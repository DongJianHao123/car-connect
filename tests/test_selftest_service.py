"""批量自动测试编排（假客户端，不触碰网络）。"""
import base64
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import selftest_core
import selftest_service


class FakeClient:
    def __init__(self, ip="172.16.203.9", log=None):
        self.ip = ip
        self.calls = []
        self.info = {"ip": ip, "mac": "c0:8b:27:a9:da:22"}
        self.motor = True
        self.version_text = "0.8.0"
        self.fail_control_call = None
        self._control_calls = 0
        self.fail_grab = False
        self.angles = {
            "grab_position": {"servo0": 100, "servo1": 200},
            "gripper_open": 30,
            "gripper_close": 90,
        }
        self.fail_preview_call = None
        self._preview_calls = 0
        self.arm_write_ok = True
        self.camera_open_ok = True
        self.camera_frame = True
        # 按次指定快照是否有画面（模拟摄像头预热）；None = 一直沿用 camera_frame
        self.frame_seq = None
        self.tennis = True
        self.demo_states = ["running", "done"]
        self.demo_index = 0
        self.cancelled = False

    def _copy(self, value):
        return json.loads(json.dumps(value))

    def sleep(self, seconds):
        pass

    def system_info(self, timeout=None):
        self.calls.append(("system_info",))
        return dict(self.info)

    def motor_connected(self, timeout=5):
        self.calls.append(("motor",))
        return self.motor

    def version(self):
        self.calls.append(("version",))
        return self.version_text

    def control(self, action, params=None, timeout=35):
        self.calls.append(("control", action))
        if action == "stop":
            return {"ok": True, "completed": True, "error": ""}
        if action == "grab" and self.fail_grab:
            return {"ok": False, "completed": False, "error": "夹爪堵转"}
        self._control_calls += 1
        if self.fail_control_call == self._control_calls:
            return {"ok": False, "completed": False, "error": "电机堵转"}
        return {"ok": True, "completed": True, "error": ""}

    def stop(self):
        self.calls.append(("stop",))

    def camera_open(self):
        self.calls.append(("camera_open",))
        if not self.camera_open_ok:
            return {"ok": False, "camera_on": False, "error": "HTTP 500"}
        return {"ok": True, "camera_on": True, "error": ""}

    def camera_close(self):
        self.calls.append(("camera_close",))
        return {"ok": True, "camera_on": False, "error": ""}

    def camera_status(self):
        self.calls.append(("camera_status",))
        return {"ok": True, "camera_on": False, "error": ""}

    def snapshot(self):
        self.calls.append(("snapshot",))
        if self.frame_seq:
            self.camera_frame = bool(self.frame_seq.pop(0))
        size = 12000 if self.camera_frame else 10
        image = base64.b64encode(b"x" * size).decode()
        return {"ok": True,
                "data": {"image": image, "width": 640, "height": 360},
                "error": ""}

    def demo_models(self):
        self.calls.append(("demo_models",))
        return {"ok": True, "models": ["tennis"] if self.tennis else ["apple"],
                "error": ""}

    def demo_init(self, params):
        self.calls.append(("demo_init",))
        self.demo_index = 0
        return {"ok": True, "error": ""}

    def demo_status(self):
        self.calls.append(("demo_status",))
        state = self.demo_states[min(self.demo_index, len(self.demo_states) - 1)]
        self.demo_index += 1
        return {"ok": True, "state": state, "message": "", "error": ""}

    def demo_stop(self):
        self.calls.append(("demo_stop",))

    def arm_read(self):
        self.calls.append(("arm_read",))
        return {"ok": True, "driver": "zp10s", "angles": self._copy(self.angles)}

    def arm_preview(self, driver, key, value, angles):
        self.calls.append(("arm_preview", key, value))
        self._preview_calls += 1
        if self.fail_preview_call == self._preview_calls:
            return False, "超时"
        return True, ""

    def arm_write(self, driver, angles):
        self.calls.append(("arm_write", driver, self._copy(angles)))
        return self.arm_write_ok, ("" if self.arm_write_ok else "写入失败")


def _device(ip="172.16.203.9", name="car1"):
    return {"ap_name": name, "lan_ip": ip, "mac": "c0:8b:27:a9:da:22",
            "car_version": "0.7.9", "ignored": False}


def _run(fake, device=None, mode="safe", **kwargs):
    device = device or _device()
    tmp = tempfile.mkdtemp()
    kwargs.setdefault("cancel_check", lambda: False)
    with mock.patch.object(config, "SELFTEST_SNAPSHOT_DIR", tmp):
        summary = selftest_service.run_selftest(
            [device], mode=mode,
            client_factory=lambda ip, log: fake, **kwargs)
    return summary, device, tmp


class SafeTierTest(unittest.TestCase):
    def test_safe_flow_all_pass(self):
        fake = FakeClient()
        done_items = []
        summary, device, tmp = _run(
            fake, on_item_done=lambda d, item: done_items.append(item))
        self.assertEqual(summary, {"pass": 1, "fail": 0, "unreachable": 0,
                                   "cancelled": 0, "total": 1})
        record = device["selftest"]
        self.assertEqual(record["error"], "")
        self.assertEqual([item["id"] for item in record["items"]],
                         ["motion_move_cm", "motion_turn_90", "camera_on",
                          "camera_off", "arm_roundtrip"])
        self.assertEqual([item["status"] for item in record["items"]],
                         ["pass"] * 5)
        self.assertTrue(record["summary"]["ok"])
        self.assertEqual(record["version"], "0.8.0")
        self.assertEqual(len(done_items), 5)
        # 基础档的两组动作：10cm 往返 + 90° 往返；最后舵机项收尾抓取一次
        controls = [c[1] for c in fake.calls if c[0] == "control"]
        self.assertEqual(controls, ["up", "down", "left", "right", "grab"])
        # 截图落盘
        self.assertEqual(len([n for n in os.listdir(tmp) if n.endswith(".jpg")]), 1)
        # 收尾三件套
        for call in ("stop", "camera_close", "demo_stop"):
            self.assertIn((call,), fake.calls)
        # 舵机 3 次摆动 + 3 次恢复 + 2 次写回（单项 + finally）
        previews = [c for c in fake.calls if c[0] == "arm_preview"]
        writes = [c for c in fake.calls if c[0] == "arm_write"]
        self.assertEqual(len(previews), 6)
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[-1][2], fake.angles)

    def test_arm_check_grab_runs_once_after_restore(self):
        fake = FakeClient()
        _, device, _ = _run(fake)
        controls = [c[1] for c in fake.calls if c[0] == "control"]
        self.assertEqual(controls.count("grab"), 1)
        self.assertEqual(controls[-1], "grab")
        arm = [i for i in device["selftest"]["items"]
               if i["id"] == "arm_roundtrip"][0]
        self.assertEqual(arm["status"], "pass")
        self.assertEqual(arm["steps"][-1]["name"], "执行一次抓取")
        self.assertTrue(arm["steps"][-1]["ok"])

    def test_grab_failure_fails_arm_item(self):
        fake = FakeClient()
        fake.fail_grab = True
        summary, device, _ = _run(fake)
        arm = [i for i in device["selftest"]["items"]
               if i["id"] == "arm_roundtrip"][0]
        self.assertEqual(arm["status"], "fail")
        self.assertEqual(arm["error"], "抓取动作失败：夹爪堵转")
        self.assertEqual(summary["fail"], 1)

    def test_small_frame_fails_camera_on(self):
        fake = FakeClient()
        fake.camera_frame = False
        summary, device, _ = _run(fake)
        camera_on = [i for i in device["selftest"]["items"]
                     if i["id"] == "camera_on"][0]
        self.assertEqual(camera_on["status"], "fail")
        self.assertIn("快照过小", camera_on["steps"][-1]["error"])
        self.assertIn("疑似摄像头故障", camera_on["hint"])
        self.assertEqual(summary["fail"], 1)

    def test_camera_polls_until_frame_arrives(self):
        # 摄像头打开后前两帧还没出画面，第 3 帧才有效：不能判成摄像头故障
        fake = FakeClient()
        fake.frame_seq = [False, False, True]
        _, device, _ = _run(fake)
        camera_on = [i for i in device["selftest"]["items"]
                     if i["id"] == "camera_on"][0]
        self.assertEqual(camera_on["status"], "pass")
        self.assertEqual(len([c for c in fake.calls if c[0] == "snapshot"]), 3)
        self.assertIn("第 3 次", camera_on["steps"][-1]["detail"])

    def test_camera_no_frame_exhausts_wait(self):
        fake = FakeClient()
        fake.frame_seq = [False] * 20
        _, device, _ = _run(fake)
        camera_on = [i for i in device["selftest"]["items"]
                     if i["id"] == "camera_on"][0]
        self.assertEqual(camera_on["status"], "fail")
        self.assertEqual(len([c for c in fake.calls if c[0] == "snapshot"]),
                         config.SELFTEST_CAMERA_FRAME_WAIT)
        self.assertIn("疑似摄像头故障", camera_on["hint"])

    def test_camera_open_error_still_polls_snapshot(self):
        # 真机上 /api/camera/open 偶发 500/超时，但快照能出画面：不能判故障
        fake = FakeClient()
        fake.camera_open_ok = False
        _, device, _ = _run(fake)
        camera_on = [i for i in device["selftest"]["items"]
                     if i["id"] == "camera_on"][0]
        self.assertEqual(camera_on["status"], "pass")
        self.assertEqual(camera_on["error"], "")
        self.assertEqual(camera_on["hint"], "")
        self.assertFalse(camera_on["steps"][0]["ok"])
        self.assertTrue(camera_on["steps"][1]["ok"])

    def test_camera_open_error_with_no_frame_keeps_both_reasons(self):
        fake = FakeClient()
        fake.camera_open_ok = False
        fake.camera_frame = False
        _, device, _ = _run(fake)
        camera_on = [i for i in device["selftest"]["items"]
                     if i["id"] == "camera_on"][0]
        self.assertEqual(camera_on["status"], "fail")
        self.assertIn("打开摄像头失败", camera_on["error"])
        self.assertIn("快照过小", camera_on["error"])
        self.assertIn("疑似摄像头故障", camera_on["hint"])

    def test_no_tennis_skips_demo(self):
        fake = FakeClient()
        fake.tennis = False
        _, device, _ = _run(fake, mode="full")
        demo = [i for i in device["selftest"]["items"] if i["id"] == "demo_grab"][0]
        self.assertEqual(demo["status"], "skip")
        self.assertEqual(demo["error"], "未找到 tennis 模型")


class FullTierTest(unittest.TestCase):
    def test_motion_failure_skips_rest_but_keeps_other_groups(self):
        fake = FakeClient()
        fake.fail_control_call = 5   # 第 5 次动作：第三行（左转 30°）的第一步
        summary, device, _ = _run(fake, mode="full")
        items = device["selftest"]["items"]
        self.assertEqual(len(items), 12)
        self.assertEqual([i["status"] for i in items[:2]], ["pass", "pass"])
        self.assertEqual(items[2]["status"], "fail")
        motion = items[:8]
        failed = [i for i in motion if i["status"] == "fail"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["error"], "电机堵转")
        self.assertIn("疑似 ESP32 固件未更新", failed[0]["hint"])
        self.assertIn(("stop",), fake.calls)
        # 失败行之后的所有动作与抓球都是 skip
        failed_index = motion.index(failed[0])
        for item in motion[failed_index + 1:]:
            self.assertEqual(item["status"], "skip")
            self.assertEqual(item["error"], "前一项动作失败，已跳过")
        demo = items[10]
        self.assertEqual(demo["status"], "skip")
        self.assertEqual(demo["error"], "前一项动作失败，已跳过")
        # 摄像头/舵机继续执行
        self.assertEqual(items[8]["status"], "pass")
        self.assertEqual(items[9]["status"], "pass")
        self.assertEqual(items[11]["status"], "pass")
        self.assertEqual(summary["fail"], 1)

    def test_time_motion_failure_has_no_esp32_hint(self):
        fake = FakeClient()
        fake.fail_control_call = 3   # 第 2 行（前进 2s）的第一步，纯 time 参数
        _, device, _ = _run(fake, mode="full")
        failed = [i for i in device["selftest"]["items"][:8]
                  if i["status"] == "fail"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["hint"], "")


class PrecheckTest(unittest.TestCase):
    def test_motor_off_aborts_without_actions(self):
        fake = FakeClient()
        fake.motor = False
        summary, device, _ = _run(fake)
        record = device["selftest"]
        self.assertEqual(record["error"],
                         "预检失败：底盘未连接（motor.connected=false）")
        self.assertEqual(record["items"], [])
        action_calls = [c for c in fake.calls
                        if c[0] in ("control", "camera_open", "camera_close",
                                    "snapshot", "arm_read", "arm_preview",
                                    "demo_models", "demo_init")]
        self.assertEqual(action_calls, [])
        self.assertEqual(summary, {"pass": 0, "fail": 1, "unreachable": 0,
                                   "cancelled": 0, "total": 1})

    def test_unreachable_makes_no_http_calls(self):
        fake = FakeClient()
        fake.info = {}
        summary, device, _ = _run(fake)
        record = device["selftest"]
        self.assertEqual(record["error"], "不可达")
        self.assertEqual(record["items"], [])
        self.assertEqual(fake.calls, [("system_info",)])
        self.assertEqual(summary["unreachable"], 1)


class CancelAndRestoreTest(unittest.TestCase):
    def test_cancel_runs_cleanup(self):
        fake = FakeClient()
        state = {"cancelled": False}

        def on_item_done(device, item):
            state["cancelled"] = True

        summary, device, _ = _run(
            fake, cancel_check=lambda: state["cancelled"],
            on_item_done=on_item_done)
        record = device["selftest"]
        self.assertEqual(record["error"], "已取消")
        statuses = [i["status"] for i in record["items"]]
        self.assertEqual(statuses[0], "pass")
        self.assertEqual(statuses[1:], ["skip"] * 4)
        for call in ("stop", "camera_close", "demo_stop"):
            self.assertIn((call,), fake.calls)
        self.assertEqual(summary["cancelled"], 1)

    def test_restore_failure_still_writes_original(self):
        fake = FakeClient()
        original = fake._copy(fake.angles)
        fake.fail_preview_call = 4   # 逆序恢复的第一次
        _, device, _ = _run(fake)
        arm = [i for i in device["selftest"]["items"] if i["id"] == "arm_roundtrip"][0]
        self.assertEqual(arm["status"], "fail")
        self.assertEqual(arm["error"], "角度未恢复，请人工检查！")
        writes = [c for c in fake.calls if c[0] == "arm_write"]
        self.assertGreaterEqual(len(writes), 2)
        self.assertEqual(writes[-1][2], original)
