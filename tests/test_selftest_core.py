"""批量自动测试纯逻辑（不触碰网络）。运行: python -m unittest discover -s tests -v"""
import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import selftest_core


def _item(item_id, status):
    return {"id": item_id, "name": item_id, "group": "x", "status": status}


class BuildItemsTest(unittest.TestCase):
    def test_safe_items_and_order(self):
        ids = [item["id"] for item in selftest_core.build_items("safe")]
        self.assertEqual(ids, ["motion_move_cm", "motion_turn_90", "camera_on",
                               "camera_off", "arm_roundtrip"])

    def test_full_items_and_order(self):
        items = selftest_core.build_items("full")
        ids = [item["id"] for item in items]
        self.assertEqual(len(items), 12)
        self.assertEqual(ids[0], "motion_move_cm")
        self.assertEqual(ids[7], "motion_grab_release")
        self.assertEqual(ids[8:], ["camera_on", "camera_off", "demo_grab",
                                   "arm_roundtrip"])

    def test_no_wifi_scan_item(self):
        for mode in ("safe", "full"):
            ids = {item["id"] for item in selftest_core.build_items(mode)}
            self.assertNotIn("wifi_scan", ids)

    def test_motion_rows_are_pairs_except_grab(self):
        for row in selftest_core.MOTION_ROWS[:-1]:
            self.assertEqual(len(row["steps"]), 2, row["id"])
        self.assertEqual([s["action"] for s in selftest_core.MOTION_ROWS[-1]["steps"]],
                         ["grab", "release"])

    def test_full_does_not_alias_safe_definitions(self):
        first = selftest_core.build_items("safe")
        first[0]["name"] = "changed"
        self.assertEqual(selftest_core.build_items("safe")[0]["name"], "前进 / 后退 10cm")


class ClassifyControlTest(unittest.TestCase):
    def test_2xx_completed(self):
        self.assertTrue(selftest_core.classify_control(200, {"completed": True})["ok"])

    def test_2xx_without_completed(self):
        verdict = selftest_core.classify_control(200, {})
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["error"], "HTTP 200")

    def test_error_from_firmware(self):
        verdict = selftest_core.classify_control(500, {"completed": False, "error": "电机堵转"})
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["error"], "电机堵转")

    def test_non_dict_body(self):
        self.assertFalse(selftest_core.classify_control(502, "bad gateway")["ok"])


class SnapshotTest(unittest.TestCase):
    def test_snapshot_ok_threshold(self):
        body = {"image": base64.b64encode(b"x" * 12000).decode()}
        self.assertTrue(selftest_core.snapshot_ok(body, 10240))
        self.assertEqual(len(selftest_core.decode_snapshot(body)), 12000)

    def test_small_or_invalid(self):
        self.assertFalse(selftest_core.snapshot_ok({"image": ""}, 10))
        self.assertFalse(selftest_core.snapshot_ok({"image": "!!!"}, 1))
        self.assertEqual(selftest_core.decode_snapshot({}), b"")


class DemoParamsTest(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(selftest_core.normalize_demo_params({}),
                         {"target_size": 300, "speed": 25, "turn_speed": 25})

    def test_clamps_and_rounds(self):
        result = selftest_core.normalize_demo_params(
            {"target_size": 5, "speed": 200, "turn_speed": 25.6})
        self.assertEqual(result, {"target_size": 50, "speed": 70, "turn_speed": 26})

    def test_non_number_falls_back(self):
        result = selftest_core.normalize_demo_params({"speed": "fast"})
        self.assertEqual(result["speed"], 25)

    def test_has_tennis(self):
        self.assertTrue(selftest_core.has_tennis(["apple", "tennis"]))
        self.assertTrue(selftest_core.has_tennis([{"name": "tennis"}]))
        self.assertFalse(selftest_core.has_tennis(["apple"]))
        self.assertFalse(selftest_core.has_tennis(None))


class SummaryTest(unittest.TestCase):
    def test_summarize(self):
        summary = selftest_core.summarize_items(
            [_item("a", "pass"), _item("b", "fail"), _item("c", "skip")])
        self.assertEqual(summary, {"pass": 1, "fail": 1, "skip": 1,
                                   "total": 3, "ok": False})

    def test_ok_requires_pass_and_no_fail(self):
        self.assertTrue(selftest_core.summarize_items([_item("a", "pass")])["ok"])
        self.assertFalse(selftest_core.summarize_items([_item("a", "skip")])["ok"])
        self.assertFalse(selftest_core.summarize_items([])["ok"])

    def test_batch_summary(self):
        records = [
            {"error": "", "summary": {"ok": True}},
            {"error": "", "summary": {"ok": False}},
            {"error": "不可达", "summary": {"ok": False}},
            {"error": "已取消", "summary": {"ok": False}},
        ]
        self.assertEqual(selftest_core.batch_summary(records),
                         {"pass": 1, "fail": 1, "unreachable": 1,
                          "cancelled": 1, "total": 4})


class ArmSweepTest(unittest.TestCase):
    ZP_ANGLES = {
        "grab_position": {"servo0": 100, "servo1": 200},
        "gripper_open": 30,
        "gripper_close": 90,
    }

    def test_zp10s_plan(self):
        plan = selftest_core.plan_arm_sweep("zp10s", self.ZP_ANGLES)
        self.assertEqual(plan["driver"], "zp10s")
        self.assertEqual([m["key"] for m in plan["moves"]],
                         ["grab_position.servo0", "grab_position.servo1", "gripper_open"])
        self.assertEqual([m["label"] for m in plan["moves"]],
                         ["底座旋转", "腕部", "夹爪"])
        self.assertEqual(plan["moves"][0]["from"], 100)
        self.assertEqual(plan["moves"][0]["to"], 140)   # 100 在中心左侧 → +40
        self.assertEqual(plan["moves"][1]["to"], 160)   # 200 在中心右侧 → -40
        self.assertEqual((plan["moves"][2]["from"], plan["moves"][2]["to"]), (30, 90))

    def test_sts3215_step_and_limits(self):
        angles = {"grab_position": {"servo1": 2000, "servo2": 4000}}
        plan = selftest_core.plan_arm_sweep("sts3215", angles)
        self.assertEqual([m["key"] for m in plan["moves"]],
                         ["grab_position.servo1", "grab_position.servo2"])
        self.assertEqual(plan["moves"][0]["to"], 2400)
        self.assertEqual(plan["moves"][1]["to"], 3600)

    def test_clamp_at_boundary_then_reverse(self):
        angles = {"grab_position": {"servo0": 270}}
        plan = selftest_core.plan_arm_sweep("zp10s", angles)
        self.assertEqual(plan["moves"][0]["to"], 230)   # 顶到上限后反向

    def test_unknown_driver_uses_zp10s(self):
        plan = selftest_core.plan_arm_sweep("", self.ZP_ANGLES)
        self.assertEqual(len(plan["moves"]), 3)

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            selftest_core.plan_arm_sweep("zp10s", {"other": 1})

    def test_original_is_deep_copied(self):
        plan = selftest_core.plan_arm_sweep("zp10s", self.ZP_ANGLES)
        plan["original"]["grab_position"]["servo0"] = 1
        self.assertEqual(self.ZP_ANGLES["grab_position"]["servo0"], 100)


class CanonicalAnglesTest(unittest.TestCase):
    def test_key_order_ignored(self):
        self.assertTrue(selftest_core.same_angles(
            {"a": 1, "b": {"c": 2, "d": 3}},
            {"b": {"d": 3, "c": 2}, "a": 1}))
        self.assertFalse(selftest_core.same_angles({"a": 1}, {"a": 2}))
        self.assertFalse(selftest_core.same_angles({"a": [1, 2]}, {"a": [2, 1]}))

    def test_canonical_json_sorted(self):
        self.assertEqual(selftest_core.canonical_json({"b": 1, "a": 2}),
                         '{"a":2,"b":1}')
