# OTA 实时进度与云端最新包 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让批量 OTA 在设备卡片上实时显示阶段与下载百分比，OTA 对话框一键获取云端最新包，并修复 408 误判与防火墙失败空等 900 秒的问题。

**Architecture:** 复用 `PackageServer` 的 `start/progress/done/abort` 事件，按客户端 IP 映射到设备的 `lan_ip`，经 `run_batch_ota` 的新增 `on_transfer` 回调串行送给 GUI；GUI 只原地更新卡片里的进度条/文字两个控件。新增独立 `cloud_ota.py` 负责云端 featured 查询与按版本落盘；`car_api` 的 408 路径改为先等真实 IP；`_upgrade_device` 在等待阶段读车侧 boot 日志做快速失败。

**Tech Stack:** Python 3、Flet 0.86、requests、unittest、PyInstaller。

**约定：** 本仓库此前所有改动均未提交 git（仓库只有一个 `init` 提交），本计划不包含 git 提交步骤；实现完成后由用户决定是否统一提交。

---

## 文件结构

| 文件 | 职责 | 改动 |
|------|------|------|
| `config.py` | 全部可调常量 | 新增 5 个常量 |
| `car_api.py` | 小车 HTTP；408 等待策略 | 修改 `_wait_robot_ip` / `send_wifi_config` |
| `cloud_ota.py` | 云端 featured 查询、下载、按版本落盘/复用 | **新增** |
| `ota_service.py` | 批量 OTA 编排与传输事件 | `device_for_client`、`on_transfer`、事件步长、boot 快速失败、confirm 相位 |
| `gui_flet.py` | Flet 界面 | 卡片进度行、云端按钮、状态清理 |
| `tests/test_cloud_ota.py` | 云端包纯逻辑测试 | **新增** |
| `tests/test_ota.py` | OTA 编排测试 | 增补映射/回调/快速失败 |
| `tests/test_car_connect.py` | 配网纯逻辑测试 | 增补 408 等待用例 |
| `tests/test_gui_repaint.py` | 客户端可见状态测试 | 增补进度行/云端按钮 |
| `README.md` | 使用说明 | 新按钮、进度、408、快速失败 |

---

## Task 1: 408 等待真实 IP（config + car_api）

**Files:**
- Modify: `config.py:63-92`
- Modify: `car_api.py:66-84`, `car_api.py:260-266`
- Test: `tests/test_car_connect.py`（追加到文件末尾）

- [ ] **Step 1: 写失败测试**

在 `tests/test_car_connect.py` 末尾追加：

```python
class SendWifiConfigWaitTest(unittest.TestCase):
    """408 后车可能仍在关联：先等真实 IP，再决定是否重发。"""

    class _Resp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    def _run(self, post_statuses, ip_values, wait_timeout):
        posts, gets, logs = [], [], []

        def fake_post(url, json=None, timeout=None):
            posts.append(json)
            status = post_statuses[min(len(posts) - 1, len(post_statuses) - 1)]
            if status == 408:
                return self._Resp(408, {"error": "连接失败，请检查密码或信号"})
            return self._Resp(200, {"ip": "172.16.1.9"})

        def fake_get(url, timeout=None):
            gets.append(url)
            ip = ip_values.pop(0) if ip_values else ""
            return self._Resp(200, {"ip": ip})

        result = {"ip": None, "error": None}
        with mock.patch.object(car_api.requests, "post", fake_post), \
             mock.patch.object(car_api.requests, "get", fake_get), \
             mock.patch.object(car_api.time, "sleep", lambda s: None), \
             mock.patch.object(config, "ROBOT_CONNECT_WAIT_TIMEOUT", wait_timeout):
            try:
                result["ip"] = car_api.send_wifi_config(
                    "192.168.4.1", "lab", "pass1234", logs.append)
            except RuntimeError as e:
                result["error"] = str(e)
        return result, posts, gets, logs

    def test_408_then_ip_appears_without_second_post(self):
        result, posts, gets, logs = self._run([408], ["172.16.1.9"], 5)
        self.assertEqual(result["ip"], "172.16.1.9")
        self.assertEqual(len(posts), 1)
        self.assertTrue(gets)
        self.assertIn("仍在连接中", "\n".join(logs))

    def test_408_then_timeout_posts_again(self):
        result, posts, _, logs = self._run([408, 200], [], 0)
        self.assertEqual(result["ip"], "172.16.1.9")
        self.assertEqual(len(posts), 2)
        self.assertIn("重新下发配置", "\n".join(logs))

    def test_two_408_raises(self):
        result, posts, _, logs = self._run([408, 408], [], 0)
        self.assertIsNone(result["ip"])
        self.assertIn("连接失败", result["error"])
        self.assertIn("仍在连接中", "\n".join(logs))
```

- [ ] **Step 2: 运行测试确认失败**

```bash
cd "E:/Project/工作空间/辰龙AI教育机器人/教学工具/car-connect-小车批量联网工具"
python -m unittest discover -s tests -p "test_car_connect.py" -v
```

预期：`FAIL` 或 `ERROR`（`_wait_robot_ip` 不接受 `timeout_message`；408 日志仍是旧文案）。

- [ ] **Step 3: 加 config 常量**

在 `config.py` 的 `ROBOT_IP_WAIT_TIMEOUT` 之后追加：

```python
# /api/wifi/connect 返回 408 后，等待车拿到真实内网 IP 的时长（秒）；
# 超时仍没拿到才重新下发配置
ROBOT_CONNECT_WAIT_TIMEOUT = 20
```

在 `OTA_TRANSFER_LOG_STEP` 之后追加：

```python
# 设备卡片进度事件的百分比步长（拉包日志仍按 OTA_TRANSFER_LOG_STEP）
OTA_TRANSFER_EVENT_STEP = 2
# 推送引导脚本后多少秒开始读车侧 boot 日志（下载/校验失败快速判定）
OTA_BOOT_CHECK_AFTER = 10

# 云端最新 OTA 版本接口（featured，无需鉴权）
CLOUD_OTA_CHECK_URL = "https://api.chenlongrobot.com/api/user/robot-versions/featured"
# 查询云端版本的 HTTP 超时（秒）
CLOUD_OTA_TIMEOUT = 15
```

- [ ] **Step 4: 改 `_wait_robot_ip` 支持中性提示**

把 `car_api.py:66-84` 整段替换为：

```python
def _wait_robot_ip(robot_ip, log, timeout=None, timeout_message=None):
    """轮询 /api/wifi/ip 拿到真实内网 IP；超时返回空串。"""
    if timeout is None:
        timeout = config.ROBOT_IP_WAIT_TIMEOUT
    url = f"{_base_url(robot_ip)}{config.ROBOT_IP_ENDPOINT}"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = requests.get(url, timeout=5)
            data = _json_or_empty(response) if response.status_code == 200 else {}
            ip = (data.get("ip") or "").strip()
            if ip and ip != _AP_SELF_IP and ip != IP_PENDING_TEXT:
                log(f"  轮询到小车内网 IP: {ip}")
                return ip
        except requests.exceptions.RequestException:
            pass
        time.sleep(1)
    if timeout_message:
        log(timeout_message)
    else:
        log(f"  小车已连上目标 WiFi，但 {timeout} 秒内没取到内网 IP")
    return ""
```

- [ ] **Step 5: 改 `send_wifi_config` 的 408 分支**

把 `car_api.py` 中这段：

```python
            reason = _error_text(response)
            last_error = reason
            if response.status_code == 408 and attempt < 2:
                log(f"  小车连目标 WiFi 失败：{reason}，5 秒后重试")
                time.sleep(5)
                continue
            raise RuntimeError(reason)
```

替换为：

```python
            reason = _error_text(response)
            last_error = reason
            if response.status_code == 408 and attempt < 2:
                wait = config.ROBOT_CONNECT_WAIT_TIMEOUT
                log(f"  小车返回 408：仍在连接中，等待最多 {wait} 秒…")
                lan_ip = _wait_robot_ip(
                    robot_ip, log, timeout=wait,
                    timeout_message=f"  小车仍未连上目标 WiFi，5 秒后重新下发配置")
                if lan_ip:
                    return lan_ip
                time.sleep(5)
                continue
            raise RuntimeError(reason)
```

说明：第二次仍 408 时 `attempt == 2`，直接 `raise RuntimeError(reason)`，不再空等。

- [ ] **Step 6: 运行测试确认通过**

```bash
python -m unittest discover -s tests -p "test_car_connect.py" -v
```

预期：`Ran N tests ... OK`（含新增 3 个）。

---

## Task 2: 新增 `cloud_ota.py`

**Files:**
- Create: `cloud_ota.py`
- Test: `tests/test_cloud_ota.py`（新增）

- [ ] **Step 1: 写失败测试**

新建 `tests/test_cloud_ota.py`：

```python
"""云端最新 OTA 包：响应解析、查询、下载/复用（不访问真实云端）。"""
import io
import os
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

import cloud_ota


def make_fake_package(directory, version="0.7.6",
                      filename="chenlong-ota-v0.7.6.bin"):
    """最小合法升级包（sh 头 + gzip tar(含 ./VERSION)），与 test_ota 同构。"""
    version_bytes = f"{version}@1795500000\n".encode("utf-8")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("./VERSION")
        info.size = len(version_bytes)
        tf.addfile(info, io.BytesIO(version_bytes))
    payload = buf.getvalue()
    template = b"#!/bin/sh\n# fake ota installer\nPAYLOAD_OFFSET=%07d\n"
    head_len = len(template % 0)
    path = os.path.join(directory, filename)
    with open(path, "wb") as f:
        f.write((template % (head_len + 1)) + payload)
    return path


def featured(version="v0.7.6", url="https://oss.example.com/pkg.bin",
             date="2026-11-23", notes="修复中文 WiFi"):
    return {"code": 200, "message": "success",
            "data": {"versionNumber": version, "imageUrl": url,
                     "releaseDate": date, "softwareDesc": notes}}


class _Resp:
    def __init__(self, status_code=200, payload=None, json_error=False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("no json")
        return self._payload


class ParseFeaturedResponseTest(unittest.TestCase):
    def test_ok(self):
        release = cloud_ota.parse_featured_response(featured())
        self.assertEqual(release["version"], "v0.7.6")
        self.assertEqual(release["url"], "https://oss.example.com/pkg.bin")
        self.assertEqual(release["release_date"], "2026-11-23")
        self.assertEqual(release["notes"], "修复中文 WiFi")

    def test_code_not_200(self):
        payload = {"code": 500, "message": "server error"}
        with self.assertRaises(RuntimeError) as ctx:
            cloud_ota.parse_featured_response(payload)
        self.assertIn("server error", str(ctx.exception))

    def test_missing_data(self):
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response({"code": 200})

    def test_missing_version(self):
        payload = featured(version="")
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response(payload)

    def test_missing_url(self):
        payload = featured(url="")
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response(payload)

    def test_url_must_be_http(self):
        payload = featured(url="ftp://oss.example.com/pkg.bin")
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response(payload)


class FetchLatestReleaseTest(unittest.TestCase):
    def _fetch(self, response=None, exc=None):
        def fake_get(url, timeout=None):
            if exc is not None:
                raise exc
            return response

        with mock.patch.object(cloud_ota.requests, "get", fake_get):
            return cloud_ota.fetch_latest_release()

    def test_ok(self):
        release = self._fetch(_Resp(payload=featured()))
        self.assertEqual(release["version"], "v0.7.6")

    def test_http_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._fetch(_Resp(status_code=500))
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_non_json(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._fetch(_Resp(json_error=True))
        self.assertIn("不是 JSON", str(ctx.exception))

    def test_network_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._fetch(exc=requests.exceptions.ConnectionError("boom"))
        self.assertIn("查询云端版本失败", str(ctx.exception))


class DownloadReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_reuses_same_version_package(self):
        path = make_fake_package(self.dir, "0.7.6")
        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=AssertionError("不应下载")):
            got, reused = cloud_ota.download_release(
                {"version": "v0.7.6", "url": "https://x/y"}, dest_dir=self.dir)
        self.assertEqual(got, path)
        self.assertTrue(reused)

    def test_downloads_and_renames_to_package_version(self):
        def fake_download(url, dest_dir=None, progress_callback=None):
            return make_fake_package(dest_dir, "0.7.6", "20261123_174267")

        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=fake_download):
            got, reused = cloud_ota.download_release(
                {"version": "v0.7.6", "url": "https://x/y"}, dest_dir=self.dir)
        self.assertFalse(reused)
        self.assertEqual(os.path.basename(got), "chenlong-ota-v0.7.6.bin")
        self.assertTrue(os.path.isfile(got))

    def test_package_version_wins_over_cloud_version(self):
        def fake_download(url, dest_dir=None, progress_callback=None):
            return make_fake_package(dest_dir, "0.7.5", "cloud-v0.8.0")

        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=fake_download):
            got, _ = cloud_ota.download_release(
                {"version": "v0.8.0", "url": "https://x/y"}, dest_dir=self.dir)
        self.assertEqual(os.path.basename(got), "chenlong-ota-v0.7.5.bin")

    def test_download_error_propagates(self):
        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=RuntimeError("下载失败: 403")):
            with self.assertRaises(RuntimeError) as ctx:
                cloud_ota.download_release(
                    {"version": "v0.7.6", "url": "https://x/y"},
                    dest_dir=self.dir)
        self.assertIn("下载失败", str(ctx.exception))
```

- [ ] **Step 2: 运行测试确认失败**

```bash
python -m unittest discover -s tests -p "test_cloud_ota.py" -v
```

预期：`ERROR: ModuleNotFoundError: No module named 'cloud_ota'`。

- [ ] **Step 3: 实现 `cloud_ota.py`**

新建 `cloud_ota.py`：

```python
"""云端最新 OTA 包：查询 featured 版本、下载并按包内版本落盘/复用。"""
import os

import requests

import config
import ota_package


def parse_featured_response(payload):
    """
    解析 featured 接口响应。

    Returns:
        dict: {"version", "url", "release_date", "notes"}
    Raises:
        RuntimeError: 格式/字段不合法（中文原因）
    """
    if not isinstance(payload, dict):
        raise RuntimeError("云端返回格式异常（不是 JSON 对象）")
    code = payload.get("code")
    if code != 200:
        message = (payload.get("message") or payload.get("msg") or "").strip()
        raise RuntimeError(f"云端返回错误: {message or f'code={code}'}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("云端返回缺少 data 字段")
    version = (data.get("versionNumber") or "").strip()
    if not version:
        raise RuntimeError("云端未返回版本号")
    url = (data.get("imageUrl") or data.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise RuntimeError("云端未返回有效的升级包地址")
    return {
        "version": version,
        "url": url,
        "release_date": (data.get("releaseDate") or "").strip(),
        "notes": (data.get("softwareDesc") or "").strip(),
    }


def fetch_latest_release(url=None, timeout=None):
    """查询云端最新版本；任何失败抛 RuntimeError（中文原因）。"""
    url = url or config.CLOUD_OTA_CHECK_URL
    if timeout is None:
        timeout = config.CLOUD_OTA_TIMEOUT
    try:
        response = requests.get(url, timeout=timeout)
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"查询云端版本失败: {e}")
    if response.status_code != 200:
        raise RuntimeError(f"查询云端版本失败: HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("查询云端版本失败: 返回内容不是 JSON")
    return parse_featured_response(payload)


def download_release(release, dest_dir=None, progress_callback=None):
    """
    下载云端升级包到 packages/chenlong-ota-v<版本>.bin。

    同版本文件已存在且可解析时直接复用（不重新下载）；下载后以包内 VERSION
    为准命名（云端版本号与包内不一致时以包内为准）。

    Returns:
        (path, reused: bool)
    Raises:
        RuntimeError: 版本信息不完整、下载失败或内容不是合法升级包
    """
    version = (release.get("version") or "").strip()
    url = (release.get("url") or "").strip()
    if not version or not url:
        raise RuntimeError("云端版本信息不完整（缺少版本号或下载地址）")
    dest_dir = dest_dir or config.PACKAGES_DIR
    os.makedirs(dest_dir, exist_ok=True)

    target = _target_path(dest_dir, version)
    if os.path.isfile(target):
        existing = ota_package.parse_package_version(target)
        if existing and ota_package.compare_versions(existing, version) == 0:
            return target, True

    path = ota_package.download_package(url, dest_dir, progress_callback)
    actual = ota_package.parse_package_version(path)
    if not actual:
        _remove_quietly(path)
        raise RuntimeError("下载的文件不是有效的升级包")
    target = _target_path(dest_dir, actual)
    if os.path.abspath(path) != os.path.abspath(target):
        try:
            os.replace(path, target)
        except OSError as e:
            raise RuntimeError(f"保存升级包失败: {e}")
    return target, False


def _target_path(dest_dir, version):
    safe = version[1:] if version[:1] in ("v", "V") else version
    return os.path.join(dest_dir, f"chenlong-ota-v{safe}.bin")


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass
```

- [ ] **Step 4: 运行测试确认通过**

```bash
python -m unittest discover -s tests -p "test_cloud_ota.py" -v
```

预期：`Ran 14 tests ... OK`（6 个解析用例 + 4 个查询用例 + 4 个下载用例）。

---

## Task 3: `ota_service` 传输事件与设备映射

**Files:**
- Modify: `ota_service.py:21-30`（新增函数）、`192-287`（PackageServer）、`289-497`（run_batch_ota）、`168-173`（confirm 相位）
- Test: `tests/test_ota.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_ota.py` 顶部 `import ota_package` 之前加 `import config`：

```python
import config
import ota_package
import ota_service
```

在 `UpgradeDeviceTest` 内追加：

```python
    def test_confirm_phase_before_recheck(self):
        car = FakeCar(version="0.7.0", final_version="0.7.5", offline_polls=2)
        (status, _, _), phases = run_one(car, wait_timeout=1)
        self.assertEqual(status, "success")
        self.assertIn("confirm", phases)
```

把 `FakeServer` 整段替换为：

```python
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
```

把 `RunBatchOtaTest._run` 的签名与调用改为（新增 `on_phase` / `on_transfer` 并透传）：

```python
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
```

在 `RunBatchOtaTest` 内追加：

```python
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
```

在文件末尾追加：

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ota.py" -v
```

预期：`FAIL`/`ERROR`（`device_for_client` 不存在、`run_batch_ota` 不接受 `on_transfer`、`confirm` 相位未发、事件步长仍为 10）。

- [ ] **Step 3: 新增 `device_for_client`**

在 `ota_service.py` 的 `select_ota_targets` 之后追加：

```python
def device_for_client(devices, client_ip):
    """按内网 IP 精确匹配正在拉包的设备；陌生客户端返回 None。"""
    if not client_ip:
        return None
    for device in devices or []:
        if (device.get("lan_ip") or "").strip() == client_ip:
            return device
    return None
```

- [ ] **Step 4: `PackageServer` 事件步长解耦**

在 `do_GET` 里把 `next_step = config.OTA_TRANSFER_LOG_STEP` 改为：

```python
                    event_step = max(1, int(config.OTA_TRANSFER_EVENT_STEP))
                    next_event = event_step
```

把后面的进度发送块改为：

```python
                            if sent < size and size:
                                pct = int(sent * 100 / size)
                                if pct >= next_event:
                                    outer._emit("progress", client=client, size=size,
                                                sent=sent, pct=pct)
                                    while next_event <= pct:
                                        next_event += event_step
```

- [ ] **Step 5: `_upgrade_device` 发 `confirm` 相位**

在读到目标版本、`time.sleep(version_confirm_delay)` 之前插入：

```python
            phase("confirm")
```

即该分支变为：

```python
        if ota_package.compare_versions(ver_raw, target_version) == 0:
            elapsed = time.time() - wait_start
            log(f"  {name} 已上报目标版本 {target_version}（{elapsed:.0f}s），"
                f"{version_confirm_delay:g}s 后复核")
            phase("confirm")
            time.sleep(version_confirm_delay)
```

- [ ] **Step 6: `run_batch_ota` 新增 `on_transfer` 并映射设备**

签名与文档改为：

```python
def run_batch_ota(devices, package_path, target_version, force=False, local_ip=None,
                  max_workers=None, on_device_start=None, on_device_done=None,
                  on_phase=None, on_transfer=None, on_log=None, on_progress=None,
                  on_complete=None, cancel_check=None, wait_timeout=None,
                  poll_interval=None, version_confirm_delay=None):
```

docstring 中 `on_phase` 改为：

```python
        on_phase(device, phase)  phase ∈ preflight / push / reboot_wait /
                                 download / install / confirm / download_failed
        on_transfer(device, pct, sent, size)  车拉包进度（0-100）
```

把 `handle_pkg_event` 整段替换为：

```python
    log_steps = {}  # client -> 下一个要打印日志的百分比档位

    def handle_pkg_event(kind, info):
        """车从 PC 拉包的过程（PackageServer 线程发来，这里在编排线程串行处理）。"""
        client = info.get("client") or "?"
        size = info.get("size") or 0
        device = device_for_client(targets, client)
        if kind == "start":
            log(f"  {client} 开始下载升级包（{_fmt_mb(size)}）")
            log_steps[client] = max(1, int(config.OTA_TRANSFER_LOG_STEP))
            if device:
                if on_phase:
                    on_phase(device, "download")
                if on_transfer:
                    on_transfer(device, 0, 0, size)
        elif kind == "progress":
            sent = info.get("sent") or 0
            pct = info.get("pct", 0)
            if device and on_transfer:
                on_transfer(device, pct, sent, size)
            step = log_steps.get(client, max(1, int(config.OTA_TRANSFER_LOG_STEP)))
            if pct >= step:
                log(f"  {client} 下载 {pct}%"
                    f"（{_fmt_mb(sent)}/{_fmt_mb(size)}）")
                while step <= pct:
                    step += max(1, int(config.OTA_TRANSFER_LOG_STEP))
                log_steps[client] = step
        elif kind == "done":
            elapsed = info.get("elapsed") or 0
            speed = size / elapsed / 1048576 if elapsed > 0 else 0
            log(f"  {client} 下载完成 {_fmt_mb(size)}，用时 {elapsed:.1f}s"
                f"（{speed:.1f}MB/s）")
            if device:
                if on_transfer:
                    on_transfer(device, 100, size, size)
                if on_phase:
                    on_phase(device, "install")
        elif kind == "abort":
            sent = info.get("sent") or 0
            pct = int(sent * 100 / size) if size else 0
            log(f"  {client} 下载中断：已发 {_fmt_mb(sent)}（{pct}%），"
                f"用时 {(info.get('elapsed') or 0):.1f}s")
            if device and on_phase:
                on_phase(device, "download_failed")
```

- [ ] **Step 7: 运行测试确认通过**

```bash
python -m unittest discover -s tests -p "test_ota.py" -v
```

预期：`Ran N tests ... OK`。

- [ ] **Step 8: 回归 GUI 线程用例（确认未破坏串行回调）**

```bash
python -m unittest discover -s tests -p "test_gui_ui_thread.py" -v
```

预期：`OK`。

---

## Task 4: boot 日志失败快速判定

**Files:**
- Modify: `ota_service.py:17-20`（新增常量与纯函数）、`155-184`（等待循环）
- Test: `tests/test_ota.py`

- [ ] **Step 1: 写失败测试**

在 `UpgradeDeviceTest` 内追加：

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ota.py" -v
```

预期：`test_boot_log_failure_fails_fast` 失败（仍等到超时，note 不含防火墙提示）。

- [ ] **Step 3: 新增纯函数**

在 `ota_service.py` 的 `_fmt_mb` 之后追加：

```python
_BOOT_FAIL_MARKERS = ("download failed", "size mismatch", "sha256 mismatch")


def boot_log_failure(text):
    """车侧 boot 日志里最后一条下载/校验失败行；没有则返回空串。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        if any(marker in line for marker in _BOOT_FAIL_MARKERS):
            return line
    return ""
```

- [ ] **Step 4: 等待循环接入快速判定**

在 `_upgrade_device` 的等待循环里，`ver_raw = (info.get("version") or "").strip()` 之后插入：

```python
        if (not seen_offline
                and time.time() - push_start >= config.OTA_BOOT_CHECK_AFTER):
            failure = boot_log_failure(car_api.get_ota_boot_log(ip))
            if failure:
                log(f"  {name} 车侧下载/校验失败：{failure}")
                return "failed", (
                    f"车侧下载/校验失败：{failure}；请确认 Windows 防火墙已放行 "
                    f"TCP {config.OTA_PORT}，且电脑与小车在同一网络"), ""
```

说明：只在「尚未离线」（车还活着、能取日志）时判定；`OTA_WAIT_TIMEOUT=900` 保留为最终兜底。

- [ ] **Step 5: 运行测试确认通过**

```bash
python -m unittest discover -s tests -p "test_ota.py" -v
```

预期：`OK`。

---

## Task 5: 设备卡片实时进度

**Files:**
- Modify: `gui_flet.py:5-20`（`import time`）、`21-34`（相位文案纯函数）、`71-81`（状态字段）、`562-665`（卡片进度行）、`719-732`（清空控件表）、`1577-1663`（回调与清理）
- Test: `tests/test_gui_repaint.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_gui_repaint.py` 的 `_make_app` 里，`app._ota_active = set()` 之后追加：

```python
        app._ota_states = {}
        app._ota_progress_widgets = {}
        app._last_ota_status_at = 0.0
```

在 `RepaintTest` 内追加：

```python
    @staticmethod
    def _device(name="car1", ip="10.0.0.2"):
        return {"ap_name": name, "status": "success", "lan_ip": ip,
                "lan_mac": "", "ignored": False}

    def test_ota_phase_text_for_download(self):
        text = gui_flet.ota_phase_text(
            {"phase": "download", "pct": 42, "sent": 22 * 1048576,
             "size": 52 * 1048576})
        self.assertIn("下载 42%", text)
        self.assertIn("22.0", text)
        self.assertIn("52.0", text)

    def test_ota_bar_value_only_for_download(self):
        self.assertIsNone(gui_flet.ota_bar_value({"phase": "install"}))
        self.assertAlmostEqual(
            gui_flet.ota_bar_value({"phase": "download", "pct": 42}), 0.42)

    def test_transfer_updates_only_progress_widgets(self):
        device = self._device()
        self.app.devices = [device]
        self.app._ota_active = {"car1"}
        self.app._ota_states = {"car1": {"phase": "preflight", "pct": None,
                                         "sent": 0, "size": 0}}
        self.app._refresh_device_list_ui()
        bar, label = self.app._ota_progress_widgets["car1"]
        self.app._last_ota_status_at = time.time()
        before = len(self.page.update_calls)
        self.app._apply_ota_transfer_ui(
            device, 42, 22 * 1048576, 52 * 1048576)
        self.assertAlmostEqual(bar.value, 0.42)
        self.assertIn("下载 42%", label.value)
        pushes = self.page.update_calls[before:]
        self.assertEqual(len(pushes), 1)
        self.assertEqual(set(pushes[0]), {id(bar), id(label)})

    def test_unknown_device_transfer_is_ignored(self):
        before = len(self.page.update_calls)
        self.app._apply_ota_transfer_ui({"ap_name": "ghost"}, 10, 1, 10)
        self.assertEqual(len(self.page.update_calls), before)
        self.assertNotIn("ghost", self.app._ota_states)

    def test_progress_row_removed_after_device_done(self):
        device = self._device()
        self.app.devices = [device]
        self.app._ota_active = {"car1"}
        self.app._ota_states = {"car1": {"phase": "download", "pct": 10,
                                         "sent": 1, "size": 10}}
        self.app._refresh_device_list_ui()
        self.assertIn("car1", self.app._ota_progress_widgets)
        self.app._apply_ota_device_done_ui(device)
        self.assertNotIn("car1", self.app._ota_progress_widgets)
        self.assertNotIn("car1", self.app._ota_states)
```

- [ ] **Step 2: 运行测试确认失败**

```bash
python -m unittest discover -s tests -p "test_gui_repaint.py" -v
```

预期：`AttributeError`（`ota_phase_text` / `_apply_ota_transfer_ui` / `_apply_ota_device_done_ui` 不存在）。

- [ ] **Step 3: 加 `import time` 与相位文案纯函数**

`gui_flet.py` 顶部 `import threading` 之后加 `import time`。

在 `report_errors` 函数之后、`class CarConnectApp` 之前追加：

```python
_OTA_PHASE_LABELS = {
    "preflight": "OTA：预检",
    "push": "OTA：推送脚本",
    "reboot_wait": "OTA：等待重启",
    "install": "OTA：安装中…",
    "confirm": "OTA：复核版本",
    "download_failed": "OTA：下载中断",
}


def ota_phase_text(state):
    """设备卡片进度行文字；state 为空返回空串。"""
    if not state:
        return ""
    phase = state.get("phase") or ""
    if phase == "download":
        pct = state.get("pct")
        if pct is None:
            return "OTA：下载"
        size = state.get("size") or 0
        sent = state.get("sent") or 0
        return (f"OTA：下载 {pct}%（{sent / 1048576:.1f}/"
                f"{size / 1048576:.1f} MB）")
    return _OTA_PHASE_LABELS.get(phase, f"OTA：{phase}")


def ota_phase_short(state):
    text = ota_phase_text(state)
    return text[4:] if text.startswith("OTA：") else text


def ota_bar_value(state):
    """下载阶段返回 0-1 进度；其余阶段 None（不定进度条）。"""
    if not state or state.get("phase") != "download":
        return None
    pct = state.get("pct")
    if pct is None:
        return None
    return max(0, min(100, int(pct))) / 100
```

- [ ] **Step 4: 加状态字段**

在 `__init__` 的 `self._ota_active = set()` 之后追加：

```python
        self._ota_states = {}
        self._ota_progress_widgets = {}
        self._last_ota_status_at = 0.0
```

- [ ] **Step 5: 卡片内加入进度行**

把 `_build_device_card` 中的：

```python
        info_column = ft.Column([title_row, subtitle], spacing=2)
```

替换为：

```python
        info_controls = [title_row, subtitle]
        ota_state = self._ota_states.get(device["ap_name"])
        if ota_state is not None:
            bar = ft.ProgressBar(value=ota_bar_value(ota_state), bar_height=3,
                                 color=ft.Colors.ORANGE, expand=True)
            label = ft.Text(
                ota_phase_text(ota_state), size=11,
                color=(ft.Colors.RED
                       if ota_state.get("phase") == "download_failed"
                       else ft.Colors.ORANGE_700))
            self._ota_progress_widgets[device["ap_name"]] = (bar, label)
            info_controls.append(ft.Row(
                [bar, label], spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER))
        info_column = ft.Column(info_controls, spacing=2)
```

`_refresh_device_list_ui` 开头、`self.device_list_view.controls.clear()` 之后追加：

```python
        self._ota_progress_widgets = {}
```

- [ ] **Step 6: 重写 OTA 回调**

把 `_on_ota_device_start` / `_on_ota_phase` / `_on_ota_device_done` 三个方法替换为：

```python
    def _on_ota_device_start(self, device):
        self._ui(self._apply_ota_device_start_ui, device)

    def _apply_ota_device_start_ui(self, device):
        name = device["ap_name"]
        self._ota_states[name] = {"phase": "preflight", "pct": None,
                                  "sent": 0, "size": 0}
        self.status_text.value = f"正在升级: {name}（预检）"
        self._push(self.status_text)
        self._refresh_device_list_ui()

    def _on_ota_phase(self, device, phase):
        self._ui(self._apply_ota_phase_ui, device, phase)

    def _apply_ota_phase_ui(self, device, phase):
        name = device["ap_name"]
        state = self._ota_states.get(name)
        if state is None:
            return
        state["phase"] = phase
        if phase != "download":
            state["pct"] = None
        self._update_ota_progress_widgets(name)
        self.status_text.value = f"正在升级: {name}（{ota_phase_short(state)}）"
        self._push(self.status_text)

    def _on_ota_transfer(self, device, pct, sent, size):
        self._ui(self._apply_ota_transfer_ui, device, pct, sent, size)

    def _apply_ota_transfer_ui(self, device, pct, sent, size):
        name = device["ap_name"]
        state = self._ota_states.get(name)
        if state is None:
            return
        state.update(phase="download", pct=pct, sent=sent, size=size)
        self._update_ota_progress_widgets(name)
        now = time.time()
        if now - self._last_ota_status_at >= 1.0:
            self._last_ota_status_at = now
            self.status_text.value = (
                f"正在升级: {name}（{ota_phase_short(state)}）")
            self._push(self.status_text)

    def _update_ota_progress_widgets(self, name):
        widgets = self._ota_progress_widgets.get(name)
        state = self._ota_states.get(name)
        if not widgets or not state:
            return
        bar, label = widgets
        bar.value = ota_bar_value(state)
        label.value = ota_phase_text(state)
        label.color = (ft.Colors.RED if state.get("phase") == "download_failed"
                       else ft.Colors.ORANGE_700)
        self._push(bar, label)

    def _on_ota_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._ui(self._apply_ota_device_done_ui, device)

    def _apply_ota_device_done_ui(self, device):
        name = device["ap_name"]
        self._ota_active.discard(name)
        self._ota_states.pop(name, None)
        self._refresh_device_list_ui()
```

- [ ] **Step 7: 结束/中断时清空状态**

`_apply_ota_aborted_ui` 里在 `self.status_text.value = "就绪"` 之后、`_refresh_device_list_ui()` 之前加：

```python
        self._ota_states.clear()
```

`_apply_ota_complete_ui` 同样位置加同一行。

- [ ] **Step 8: `_start_ota` 接入**

在 `_start_ota` 的 `self._ota_active = {d["ap_name"] for d in devices_to_process}` 之后加：

```python
        self._ota_states = {}
        self._ota_progress_widgets = {}
        self._last_ota_status_at = 0.0
```

在 `run_batch_ota(...)` 调用里、`on_phase=self._on_ota_phase,` 之后加：

```python
                    on_transfer=self._on_ota_transfer,
```

- [ ] **Step 9: 运行测试确认通过**

```bash
python -m unittest discover -s tests -p "test_gui_repaint.py" -v
```

预期：`Ran N tests ... OK`（含新增 5 个）。

---

## Task 6: 对话框「获取云端最新包」

**Files:**
- Modify: `gui_flet.py:13-20`（`import cloud_ota`）、`71-81`（`ota_cloud_btn` 字段）、`1398-1448`（对话框布局）、`1526-1537` 之后（新增方法）
- Test: `tests/test_gui_repaint.py`

- [ ] **Step 1: 写失败测试**

在 `RepaintTest._make_app` 里追加 OTA 包字段（`app._ota_active = set()` 之前）：

```python
        app.ota_package_path = ""
        app.ota_package_sha = ""
        app.ota_package_size = 0
        app.ota_package_version = ""
        app.ota_target_version = ""
        app.ota_force = False
        app.ota_workers = 1
        app._ota_local_ip = ""
```

在 `RepaintTest` 内追加：

```python
    def test_cloud_button_fills_package_path(self):
        path = os.path.join(self._tmp, "chenlong-ota-v0.7.6.bin")
        with open(path, "wb") as f:
            f.write(b"fake package")
        release = {"version": "v0.7.6", "url": "https://x/pkg",
                   "release_date": "2026-11-23", "notes": "修复中文 WiFi"}
        with mock.patch.object(gui_flet.cloud_ota, "fetch_latest_release",
                               lambda: release), \
             mock.patch.object(gui_flet.cloud_ota, "download_release",
                               lambda rel, progress_callback=None: (path, True)), \
             mock.patch.object(gui_flet.ota_package, "parse_package_version",
                               lambda p: "0.7.6"), \
             mock.patch.object(gui_flet.ota_package, "sha256_file",
                               lambda p: "a" * 64):
            self.app._show_ota_dialog("10.0.0.1", 1)
            self.app._on_ota_fetch_cloud()
            self.assertTrue(self._wait(
                lambda: self.app.ota_package_path == path))
        self.assertEqual(self.app.ota_package_version, "0.7.6")
        self.assertFalse(self.app.ota_cloud_btn.disabled)
```

- [ ] **Step 2: 运行测试确认失败**

```bash
python -m unittest discover -s tests -p "test_gui_repaint.py" -v
```

预期：`AttributeError: module 'gui_flet' has no attribute 'cloud_ota'` 或 `_on_ota_fetch_cloud` 不存在。

- [ ] **Step 3: 导入模块与字段**

`gui_flet.py` 顶部 `import ota_package` 之后加：

```python
import cloud_ota
```

`__init__` 的 `self.ota_btn = None` 之后加：

```python
        self.ota_cloud_btn = None
```

- [ ] **Step 4: 对话框加按钮**

在 `_show_ota_dialog` 里、`self.ota_download_progress = ...` 之前加：

```python
        self.ota_cloud_btn = ft.FilledTonalButton(
            content=ft.Text("获取云端最新包"), icon=ft.Icons.CLOUD_DOWNLOAD,
            on_click=lambda e: self._on_ota_fetch_cloud())
```

在 `content` 的 `ft.Column([...])` 中，`ft.Text(f"待升级 ...")` 之后加一行：

```python
            ft.Row([self.ota_cloud_btn]),
```

- [ ] **Step 5: 新增云端获取方法**

在 `_apply_ota_download_progress` 之后、`_on_ota_start` 之前追加：

```python
    @report_errors
    def _on_ota_fetch_cloud(self):
        btn = getattr(self, "ota_cloud_btn", None)
        progress = getattr(self, "ota_download_progress", None)
        info = getattr(self, "ota_info_text", None)
        if btn is not None:
            btn.disabled = True
        if progress is not None:
            progress.visible = True
            progress.value = None
        if info is not None:
            info.value = "正在查询云端最新版本…"
        self._push(*[c for c in (btn, progress, info) if c is not None])

        def worker():
            try:
                release = cloud_ota.fetch_latest_release()
                self._ui(self._apply_cloud_release_info, release)
                path, reused = cloud_ota.download_release(
                    release, progress_callback=self._on_ota_download_progress)
                self._log(("复用已有升级包: " if reused
                           else "云端升级包已下载: ") + path)
                self._set_ota_package(path)
                self._ui(self._apply_cloud_target_version, release)
                self._show_snackbar(f"已获取云端最新包 {release['version']}")
            except Exception as ex:
                self._log(f"获取云端升级包失败: {ex}")
                self._show_snackbar(f"获取云端包失败: {ex}", is_error=True)
            finally:
                self._ui(self._apply_cloud_fetch_done)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_cloud_release_info(self, release):
        notes = (release.get("notes") or "").splitlines()
        first = notes[0][:60] if notes else ""
        text = f"云端最新 {release['version']}"
        if release.get("release_date"):
            text += f"（{release['release_date']}）"
        if first:
            text += f"：{first}"
        info = getattr(self, "ota_info_text", None)
        if info is not None:
            info.value = text
            self._push(info)

    def _apply_cloud_target_version(self, release):
        version_field = getattr(self, "ota_version_field", None)
        package_version = self.ota_package_version or ""
        if version_field is not None and not (version_field.value or "").strip():
            version_field.value = package_version or release.get("version", "")
            self._push(version_field)
        cloud_version = release.get("version") or ""
        if (package_version and cloud_version
                and ota_package.compare_versions(package_version,
                                                 cloud_version) != 0):
            self._log(f"注意：云端版本 {cloud_version} 与包内版本 "
                      f"{package_version} 不一致，以包内版本为准")
            info = getattr(self, "ota_info_text", None)
            if info is not None:
                info.value = (f"注意：云端 {cloud_version} 与包内 "
                              f"{package_version} 不一致，以包内为准")
                self._push(info)

    def _apply_cloud_fetch_done(self):
        btn = getattr(self, "ota_cloud_btn", None)
        progress = getattr(self, "ota_download_progress", None)
        if btn is not None:
            btn.disabled = False
        if progress is not None:
            progress.visible = False
        self._push(*[c for c in (btn, progress) if c is not None])
```

- [ ] **Step 6: 运行测试确认通过**

```bash
python -m unittest discover -s tests -p "test_gui_repaint.py" -v
```

预期：`OK`。

---

## Task 7: README、全量回归与重新打包

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 更新批量 OTA 说明**

把 `README.md` 第 5 条（`5. **批量 OTA（可选）**` 起 3 段）替换为：

```markdown
5. **批量 OTA（可选）**：电脑连着教室 WiFi 时，点「批量 OTA」，选升级包（点「获取云端
   最新包」自动查询并下载云端 featured 版本；也可选本地文件，或填 URL 由本机下载一次到
   `packages/`），确认目标版本后点「开始升级」。工具把引导脚本逐台推给小车，小车自己从
   本机拉包、校验 sha256 后安装，约 1 分钟内完成一台；已是目标版本的车默认跳过，勾选
   「强制重装」可同版本重刷（版本更高的车也只在强制时才会降级）。并发数可调 1-5，默认 1。
   升级期间设备卡片实时显示阶段（预检 / 推送脚本 / 等待重启 / 下载 42%（22.0/52.4 MB）/
   安装中 / 复核版本），下载中断会立即标红。每台车的 OTA 结果（成功/失败/已最新/中断）
   会写入设备记录，卡片上显示 OTA 小标，详情里可看失败原因。
```

- [ ] **Step 2: 更新失败诊断说明**

把「失败诊断」两条 bullet（`- **失败诊断**` 与 `- 未放行防火墙时...`）替换为：

```markdown
   - **失败诊断**：升级失败时工具会尝试从车侧取回 `GET /__ota_boot.log` 的最后一行
     （下载失败/校验失败/安装失败），放在结果弹窗和详情里。推送后约 10 秒若车仍在线且
     日志出现 `download failed` / `size mismatch` / `sha256 mismatch`，会立即判定失败并
     提示检查防火墙 18080 与网络，不再空等 900 秒。
   - 未放行防火墙时第一台会很快失败（版本未变），车侧日志通常是 `download failed`。
```

- [ ] **Step 3: 配网流程补 408 说明**

在「配网流程（每台车）」列表第 7 条之后加：

```markdown
   > `/api/wifi/connect` 返回 408 时，车可能仍在关联目标 WiFi：工具先轮询
   > `/api/wifi/ip` 最多 `ROBOT_CONNECT_WAIT_TIMEOUT`（默认 20 秒），拿到真实 IP 即
   > 视为成功；确实拿不到才重新下发一次配置。
```

- [ ] **Step 4: 常量表补新项**

在 `README.md` 常量表 `OTA_VERSION_CONFIRM_DELAY` 行之后加：

```markdown
| `ROBOT_CONNECT_WAIT_TIMEOUT` | `/api/wifi/connect` 返回 408 后等待真实 IP 的时长（秒） | `20` |
| `OTA_TRANSFER_EVENT_STEP` / `OTA_TRANSFER_LOG_STEP` | 卡片进度事件步长 / 拉包日志步长（%） | `2` / `10` |
| `OTA_BOOT_CHECK_AFTER` | 推送后开始读车侧 boot 日志的秒数（失败快速判定） | `10` |
| `CLOUD_OTA_CHECK_URL` / `CLOUD_OTA_TIMEOUT` | 云端 featured 版本接口 / 查询超时（秒） | featured / `15` |
```

- [ ] **Step 5: 常见问题与文件表**

把 `- **批量 OTA 第一台就失败，详情里有 download failed**` 那条替换为：

```markdown
- **批量 OTA 第一台就失败，详情里有 `download failed`**：Windows 防火墙默认拦截入站
  18080；工具会在推送后约 10 秒内读车侧日志并给出提示，按上面命令放行后重试。
```

文件表 `ota_package.py` 行之后加：

```markdown
| `cloud_ota.py` | 云端最新包：featured 查询、下载、按包内版本落盘/复用 |
```

- [ ] **Step 6: 全量单测**

```bash
cd "E:/Project/工作空间/辰龙AI教育机器人/教学工具/car-connect-小车批量联网工具"
python -m unittest discover -s tests -v
```

预期：`Ran N tests ... OK`（`N ≥ 150`，0 个 FAILED/ERROR）。

- [ ] **Step 7: GUI 冒烟（假 Page 全流程）**

```bash
python C:/Users/Dell/aka-tmp/gui_smoke.py
```

预期：脚本正常结束，无 traceback，输出包含 UI ok / 扫描/弹窗流程成功。

- [ ] **Step 8: 真 Flet 启动冒烟**

```bash
python C:/Users/Dell/aka-tmp/carconnect_live.py
```

预期：窗口自动打开，连续两次扫描后打印 `SCAN1: done ... scan_btn.disabled= False`、`SCAN2: done ...`、`RESULTS: UI ok`，8 秒后窗口关闭。

- [ ] **Step 9: 重新打包 exe**

```bash
python build_exe.py
ls -l dist/CarConnect.exe
```

预期：`dist/CarConnect.exe` 生成（约 82MB）。

- [ ] **Step 10: 打包产物启动冒烟**

```bash
cp dist/CarConnect.exe C:/Users/Dell/aka-tmp/CarConnect-smoke.exe
"C:/Users/Dell/aka-tmp/CarConnect-smoke.exe" &
sleep 14
tasklist | grep -i CarConnect-smoke
taskkill //F //IM CarConnect-smoke.exe
```

预期：`tasklist` 能看到进程（启动 14 秒未退出），`C:/Users/Dell/aka-tmp/log.txt` 有本次启动日志；关闭进程后无残留。

---

## 验收标准（对照设计文档）

1. 批量 OTA 时设备卡片出现 3px 进度条 + 阶段文字；下载阶段显示 `下载 N%（x/y MB）`，结束后进度行消失、恢复结果徽标。
2. 进度事件步长 2%，日志仍每 10% 一条；多台并发时按 `lan_ip` 精确映射，陌生 IP 只记日志。
3. OTA 对话框「获取云端最新包」一键完成查询→下载/复用→回填路径/版本/信息；云端与包内版本不一致时以包内为准并有提示；手工 URL/本地文件不受影响。
4. `/api/wifi/connect` 408 后先等真实 IP（最多 20s），拿到即成功；两次 408 才报错，日志为「仍在连接中」。
5. 推送后约 10 秒、车仍在线且 boot 日志含失败关键字时，秒级失败并提示「防火墙 18080 / 同一网络」；900s 超时仍作最终兜底。
6. 全量单测、GUI 冒烟、真 Flet 冒烟、exe 打包与启动全部通过。
