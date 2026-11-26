"""IP 确认 / 校正的纯逻辑测试（不触碰真实网络）。

运行: python -m unittest discover -s tests -v
"""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import car_api
import config


class WaitStableIpTest(unittest.TestCase):
    def _run(self, sequence, timeout=1.0):
        """按 sequence 依次返回 get_system_info 的结果，用完后重复最后一个。"""
        seq = list(sequence)

        def fake(_robot_ip=None, timeout=8):
            return seq.pop(0) if len(seq) > 1 else seq[0]

        with mock.patch.object(car_api, "get_system_info", side_effect=fake):
            with mock.patch.object(config, "IP_CONFIRM_TIMEOUT", timeout), \
                 mock.patch.object(config, "IP_CONFIRM_INTERVAL", 0.01), \
                 mock.patch.object(config, "IP_CONFIRM_STABLE_COUNT", 2):
                return car_api.wait_stable_ip(log_callback=lambda m: None)

    def test_two_consecutive_same(self):
        self.assertEqual(self._run([{"ip": "172.16.203.5"}] * 2), "172.16.203.5")

    def test_ignores_first_transient_value(self):
        seq = [{"ip": "172.16.203.5"}, {"ip": "172.16.203.6"},
               {"ip": "172.16.203.6"}]
        self.assertEqual(self._run(seq), "172.16.203.6")

    def test_rejects_ap_self_ip(self):
        seq = [{"ip": "192.168.4.1"}, {"ip": "192.168.4.1"},
               {"ip": "172.16.203.7"}, {"ip": "172.16.203.7"}]
        self.assertEqual(self._run(seq), "172.16.203.7")

    def test_rejects_link_local(self):
        seq = [{"ip": "169.254.3.4"}, {"ip": "169.254.3.4"},
               {"ip": "172.16.203.8"}, {"ip": "172.16.203.8"}]
        self.assertEqual(self._run(seq), "172.16.203.8")

    def test_timeout_returns_empty(self):
        self.assertEqual(self._run([{"ip": ""}], timeout=0.1), "")

    def test_is_lan_ip(self):
        self.assertTrue(car_api.is_lan_ip("172.16.203.9"))
        self.assertFalse(car_api.is_lan_ip(""))
        self.assertFalse(car_api.is_lan_ip("192.168.4.1"))
        self.assertFalse(car_api.is_lan_ip("169.254.1.1"))
        self.assertFalse(car_api.is_lan_ip(car_api.IP_PENDING_TEXT))


import data_manager
import ip_fix_service


def _device(name="chenlong-robot-1", ip="172.16.203.10",
            mac="38:7a:cc:9b:0a:de", **kw):
    d = data_manager.create_default_device(name)
    d.update({"status": "success", "lan_ip": ip, "mac": mac})
    d.update(kw)
    return d


class NormalizeMacTest(unittest.TestCase):
    def test_common_forms(self):
        want = "387acc9b0ade"
        for raw in ("38:7A:CC:9B:0A:DE", "38-7a-cc-9b-0a-de",
                    "387a.cc9b.0ade", " 387acc9b0ade "):
            self.assertEqual(ip_fix_service.normalize_mac(raw), want)

    def test_invalid(self):
        for raw in ("", "38:7a:cc", "zz:zz:zz:zz:zz:zz", None):
            self.assertEqual(ip_fix_service.normalize_mac(raw), "")


class SubnetPrefixTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(ip_fix_service.subnet_prefix("172.16.203.12"),
                         "172.16.203.")

    def test_invalid(self):
        for raw in ("", "172.16.203", "abc.def.1.2", "172.16.203.12/24"):
            self.assertEqual(ip_fix_service.subnet_prefix(raw), "")


class SelectFixableTest(unittest.TestCase):
    def test_filters(self):
        good = _device()
        devices = [
            good,
            _device("a", ignored=True),
            _device("b", status="failed"),
            _device("c", lan_ip="192.168.4.1"),
            _device("d", mac=""),
        ]
        self.assertEqual(ip_fix_service.select_fixable(devices), [good])


class FixDevicesTest(unittest.TestCase):
    def setUp(self):
        self.done = []
        self.progress = []
        self.logs = []

    def _run(self, devices, identities, alive=(), arp="", cancel=None):
        with mock.patch.object(ip_fix_service, "_fetch_identity",
                               side_effect=lambda ip: identities.get(ip, "")), \
             mock.patch.object(ip_fix_service, "scan_alive_hosts",
                               return_value=list(alive)), \
             mock.patch.object(ip_fix_service.wifi_manager,
                               "resolve_mac_via_arp", return_value=arp), \
             mock.patch.object(data_manager, "write_log"):
            return ip_fix_service.fix_devices(
                devices,
                on_device_done=self.done.append,
                on_log=self.logs.append,
                on_progress=lambda c, t: self.progress.append((c, t)),
                cancel_check=cancel,
                settle_seconds=0,
            )

    def test_direct_probe_confirms(self):
        d = _device(ip="172.16.203.10")
        summary = self._run([d], {"172.16.203.10": "387acc9b0ade"})
        self.assertEqual(summary["confirmed"], 1)
        self.assertEqual(d["lan_ip"], "172.16.203.10")
        self.assertEqual(d["ip_fix_note"], "已确认")
        self.assertTrue(d["reachable"])
        self.assertEqual(self.progress, [(1, 1)])
        self.assertEqual(self.done, [d])

    def test_scan_corrects_ip(self):
        d = _device(ip="172.16.203.10", lan_mac="38:7a:cc:9b:0a:df",
                    mac="38:7a:cc:9b:0a:de")
        identities = {"172.16.203.99": "387acc9b0ade"}
        summary = self._run([d], identities, alive=["172.16.203.99"],
                            arp="38:7a:cc:9b:0a:df")
        self.assertEqual(summary["corrected"], 1)
        self.assertEqual(d["lan_ip"], "172.16.203.99")
        self.assertEqual(d["ip_fix_note"], "已校正 172.16.203.10→172.16.203.99")
        self.assertTrue(d["reachable"])
        self.assertEqual(d["lan_mac"], "38:7a:cc:9b:0a:df")

    def test_not_found_keeps_ip(self):
        d = _device(ip="172.16.203.10")
        summary = self._run([d], {}, alive=[])
        self.assertEqual(summary["not_found"], 1)
        self.assertEqual(d["lan_ip"], "172.16.203.10")
        self.assertIn("未找到", d["ip_fix_note"])
        self.assertIsNone(d["reachable"])

    def test_skips_without_mac(self):
        d = _device(mac="")
        summary = self._run([d], {})
        self.assertEqual(summary["confirmed"] + summary["corrected"]
                         + summary["not_found"], 0)
        self.assertEqual(summary["skipped"], 1)

    def test_cancel_stops_immediately(self):
        d = _device()
        summary = self._run([d], {}, cancel=lambda: True)
        self.assertEqual(summary["confirmed"], 0)
        self.assertEqual(self.done, [])


class ProcessDeviceInfoTest(unittest.TestCase):
    """配网后应顺带记录版本、确认稳定 IP 并标记在线。"""

    def test_fetches_version_and_stable_ip(self):
        import batch_service

        device = data_manager.create_default_device("chenlong-robot-1")
        patches = [
            mock.patch.object(batch_service.wifi_manager, "disconnect"),
            mock.patch.object(batch_service.wifi_manager, "connect_ap"),
            mock.patch.object(batch_service.car_api, "probe_car"),
            mock.patch.object(batch_service.car_api, "get_system_mac",
                              return_value="38:7a:cc:9b:0a:de"),
            mock.patch.object(batch_service.car_api, "get_ota_version",
                              return_value={"version": "0.7.7"}),
            mock.patch.object(batch_service.car_api, "get_wifi_status",
                              return_value={}),
            mock.patch.object(batch_service.car_api, "scan_wifi_from_car",
                              return_value={"list": [{"ssid": "cls"}]}),
            mock.patch.object(batch_service.car_api, "send_wifi_config",
                              return_value="172.16.203.5"),
            mock.patch.object(batch_service.car_api, "wait_stable_ip",
                              return_value="172.16.203.6"),
            mock.patch.object(data_manager, "write_log"),
        ]
        with patches[0], patches[1], patches[2], patches[3], patches[4], \
                patches[5], patches[6], patches[7], patches[8], patches[9]:
            result = batch_service._process_device(
                device, "cls", "", time.time() + 60, lambda m: None)
        self.assertEqual(result["ip"], "172.16.203.6")
        self.assertEqual(device["car_version"], "0.7.7")
        self.assertTrue(device["reachable"])


class DataFieldsTest(unittest.TestCase):
    def test_default_and_update(self):
        d = data_manager.create_default_device("x")
        self.assertEqual(d["ip_fix_note"], "")
        self.assertEqual(d["ip_fix_at"], "")
        data_manager.update_ip_fix(d, "已确认")
        self.assertEqual(d["ip_fix_note"], "已确认")
        self.assertTrue(d["ip_fix_at"])

    def test_csv_has_columns(self):
        import csv
        import tempfile

        d = _device()
        data_manager.update_ip_fix(d, "已校正 1→2")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.csv")
            data_manager.export_csv([d], path)
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                row = next(csv.DictReader(f))
        self.assertEqual(row["ip_fix_note"], "已校正 1→2")
        self.assertTrue(row["ip_fix_at"])


class GuiWiringTest(unittest.TestCase):
    """无窗口构造控件：复制/校正入口必须存在。"""

    def setUp(self):
        import flet as ft
        import gui_flet

        app = object.__new__(gui_flet.CarConnectApp)
        app.page = mock.MagicMock()
        app.page.window = mock.MagicMock()
        app.page.session = None
        app.devices = []
        app.is_running = False
        app.is_cancelled = False
        app._ota_active = set()
        app._ota_states = {}
        app._ota_progress_widgets = {}
        app._finding = set()
        app._build_button_controls()
        self.app = app
        self.ft = ft

    def test_fix_button_exists(self):
        self.assertIsNotNone(self.app.fix_btn)
        self.assertEqual(self.app.fix_btn.content.value, "校正 IP")

    def test_card_has_copy_button(self):
        card = self.app._build_device_card(_device())
        row = card.content.content
        icons = [getattr(c, "icon", None) for c in row.controls]
        self.assertIn(self.ft.Icons.CONTENT_COPY, icons)


if __name__ == "__main__":
    unittest.main()
