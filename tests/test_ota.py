"""批量 OTA 纯逻辑单元测试（不触碰真实小车）。"""
import hashlib
import io
import os
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import ota_package
import ota_service


def make_fake_package(directory, version="0.7.5", filename="aka-00-server"):
    """拼一个「sh 头 + gzip tar(含 ./VERSION)」的最小合法升级包。

    PAYLOAD_OFFSET 是 1-based：gzip 首字节的 1-based 下标 = 头长度 + 1。
    """
    version_bytes = f"{version}@1794985457\n".encode("utf-8")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("./VERSION")
        info.size = len(version_bytes)
        tf.addfile(info, io.BytesIO(version_bytes))
    payload = buf.getvalue()

    template = b"#!/bin/sh\n# fake ota installer\nPAYLOAD_OFFSET=%07d\n"
    head_len = len(template % 0)
    data = (template % (head_len + 1)) + payload
    path = os.path.join(directory, filename)
    with open(path, "wb") as f:
        f.write(data)
    return path


class ParsePackageVersionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_version_from_payload(self):
        # 文件名里没有版本号，必须从包内 ./VERSION 解析
        path = make_fake_package(self.dir, "0.7.5", "aka-00-server")
        self.assertEqual(ota_package.parse_package_version(path), "0.7.5")

    def test_filename_fallback(self):
        path = os.path.join(self.dir, "aka-00-server-v0.8.1")
        with open(path, "wb") as f:
            f.write(b"garbage, not a package")
        self.assertEqual(ota_package.parse_package_version(path), "0.8.1")

    def test_invalid_returns_none(self):
        path = os.path.join(self.dir, "aka-00-server")
        with open(path, "wb") as f:
            f.write(b"random bytes")
        self.assertIsNone(ota_package.parse_package_version(path))


class Sha256FileTest(unittest.TestCase):
    def test_matches_hashlib(self):
        with tempfile.TemporaryDirectory() as d:
            path = make_fake_package(d)
            with open(path, "rb") as f:
                expected = hashlib.sha256(f.read()).hexdigest()
            self.assertEqual(ota_package.sha256_file(path), expected)


class CompareVersionsTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(ota_package.normalize_version("v0.7.5@1794985457"), "0.7.5")
        self.assertEqual(ota_package.normalize_version(" 0.7 "), "0.7")

    def test_equal(self):
        self.assertEqual(ota_package.compare_versions("v0.7.5@1794985457", "0.7.5"), 0)
        self.assertEqual(ota_package.compare_versions("0.7", "0.7.0"), 0)

    def test_older_higher(self):
        self.assertEqual(ota_package.compare_versions("0.7.0", "0.7.5"), -1)
        self.assertEqual(ota_package.compare_versions("0.8", "0.7.9"), 1)

    def test_unparseable_only_equality(self):
        self.assertEqual(ota_package.compare_versions("dev-build", "dev-build"), 0)
        self.assertIsNone(ota_package.compare_versions("dev-build", "0.7.5"))
        self.assertIsNone(ota_package.compare_versions("", "0.7.5"))


class UrlDownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        package = make_fake_package(self.dir, "0.7.5", "aka-00-server-v0.7.5")
        with open(package, "rb") as f:
            self.data = f.read()

        holder = {"data": self.data, "path": "/files/pkg"}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != holder["path"]:
                    self.send_error(404)
                    return
                data = holder["data"]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, fmt, *args):
                pass

        self.holder = holder
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_download_writes_file_and_reports_progress(self):
        dest = os.path.join(self.dir, "packages")
        seen = []
        path = ota_package.download_package(
            f"http://127.0.0.1:{self.port}/files/pkg",
            dest_dir=dest,
            progress_callback=lambda got, total: seen.append((got, total)),
        )
        self.assertTrue(os.path.exists(path))
        self.assertEqual(os.path.basename(path), "pkg")
        self.assertEqual(ota_package.sha256_file(path), hashlib.sha256(self.data).hexdigest())
        self.assertTrue(seen)
        self.assertEqual(seen[-1][0], len(self.data))

    def test_download_rejects_invalid_package(self):
        self.holder["data"] = b"not a package"
        bad_dir = os.path.join(self.dir, "bad")
        with self.assertRaises(RuntimeError):
            ota_package.download_package(
                f"http://127.0.0.1:{self.port}/files/pkg", dest_dir=bad_dir)
        self.assertFalse(os.path.isdir(bad_dir) and os.listdir(bad_dir))


class SelectTargetsTest(unittest.TestCase):
    def test_filters(self):
        devices = [
            {"ap_name": "a", "lan_ip": "10.0.0.2", "ignored": False},
            {"ap_name": "b", "lan_ip": "", "ignored": False},
            {"ap_name": "c", "lan_ip": "192.168.4.1", "ignored": False},
            {"ap_name": "d", "lan_ip": "获取中...", "ignored": False},
            {"ap_name": "e", "lan_ip": "10.0.0.9", "ignored": True},
        ]
        names = [d["ap_name"] for d in ota_service.select_ota_targets(devices)]
        self.assertEqual(names, ["a"])


class BootstrapScriptTest(unittest.TestCase):
    def test_contents(self):
        sha = "0cd3d131deadbeef" * 4
        script = ota_service.build_bootstrap_script(
            "10.0.0.1", 18080, "/t/ab12cd34ef56/pk9", 52343673, sha)
        self.assertIn("http://10.0.0.1:18080/t/ab12cd34ef56/pk9", script)
        self.assertIn('"52343673"', script)
        self.assertIn(sha, script)
        self.assertIn('trap \'rm -f "$LOCK"\' EXIT', script)
        self.assertIn('"$TMP" --update', script)
        self.assertIn("chmod 755", script)
        self.assertNotIn("exec ", script)

    def test_captures_update_output(self):
        # --update 的输出原来被 install.sh 丢到 /dev/null，失败时无从排查；
        # 现在要落到板上的日志文件里。
        script = ota_service.build_bootstrap_script(
            "10.0.0.1", 18080, "/t/ab12cd34ef56/pk9", 52343673, "deadbeef" * 8)
        self.assertIn("ota-update.log", script)

    def test_relaunches_service_when_capp_down(self):
        # --update 失败时 stop_service 已杀掉 init.sh 守护和 aka-capp，
        # 没有兜底就会「服务全死、只剩热点，必须断电重启」。
        # bootstrap 必须在 capp 没起来时重新拉起 init.sh。
        script = ota_service.build_bootstrap_script(
            "10.0.0.1", 18080, "/t/ab12cd34ef56/pk9", 52343673, "deadbeef" * 8)
        self.assertIn("[a]ka-capp", script)        # 检测 capp 是否在跑
        self.assertIn('"$DIR/init.sh"', script)    # 兜底拉起守护脚本
        # 兜底必须在 --update 返回之后（即失败路径）才执行
        self.assertGreater(script.index('"$DIR/init.sh"'),
                           script.index('"$TMP" --update'))


class PackageServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = make_fake_package(self.tmp.name)
        with open(self.path, "rb") as f:
            self.data = f.read()
        self.server = ota_service.PackageServer(
            self.path, token="abc123", port=0, bind_ip="127.0.0.1")
        self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def _get(self, path):
        import urllib.request
        url = f"http://127.0.0.1:{self.server.port}{path}"
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.read()

    def test_serves_package_with_token(self):
        body = self._get("/t/abc123/pkg")
        self.assertEqual(body, self.data)
        self.assertEqual(self.server.served_count, 1)
        self.assertEqual(self.server.served_bytes, len(self.data))

    def test_wrong_path_is_404(self):
        import urllib.error
        for path in ("/t/wrong/pkg", "/t/abc123/other", "/t/../pkg"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._get(path)
            self.assertEqual(ctx.exception.code, 404)


class PackageServerTransferLogTest(unittest.TestCase):
    """拉包过程要能报出：开始 / 每 10% 进度 / 完成（含耗时）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "pkg.bin")
        self.data = b"\0" * (1024 * 1024)  # 1MB，保证多块传输
        with open(self.path, "wb") as f:
            f.write(self.data)
        self.events = []
        self.server = ota_service.PackageServer(
            self.path, token="tok", port=0, bind_ip="127.0.0.1",
            on_event=lambda kind, info: self.events.append((kind, dict(info))))
        self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def test_events_cover_full_transfer(self):
        import urllib.request
        url = f"http://127.0.0.1:{self.server.port}/t/tok/pkg"
        with urllib.request.urlopen(url, timeout=5) as resp:
            self.assertEqual(len(resp.read()), len(self.data))
        kinds = [k for k, _ in self.events]
        self.assertEqual(kinds[0], "start")
        self.assertEqual(kinds[-1], "done")
        self.assertIn("progress", kinds)
        self.assertEqual(self.events[0][1]["size"], len(self.data))
        self.assertIn("client", self.events[0][1])
        pcts = [i["pct"] for k, i in self.events if k == "progress"]
        self.assertEqual(pcts, sorted(pcts))
        self.assertGreaterEqual(max(pcts), 50)
        done = self.events[-1][1]
        self.assertEqual(done["sent"], len(self.data))
        self.assertIn("elapsed", done)


class FakeCar:
    """模拟一台车的 OTA 行为。

    offline_polls: 推送后多少次轮询返回「不可达」再恢复；None = 永远不可达。
    final_version: 恢复后报告的版本。
    """

    def __init__(self, version="0.7.0", final_version="0.7.5",
                 offline_polls=1, support_ota=True):
        self.version = version
        self.final_version = final_version
        self.offline_polls = offline_polls
        self.support_ota = support_ota
        self.pushed = False
        self.polls = 0
        self.uploads = []

    def get_version(self, ip=None, timeout=None):
        if not self.support_ota:
            return {}
        if not self.pushed:
            return {"version": self.version}
        self.polls += 1
        if self.offline_polls is None:
            return {}
        if self.polls <= self.offline_polls:
            return {}
        return {"version": self.final_version}

    def get_system_info(self, ip=None, timeout=None):
        return {"ip": ip, "mac": "aa:bb:cc:dd:ee:ff"}

    def post_bootstrap(self, ip, script_bytes, filename="x", timeout=None):
        self.uploads.append(script_bytes)
        self.pushed = True
        self.polls = 0
        return True, ""


def run_one(car, device=None, target="0.7.5", force=False, cancel=None, wait_timeout=3,
            boot_log="", logs=None, poll_log_interval=0):
    device = device or {"ap_name": "car1", "lan_ip": "10.0.0.2", "ignored": False}
    phases = []
    with mock.patch.object(ota_service.car_api, "get_ota_version", car.get_version), \
         mock.patch.object(ota_service.car_api, "get_system_info", car.get_system_info), \
         mock.patch.object(ota_service.car_api, "post_ota_bootstrap", car.post_bootstrap), \
         mock.patch.object(ota_service.car_api, "get_ota_boot_log",
                           lambda ip=None, timeout=None: boot_log):
        result = ota_service._upgrade_device(
            device, target, force, "10.0.0.1", 18080, "/t/tok/pkg",
            1234, "deadbeef", logs.append if logs is not None else (lambda m: None),
            on_phase=lambda d, p: phases.append(p),
            cancel_check=cancel,
            wait_timeout=wait_timeout,
            poll_interval=0.01,
            version_confirm_delay=0,
            poll_log_interval=poll_log_interval,
        )
    return result, phases


class UpgradeDeviceTest(unittest.TestCase):
    def test_success(self):
        car = FakeCar()
        (status, note, version), phases = run_one(car)
        self.assertEqual(status, "success")
        self.assertEqual(version, "0.7.5")
        self.assertIn("reboot_wait", phases)
        self.assertTrue(car.uploads)
        self.assertIn(b"/t/tok/pkg", car.uploads[0])

    def test_success_records_car_version(self):
        device = {"ap_name": "car1", "lan_ip": "10.0.0.2", "ignored": False}
        car = FakeCar(version="0.7.0", final_version="0.7.5", offline_polls=2)
        (status, _, _), _ = run_one(car, device=device)
        self.assertEqual(status, "success")
        self.assertEqual(device["car_version"], "0.7.5")
        self.assertTrue(device["car_version_at"])

    def test_preflight_records_current_version_when_skipped(self):
        device = {"ap_name": "car1", "lan_ip": "10.0.0.2", "ignored": False}
        (status, _, _), _ = run_one(FakeCar(version="0.7.5"), device=device)
        self.assertEqual(status, "skipped_latest")
        self.assertEqual(device["car_version"], "0.7.5")
        self.assertTrue(device["car_version_at"])

    def test_skipped_latest(self):
        (status, _, _), phases = run_one(FakeCar(version="0.7.5"))
        self.assertEqual(status, "skipped_latest")
        self.assertEqual(phases, ["preflight"])

    def test_skipped_newer(self):
        (status, note, version), _ = run_one(FakeCar(version="0.8.0"))
        self.assertEqual(status, "skipped_newer")
        self.assertIn("0.8.0", note)
        self.assertEqual(version, "0.8.0")

    def test_force_upgrades_same_version(self):
        car = FakeCar(version="0.7.5", final_version="0.7.5")
        (status, _, _), _ = run_one(car, force=True)
        self.assertEqual(status, "success")
        self.assertTrue(car.pushed)

    def test_version_unchanged_after_reboot(self):
        car = FakeCar(version="0.7.0", final_version="0.7.0", offline_polls=1)
        (status, note, _), _ = run_one(car)
        self.assertEqual(status, "failed")
        self.assertIn("重启后版本仍为 0.7.0", note)

    def test_version_unchanged_includes_boot_log(self):
        car = FakeCar(version="0.7.0", final_version="0.7.0", offline_polls=1)
        (status, note, _), _ = run_one(
            car, boot_log="start\ninstall ok\ndownload failed rc=7\n")
        self.assertEqual(status, "failed")
        self.assertIn("download failed rc=7", note)

    def test_timeout_without_reboot(self):
        car = FakeCar(version="0.7.0", final_version="0.7.0", offline_polls=0)
        (status, note, _), _ = run_one(car, wait_timeout=0.3)
        self.assertEqual(status, "failed")
        self.assertIn("车未重启", note)

    def test_timeout_stuck_offline(self):
        car = FakeCar(version="0.7.0", offline_polls=None)
        (status, note, _), _ = run_one(car, wait_timeout=0.3)
        self.assertEqual(status, "failed")
        self.assertIn("卡在下载/安装", note)

    def test_old_firmware_without_ota(self):
        car = FakeCar(support_ota=False)
        (status, note, _), _ = run_one(car)
        self.assertEqual(status, "failed")
        self.assertIn("不支持 OTA", note)

    def test_cancel_returns_interrupted(self):
        (status, _, _), _ = run_one(FakeCar(), cancel=lambda: True)
        self.assertEqual(status, "interrupted")

    def test_confirm_phase_before_recheck(self):
        car = FakeCar(version="0.7.0", final_version="0.7.5", offline_polls=2)
        (status, _, _), phases = run_one(car, wait_timeout=1)
        self.assertEqual(status, "success")
        self.assertIn("confirm", phases)

    def test_boot_log_failure_fails_fast(self):
        car = FakeCar(version="0.7.0", final_version="0.7.0", offline_polls=0)
        with mock.patch.object(config, "OTA_BOOT_CHECK_AFTER", 0):
            (status, note, _), _ = run_one(
                car, wait_timeout=5, boot_log="start\ndownload failed rc=7\n")
        self.assertEqual(status, "failed")
        self.assertIn("download failed rc=7", note)
        self.assertIn("防火墙", note)
        self.assertIn("18080", note)

    def test_boot_log_without_failure_keeps_waiting(self):
        car = FakeCar(version="0.7.0", final_version="0.7.0", offline_polls=0)
        with mock.patch.object(config, "OTA_BOOT_CHECK_AFTER", 0):
            (status, note, _), _ = run_one(
                car, wait_timeout=0.3, boot_log="start\ninstall ok\n")
        self.assertEqual(status, "failed")
        self.assertIn("车未重启", note)


class WaitPollLoggingTest(unittest.TestCase):
    """重启等待阶段的日志：开始 → 下线 → 状态变化 → 版本复核。"""

    def test_logs_offline_and_confirm(self):
        logs = []
        car = FakeCar(version="0.7.0", final_version="0.7.5", offline_polls=2)
        (status, _, _), _ = run_one(car, wait_timeout=1, logs=logs)
        self.assertEqual(status, "success")
        text = "\n".join(logs)
        self.assertIn("等待重启", text)
        self.assertIn("已下线", text)
        self.assertIn("轮询", text)
        self.assertIn("离线", text)
        self.assertIn("复核", text)

    def test_heartbeat_is_throttled_when_state_unchanged(self):
        logs = []
        car = FakeCar(version="0.7.0", final_version="0.7.5", offline_polls=50)
        run_one(car, wait_timeout=0.6, logs=logs, poll_log_interval=100)
        offline_logs = [m for m in logs if "轮询" in m and "离线" in m]
        # 状态没变、也没到心跳间隔 → 只打第一条
        self.assertEqual(len(offline_logs), 1)

    def test_logs_online_not_restarted(self):
        logs = []
        car = FakeCar(version="0.7.0", final_version="0.7.0", offline_polls=0)
        run_one(car, wait_timeout=0.2, logs=logs, poll_log_interval=0)
        text = "\n".join(logs)
        self.assertIn("尚未重启", text)


class FakeServer:
    instances = []
    emit_on_start = False
    abort_on_start = False

    def __init__(self, package_path, token=None, port=None, bind_ip="0.0.0.0",
                 on_event=None):
        self.path = f"/t/{token or 'tok'}/pkg"
        self.port = port or 18080
        self.package_path = package_path
        self.on_event = on_event
        self.started = False
        self.stopped = False
        FakeServer.instances.append(self)

    def start(self):
        self.started = True
        if self.on_event and FakeServer.emit_on_start:
            self.on_event("start", {"client": "10.9.9.9", "size": 1048576})
            if FakeServer.abort_on_start:
                self.on_event("abort", {"client": "10.9.9.9", "size": 1048576,
                                        "sent": 1024, "elapsed": 0.2})
            else:
                self.on_event("progress", {"client": "10.9.9.9", "size": 1048576,
                                           "sent": 524288, "pct": 50})
                self.on_event("done", {"client": "10.9.9.9", "size": 1048576,
                                       "sent": 1048576, "elapsed": 2.0})
        return self

    def stop(self):
        self.stopped = True


class RunBatchOtaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.package = make_fake_package(self.tmp.name, "0.7.5")
        import config
        self.log_patch = mock.patch.object(
            config, "LOG_FILE", os.path.join(self.tmp.name, "log.txt"))
        self.log_patch.start()
        FakeServer.instances = []

    def tearDown(self):
        self.log_patch.stop()
        self.tmp.cleanup()

    def _run(self, cars, devices, cancel_check=None, wait_timeout=3, max_workers=1,
             logs=None, on_phase=None, on_transfer=None):
        def get_version(ip=None, timeout=None):
            return cars[ip].get_version(ip, timeout)

        def get_sys(ip=None, timeout=None):
            return {"ip": ip}

        def post(ip, script_bytes, filename="x", timeout=None):
            return cars[ip].post_bootstrap(ip, script_bytes)

        done = []
        results = []
        with mock.patch.object(ota_service, "PackageServer", FakeServer), \
             mock.patch.object(ota_service.car_api, "get_ota_version", get_version), \
             mock.patch.object(ota_service.car_api, "get_system_info", get_sys), \
             mock.patch.object(ota_service.car_api, "post_ota_bootstrap", post), \
             mock.patch.object(ota_service.car_api, "get_ota_boot_log",
                               lambda ip=None, timeout=None: ""):
            ota_service.run_batch_ota(
                devices, self.package, "0.7.5", local_ip="10.0.0.1",
                max_workers=max_workers,
                on_device_done=done.append,
                on_log=logs.append if logs is not None else None,
                on_phase=on_phase,
                on_transfer=on_transfer,
                on_complete=lambda *a: results.append(a),
                cancel_check=cancel_check,
                wait_timeout=wait_timeout,
                poll_interval=0.01,
                version_confirm_delay=0,
            )
        return done, results

    def test_success_and_latest(self):
        cars = {"10.0.0.2": FakeCar(version="0.7.0"),
                "10.0.0.3": FakeCar(version="0.7.5")}
        devices = [
            {"ap_name": "car1", "lan_ip": "10.0.0.2", "ignored": False},
            {"ap_name": "car2", "lan_ip": "10.0.0.3", "ignored": False},
        ]
        done, results = self._run(cars, devices)
        self.assertEqual(len(done), 2)
        self.assertEqual(results[-1], (1, 0, 1, 0, 0))
        self.assertEqual(devices[0]["ota_status"], "success")
        self.assertEqual(devices[0]["ota_version"], "0.7.5")
        self.assertEqual(devices[1]["ota_status"], "skipped_latest")
        self.assertTrue(FakeServer.instances[-1].started)
        self.assertTrue(FakeServer.instances[-1].stopped)

    def test_failed_and_interrupted(self):
        cars = {"10.0.0.2": FakeCar(version="0.7.0", final_version="0.7.0"),
                "10.0.0.3": FakeCar(version="0.7.0")}
        devices = [
            {"ap_name": "car1", "lan_ip": "10.0.0.2", "ignored": False},
            {"ap_name": "car2", "lan_ip": "10.0.0.3", "ignored": False},
        ]
        flag = {"cancel": False}

        def on_done(device):
            flag["cancel"] = True

        cars["10.0.0.2"].offline_polls = 1
        results = []
        with mock.patch.object(ota_service, "PackageServer", FakeServer), \
             mock.patch.object(ota_service.car_api, "get_ota_version",
                               lambda ip=None, timeout=None: cars[ip].get_version(ip, timeout)), \
             mock.patch.object(ota_service.car_api, "get_system_info",
                               lambda ip=None, timeout=None: {"ip": ip}), \
             mock.patch.object(ota_service.car_api, "post_ota_bootstrap",
                               lambda ip, s, filename="x", timeout=None: cars[ip].post_bootstrap(ip, s)), \
             mock.patch.object(ota_service.car_api, "get_ota_boot_log",
                               lambda ip=None, timeout=None: ""):
            ota_service.run_batch_ota(
                devices, self.package, "0.7.5", local_ip="10.0.0.1",
                max_workers=1, on_device_done=on_done,
                on_complete=lambda *a: results.append(a),
                wait_timeout=0.3, poll_interval=0.01, version_confirm_delay=0,
                cancel_check=lambda: flag["cancel"],
            )
        self.assertEqual(results[-1], (0, 1, 0, 0, 1))
        self.assertEqual(sorted(d["ota_status"] for d in devices),
                         ["failed", "interrupted"])

    def test_transfer_events_are_logged(self):
        FakeServer.emit_on_start = True
        self.addCleanup(setattr, FakeServer, "emit_on_start", False)
        cars = {"10.0.0.2": FakeCar(version="0.7.5")}
        devices = [{"ap_name": "car1", "lan_ip": "10.0.0.2", "ignored": False}]
        logs = []
        self._run(cars, devices, logs=logs)
        text = "\n".join(logs)
        self.assertIn("10.9.9.9 开始下载升级包", text)
        self.assertIn("下载 50%", text)
        self.assertIn("下载完成", text)

    def test_transfer_and_phase_callbacks_map_client_ip(self):
        FakeServer.emit_on_start = True
        self.addCleanup(setattr, FakeServer, "emit_on_start", False)
        cars = {"10.9.9.9": FakeCar(version="0.7.5")}
        devices = [{"ap_name": "car1", "lan_ip": "10.9.9.9", "ignored": False}]
        transfers, phases = [], []
        self._run(
            cars, devices,
            on_phase=lambda d, p: phases.append((d["ap_name"], p)),
            on_transfer=lambda d, pct, sent, size:
                transfers.append((d["ap_name"], pct, sent, size)),
        )
        self.assertEqual(transfers, [
            ("car1", 0, 0, 1048576),
            ("car1", 50, 524288, 1048576),
            ("car1", 100, 1048576, 1048576),
        ])
        self.assertEqual(phases[:2], [("car1", "download"), ("car1", "install")])

    def test_abort_marks_download_failed(self):
        FakeServer.emit_on_start = True
        FakeServer.abort_on_start = True
        self.addCleanup(setattr, FakeServer, "emit_on_start", False)
        self.addCleanup(setattr, FakeServer, "abort_on_start", False)
        cars = {"10.9.9.9": FakeCar(version="0.7.5")}
        devices = [{"ap_name": "car1", "lan_ip": "10.9.9.9", "ignored": False}]
        transfers, phases = [], []
        self._run(
            cars, devices,
            on_phase=lambda d, p: phases.append((d["ap_name"], p)),
            on_transfer=lambda d, pct, sent, size:
                transfers.append((d["ap_name"], pct, sent, size)),
        )
        self.assertIn(("car1", "download_failed"), phases)
        self.assertEqual(transfers, [("car1", 0, 0, 1048576)])

    def test_no_targets(self):
        results = []
        ota_service.run_batch_ota(
            [{"ap_name": "x", "lan_ip": "", "ignored": False}],
            self.package, "0.7.5", local_ip="10.0.0.1",
            on_complete=lambda *a: results.append(a))
        self.assertEqual(results[-1], (0, 0, 0, 0, 0))


class UpdateOtaResultTest(unittest.TestCase):
    def test_fields(self):
        import data_manager
        device = data_manager.create_default_device("car-x")
        self.assertEqual(device["ota_status"], "")
        data_manager.update_ota_result(device, "success", version="0.7.5", note="ok")
        self.assertEqual(device["ota_status"], "success")
        self.assertEqual(device["ota_version"], "0.7.5")
        self.assertEqual(device["ota_note"], "ok")
        self.assertTrue(device["ota_at"])

    def test_csv_contains_ota_columns(self):
        import data_manager
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.csv")
            device = data_manager.create_default_device("car-x")
            data_manager.update_ota_result(device, "failed", note="x")
            data_manager.export_csv([device], path)
            with open(path, encoding="utf-8-sig") as f:
                header = f.readline().strip()
        for col in ("ota_status", "ota_version", "ota_note", "ota_at",
                    "car_version", "car_version_at"):
            self.assertIn(col, header)


class DeviceForClientTest(unittest.TestCase):
    def test_matches_exact_lan_ip(self):
        devices = [{"ap_name": "a", "lan_ip": "10.0.0.2"},
                   {"ap_name": "b", "lan_ip": "10.0.0.22"}]
        self.assertEqual(
            ota_service.device_for_client(devices, "10.0.0.2")["ap_name"], "a")
        self.assertIsNone(ota_service.device_for_client(devices, "10.0.0.9"))
        self.assertIsNone(ota_service.device_for_client(devices, ""))
        self.assertIsNone(ota_service.device_for_client([], "10.0.0.2"))


class PackageServerEventStepTest(unittest.TestCase):
    def test_event_step_comes_from_config(self):
        import urllib.request
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pkg.bin")
            with open(path, "wb") as f:
                f.write(b"\0" * (1024 * 1024))
            events = []
            server = ota_service.PackageServer(
                path, token="tok", port=0, bind_ip="127.0.0.1",
                on_event=lambda kind, info: events.append((kind, dict(info))))
            server.start()
            try:
                with mock.patch.object(config, "OTA_TRANSFER_EVENT_STEP", 50):
                    with urllib.request.urlopen(
                            f"http://127.0.0.1:{server.port}/t/tok/pkg",
                            timeout=5) as resp:
                        resp.read()
            finally:
                server.stop()
        pcts = [i["pct"] for k, i in events if k == "progress"]
        self.assertEqual(pcts, [50])
