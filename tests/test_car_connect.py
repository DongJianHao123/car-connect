"""纯逻辑单元测试：SSID 解码与配网参数校验（不触碰网络/注册表）。

运行: python -m unittest discover -s tests -v
"""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import car_api
import batch_service
import config
import data_manager
import wifi_manager
import verify_service


class DecodeSsidTest(unittest.TestCase):
    def test_escaped_chinese(self):
        # 数据取自车 A 实测 /api/wifi/scan（旧 capp 不解码 \xHH）
        self.assertEqual(
            car_api.decode_ssid(
                "\\xe7\\xb1\\xb3\\xe5\\xa1\\x94\\xe8\\xa7\\x86\\xe7\\x95\\x8c"),
            "米塔视界",
        )

    def test_plain_names_unchanged(self):
        self.assertEqual(car_api.decode_ssid("oneone"), "oneone")
        self.assertEqual(car_api.decode_ssid("家Home"), "家Home")

    def test_mixed_ascii_and_escapes(self):
        self.assertEqual(
            car_api.decode_ssid(
                "AI\\xe5\\x8e\\x9f\\xe7\\x82\\xb9\\xe7\\xa4\\xbe\\xe5\\x8c\\xba_IPv6"),
            "AI原点社区_IPv6",
        )

    def test_invalid_escape_kept_literal(self):
        self.assertEqual(car_api.decode_ssid("\\xZZ\\x41"), "\\xZZA")

    def test_hidden_network_nul_cleaned_to_empty(self):
        self.assertEqual(car_api.decode_ssid("\\x00\\x00\\x00"), "")


class ValidateTargetTest(unittest.TestCase):
    def test_empty_ssid(self):
        self.assertIsNotNone(batch_service.validate_target("", "12345678"))

    def test_quote_in_password(self):
        self.assertIsNotNone(batch_service.validate_target("lab", 'pass"word'))

    def test_control_char_in_password(self):
        self.assertIsNotNone(batch_service.validate_target("lab", "pass\tword"))

    def test_short_password(self):
        self.assertIsNotNone(batch_service.validate_target("lab", "1234567"))

    def test_too_long_password(self):
        self.assertIsNotNone(batch_service.validate_target("lab", "x" * 64))

    def test_open_network(self):
        self.assertIsNone(batch_service.validate_target("lab", ""))

    def test_valid_chinese_ssid(self):
        self.assertIsNone(batch_service.validate_target("实验室-3F", "pass1234"))


class ParseWlanIpv4Test(unittest.TestCase):
    def test_real_output_with_virtual_adapter_first(self):
        # 取自真机 ipconfig：Wi-Fi Direct 虚拟适配器排在 WLAN 前面且没有 IPv4，
        # 不能只看第一个"无线局域网适配器"段落。
        output = (
            "\nWindows IP 配置\n\n\n"
            "以太网适配器 以太网 2:\n\n   媒体状态  . . . . . . . . . . . . : 媒体已断开连接\n\n"
            "无线局域网适配器 本地连接* 1:\n\n   媒体状态  . . . . . . . . . . . . : 媒体已断开连接\n\n"
            "无线局域网适配器 WLAN:\n\n"
            "   连接特定的 DNS 后缀 . . . . . . . : \n"
            "   IPv4 地址 . . . . . . . . . . . . : 192.168.4.136\n"
            "   子网掩码  . . . . . . . . . . . . : 255.255.255.0\n\n"
            "以太网适配器 蓝牙网络连接:\n\n   媒体状态  . . . . . . . . . . . . : 媒体已断开连接\n"
        )
        self.assertEqual(wifi_manager._parse_wlan_ipv4(output), "192.168.4.136")

    def test_virtual_adapter_only_returns_empty(self):
        output = (
            "无线局域网适配器 本地连接* 1:\n\n"
            "   媒体状态  . . . . . . . . . . . . : 媒体已断开连接\n\n"
        )
        self.assertEqual(wifi_manager._parse_wlan_ipv4(output), "")

    def test_english_output(self):
        output = (
            "Wireless LAN adapter Local Area Connection* 1:\r\n\r\n"
            "   Media State . . . . . . . . . . . : Media disconnected\r\n\r\n"
            "Wireless LAN adapter Wi-Fi:\r\n\r\n"
            "   IPv4 Address. . . . . . . . . . . : 172.16.203.197\r\n"
            "   Subnet Mask . . . . . . . . . . . : 255.255.255.0\r\n"
        )
        self.assertEqual(wifi_manager._parse_wlan_ipv4(output), "172.16.203.197")


class OnlineCheckTest(unittest.TestCase):
    TARGET = "教室-WiFi-2.4G"

    def test_connected_with_real_ip_is_online(self):
        status = {"ssid": self.TARGET, "ip": "172.16.203.242"}
        self.assertTrue(batch_service.is_online_for_target(status, self.TARGET))

    def test_ap_self_ip_is_not_online(self):
        status = {"ssid": self.TARGET, "ip": "192.168.4.1"}
        self.assertFalse(batch_service.is_online_for_target(status, self.TARGET))

    def test_pending_or_empty_ip_is_not_online(self):
        for ip in ("", "获取中...", "  "):
            status = {"ssid": self.TARGET, "ip": ip}
            self.assertFalse(
                batch_service.is_online_for_target(status, self.TARGET), ip)

    def test_other_ssid_is_not_online(self):
        status = {"ssid": "别的WiFi", "ip": "172.16.203.242"}
        self.assertFalse(batch_service.is_online_for_target(status, self.TARGET))

    def test_empty_status_is_not_online(self):
        self.assertFalse(batch_service.is_online_for_target({}, self.TARGET))
        self.assertFalse(
            batch_service.is_online_for_target({"ssid": None, "ip": "1.2.3.4"}, self.TARGET))


class DeviceFilterTest(unittest.TestCase):
    def setUp(self):
        self.devices = [
            {"ap_name": "a", "status": "success", "ignored": False},
            {"ap_name": "b", "status": "pending", "ignored": False},
            {"ap_name": "c", "status": "failed", "ignored": False},
            {"ap_name": "d", "status": "pending", "ignored": True},
            {"ap_name": "e", "status": "failed", "ignored": True},
            {"ap_name": "f", "status": "success", "ignored": True},
        ]

    def test_pending_excludes_ignored_and_success(self):
        names = [d["ap_name"] for d in batch_service.select_pending(self.devices)]
        self.assertEqual(names, ["b", "c"])

    def test_retry_excludes_ignored(self):
        names = [d["ap_name"] for d in batch_service.select_failed(self.devices)]
        self.assertEqual(names, ["c"])

    def test_old_records_without_ignored_field(self):
        old = [{"ap_name": "x", "status": "pending"}]
        self.assertEqual(len(batch_service.select_pending(old)), 1)

    def test_target_changed_includes_success(self):
        devices = [{"ap_name": "a", "status": "success", "ignored": False,
                    "configured_ssid": "旧WiFi"}]
        names = [d["ap_name"] for d in batch_service.select_pending(devices, "新WiFi")]
        self.assertEqual(names, ["a"])

    def test_same_target_still_skips_success(self):
        devices = [{"ap_name": "a", "status": "success", "ignored": False,
                    "configured_ssid": "新WiFi"}]
        self.assertEqual(batch_service.select_pending(devices, "新WiFi"), [])

    def test_legacy_success_without_configured_ssid_included_for_any_target(self):
        devices = [{"ap_name": "a", "status": "success", "ignored": False}]
        names = [d["ap_name"] for d in batch_service.select_pending(devices, "任意WiFi")]
        self.assertEqual(names, ["a"])

    def test_ignored_success_still_excluded_when_target_changed(self):
        devices = [{"ap_name": "a", "status": "success", "ignored": True,
                    "configured_ssid": "旧WiFi"}]
        self.assertEqual(batch_service.select_pending(devices, "新WiFi"), [])

    def test_pending_and_failed_included_for_any_target(self):
        devices = [
            {"ap_name": "b", "status": "pending", "ignored": False},
            {"ap_name": "c", "status": "failed", "ignored": False,
             "configured_ssid": "新WiFi"},
        ]
        names = [d["ap_name"] for d in batch_service.select_pending(devices, "新WiFi")]
        self.assertEqual(names, ["b", "c"])


class ParseNetworkSsidsTest(unittest.TestCase):
    def test_basic_chinese_and_ascii(self):
        output = (
            "接口名称 : WLAN\n"
            "当前有 3 个网络可见。\n\n"
            "SSID 1 : Tsinghua-Dongsheng\n"
            "    Network type            : 结构\n"
            "SSID 2 : 教室-WiFi\n"
            "    Network type            : 结构\n"
            "SSID 3 : chenlong-robot-605630\n"
        )
        self.assertEqual(
            wifi_manager._parse_network_ssids(output),
            ["Tsinghua-Dongsheng", "教室-WiFi", "chenlong-robot-605630"],
        )

    def test_hidden_ssid_does_not_pick_next_line(self):
        # 隐藏网络是 'SSID 5 : '（空值），旧正则会把下一行吞成 SSID
        output = (
            "SSID 4 : aloha\n"
            "    Network type            : 结构\n"
            "SSID 5 : \n"
            "    Network type            : 结构\n"
            "SSID 6 : 0312\n"
        )
        self.assertEqual(wifi_manager._parse_network_ssids(output),
                         ["aloha", "0312"])

    def test_bssid_lines_ignored(self):
        output = (
            "SSID 1 : car-a\n"
            "    BSSID 1                 : f8:c9:03:39:85:d2\n"
            "    BSSID 2                 : aa:bb:cc:dd:ee:ff\n"
            "SSID 2 : car-b\n"
        )
        self.assertEqual(wifi_manager._parse_network_ssids(output),
                         ["car-a", "car-b"])

    def test_empty_output(self):
        self.assertEqual(wifi_manager._parse_network_ssids(""), [])


class WlanApiSsidTest(unittest.TestCase):
    def test_decode_bytes_utf8_chinese(self):
        self.assertEqual(wifi_manager._decode_ssid_bytes("原点".encode("utf-8")), "原点")

    def test_decode_bytes_stops_at_nul(self):
        self.assertEqual(wifi_manager._decode_ssid_bytes(b"lab\x00\x00junk"), "lab")

    def test_decode_bytes_empty(self):
        self.assertEqual(wifi_manager._decode_ssid_bytes(b""), "")

    def test_read_visible_prefers_wlanapi(self):
        with mock.patch.object(wifi_manager, "_read_ssids_via_wlanapi",
                               return_value=["a", "b"]), \
                mock.patch.object(wifi_manager, "_read_ssids_via_netsh") as netsh:
            self.assertEqual(wifi_manager._read_visible_ssids(), ["a", "b"])
        netsh.assert_not_called()

    def test_falls_back_to_netsh_when_api_unavailable(self):
        with mock.patch.object(wifi_manager, "_read_ssids_via_wlanapi",
                               return_value=None), \
                mock.patch.object(wifi_manager, "_read_ssids_via_netsh",
                                  return_value=["x"]) as netsh:
            self.assertEqual(wifi_manager._read_visible_ssids(), ["x"])
        netsh.assert_called_once()

    def test_empty_api_result_does_not_fall_back(self):
        # API 可用但确实没有可见网络：不再落到 netsh（避免慢长尾）
        with mock.patch.object(wifi_manager, "_read_ssids_via_wlanapi", return_value=[]), \
                mock.patch.object(wifi_manager, "_read_ssids_via_netsh") as netsh:
            self.assertEqual(wifi_manager._read_visible_ssids(), [])
        netsh.assert_not_called()


class FakeClock:
    """可注入的时钟 + sleep，时间只随 sleep 前进。"""
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class PollScanTest(unittest.TestCase):
    def test_returns_as_soon_as_match_appears(self):
        clock = FakeClock()
        reads = iter([[], [], ["chenlong-robot-a", "other", "chenlong-robot-b"]])
        triggers = []

        result = wifi_manager._poll_scan(
            read_ssids=lambda: next(reads),
            is_match=lambda s: s.startswith("chenlong-robot"),
            trigger=lambda: triggers.append(clock()),
            timeout=10, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep,
        )

        self.assertEqual(result, ["chenlong-robot-a", "chenlong-robot-b"])
        self.assertLess(clock.t, 4)          # 不应等满超时
        self.assertEqual(len(triggers), 1)   # 一轮内不必反复触发

    def test_returns_empty_at_timeout_and_retriggers(self):
        clock = FakeClock()
        triggers = []
        reads = []

        def read():
            reads.append(clock())
            return []

        result = wifi_manager._poll_scan(
            read_ssids=read,
            is_match=lambda s: True,
            trigger=lambda: triggers.append(clock()),
            timeout=10, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep,
        )

        self.assertEqual(result, [])
        self.assertGreaterEqual(clock.t, 10)
        self.assertLess(clock.t, 11)
        # 0s、4s、8s 各触发一次
        self.assertEqual(triggers, [0.0, 4.0, 8.0])

    def test_matches_sorted_and_deduplicated(self):
        clock = FakeClock()
        result = wifi_manager._poll_scan(
            read_ssids=lambda: ["b", "a", "b"],
            is_match=lambda s: True,
            trigger=lambda: None,
            timeout=5, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep,
        )
        self.assertEqual(result, ["a", "b"])

    def test_on_update_fires_only_when_snapshot_changes(self):
        clock = FakeClock()
        sequence = iter([[], ["a"], ["a"], ["a", "b"], ["a", "b"]])
        updates = []

        result = wifi_manager._poll_scan(
            read_ssids=lambda: next(sequence, ["a", "b"]),
            is_match=lambda s: True,
            trigger=lambda: None,
            timeout=5, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep,
            on_update=lambda names: updates.append((clock(), list(names))),
            settle=1.0,
        )

        self.assertEqual(result, ["a", "b"])
        # 首次空快照也要通知（GUI 用来显示"扫描中 0 台"），之后只在变化时通知
        self.assertEqual([names for _, names in updates],
                         [[], ["a"], ["a", "b"]])

    def test_settle_waits_for_late_arrivals_after_first_match(self):
        clock = FakeClock()

        def read():
            return ["a"] if clock.t < 1.0 else ["a", "b"]

        updates = []
        result = wifi_manager._poll_scan(
            read_ssids=read,
            is_match=lambda s: True,
            trigger=lambda: None,
            timeout=5, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep,
            on_update=updates.append,
            settle=1.5,
        )

        self.assertEqual(result, ["a", "b"])
        self.assertAlmostEqual(clock.t, 1.5)
        self.assertEqual(updates, [["a"], ["a", "b"]])

    def test_logs_parameters_trigger_and_timeout(self):
        clock = FakeClock()
        lines = []
        result = wifi_manager._poll_scan(
            read_ssids=lambda: [],
            is_match=lambda s: True,
            trigger=lambda: True,
            timeout=2, poll_interval=0.5, retrigger_interval=1,
            clock=clock, sleep=clock.sleep,
            log=lines.append,
        )

        self.assertEqual(result, [])
        text = "\n".join(lines)
        self.assertIn("扫描参数: 超时 2s", text)
        self.assertIn("补全窗口 关闭", text)
        self.assertIn("轮询 0.5s", text)
        self.assertIn("首次读取可见列表", text)
        self.assertIn("触发 WLAN 扫描 #1", text)
        self.assertIn("触发 WLAN 扫描 #2", text)  # 1s 时重触发
        self.assertIn("扫描结束（超时 2s）", text)
        self.assertIn("总耗时 2.00s", text)

    def test_logs_new_matches_and_settle_end(self):
        clock = FakeClock()
        lines = []
        sequence = iter([["a"], ["a", "b"]])

        wifi_manager._poll_scan(
            read_ssids=lambda: next(sequence, ["a", "b"]),
            is_match=lambda s: True,
            trigger=lambda: True,
            timeout=5, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep,
            settle=1.0, log=lines.append,
        )

        text = "\n".join(lines)
        self.assertIn("结果更新 @ 0.00s: 1 个，新增 1: a", text)
        self.assertIn("新增 1: b", text)
        self.assertIn("扫描结束（补全窗口已到）", text)
        self.assertIn("总耗时 1.00s", text)

    def test_logs_trigger_failure(self):
        clock = FakeClock()
        lines = []
        wifi_manager._poll_scan(
            read_ssids=lambda: [],
            is_match=lambda s: True,
            trigger=lambda: False,
            timeout=1, poll_interval=0.5, retrigger_interval=4,
            clock=clock, sleep=clock.sleep, log=lines.append,
        )
        self.assertIn("失败", "\n".join(lines))

    def test_read_error_is_logged_and_reraised(self):
        clock = FakeClock()
        lines = []

        def bad_read():
            raise RuntimeError("netsh 超时")

        with self.assertRaises(RuntimeError):
            wifi_manager._poll_scan(
                read_ssids=bad_read,
                is_match=lambda s: True,
                trigger=lambda: True,
                timeout=1, clock=clock, sleep=clock.sleep,
                log=lines.append,
            )
        self.assertIn("读取可见列表失败", "\n".join(lines))


class ScanNetworksProgressiveTest(unittest.TestCase):
    def test_forwards_on_update_timeout_and_settle(self):
        captured = {}
        callback = lambda names: None  # noqa: E731

        def fake_poll(**kwargs):
            captured.update(kwargs)
            return ["chenlong-robot-1"]

        with mock.patch.object(wifi_manager, "_poll_scan", side_effect=fake_poll):
            result = wifi_manager.scan_networks(on_update=callback)

        self.assertEqual(result, ["chenlong-robot-1"])
        self.assertIs(captured["on_update"], callback)
        self.assertEqual(captured["timeout"], config.WIFI_SCAN_TIMEOUT)
        self.assertEqual(captured["settle"], config.WIFI_SCAN_SETTLE)

    def test_matches_only_ap_prefix(self):
        captured = {}

        def fake_poll(**kwargs):
            captured.update(kwargs)
            return []

        with mock.patch.object(wifi_manager, "_poll_scan", side_effect=fake_poll):
            wifi_manager.scan_networks()

        is_match = captured["is_match"]
        self.assertTrue(is_match("chenlong-robot-abcd"))
        self.assertFalse(is_match("other-wifi"))

    def test_forwards_log_callback(self):
        captured = {}
        logs = lambda message: None  # noqa: E731

        def fake_poll(**kwargs):
            captured.update(kwargs)
            return []

        with mock.patch.object(wifi_manager, "_poll_scan", side_effect=fake_poll):
            wifi_manager.scan_networks(log=logs)

        self.assertIs(captured["log"], logs)


class FilterNetworkNamesTest(unittest.TestCase):
    def test_sorts_dedupes_and_drops_mac_like(self):
        names = ["wifi-b", "aa:bb:cc:dd:ee:ff", "wifi-a", "wifi-b",
                 "aa-bb-cc-dd-ee-ff"]
        self.assertEqual(wifi_manager._filter_network_names(names),
                         ["wifi-a", "wifi-b"])

    def test_keeps_normal_names(self):
        self.assertEqual(wifi_manager._filter_network_names(["仕咖", "lab"]),
                         ["lab", "仕咖"])


class ScanAllProgressiveTest(unittest.TestCase):
    def test_progress_and_result_are_mac_filtered(self):
        updates = []

        def fake_poll(read_ssids, is_match, trigger, timeout,
                      on_update=None, settle=None, log=None):
            on_update(["wifi-b", "aa:bb:cc:dd:ee:ff"])
            on_update(["wifi-b", "wifi-a"])
            return ["wifi-b", "wifi-a", "aa:bb:cc:dd:ee:ff"]

        with mock.patch.object(wifi_manager, "_poll_scan", side_effect=fake_poll):
            result = wifi_manager.scan_all_networks(on_update=updates.append)

        self.assertEqual(updates, [["wifi-b"], ["wifi-a", "wifi-b"]])
        self.assertEqual(result, ["wifi-a", "wifi-b"])

    def test_forwards_log_callback(self):
        captured = {}
        logs = lambda message: None  # noqa: E731

        def fake_poll(read_ssids, is_match, trigger, timeout,
                      on_update=None, settle=None, log=None):
            captured["log"] = log
            return []

        with mock.patch.object(wifi_manager, "_poll_scan", side_effect=fake_poll):
            wifi_manager.scan_all_networks(log=logs)

        self.assertIs(captured["log"], logs)


class ParseArpMacTest(unittest.TestCase):
    def test_chinese_output(self):
        output = (
            "接口: 172.16.203.197 --- 0x13\n"
            "  Internet 地址          物理地址              类型\n"
            "  172.16.203.242        14-0a-02-d9-3d-bc     动态\n"
            "  172.16.203.254        c4-07-78-e7-1d-e0     动态\n"
        )
        self.assertEqual(wifi_manager._parse_arp_mac(output, "172.16.203.242"),
                         "14:0a:02:d9:3d:bc")

    def test_english_output_with_colons(self):
        output = (
            "  Internet Address      Physical Address      Type\r\n"
            "  172.16.203.242        14:0A:02:D9:3D:BC     dynamic\r\n"
        )
        self.assertEqual(wifi_manager._parse_arp_mac(output, "172.16.203.242"),
                         "14:0a:02:d9:3d:bc")

    def test_ip_not_present(self):
        output = "  172.16.203.242        14-0a-02-d9-3d-bc     动态\n"
        self.assertEqual(wifi_manager._parse_arp_mac(output, "172.16.203.99"), "")

    def test_arp_placeholder_mac_ignored(self):
        output = (
            "  172.16.203.242        ff-ff-ff-ff-ff-ff     静态\n"
            "  172.16.203.242        01-00-5e-00-00-01     静态\n"
        )
        self.assertEqual(wifi_manager._parse_arp_mac(output, "172.16.203.242"), "")


class MergeScanResultTest(unittest.TestCase):
    def test_preserves_existing_and_adds_new(self):
        existing = [
            {"ap_name": "chenlong-robot-b", "status": "success", "lan_ip": "172.16.1.2",
             "mac": "aa:bb", "lan_mac": "cc:dd", "ignored": True, "was_online": True,
             "fail_count": 1, "last_log": "旧日志"},
        ]
        merged = data_manager.merge_scan_result(
            existing, ["chenlong-robot-a", "chenlong-robot-b"])
        self.assertEqual([d["ap_name"] for d in merged],
                         ["chenlong-robot-a", "chenlong-robot-b"])
        new = merged[0]
        self.assertEqual(new["status"], "pending")
        self.assertFalse(new["ignored"])
        kept = merged[1]
        self.assertEqual(kept["status"], "success")
        self.assertEqual(kept["lan_ip"], "172.16.1.2")
        self.assertEqual(kept["mac"], "aa:bb")
        self.assertEqual(kept["lan_mac"], "cc:dd")
        self.assertTrue(kept["ignored"])
        self.assertTrue(kept["was_online"])
        self.assertEqual(kept["fail_count"], 1)
        self.assertEqual(kept["last_log"], "旧日志")

    def test_dropped_devices_not_in_result(self):
        existing = [{"ap_name": "chenlong-robot-old", "status": "success"}]
        merged = data_manager.merge_scan_result(existing, ["chenlong-robot-new"])
        self.assertEqual([d["ap_name"] for d in merged], ["chenlong-robot-new"])


class WriteLogConcurrencyTest(unittest.TestCase):
    def test_concurrent_writes_keep_each_line_intact(self):
        import tempfile
        import threading

        tmp = tempfile.mkdtemp()
        log_path = os.path.join(tmp, "concurrent.log")
        writes = 24
        payload = "x" * 2000
        errors = []

        def worker(index):
            try:
                for i in range(writes):
                    data_manager.write_log("T%02d-%02d %s" % (index, i, payload))
            except Exception as exc:  # pragma: no cover - 诊断用
                errors.append(exc)

        with mock.patch.object(config, "LOG_FILE", log_path):
            threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(errors, [])
        with open(log_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()

        # 每条日志必须是一整行：[时间戳] 消息
        pattern = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}\] "
                             r"T\d{2}-\d{2} " + "x" * 2000 + r"$")
        broken = [line[:80] for line in lines if not pattern.match(line)]
        self.assertEqual(broken, [], "并发写日志出现残缺/交错行")
        self.assertEqual(len(lines), 8 * writes)

    def test_log_line_has_millisecond_timestamp(self):
        import tempfile

        tmp = tempfile.mkdtemp()
        log_path = os.path.join(tmp, "format.log")
        with mock.patch.object(config, "LOG_FILE", log_path):
            data_manager.write_log("扫描参数: 超时 5s")
        with open(log_path, "r", encoding="utf-8") as f:
            line = f.read()
        self.assertRegex(line, r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}\] "
                               r"扫描参数: 超时 5s\n$")


class DefaultDeviceFieldsTest(unittest.TestCase):
    def test_new_fields_present(self):
        d = data_manager.create_default_device("chenlong-robot-123")
        self.assertEqual(d["ignored"], False)
        self.assertEqual(d["mac"], "")
        self.assertEqual(d["lan_mac"], "")
        self.assertEqual(d["was_online"], False)
        self.assertEqual(d["car_version"], "")
        self.assertEqual(d["car_version_at"], "")
        self.assertEqual(d["configured_ssid"], "")


class UpdateCarVersionTest(unittest.TestCase):
    def test_sets_version_and_time(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        d["status"] = "success"
        data_manager.update_car_version(d, " 0.7.5 ", at="2026-11-19 15:00:00")
        self.assertEqual(d["car_version"], "0.7.5")
        self.assertEqual(d["car_version_at"], "2026-11-19 15:00:00")
        self.assertEqual(d["status"], "success")

    def test_empty_version_keeps_previous(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        data_manager.update_car_version(d, "0.7.4", at="t1")
        data_manager.update_car_version(d, "", at="t2")
        self.assertEqual(d["car_version"], "0.7.4")
        self.assertEqual(d["car_version_at"], "t1")


class UpdateReachabilityTest(unittest.TestCase):
    def test_sets_fields_without_touching_status(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        d["status"] = "success"
        data_manager.update_reachability(d, True, checked_at="2026-11-19 14:00:00")
        self.assertTrue(d["reachable"])
        self.assertEqual(d["checked_at"], "2026-11-19 14:00:00")
        self.assertEqual(d["status"], "success")
        self.assertEqual(d["reachable_note"], "")

    def test_offline_keeps_reason(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        data_manager.update_reachability(d, False, note="超时", checked_at="t")
        self.assertFalse(d["reachable"])
        self.assertEqual(d["reachable_note"], "超时")


class SelectVerifiableTest(unittest.TestCase):
    def test_only_valid_lan_ips(self):
        devices = [
            {"ap_name": "a", "lan_ip": "172.16.203.242"},
            {"ap_name": "b", "lan_ip": ""},
            {"ap_name": "c", "lan_ip": "192.168.4.1"},
            {"ap_name": "d", "lan_ip": "获取中..."},
            {"ap_name": "e", "lan_ip": " 172.16.203.250 "},
            {"ap_name": "f"},
        ]
        names = [d["ap_name"] for d in verify_service.select_verifiable(devices)]
        self.assertEqual(names, ["a", "e"])


class VerifyDevicesTest(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        self.mock = mock
        self.original_probe = verify_service._probe_device
        self.original_arp = wifi_manager.resolve_mac_via_arp

    def tearDown(self):
        verify_service._probe_device = self.original_probe
        wifi_manager.resolve_mac_via_arp = self.original_arp

    def _devices(self):
        return [
            {"ap_name": "ok1", "lan_ip": "172.16.203.242", "mac": "", "lan_mac": "",
             "reachable": None, "reachable_note": "", "checked_at": "", "status": "success"},
            {"ap_name": "ok2", "lan_ip": "172.16.203.250", "mac": "aa:bb:cc:dd:ee:05",
             "lan_mac": "c0:8b:27:aa:bb:02", "reachable": None, "reachable_note": "",
             "checked_at": "", "status": "success"},
            {"ap_name": "down", "lan_ip": "172.16.203.99", "mac": "", "lan_mac": "",
             "reachable": None, "reachable_note": "", "checked_at": "", "status": "failed"},
            {"ap_name": "noip", "lan_ip": "", "mac": "", "lan_mac": "",
             "reachable": None, "reachable_note": "", "checked_at": "", "status": "pending"},
        ]

    def test_marks_online_offline_and_skips_no_ip(self):
        def fake_probe(ip, timeout):
            if ip == "172.16.203.99":
                return False, "", "连接超时", ""
            return (True, "" if ip.endswith(".242") else "aa:bb:cc:dd:ee:05", "",
                    "0.7.5@1794985457" if ip.endswith(".242") else "0.7.4")

        verify_service._probe_device = fake_probe
        wifi_manager.resolve_mac_via_arp = lambda ip, log_callback=None: "14:0a:02:d9:3d:bc"

        devices = self._devices()
        done = {}
        progress = []
        logs = []

        verify_service.verify_devices(
            devices,
            on_device_done=lambda d: done.setdefault("done", []).append(d["ap_name"]),
            on_log=logs.append,
            on_progress=lambda cur, total: progress.append((cur, total)),
            on_complete=lambda online, offline, skipped: done.update(
                online=online, offline=offline, skipped=skipped),
        )

        ok1, ok2, down, noip = devices
        self.assertEqual(done["online"], 2)
        self.assertEqual(done["offline"], 1)
        self.assertEqual(done["skipped"], 1)
        self.assertEqual(sorted(done["done"]), ["down", "ok1", "ok2"])
        self.assertEqual(progress[-1], (3, 3))

        self.assertTrue(ok1["reachable"])
        self.assertEqual(ok1["mac"], "")  # 探测没返回 mac 时不覆盖
        self.assertEqual(ok1["lan_mac"], "14:0a:02:d9:3d:bc")  # ARP 补内网 MAC
        self.assertTrue(ok2["reachable"])
        self.assertEqual(ok2["lan_mac"], "c0:8b:27:aa:bb:02")  # 已有则不再 ARP
        # 在线设备顺带记录固件版本（去 @时间戳 后缀）
        self.assertEqual(ok1["car_version"], "0.7.5")
        self.assertEqual(ok1["car_version_at"], ok1["checked_at"])
        self.assertEqual(ok2["car_version"], "0.7.4")
        self.assertEqual(down.get("car_version", ""), "")
        self.assertFalse(down["reachable"])
        self.assertIn("超时", down["reachable_note"])
        self.assertIsNone(noip["reachable"])
        self.assertTrue(ok1["checked_at"])
        self.assertTrue(any("在线 2 台" in m for m in logs) or
                        any("验证完成" in m for m in logs))


class UpdateDeviceStatusTest(unittest.TestCase):
    def test_success_records_ip_mac_and_online_flag(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        data_manager.update_device_status(
            d, status="success", lan_ip="172.16.203.242", log_msg="done",
            mac="14:0a:02:d9:3d:bc", lan_mac="14:0a:02:d9:3d:bd", was_online=True,
        )
        self.assertEqual(d["status"], "success")
        self.assertEqual(d["lan_ip"], "172.16.203.242")
        self.assertEqual(d["mac"], "14:0a:02:d9:3d:bc")
        self.assertEqual(d["lan_mac"], "14:0a:02:d9:3d:bd")
        self.assertTrue(d["was_online"])
        self.assertEqual(d["fail_count"], 0)

    def test_failure_keeps_existing_mac(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        d["mac"] = "14:0a:02:d9:3d:bc"
        data_manager.update_device_status(d, status="failed", log_msg="boom")
        self.assertEqual(d["mac"], "14:0a:02:d9:3d:bc")
        self.assertEqual(d["fail_count"], 1)

    def test_success_records_configured_ssid(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        data_manager.update_device_status(
            d, status="success", lan_ip="172.16.203.242", configured_ssid="教室WiFi")
        self.assertEqual(d["configured_ssid"], "教室WiFi")

    def test_configured_ssid_not_touched_when_omitted(self):
        d = data_manager.create_default_device("chenlong-robot-1")
        d["configured_ssid"] = "旧WiFi"
        data_manager.update_device_status(d, status="failed", log_msg="boom")
        self.assertEqual(d["configured_ssid"], "旧WiFi")


class RunBatchConfiguredSsidTest(unittest.TestCase):
    """批量配网成功时把目标 WiFi 记到设备上，供“换了 WiFi 重新配网”判断。"""

    def _run(self, device, result=None, error=None):
        kwargs = {"return_value": result} if error is None else {"side_effect": error}
        with mock.patch.object(batch_service, "_process_device", **kwargs), \
                mock.patch.object(wifi_manager, "disconnect"), \
                mock.patch.object(wifi_manager, "connect_to_wifi"), \
                mock.patch.object(batch_service, "_resolve_lan_macs"), \
                mock.patch.object(batch_service.data_manager, "write_log"), \
                mock.patch.object(batch_service.time, "sleep"):
            batch_service.run_batch([device], "新WiFi", "")

    def test_success_records_configured_ssid(self):
        device = data_manager.create_default_device("chenlong-robot-1")
        self._run(device, result={"ip": "172.16.203.242", "was_online": False})
        self.assertEqual(device["status"], "success")
        self.assertEqual(device["configured_ssid"], "新WiFi")

    def test_failure_keeps_previous_configured_ssid(self):
        device = data_manager.create_default_device("chenlong-robot-1")
        device["status"] = "success"
        device["configured_ssid"] = "旧WiFi"
        self._run(device, error=RuntimeError("boom"))
        self.assertEqual(device["status"], "failed")
        self.assertEqual(device["configured_ssid"], "旧WiFi")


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


if __name__ == "__main__":
    unittest.main()
