"""客户端可见状态：只有被 page.update(...) 推送过的控件状态，用户才看得到。

背景：Flet 0.86 的 Page.update() 默认重算整页补丁；如果只改控件属性、不调用
update（也没有把控件传给 update），客户端不会刷新。要等下一次客户端事件
（点击、窗口获得焦点等）触发 session.after_event 的自动更新才被推上去。
实测表现：扫描结束后「扫描小车热点」等按钮一直灰着，点它没反应；切到别的
应用再切回来（窗口 focus 事件）才恢复——这就是“第二次点击卡住”的根因。

这里用假 Page 记录每次 update 推送的控件及其 disabled 状态，模拟客户端视角。

运行: python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import gui_flet


class _ClientPage:
    """记录“已推送”状态的假 Page；没推送过的状态就是客户端看不到的。"""

    _TRACKED = (
        "scan_btn", "load_history_btn", "batch_btn", "retry_btn", "verify_btn",
        "ota_btn", "export_btn", "clear_btn", "ssid_dropdown", "password_field",
        "scan_wifi_btn", "status_text", "progress_bar", "log_textfield", "stop_btn",
    )

    def __init__(self):
        self.window = types.SimpleNamespace(
            width=0, height=0, min_width=0, min_height=0, icon=None)
        self.controls = []
        self.dialogs = []
        self.app = None
        self._lock = threading.Lock()
        self._pushed = {}
        self.update_calls = []

    def add(self, *controls):
        self.controls.extend(controls)

    def update(self, *controls):
        with self._lock:
            self.update_calls.append(tuple(id(c) for c in controls))
            targets = controls or [getattr(self.app, n, None)
                                   for n in self._TRACKED]
            for c in targets:
                if c is not None and hasattr(c, "disabled"):
                    self._pushed[id(c)] = c.disabled

    def show_dialog(self, dialog):
        if dialog in self.dialogs:
            raise RuntimeError("Dialog is already opened")
        dialog.open = True
        self.dialogs.append(dialog)

    def pop_dialog(self):
        for dlg in reversed(self.dialogs):
            if getattr(dlg, "open", False):
                dlg.open = False
                return dlg
        return None

    def pushed_disabled(self, control):
        with self._lock:
            return self._pushed.get(id(control))


class RepaintTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._log_patch = mock.patch.object(
            config, "LOG_FILE", os.path.join(self._tmp, "repaint.log"))
        self._record_patch = mock.patch.object(
            config, "DEVICE_RECORD_FILE", os.path.join(self._tmp, "record.json"))
        self._log_patch.start()
        self._record_patch.start()

        self.page = _ClientPage()
        self.app = self._make_app(self.page)

    def tearDown(self):
        self._log_patch.stop()
        self._record_patch.stop()

    @staticmethod
    def _make_app(page):
        app = object.__new__(gui_flet.CarConnectApp)
        app.page = page
        app.devices = []
        app.is_running = False
        app.is_cancelled = False
        app._scanning = False
        app._scanning_target = False
        app.ota_package_path = ""
        app.ota_package_sha = ""
        app.ota_package_size = 0
        app.ota_package_version = ""
        app.ota_target_version = ""
        app.ota_force = False
        app.ota_workers = 1
        app._ota_local_ip = ""
        app._ota_active = set()
        app._ota_states = {}
        app._ota_progress_widgets = {}
        app._last_ota_status_at = 0.0
        app._finding = set()
        # 只建控件，不走 __init__（避免启动时真的扫 WiFi）
        app._build_config_controls()
        app._build_device_list_controls()
        app._build_button_controls()
        app._build_log_controls()
        app._build_status_bar()
        page.app = app
        return app

    @staticmethod
    def _wait(predicate, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.005)
        return predicate()

    def test_scan_completion_reenables_buttons_on_client(self):
        """扫描结束后按钮必须真的被推回可点状态（否则第二次点没有任何反应）。"""

        def fake_scan(on_update=None, log=None):
            if log:
                log("扫描参数: 测试")
            if on_update:
                on_update([])
                on_update(["chenlong-robot-a"])
            return ["chenlong-robot-a"]

        with mock.patch.object(gui_flet.wifi_manager, "scan_networks", fake_scan):
            self.app._on_scan()
            self.assertTrue(
                self._wait(lambda: self.page.pushed_disabled(self.app.scan_btn) is False
                           and self.page.pushed_disabled(self.app.batch_btn) is False),
                "扫描线程没有结束，或结束状态没有推送到客户端")

        self.assertIs(self.page.pushed_disabled(self.app.scan_btn), False,
                      "扫描结束后「扫描小车热点」仍是禁用状态：没有 update 推送")
        self.assertIs(self.page.pushed_disabled(self.app.batch_btn), False,
                      "扫描结束后「一键批量连接」仍是禁用状态：没有 update 推送")

    def test_buttons_state_push_reaches_client(self):
        self.app._set_buttons_state(False)
        self.assertIs(self.page.pushed_disabled(self.app.batch_btn), True,
                      "禁用按钮没有推送到客户端")
        self.app._set_buttons_state(True)
        self.assertIs(self.page.pushed_disabled(self.app.batch_btn), False,
                      "恢复按钮没有推送到客户端")

    def test_log_update_targets_log_control(self):
        """日志高频更新只推日志控件，不再整页重算（日志越长整页更新越慢）。"""
        self.app._log("hello")
        self.assertEqual(self.page.update_calls[-1],
                         (id(self.app.log_textfield),))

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


if __name__ == "__main__":
    unittest.main()
