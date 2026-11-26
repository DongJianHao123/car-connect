"""批量自动测试用到的 car_api 封装与 data_manager 字段/导出。"""
import csv
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import car_api
import data_manager


def _response(status, payload):
    response = mock.Mock()
    response.status_code = status
    response.json.return_value = payload
    return response


class CarApiSelftestTest(unittest.TestCase):
    def test_control_builds_query(self):
        with mock.patch.object(car_api.requests, "get",
                               return_value=_response(200, {"completed": True})) as get:
            status, data, error = car_api.control(
                "172.16.203.9", "up", speed=30, distance=10, timeout=5)
        self.assertEqual(status, 200)
        self.assertTrue(data["completed"])
        self.assertEqual(error, "")
        self.assertEqual(get.call_args.kwargs["params"],
                         {"action": "up", "speed": 30, "distance": 10})
        self.assertEqual(get.call_args.kwargs["timeout"], 5)

    def test_control_time_takes_low_priority(self):
        with mock.patch.object(car_api.requests, "get",
                               return_value=_response(200, {"completed": True})) as get:
            car_api.control("172.16.203.9", "up", angle=30, time_ms=2000)
        self.assertEqual(get.call_args.kwargs["params"],
                         {"action": "up", "angle": 30})

    def test_404_maps_to_upgrade_hint(self):
        with mock.patch.object(car_api.requests, "get",
                               return_value=_response(404, {})):
            status, _, error = car_api.control("172.16.203.9", "up")
        self.assertEqual(status, 404)
        self.assertEqual(error, "固件不支持该接口（需升级）")

    def test_timeout_status_zero(self):
        with mock.patch.object(car_api.requests, "get",
                               side_effect=car_api.requests.exceptions.Timeout):
            status, data, error = car_api.control("172.16.203.9", "up", timeout=5)
        self.assertEqual((status, data, error), (0, {}, "超时（5s）"))

    def test_motor_status_returns_dict(self):
        with mock.patch.object(car_api.requests, "get",
                               return_value=_response(200, {"motor": {"connected": True}})):
            data = car_api.get_motor_status("172.16.203.9")
        self.assertTrue(data["motor"]["connected"])

    def test_set_arm_angles_posts_body(self):
        with mock.patch.object(car_api.requests, "post",
                               return_value=_response(200, {})) as post:
            ok, error = car_api.set_arm_angles(
                "172.16.203.9", "zp10s", {"gripper_open": 30})
        self.assertTrue(ok)
        self.assertEqual(error, "")
        self.assertEqual(post.call_args.kwargs["json"],
                         {"driver": "zp10s", "angles": {"gripper_open": 30}})


class DataManagerSelftestTest(unittest.TestCase):
    def test_update_selftest_sets_ts(self):
        device = data_manager.create_default_device("car1")
        data_manager.update_selftest(device, {"mode": "safe", "items": []})
        self.assertEqual(device["selftest"]["mode"], "safe")
        self.assertIsInstance(device["selftest"]["ts"], int)

    def test_result_text_variants(self):
        passing = {"error": "", "summary": {"pass": 4, "fail": 0, "total": 4, "ok": True}}
        failing = {"error": "", "summary": {"pass": 1, "fail": 2, "total": 4, "ok": False}}
        self.assertEqual(data_manager.selftest_result_text(passing), "通过 4/4")
        self.assertEqual(data_manager.selftest_result_text(failing), "失败 2/4")
        self.assertEqual(data_manager.selftest_result_text({"error": "不可达"}), "不可达")
        self.assertEqual(data_manager.selftest_result_text(None), "未测")

    def test_failed_names(self):
        record = {"items": [{"name": "摄像头取帧", "status": "fail",
                             "hint": "疑似摄像头故障"},
                            {"name": "WiFi 扫描", "status": "pass"}]}
        self.assertEqual(data_manager.selftest_failed_names(record),
                         "摄像头取帧（疑似摄像头故障）")

    def test_exports_json_and_csv(self):
        device = {
            "ap_name": "car1", "lan_ip": "172.16.203.9", "mac": "aa:bb",
            "car_version": "0.8.0",
            "selftest": {
                "ts": 1795602070, "mode": "safe", "version": "0.8.0", "error": "",
                "items": [{"name": "摄像头取帧", "status": "fail",
                           "hint": "疑似摄像头故障"}],
                "summary": {"pass": 0, "fail": 1, "skip": 0, "total": 1, "ok": False},
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            json_path = os.path.join(tmp, "selftest.json")
            csv_path = os.path.join(tmp, "selftest.csv")
            data_manager.export_selftest_json([device], json_path)
            data_manager.export_selftest_csv([device], csv_path)
            with open(json_path, encoding="utf-8") as handle:
                payload = json.load(handle)
            with open(csv_path, encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(payload[0]["name"], "car1")
        self.assertEqual(payload[0]["selftest"]["summary"]["fail"], 1)
        self.assertEqual(payload[0]["selftest"]["items"][0]["hint"],
                         "疑似摄像头故障")
        self.assertEqual(rows[0], ["名称", "IP", "MAC", "版本", "测试时间", "档位",
                                   "结论", "通过数", "失败数", "失败项"])
        self.assertEqual(rows[1][0], "car1")
        self.assertEqual(rows[1][5], "基础档")
        self.assertEqual(rows[1][6], "失败 1/1")
        self.assertEqual(rows[1][9], "摄像头取帧（疑似摄像头故障）")

    def test_device_csv_has_selftest_columns(self):
        device = data_manager.create_default_device("car1")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "devices.csv")
            data_manager.export_csv([device], path)
            with open(path, encoding="utf-8-sig", newline="") as handle:
                header = next(csv.reader(handle))
        self.assertIn("selftest_at", header)
        self.assertIn("selftest_result", header)
        self.assertIn("selftest_failed", header)
