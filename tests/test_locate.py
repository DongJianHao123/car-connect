"""找车服务单测：只动夹爪舵机（arm/angles/preview），不执行完整抓取序列。"""
import unittest
from unittest import mock

import locate_service


ANGLES = {
    "gripper_open": 4000,
    "gripper_close": 3000,
    "grab_position": {"servo1": 2100, "servo2": 1200},
    "lift_position": {"servo1": 1500, "servo2": 1300},
}


class WiggleGripperTest(unittest.TestCase):
    def _run(self, info=None, preview=None, toggles=2, delay=0.6, log=None):
        info = {"driver": "sts3215", "angles": ANGLES} if info is None else info
        preview = preview or (lambda *a, **k: (True, ""))
        sleeps = []
        with mock.patch.object(locate_service.car_api, "get_arm_angles",
                               return_value=info) as get_m, \
             mock.patch.object(locate_service.car_api, "preview_arm_angle",
                               side_effect=preview) as prev_m:
            ok, err = locate_service.wiggle_gripper(
                "172.16.203.242", log=log, toggles=toggles, delay=delay,
                sleep=sleeps.append)
        return ok, err, get_m, prev_m, sleeps

    def test_opens_and_closes_twice(self):
        logs = []
        ok, err, get_m, prev_m, sleeps = self._run(log=logs.append)
        self.assertTrue(ok, err)
        self.assertEqual(err, "")
        get_m.assert_called_once_with("172.16.203.242")
        keys = [c.args[2] for c in prev_m.call_args_list]
        self.assertEqual(keys, ["gripper_open", "gripper_close"] * 2)
        values = [c.args[3] for c in prev_m.call_args_list]
        self.assertEqual(values, [4000, 3000, 4000, 3000])
        for call in prev_m.call_args_list:
            self.assertEqual(call.args[0], "172.16.203.242")
            self.assertEqual(call.args[1], ANGLES)  # 原样回传车上保存的角度
            self.assertEqual(call.kwargs.get("driver"), "sts3215")
        self.assertEqual(sleeps, [0.6, 0.6, 0.6])  # 最后一次动作后不再等
        self.assertTrue(any("gripper_open" in m for m in logs))

    def test_uses_saved_angles_not_defaults(self):
        custom = dict(ANGLES, gripper_open=4100, gripper_close=2900)
        ok, _, _, prev_m, _ = self._run(
            info={"driver": "sts3215", "angles": custom}, delay=0)
        self.assertTrue(ok)
        values = [c.args[3] for c in prev_m.call_args_list]
        self.assertEqual(values, [4100, 2900, 4100, 2900])

    def test_read_angles_failure(self):
        ok, err, _, prev_m, sleeps = self._run(info={})
        self.assertFalse(ok)
        self.assertIn("无法读取机械臂角度", err)
        self.assertEqual(prev_m.call_count, 0)
        self.assertEqual(sleeps, [])

    def test_missing_gripper_keys(self):
        ok, err, _, prev_m, _ = self._run(info={"driver": "zp10s",
                                                "angles": {"gripper_open": 150}})
        self.assertFalse(ok)
        self.assertIn("缺少夹爪开合角度", err)
        self.assertEqual(prev_m.call_count, 0)

    def test_preview_failure_stops_sequence(self):
        calls = []

        def preview(*args, **kwargs):
            calls.append(args)
            if len(calls) == 2:
                return False, "超时无响应"
            return True, ""

        ok, err, _, prev_m, sleeps = self._run(preview=preview, delay=0.6)
        self.assertFalse(ok)
        self.assertIn("第 2 步", err)
        self.assertIn("超时无响应", err)
        self.assertEqual(prev_m.call_count, 2)
        self.assertEqual(sleeps, [0.6])

    def test_single_toggle(self):
        ok, _, _, prev_m, sleeps = self._run(toggles=1, delay=0)
        self.assertTrue(ok)
        self.assertEqual([c.args[2] for c in prev_m.call_args_list],
                         ["gripper_open", "gripper_close"])
        self.assertEqual(sleeps, [0])


if __name__ == "__main__":
    unittest.main()
