# car-connect 批量自动测试 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 car-connect 工具里对一批已配网小车一键下发自动测试（安全档/完整档），把每台车的逐项结果写进设备记录，并在卡片徽标、详情、批次汇总和 JSON/CSV 导出里呈现。

**Architecture:** 新增 `selftest_core.py`（纯逻辑，可单测）与 `selftest_service.py`（线程池并发 + 每车串行流程，不依赖 Flet）；复用 `car_api.py` 并补 ~10 个接口封装；`data_manager.py` 增加 `selftest` 字段与导出；`gui_flet.py` 接工具栏按钮、选项弹窗、徽标、详情区块和汇总弹窗。判定规则逐条对齐网页端 `AKA-00/frontend/src/selftest/{core,client,runner}.ts`，不改固件、不改网页端。

**Tech Stack:** Python 3（标准库 `unittest` / `ThreadPoolExecutor` / `requests`）、Flet 0.86、PyInstaller（`build_exe.py`）。

**设计依据：** `docs/superpowers/specs/2026-11-26-batch-selftest-design.md`（已评审通过）。

---

## 前置：工作区整理（必须先做）

所有命令都在工具根目录执行：

```bash
cd "E:/Project/工作空间/辰龙AI教育机器人/教学工具/car-connect-小车批量联网工具"
git status --short
```

该仓库当前可能还有与本次功能无关的未提交改动（IP 校正/复制、README、`build_out.txt`、`.claude/` 等）。**开始 Task 1 前，先由项目负责人确认这些改动的去留**：

- 属于历史工作的：单独提交或 `git stash`（不要夹进本计划的提交）。
- `.claude/`、`build_out.txt`、`__pycache__/` 等：不要提交。

之后每个任务的提交只 `git add` 本任务列出的文件，禁止 `git add -A`。

---

## 文件结构

| 文件 | 动作 | 职责 |
|------|------|------|
| `config.py` | 修改 | 新增 `SELFTEST_*` 常量（§3.7） |
| `selftest_core.py` | 新建 | 两档测试项定义、控制判定、快照校验、舵机摆动计划、汇总；不 import requests/config/gui |
| `selftest_service.py` | 新建 | `SelftestClient`、`select_targets`、`run_selftest`、每车串行流程与收尾；不 import flet |
| `car_api.py` | 修改 | `_request_json` + `control`/`get_motor_status`/`camera_*`/`demo_*`/`set_arm_angles` |
| `data_manager.py` | 修改 | 设备记录 `selftest` 字段、`update_selftest`、结果文案/时间、CSV 三列、JSON/CSV 导出 |
| `gui_flet.py` | 修改 | 工具栏按钮、选项弹窗、后台 worker、回调、卡片徽标、详情区块、汇总弹窗、导出 |
| `tests/test_selftest_core.py` | 新建 | core 纯逻辑单测 |
| `tests/test_selftest_service.py` | 新建 | 假客户端驱动的编排单测 |
| `tests/test_ip_fix.py` 或新建文件 | 修改/新建 | car_api 新封装与 data_manager 新字段的测试（本计划放在 `tests/test_selftest_service.py` 之外的新文件 `tests/test_selftest_api_data.py`） |
| `README.md` | 修改 | 使用说明、配置表、FAQ、文件说明 |

测试运行方式（与现有 176 个用例一致）：

```bash
python -m unittest discover -s tests -v
```

---

### Task 1: config 常量

**Files:**
- Modify: `config.py:134`（`PACKAGES_DIR` 之后、`resource_path` 之前）

- [ ] **Step 1: 加入常量**

在 `PACKAGES_DIR = os.path.join(BASE_DIR, "packages")` 之后插入：

```python
# ==================== 批量自动测试 ====================
# 车与车之间的默认并发数（选项面板可调 1-5）
SELFTEST_CONCURRENCY = 3
# 每台车开始前探测 /api/system/info 的超时（秒）
SELFTEST_PROBE_TIMEOUT = 3
# 单台车总时限（秒）：安全档 / 完整档
SELFTEST_CAR_DEADLINE_SAFE = 120
SELFTEST_CAR_DEADLINE_FULL = 900
# 行驶动作速度（%）——/api/control 的 speed
SELFTEST_SPEED = 30
# 快照判「有画面」的最小 JPEG 字节数
SELFTEST_SNAPSHOT_MIN_BYTES = 10240
# 测试截图保存目录（与 exe 同目录）
SELFTEST_SNAPSHOT_DIR = os.path.join(BASE_DIR, "selftest_snapshots")
# 自动抓网球轮询上限（秒）
SELFTEST_DEMO_TIMEOUT = 90
# 自动抓网球默认参数（与网页 Demo 页一致）
SELFTEST_DEMO_PARAMS = {"target_size": 300, "speed": 25, "turn_speed": 25}
```

- [ ] **Step 2: 验证可导入**

Run: `python -c "import config; print(config.SELFTEST_CONCURRENCY, config.SELFTEST_SNAPSHOT_DIR)"`

Expected: `3 E:\Project\工作空间\辰龙AI教育机器人\教学工具\car-connect-小车批量联网工具\selftest_snapshots`

- [ ] **Step 3: 提交**

```bash
git add config.py
git commit -m "feat(selftest): 新增批量自动测试配置常量"
```

---

### Task 2: selftest_core 纯逻辑（项目/判定/快照/抓球参数/汇总）

**Files:**
- Create: `selftest_core.py`
- Create: `tests/test_selftest_core.py`

- [ ] **Step 1: 先写失败测试**

`tests/test_selftest_core.py`：

```python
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
        self.assertEqual(ids, ["camera_on", "camera_off", "arm_roundtrip", "wifi_scan"])

    def test_full_items_and_order(self):
        items = selftest_core.build_items("full")
        ids = [item["id"] for item in items]
        self.assertEqual(len(items), 13)
        self.assertEqual(ids[0], "motion_move_cm")
        self.assertEqual(ids[7], "motion_grab_release")
        self.assertEqual(ids[8:], ["camera_on", "camera_off", "demo_grab",
                                   "arm_roundtrip", "wifi_scan"])

    def test_motion_rows_are_pairs_except_grab(self):
        for row in selftest_core.MOTION_ROWS[:-1]:
            self.assertEqual(len(row["steps"]), 2, row["id"])
        self.assertEqual([s["action"] for s in selftest_core.MOTION_ROWS[-1]["steps"]],
                         ["grab", "release"])

    def test_full_does_not_alias_safe_definitions(self):
        first = selftest_core.build_items("safe")
        first[0]["name"] = "changed"
        self.assertEqual(selftest_core.build_items("safe")[0]["name"], "摄像头取帧")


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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest discover -s tests -p "test_selftest_core.py" -v`

Expected: FAIL / ERROR `ModuleNotFoundError: No module named 'selftest_core'`

- [ ] **Step 3: 实现 `selftest_core.py`（本任务部分）**

```python
"""批量自动测试的纯逻辑：不 import requests / config / gui_flet，可直接单测。"""
import base64
import binascii
import json

MODE_SAFE = "safe"
MODE_FULL = "full"

ITEM_NAMES = {
    "motion_move_cm": "前进 / 后退 10cm",
    "motion_move_time": "前进 / 后退 2s",
    "motion_turn_30": "左转 / 右转 30°",
    "motion_turn_60": "左转 / 右转 60°",
    "motion_turn_90": "左转 / 右转 90°",
    "motion_turn_180": "左转 / 右转 180°",
    "motion_turn_time": "左转 / 右转 2s",
    "motion_grab_release": "抓取 → 放下",
    "camera_on": "摄像头取帧",
    "camera_off": "摄像头关闭",
    "demo_grab": "自动抓网球",
    "arm_roundtrip": "舵机往返",
    "wifi_scan": "WiFi 扫描",
}

GROUPS = {
    "motion_move_cm": "motion",
    "motion_move_time": "motion",
    "motion_turn_30": "motion",
    "motion_turn_60": "motion",
    "motion_turn_90": "motion",
    "motion_turn_180": "motion",
    "motion_turn_time": "motion",
    "motion_grab_release": "motion",
    "camera_on": "camera",
    "camera_off": "camera",
    "demo_grab": "demo",
    "arm_roundtrip": "arm",
    "wifi_scan": "wifi",
}

# 8 行动作（7 组成对 + 抓取/放下），超时与网页端 core.ts 一致
MOTION_ROWS = [
    {"id": "motion_move_cm", "steps": [
        {"name": "前进 10cm", "action": "up", "params": {"distance": 10}, "timeout": 35},
        {"name": "后退 10cm", "action": "down", "params": {"distance": 10}, "timeout": 35},
    ]},
    {"id": "motion_move_time", "steps": [
        {"name": "前进 2s", "action": "up", "params": {"time": 2000}, "timeout": 7},
        {"name": "后退 2s", "action": "down", "params": {"time": 2000}, "timeout": 7},
    ]},
    {"id": "motion_turn_30", "steps": [
        {"name": "左转 30°", "action": "left", "params": {"angle": 30}, "timeout": 35},
        {"name": "右转 30°", "action": "right", "params": {"angle": 30}, "timeout": 35},
    ]},
    {"id": "motion_turn_60", "steps": [
        {"name": "左转 60°", "action": "left", "params": {"angle": 60}, "timeout": 35},
        {"name": "右转 60°", "action": "right", "params": {"angle": 60}, "timeout": 35},
    ]},
    {"id": "motion_turn_90", "steps": [
        {"name": "左转 90°", "action": "left", "params": {"angle": 90}, "timeout": 35},
        {"name": "右转 90°", "action": "right", "params": {"angle": 90}, "timeout": 35},
    ]},
    {"id": "motion_turn_180", "steps": [
        {"name": "左转 180°", "action": "left", "params": {"angle": 180}, "timeout": 35},
        {"name": "右转 180°", "action": "right", "params": {"angle": 180}, "timeout": 35},
    ]},
    {"id": "motion_turn_time", "steps": [
        {"name": "左转 2s", "action": "left", "params": {"time": 2000}, "timeout": 7},
        {"name": "右转 2s", "action": "right", "params": {"time": 2000}, "timeout": 7},
    ]},
    {"id": "motion_grab_release", "steps": [
        {"name": "抓取", "action": "grab", "params": {}, "timeout": 10},
        {"name": "放下", "action": "release", "params": {}, "timeout": 5},
    ]},
]

_SAFE_IDS = ["camera_on", "camera_off", "arm_roundtrip", "wifi_scan"]
_FULL_IDS = [row["id"] for row in MOTION_ROWS] + [
    "camera_on", "camera_off", "demo_grab", "arm_roundtrip", "wifi_scan"]


def build_items(mode):
    """按档位返回测试项定义（新 dict，调用方可随便改）。"""
    ids = _FULL_IDS if mode == MODE_FULL else _SAFE_IDS
    return [{"id": i, "name": ITEM_NAMES[i], "group": GROUPS[i]} for i in ids]


def classify_control(status, body):
    """判定 /api/control：HTTP 2xx 且 completed===true 才算通过。"""
    data = body if isinstance(body, dict) else {}
    completed = data.get("completed") is True
    if 200 <= status < 300 and completed:
        return {"ok": True, "completed": True, "error": ""}
    message = data.get("error")
    error = (message.strip() if isinstance(message, str) and message.strip()
             else f"HTTP {status}")
    return {"ok": False, "completed": completed, "error": error}


def decode_snapshot(body):
    """把 /api/camera/snapshot 的 base64 image 解成 bytes；非法返回 b''。"""
    image = body.get("image") if isinstance(body, dict) else None
    if not isinstance(image, str) or not image:
        return b""
    try:
        return base64.b64decode(image)
    except (binascii.Error, ValueError):
        return b""


def snapshot_ok(body, min_bytes):
    return len(decode_snapshot(body)) >= int(min_bytes)


# 与网页 Demo 页 DEFAULT_PARAMS 一致；limits 是固件脚本能接受的范围
DEMO_DEFAULTS = {"target_size": 300, "speed": 25, "turn_speed": 25}
DEMO_LIMITS = {
    "target_size": (50, 1000),
    "speed": (5, 70),
    "turn_speed": (5, 60),
}


def normalize_demo_params(values, defaults=None, limits=None):
    """把抓球参数收敛到合法区间；非数字回落到默认值。"""
    values = values or {}
    defaults = defaults or DEMO_DEFAULTS
    limits = limits or DEMO_LIMITS
    result = {}
    for key, (low, high) in limits.items():
        raw = values.get(key)
        base = defaults.get(key, DEMO_DEFAULTS[key])
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = int(round(raw))
        else:
            value = base
        result[key] = min(high, max(low, value))
    return result


def has_tennis(models):
    """模型清单里是否有 tennis（兼容字符串与 {name} 两种返回）。"""
    for model in models or []:
        if isinstance(model, str) and model == "tennis":
            return True
        if isinstance(model, dict) and model.get("name") == "tennis":
            return True
    return False


def summarize_items(items):
    """单车汇总：ok = 无失败且至少一项通过。"""
    summary = {"pass": 0, "fail": 0, "skip": 0, "total": len(items), "ok": False}
    for item in items:
        status = item.get("status")
        if status in ("pass", "fail", "skip"):
            summary[status] += 1
        else:
            summary["skip"] += 1
    summary["ok"] = summary["fail"] == 0 and summary["pass"] > 0
    return summary


def batch_summary(records):
    """批次汇总：单车 ok 记通过；不可达/取消单列；其余记失败。"""
    summary = {"pass": 0, "fail": 0, "unreachable": 0,
               "cancelled": 0, "total": len(records)}
    for record in records:
        error = (record.get("error") or "").strip()
        if error == "不可达":
            summary["unreachable"] += 1
        elif error == "已取消":
            summary["cancelled"] += 1
        elif (record.get("summary") or {}).get("ok"):
            summary["pass"] += 1
        else:
            summary["fail"] += 1
    return summary
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest discover -s tests -p "test_selftest_core.py" -v`

Expected: `OK`（本任务 17 个用例）

- [ ] **Step 5: 提交**

```bash
git add selftest_core.py tests/test_selftest_core.py
git commit -m "feat(selftest): core 项目定义/控制判定/快照/汇总"
```

---

### Task 3: selftest_core 舵机摆动计划与角度比对

**Files:**
- Modify: `selftest_core.py`（追加到底部）
- Modify: `tests/test_selftest_core.py`（追加测试类）

- [ ] **Step 1: 先写失败测试**

在 `tests/test_selftest_core.py` 末尾追加：

```python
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest discover -s tests -p "test_selftest_core.py" -k ArmSweepTest -v`

Expected: ERROR `AttributeError: module 'selftest_core' has no attribute 'plan_arm_sweep'`

- [ ] **Step 3: 实现（追加到 `selftest_core.py` 底部）**

```python
# 每种驱动的两个手臂舵机 + 摆动步幅（幅度要大到人眼能明显看出动作）
ARM_SWEEP = {
    "zp10s": {"servos": ["servo0", "servo1"], "step": 40, "min": 0, "max": 270},
    "sts3215": {"servos": ["servo1", "servo2"], "step": 400, "min": 0, "max": 4095},
}


def canonical_json(value):
    """键序无关的 JSON 文本（用于角度配置比较）。"""
    if isinstance(value, list):
        return "[" + ",".join(canonical_json(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(
            f"{json.dumps(key)}:{canonical_json(value[key])}"
            for key in sorted(value)) + "}"
    return json.dumps(value, ensure_ascii=False)


def same_angles(a, b):
    return canonical_json(a) == canonical_json(b)


def _number_at(node, *path):
    cursor = node
    for key in path:
        if not isinstance(cursor, dict):
            return None
        cursor = cursor.get(key)
    if isinstance(cursor, (int, float)) and not isinstance(cursor, bool):
        return cursor
    return None


def _swing_to(from_value, step, low, high):
    """向量程中心方向摆一步；顶到限位时反向。"""
    center = (low + high) / 2
    preferred = from_value - step if from_value > center else from_value + step
    clamped = min(high, max(low, preferred))
    if clamped != from_value:
        return int(clamped)
    reverse = from_value + step if from_value > center else from_value - step
    return int(min(high, max(low, reverse)))


def plan_arm_sweep(driver, angles):
    """
    舵机故障排查计划：底座旋转 / 腕部各摆一次 + 夹爪张开→闭合。

    只做角度预览（preview），不改写配置；恢复由调用方逆序 preview + 写回原始值。
    """
    conf = ARM_SWEEP.get(driver) or ARM_SWEEP["zp10s"]
    original = json.loads(json.dumps(angles))
    moves = []

    for index, servo in enumerate(conf["servos"]):
        value = _number_at(angles, "grab_position", servo)
        if value is None:
            continue
        moves.append({
            "key": f"grab_position.{servo}",
            "label": "底座旋转" if index == 0 else "腕部",
            "from": int(value),
            "to": _swing_to(float(value), conf["step"], conf["min"], conf["max"]),
        })

    open_value = _number_at(angles, "gripper_open")
    close_value = _number_at(angles, "gripper_close")
    if open_value is not None and close_value is not None and open_value != close_value:
        moves.append({"key": "gripper_open", "label": "夹爪",
                      "from": int(open_value), "to": int(close_value)})

    if not moves:
        raise ValueError("角度配置里没有可调整的舵机参数")
    return {"driver": driver, "original": original, "moves": moves}
```

- [ ] **Step 4: 跑全部 core 测试确认通过**

Run: `python -m unittest discover -s tests -p "test_selftest_core.py" -v`

Expected: `OK`（25 个用例）

- [ ] **Step 5: 提交**

```bash
git add selftest_core.py tests/test_selftest_core.py
git commit -m "feat(selftest): 舵机摆动计划与角度比对"
```

---

### Task 4: car_api 接口封装

**Files:**
- Modify: `car_api.py`（辅助函数区 + 文件末尾）
- Create: `tests/test_selftest_api_data.py`

- [ ] **Step 1: 先写失败测试**

`tests/test_selftest_api_data.py`：

```python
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
        record = {"items": [{"name": "摄像头取帧", "status": "fail"},
                            {"name": "WiFi 扫描", "status": "pass"}]}
        self.assertEqual(data_manager.selftest_failed_names(record), "摄像头取帧")

    def test_exports_json_and_csv(self):
        device = {
            "ap_name": "car1", "lan_ip": "172.16.203.9", "mac": "aa:bb",
            "car_version": "0.8.0",
            "selftest": {
                "ts": 1795602070, "mode": "safe", "version": "0.8.0", "error": "",
                "items": [{"name": "摄像头取帧", "status": "fail"}],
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
        self.assertEqual(rows[0], ["名称", "IP", "MAC", "版本", "测试时间", "档位",
                                   "结论", "通过数", "失败数", "失败项"])
        self.assertEqual(rows[1][0], "car1")
        self.assertEqual(rows[1][6], "失败 1/1")
        self.assertEqual(rows[1][9], "摄像头取帧")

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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest discover -s tests -p "test_selftest_api_data.py" -v`

Expected: ERROR `AttributeError: module 'car_api' has no attribute 'control'`

- [ ] **Step 3: 在 `car_api.py` 的 `_error_text` 之后追加通用请求函数**

```python
def _request_json(method, robot_ip, endpoint, timeout, params=None, body=None):
    """
    通用 JSON 请求，供批量自动测试的多个接口复用。

    Returns:
        (status, data, error)：连接/超时 status=0；404 的 error 统一成升级提示。
    """
    url = f"{_base_url(robot_ip)}{endpoint}"
    try:
        if method == "GET":
            response = requests.get(url, params=params, timeout=timeout)
        else:
            response = requests.post(url, params=params, json=body, timeout=timeout)
    except requests.exceptions.Timeout:
        return 0, {}, f"超时（{timeout}s）"
    except requests.exceptions.ConnectionError:
        return 0, {}, "无法连接（未开机或不在同一网络）"
    except requests.exceptions.RequestException as e:
        return 0, {}, str(e)

    data = _json_or_empty(response)
    if 200 <= response.status_code < 300:
        return response.status_code, data, ""
    if response.status_code == 404:
        return 404, data, "固件不支持该接口（需升级）"
    return response.status_code, data, _error_text(response)
```

- [ ] **Step 4: 在 `car_api.py` 文件末尾追加接口封装**

```python
# ==================== 批量自动测试接口 ====================

def control(robot_ip, action, speed=None, distance=None, angle=None,
            time_ms=None, timeout=35):
    """GET /api/control?action=...（distance/angle 优先于 time，与固件一致）。"""
    params = {"action": action}
    if speed is not None:
        params["speed"] = int(speed)
    if distance is not None:
        params["distance"] = distance
    elif angle is not None:
        params["angle"] = angle
    elif time_ms is not None and time_ms > 0:
        params["time"] = int(time_ms)
    return _request_json("GET", robot_ip, "/api/control", timeout, params=params)


def get_motor_status(robot_ip=None, timeout=5):
    """GET /api/motor/status；失败返回 {}。"""
    status, data, _ = _request_json("GET", robot_ip, "/api/motor/status", timeout)
    return data if status == 200 else {}


def camera_open(robot_ip=None, timeout=8):
    return _request_json("POST", robot_ip, "/api/camera/open", timeout, body={})


def camera_close(robot_ip=None, timeout=8):
    return _request_json("POST", robot_ip, "/api/camera/close", timeout, body={})


def get_camera_status(robot_ip=None, timeout=5):
    return _request_json("GET", robot_ip, "/api/camera/status", timeout)


def get_camera_snapshot(robot_ip=None, timeout=10):
    return _request_json("GET", robot_ip, "/api/camera/snapshot", timeout)


def demo_init(robot_ip, params, timeout=15):
    return _request_json("POST", robot_ip, "/api/demo/init", timeout, body=params)


def get_demo_status(robot_ip=None, timeout=5):
    return _request_json("GET", robot_ip, "/api/demo/status", timeout)


def demo_stop(robot_ip=None, timeout=8):
    return _request_json("POST", robot_ip, "/api/demo/stop", timeout, body={})


def get_demo_list(robot_ip=None, timeout=8):
    return _request_json("GET", robot_ip, "/api/demo/list", timeout)


def set_arm_angles(robot_ip, driver, angles, timeout=8):
    """POST /api/arm/angles 写回完整角度配置。Returns: (ok, error)。"""
    status, _, error = _request_json(
        "POST", robot_ip, "/api/arm/angles", timeout,
        body={"driver": driver, "angles": angles})
    return 200 <= status < 300, error
```

- [ ] **Step 5: 在 `data_manager.py` 实现字段与导出**

在 `create_default_device` 的 `"ip_fix_note": ""` 之后、`"last_log"` 之前插入：

```python
        "selftest": None,
```

在文件顶部 `import threading` 之后补 `import time`（若已导入则跳过）。

在 `update_ota_result` 之后追加：

```python
def update_selftest(device, record, at=None):
    """记录最近一次批量自动测试结果（覆盖旧记录，不影响其它状态）。"""
    stored = dict(record or {})
    if not stored.get("ts"):
        stored["ts"] = at or int(time.time())
    device["selftest"] = stored


def format_selftest_ts(record):
    """把记录里的 epoch 秒格式化成可读时间；缺失/非法返回空串。"""
    ts = (record or {}).get("ts")
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def selftest_result_text(record):
    """一条结论文案：通过 4/4 / 失败 2/13 / 不可达 / 已取消 / 未测。"""
    if not record:
        return "未测"
    error = (record.get("error") or "").strip()
    summary = record.get("summary") or {}
    if error:
        return error
    if summary.get("ok"):
        return f"通过 {summary.get('pass', 0)}/{summary.get('total', 0)}"
    return f"失败 {summary.get('fail', 0)}/{summary.get('total', 0)}"


def selftest_failed_names(record):
    """失败项名称，用中文分号连接。"""
    if not record:
        return ""
    return "；".join(
        item.get("name") or item.get("id") or ""
        for item in record.get("items") or []
        if item.get("status") == "fail")


def export_selftest_json(devices, filepath):
    """导出每台车的最近一次自动测试（含完整 items/steps）。"""
    rows = []
    for device in devices or []:
        record = device.get("selftest")
        if not record:
            continue
        rows.append({
            "name": device.get("ap_name", ""),
            "ip": device.get("lan_ip", ""),
            "mac": device.get("mac", ""),
            "version": device.get("car_version", ""),
            "selftest": record,
        })
    with open(filepath, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=2)


def export_selftest_csv(devices, filepath):
    """导出自动测试汇总 CSV（每车一行）。"""
    with open(filepath, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["名称", "IP", "MAC", "版本", "测试时间", "档位",
                         "结论", "通过数", "失败数", "失败项"])
        for device in devices or []:
            record = device.get("selftest")
            if not record:
                continue
            summary = record.get("summary") or {}
            writer.writerow([
                device.get("ap_name", ""),
                device.get("lan_ip", ""),
                device.get("mac", ""),
                record.get("version") or device.get("car_version", ""),
                format_selftest_ts(record),
                record.get("mode", ""),
                selftest_result_text(record),
                summary.get("pass", 0),
                summary.get("fail", 0),
                selftest_failed_names(record),
            ])
```

修改 `export_csv`：`fieldnames` 末尾追加三列，并改为逐行补值：

```python
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["ap_name", "status", "lan_ip", "mac", "lan_mac",
                        "configured_ssid", "ignored", "fail_count",
                        "reachable", "reachable_note",
                        "checked_at", "car_version", "car_version_at",
                        "ota_status", "ota_version", "ota_note",
                        "ota_at", "ip_fix_at", "ip_fix_note", "last_log",
                        "selftest_at", "selftest_result", "selftest_failed"],
            extrasaction="ignore",
        )
        writer.writeheader()
        for d in devices:
            row = dict(d)
            record = d.get("selftest") or {}
            row["selftest_at"] = format_selftest_ts(record) if record else ""
            row["selftest_result"] = selftest_result_text(record) if record else ""
            row["selftest_failed"] = selftest_failed_names(record) if record else ""
            writer.writerow(row)
```

- [ ] **Step 6: 跑测试确认通过**

Run: `python -m unittest discover -s tests -p "test_selftest_api_data.py" -v`

Expected: `OK`（11 个用例）

- [ ] **Step 7: 提交**

```bash
git add car_api.py data_manager.py tests/test_selftest_api_data.py
git commit -m "feat(selftest): car_api 接口封装与 data_manager 结果字段/导出"
```

---

### Task 5: selftest_service 编排（假客户端单测）

**Files:**
- Create: `selftest_service.py`
- Create: `tests/test_selftest_service.py`

- [ ] **Step 1: 先写失败测试**

`tests/test_selftest_service.py`：

```python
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
        self.angles = {
            "grab_position": {"servo0": 100, "servo1": 200},
            "gripper_open": 30,
            "gripper_close": 90,
        }
        self.fail_preview_call = None
        self._preview_calls = 0
        self.arm_write_ok = True
        self.camera_frame = True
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
        self._control_calls += 1
        if self.fail_control_call == self._control_calls:
            return {"ok": False, "completed": False, "error": "电机堵转"}
        return {"ok": True, "completed": True, "error": ""}

    def stop(self):
        self.calls.append(("stop",))

    def camera_open(self):
        self.calls.append(("camera_open",))
        return {"ok": True, "camera_on": True, "error": ""}

    def camera_close(self):
        self.calls.append(("camera_close",))
        return {"ok": True, "camera_on": False, "error": ""}

    def camera_status(self):
        self.calls.append(("camera_status",))
        return {"ok": True, "camera_on": False, "error": ""}

    def snapshot(self):
        self.calls.append(("snapshot",))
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

    def wifi_scan(self):
        self.calls.append(("wifi_scan",))
        return {"ok": True,
                "list": [{"ssid": "Class"}, {"ssid": ""}],
                "connected": "Class", "error": ""}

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
        self.assertEqual([item["status"] for item in record["items"]],
                         ["pass", "pass", "pass", "pass"])
        self.assertTrue(record["summary"]["ok"])
        self.assertEqual(record["version"], "0.8.0")
        self.assertEqual(len(done_items), 4)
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

    def test_small_frame_fails_camera_on(self):
        fake = FakeClient()
        fake.camera_frame = False
        summary, device, _ = _run(fake)
        camera_on = device["selftest"]["items"][0]
        self.assertEqual(camera_on["status"], "fail")
        self.assertIn("快照过小", camera_on["steps"][-1]["error"])
        self.assertEqual(summary["fail"], 1)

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
        self.assertEqual(len(items), 13)
        self.assertEqual([i["status"] for i in items[:2]], ["pass", "pass"])
        self.assertEqual(items[2]["status"], "fail")
        motion = items[:8]
        failed = [i for i in motion if i["status"] == "fail"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["error"], "电机堵转")
        self.assertIn(("stop",), fake.calls)
        # 失败行之后的所有动作与抓球都是 skip
        failed_index = motion.index(failed[0])
        for item in motion[failed_index + 1:]:
            self.assertEqual(item["status"], "skip")
            self.assertEqual(item["error"], "前一项动作失败，已跳过")
        demo = items[10]
        self.assertEqual(demo["status"], "skip")
        self.assertEqual(demo["error"], "前一项动作失败，已跳过")
        # 摄像头/舵机/WiFi 继续执行
        self.assertEqual(items[8]["status"], "pass")
        self.assertEqual(items[9]["status"], "pass")
        self.assertEqual(items[11]["status"], "pass")
        self.assertEqual(items[12]["status"], "pass")
        self.assertEqual(summary["fail"], 1)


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
                                    "wifi_scan", "demo_models", "demo_init")]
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
        self.assertEqual(fake.calls, [("system_info",), ("system_info",)])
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
        self.assertEqual(statuses[1:], ["skip", "skip", "skip"])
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
```

注意：`test_motion_failure_skips_rest_but_keeps_other_groups` 让第 5 次 `/api/control`（第三行 `motion_turn_30` 的“左转 30°”第一步）失败；前两行各调用 2 次且都成功，所以 items[0]、items[1] 是 pass，items[2] 是 fail，其余 motion 行与 `demo_grab` 为 skip。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest discover -s tests -p "test_selftest_service.py" -v`

Expected: ERROR `ModuleNotFoundError: No module named 'selftest_service'`

- [ ] **Step 3: 实现 `selftest_service.py`**

```python
"""
批量自动测试编排 — 线程池并发 + 每车串行流程。

判定逻辑与网页 /self-test（AKA-00/frontend/src/selftest）一致；不 import flet。
"""
import copy
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import car_api
import config
import data_manager
import selftest_core

MOTION_BY_ID = {row["id"]: row for row in selftest_core.MOTION_ROWS}


class SelftestClient:
    """一台车的 HTTP 封装。测试可注入同接口的假对象：factory(ip, log)。"""

    def __init__(self, ip, log=None):
        self.ip = ip
        self.log = log or (lambda message: None)

    # ---- 预检 ----
    def system_info(self, timeout=None):
        return car_api.get_system_info(
            self.ip, timeout=timeout or config.SELFTEST_PROBE_TIMEOUT)

    def motor_connected(self, timeout=5):
        data = car_api.get_motor_status(self.ip, timeout=timeout)
        motor = data.get("motor") if isinstance(data, dict) else None
        return bool(isinstance(motor, dict) and motor.get("connected") is True)

    def version(self):
        data = car_api.get_ota_version(
            self.ip, timeout=config.SELFTEST_PROBE_TIMEOUT)
        return str((data or {}).get("version") or "")

    # ---- 行驶 ----
    def control(self, action, params=None, timeout=35):
        params = params or {}
        status, data, error = car_api.control(
            self.ip, action, speed=params.get("speed"),
            distance=params.get("distance"), angle=params.get("angle"),
            time_ms=params.get("time"), timeout=timeout)
        verdict = selftest_core.classify_control(status, data)
        if status == 0 or status == 404:
            verdict["ok"] = False
            verdict["error"] = error
        return verdict

    def stop(self):
        car_api.control(self.ip, "stop", timeout=5)

    # ---- 摄像头 ----
    def camera_open(self):
        status, data, error = car_api.camera_open(self.ip)
        return {"ok": 200 <= status < 300,
                "camera_on": bool(data.get("camera_on")), "error": error}

    def camera_close(self):
        status, data, error = car_api.camera_close(self.ip)
        return {"ok": 200 <= status < 300,
                "camera_on": bool(data.get("camera_on")), "error": error}

    def camera_status(self):
        status, data, error = car_api.get_camera_status(self.ip)
        return {"ok": 200 <= status < 300,
                "camera_on": bool(data.get("camera_on")), "error": error}

    def snapshot(self):
        status, data, error = car_api.get_camera_snapshot(self.ip)
        return {"ok": 200 <= status < 300,
                "data": data if isinstance(data, dict) else {}, "error": error}

    # ---- Demo ----
    def demo_models(self):
        status, data, error = car_api.get_demo_list(self.ip)
        models = data.get("models") if isinstance(data, dict) else []
        return {"ok": 200 <= status < 300,
                "models": models if isinstance(models, list) else [],
                "error": error}

    def demo_init(self, params):
        payload = dict(params)
        payload.update({"action": "grab", "model": "tennis",
                        "mode": "once", "wait": False})
        status, _, error = car_api.demo_init(self.ip, payload)
        return {"ok": 200 <= status < 300, "error": error}

    def demo_status(self):
        status, data, error = car_api.get_demo_status(self.ip)
        data = data if isinstance(data, dict) else {}
        return {"ok": 200 <= status < 300,
                "state": str(data.get("state") or ""),
                "message": str(data.get("message") or ""), "error": error}

    def demo_stop(self):
        car_api.demo_stop(self.ip)

    # ---- WiFi ----
    def wifi_scan(self):
        try:
            data = car_api.scan_wifi_from_car(self.ip, log_callback=self.log)
        except Exception as ex:
            return {"ok": False, "list": [], "connected": "", "error": str(ex)}
        return {"ok": True, "list": data.get("list") or [],
                "connected": data.get("connected") or "", "error": ""}

    # ---- 舵机 ----
    def arm_read(self):
        data = car_api.get_arm_angles(self.ip, timeout=5)
        angles = data.get("angles") if isinstance(data, dict) else None
        if not isinstance(angles, dict):
            return {"ok": False, "driver": "", "angles": {}}
        return {"ok": True, "driver": data.get("driver") or "", "angles": angles}

    def arm_preview(self, driver, key, value, angles):
        return car_api.preview_arm_angle(
            self.ip, angles, key, value, driver=driver or None)

    def arm_write(self, driver, angles):
        return car_api.set_arm_angles(self.ip, driver, angles)

    def sleep(self, seconds):
        time.sleep(seconds)


def select_targets(devices):
    """可测试设备：有有效内网 IP 且未被忽略（与批量 OTA 同口径）。"""
    result = []
    for device in devices or []:
        if device.get("ignored"):
            continue
        ip = (device.get("lan_ip") or "").strip()
        if not car_api.is_lan_ip(ip):
            continue
        result.append(device)
    return result


def run_selftest(devices, mode=selftest_core.MODE_SAFE, concurrency=None,
                 on_device_start=None, on_item_done=None, on_device_done=None,
                 on_log=None, on_progress=None, on_complete=None,
                 cancel_check=None, client_factory=None):
    """
    对一批小车并发执行自动测试（车之间并行，车内严格串行）。

    Returns:
        dict: {"pass": int, "fail": int, "unreachable": int,
               "cancelled": int, "total": int}
    """
    targets = select_targets(devices)
    if concurrency is None:
        concurrency = config.SELFTEST_CONCURRENCY
    concurrency = max(1, min(5, int(concurrency)))
    factory = client_factory or SelftestClient
    total = len(targets)

    def log(message):
        # GUI 的日志回调会自己落盘（_log → write_log），这里避免重复写两份
        if on_log:
            on_log(message)
        else:
            data_manager.write_log(message)

    records = []
    done_count = 0

    if total == 0:
        summary = {"pass": 0, "fail": 0, "unreachable": 0,
                   "cancelled": 0, "total": 0}
        if on_complete:
            on_complete(summary)
        return summary

    def work(device):
        if cancel_check and cancel_check():
            # 已排队的车在取消后不再开始（不发探测、不发任何动作）
            record = _empty_record(device, mode, "已取消")
            data_manager.update_selftest(device, record)
            if on_device_done:
                on_device_done(device, record)
            return record
        ip = (device.get("lan_ip") or "").strip()
        client = factory(ip, log)
        if on_device_start:
            on_device_start(device, mode)
        record = _run_car(device, mode, client, log, on_item_done, cancel_check)
        data_manager.update_selftest(device, record)
        if on_device_done:
            on_device_done(device, record)
        return record

    executor = ThreadPoolExecutor(max_workers=concurrency)
    futures = {}
    try:
        for device in targets:
            if cancel_check and cancel_check():
                break
            futures[executor.submit(work, device)] = device
        for future in as_completed(futures):
            device = futures[future]
            try:
                record = future.result()
            except Exception as ex:
                log(f"[测试] {device.get('ap_name')} 执行异常: {ex}")
                record = _empty_record(device, mode, f"内部错误：{ex}")
                data_manager.update_selftest(device, record)
                if on_device_done:
                    on_device_done(device, record)
            records.append(record)
            done_count += 1
            if on_progress:
                on_progress(done_count, total)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    summary = selftest_core.batch_summary(records)
    summary["total"] = total
    if on_complete:
        on_complete(summary)
    return summary


def _empty_record(device, mode, error):
    return {
        "ts": int(time.time()),
        "mode": mode,
        "ip": (device.get("lan_ip") or "").strip(),
        "mac": (device.get("mac") or "").strip(),
        "version": (device.get("car_version") or "").strip(),
        "error": error,
        "items": [],
        "summary": {"pass": 0, "fail": 0, "skip": 0, "total": 0, "ok": False},
    }


def _run_car(device, mode, client, log, on_item_done, cancel_check):
    name = device.get("ap_name") or device.get("lan_ip") or "?"
    started_at = time.time()
    deadline = started_at + (
        config.SELFTEST_CAR_DEADLINE_FULL if mode == selftest_core.MODE_FULL
        else config.SELFTEST_CAR_DEADLINE_SAFE)
    record = _empty_record(device, mode, "")

    def cancelled():
        return bool(cancel_check and cancel_check())

    def timed_out():
        return time.time() > deadline

    def emit(item):
        if on_item_done:
            on_item_done(device, copy.deepcopy(item))

    log(f"[测试] {name}（{record['ip']}）开始，档位 "
        f"{'完整' if mode == selftest_core.MODE_FULL else '安全'}")

    info = _probe(client)
    if not info:
        record["error"] = "不可达"
        record["ts"] = int(time.time())
        log(f"[测试] {name} 不可达")
        return record
    record["mac"] = (info.get("mac") or record["mac"]).strip()
    record["ip"] = (info.get("ip") or record["ip"]).strip() or record["ip"]

    version = client.version()
    if version:
        record["version"] = version

    if not _motor_ok(client):
        record["error"] = "预检失败：底盘未连接（motor.connected=false）"
        record["ts"] = int(time.time())
        log(f"[测试] {name} 预检失败：底盘未连接")
        return record

    items = [_new_item(definition)
             for definition in selftest_core.build_items(mode)]
    record["items"] = items
    by_id = {item["id"]: item for item in items}

    arm_snapshot = None
    motion_blocked = False
    stop_reason = ""

    def skip_pending(reason):
        for item in items:
            if item["status"] == "pending":
                _set_skip(item, reason)
                emit(item)

    try:
        for definition in selftest_core.build_items(mode):
            item = by_id[definition["id"]]
            if cancelled():
                stop_reason = "已取消"
                skip_pending("已取消")
                break
            if timed_out():
                stop_reason = "已超时"
                skip_pending("已超时")
                break

            if definition["group"] == "motion":
                if motion_blocked:
                    _set_skip(item, "前一项动作失败，已跳过")
                else:
                    item["status"] = "running"
                    _run_motion_row(client, item, MOTION_BY_ID[definition["id"]])
                    if item["status"] == "fail":
                        motion_blocked = True
                emit(item)
                continue

            if definition["id"] == "demo_grab" and motion_blocked:
                _set_skip(item, "前一项动作失败，已跳过")
                emit(item)
                continue

            item["status"] = "running"
            if definition["id"] == "camera_on":
                _run_camera_on(client, item, record["mac"])
            elif definition["id"] == "camera_off":
                _run_camera_off(client, item)
            elif definition["id"] == "demo_grab":
                _run_demo(client, item, cancelled)
            elif definition["id"] == "arm_roundtrip":
                arm_snapshot = _run_arm(client, item)
            elif definition["id"] == "wifi_scan":
                _run_wifi(client, item)
            emit(item)
    finally:
        try:
            client.stop()
        except Exception:
            pass
        try:
            client.camera_close()
        except Exception:
            pass
        try:
            client.demo_stop()
        except Exception:
            pass
        if arm_snapshot:
            try:
                client.arm_write(arm_snapshot["driver"], arm_snapshot["angles"])
            except Exception:
                pass

    record["error"] = stop_reason
    record["ts"] = int(time.time())
    record["summary"] = selftest_core.summarize_items(items)
    summary = record["summary"]
    log(f"[测试] {name} 完成：通过 {summary['pass']}/{summary['total']}，"
        f"失败 {summary['fail']}，跳过 {summary['skip']}"
        + (f"（{stop_reason}）" if stop_reason else ""))
    return record


def _elapsed_ms(started):
    return int((time.time() - started) * 1000)


def _step(name, ok, elapsed_ms=0, detail="", error=""):
    return {"name": name, "ok": bool(ok), "elapsedMs": int(elapsed_ms),
            "detail": detail or "", "error": error or ""}


def _new_item(definition):
    return {"id": definition["id"], "name": definition["name"],
            "group": definition["group"], "status": "pending",
            "steps": [], "elapsedMs": 0, "error": ""}


def _set_skip(item, reason):
    item["status"] = "skip"
    item["error"] = reason


def _probe(client):
    info = client.system_info()
    if info:
        return info
    client.sleep(1)
    return client.system_info()


def _motor_ok(client):
    if client.motor_connected():
        return True
    client.sleep(1)
    return client.motor_connected()


def _run_motion_row(client, item, row):
    started = time.time()
    ok_all = True
    error = ""
    for step in row["steps"]:
        params = dict(step.get("params") or {})
        params["speed"] = config.SELFTEST_SPEED
        step_started = time.time()
        result = client.control(step["action"], params,
                                timeout=step.get("timeout", 35))
        item["steps"].append(_step(step["name"], result["ok"],
                                   _elapsed_ms(step_started),
                                   error=result.get("error", "")))
        item["elapsedMs"] = _elapsed_ms(started)
        if not result["ok"]:
            ok_all = False
            error = result.get("error") or f"{step['name']} 失败"
            client.stop()
            break
    item["status"] = "pass" if ok_all else "fail"
    item["error"] = "" if ok_all else error
    item["elapsedMs"] = _elapsed_ms(started)


def _run_camera_on(client, item, mac):
    started = time.time()
    open_result = client.camera_open()
    item["steps"].append(_step("打开摄像头", open_result["ok"], 0,
                               error=open_result.get("error", "")))
    frame_ok = False
    frame_error = ""
    if open_result["ok"]:
        snap = client.snapshot()
        raw = selftest_core.decode_snapshot(snap["data"])
        body = snap["data"]
        frame_ok = (snap["ok"]
                    and len(raw) >= config.SELFTEST_SNAPSHOT_MIN_BYTES)
        detail = (f"{body.get('width', '?')}x{body.get('height', '?')}，"
                  f"{len(raw)} 字节")
        if frame_ok:
            path = save_snapshot(mac, raw, started)
            if path:
                detail += f"，已保存 {os.path.basename(path)}"
        else:
            frame_error = snap.get("error") or "快照过小，可能没有画面"
        item["steps"].append(_step("抓取一帧快照", frame_ok, 0,
                                   detail=detail, error=frame_error))
    ok = open_result["ok"] and frame_ok
    item["status"] = "pass" if ok else "fail"
    item["error"] = "" if ok else (
        open_result.get("error") or frame_error or "未取到有效画面")
    item["elapsedMs"] = _elapsed_ms(started)


def _run_camera_off(client, item):
    started = time.time()
    close_result = client.camera_close()
    status_result = client.camera_status()
    ok = (close_result["ok"] and status_result["ok"]
          and status_result["camera_on"] is False)
    error = close_result.get("error") or status_result.get("error") or ""
    if not ok and not error:
        error = "关闭后摄像头仍为开启"
    item["steps"].append(_step("关闭并确认 camera_on=false", ok,
                               _elapsed_ms(started), error=error))
    item["status"] = "pass" if ok else "fail"
    item["error"] = "" if ok else error
    item["elapsedMs"] = _elapsed_ms(started)


def _run_demo(client, item, cancelled):
    started = time.time()
    models = client.demo_models()
    if not (models["ok"] and selftest_core.has_tennis(models["models"])):
        _set_skip(item, "未找到 tennis 模型")
        item["elapsedMs"] = _elapsed_ms(started)
        return

    params = selftest_core.normalize_demo_params(config.SELFTEST_DEMO_PARAMS)
    init = client.demo_init(params)
    item["steps"].append(_step("启动抓球", init["ok"], 0,
                               error=init.get("error", "")))
    if not init["ok"]:
        item["status"] = "fail"
        item["error"] = init.get("error") or "启动失败"
        item["elapsedMs"] = _elapsed_ms(started)
        return

    deadline = started + config.SELFTEST_DEMO_TIMEOUT
    state, message = "running", ""
    while time.time() < deadline:
        status = client.demo_status()
        state = status["state"] or state
        if status["message"]:
            message = status["message"]
        if state in ("done", "failed", "aborted"):
            break
        if cancelled():
            break
        client.sleep(1)

    if cancelled():
        client.demo_stop()
        _set_skip(item, "已取消")
        item["elapsedMs"] = _elapsed_ms(started)
        return

    timed_out = state not in ("done", "failed", "aborted")
    if timed_out:
        client.demo_stop()
    ok = state == "done"
    if ok:
        error = ""
    elif timed_out:
        error = f"超时 {config.SELFTEST_DEMO_TIMEOUT}s，已停止"
    else:
        error = message or "脚本执行失败"
    item["steps"].append(_step(
        "抓球脚本完成" if ok else "抓球脚本未完成", ok,
        _elapsed_ms(started), detail=message, error=error))
    item["status"] = "pass" if ok else "fail"
    item["error"] = error
    item["elapsedMs"] = _elapsed_ms(started)


def _run_arm(client, item):
    """三个舵机轮流摆一次 → 逆序恢复 → 写回原始值 → 重读比对。"""
    started = time.time()
    read = client.arm_read()
    if not read["ok"]:
        item["status"] = "fail"
        item["error"] = "读取角度失败"
        item["elapsedMs"] = _elapsed_ms(started)
        return None

    original = {"driver": read["driver"], "angles": read["angles"]}
    item["steps"].append(_step("读取原始角度", True, 0, detail=read["driver"]))
    try:
        plan = selftest_core.plan_arm_sweep(original["driver"],
                                            original["angles"])
    except ValueError as ex:
        item["status"] = "fail"
        item["error"] = str(ex)
        item["elapsedMs"] = _elapsed_ms(started)
        return original

    moves_ok = True
    for move in plan["moves"]:
        ok, error = client.arm_preview(plan["driver"], move["key"],
                                       move["to"], plan["original"])
        moves_ok = moves_ok and ok
        item["steps"].append(_step(
            f"{move['label']} {move['from']} → {move['to']}", ok, 0,
            error=error))
        client.sleep(1)

    restored = True
    for move in reversed(plan["moves"]):
        ok, error = client.arm_preview(plan["driver"], move["key"],
                                       move["from"], plan["original"])
        restored = restored and ok
        item["steps"].append(_step(
            f"{move['label']} 恢复 {move['to']} → {move['from']}", ok, 0,
            error=error))
        client.sleep(0.8)

    write_ok, write_error = client.arm_write(plan["driver"], plan["original"])
    item["steps"].append(_step("写回原始角度", write_ok, 0, error=write_error))
    verify = client.arm_read()
    config_ok = (write_ok and verify["ok"]
                 and selftest_core.same_angles(verify["angles"],
                                               original["angles"]))
    item["steps"].append(_step("恢复后参数与原始值一致", config_ok, 0))

    ok = moves_ok and restored and config_ok
    if not (restored and config_ok):
        item["error"] = "角度未恢复，请人工检查！"
    elif not moves_ok:
        item["error"] = "舵机动作未全部成功"
    else:
        item["error"] = ""
    item["status"] = "pass" if ok else "fail"
    item["elapsedMs"] = _elapsed_ms(started)
    return original


def _run_wifi(client, item):
    started = time.time()
    scan = client.wifi_scan()
    networks = [net for net in scan["list"]
                if str(net.get("ssid") or "").strip()]
    ok = scan["ok"] and len(networks) > 0
    detail = f"共 {len(networks)} 个网络"
    connected = scan.get("connected") or ""
    if connected:
        names = {str(net.get("ssid") or "").strip() for net in networks}
        detail += f"，当前连接 {connected}" + (
            "（在列表中）" if connected in names else "（不在列表中）")
    error = "" if ok else (scan.get("error") or "未扫描到任何 WiFi")
    item["steps"].append(_step("扫描周边 WiFi", ok, _elapsed_ms(started),
                               detail=detail, error=error))
    item["status"] = "pass" if ok else "fail"
    item["error"] = error
    item["elapsedMs"] = _elapsed_ms(started)


def save_snapshot(mac, raw, started):
    """把快照写到 SELFTEST_SNAPSHOT_DIR/<mac>-<时间>.jpg；失败返回空串。"""
    try:
        os.makedirs(config.SELFTEST_SNAPSHOT_DIR, exist_ok=True)
        safe_mac = "".join(ch for ch in (mac or "") if ch.isalnum()) or "unknown"
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(started))
        path = os.path.join(config.SELFTEST_SNAPSHOT_DIR,
                            f"{safe_mac}-{stamp}.jpg")
        with open(path, "wb") as handle:
            handle.write(raw)
        return path
    except OSError:
        return ""
```

- [ ] **Step 4: 跑 service 测试**

Run: `python -m unittest discover -s tests -p "test_selftest_service.py" -v`

Expected: `OK`（8 个用例）

如果 `test_motion_failure_skips_rest_but_keeps_other_groups` 的前两行断言与实现不一致，以“motion 中恰有 1 个 fail、其余后续 motion + demo 为 skip”为准修正该测试（不要改实现口径）。

- [ ] **Step 5: 跑全部单元测试**

Run: `python -m unittest discover -s tests -v`

Expected: `OK`（现有 176 + 新增 44 = 220 个左右）

- [ ] **Step 6: 提交**

```bash
git add selftest_service.py tests/test_selftest_service.py
git commit -m "feat(selftest): 批量测试编排与假客户端单测"
```

---

### Task 6: GUI 入口、选项弹窗、后台 worker 与回调

**Files:**
- Modify: `gui_flet.py`（imports / `__init__` / `_build_button_controls` / 按钮状态列表 / 新增方法块）
- Modify: `C:/Users/Dell/aka-tmp/gui_smoke.py`（追加冒烟断言，不在仓库内）

- [ ] **Step 1: 先追加冒烟断言并确认失败**

在 `C:/Users/Dell/aka-tmp/gui_smoke.py` 末尾追加：

```python
# ===== 批量自动测试：选项弹窗 =====
app._show_selftest_dialog(1)
assert page.open_dialog is not None, "批量测试选项弹窗没有显示"
app.selftest_mode_full_check.value = True
app.selftest_mode_full_check.on_change(None)
assert app.selftest_mode_hint.visible is True
app._close_dialog()
assert page.open_dialog is None
print("selftest dialog smoke OK")
```

Run: `python C:/Users/Dell/aka-tmp/gui_smoke.py`

Expected: FAIL `AttributeError: 'CarConnectApp' object has no attribute '_show_selftest_dialog'`

- [ ] **Step 2: 加 imports**

`gui_flet.py` 的 `import ip_fix_service` 之后加：

```python
import selftest_core
import selftest_service
```

- [ ] **Step 3: `__init__` 状态**

`self.ota_btn = None` 之后加：

```python
        self.selftest_btn = None
        self._selftest_ran = False
```

- [ ] **Step 4: 工具栏按钮**

在 `_build_button_controls` 里 `self.ota_btn = ...` 之后插入：

```python
        self.selftest_btn = ft.OutlinedButton(
            content=ft.Text("批量测试"),
            icon=ft.Icons.SCIENCE,
            tooltip="对在线小车批量执行自动测试（安全档/完整档）",
            on_click=lambda e: self._on_selftest_click(),
        )
```

`btn_card` 的 `ft.Column([...])` 里 `self.ota_btn,` 之后加 `self.selftest_btn,`。

- [ ] **Step 5: 按钮禁用列表**

`_set_buttons_state_ui` 与 `_set_scanning_state_ui` 的 `controls = [...]` 里，`self.ota_btn,` 之后都加上 `self.selftest_btn,`。

- [ ] **Step 6: 新增方法块**

在 `# ==================== 事件: 批量 OTA ====================` 之前插入：

```python
    # ==================== 事件: 批量自动测试 ====================

    @report_errors
    def _on_selftest_click(self):
        if self.is_running:
            self._show_snackbar("操作进行中，请稍后再试")
            return
        targets = selftest_service.select_targets(self.devices)
        if not targets:
            self._show_snackbar("没有可测试的设备（需要有内网 IP 且未被忽略）")
            return
        local_ip = wifi_manager.get_interface_ip()
        if not local_ip:
            self._show_snackbar("电脑未连接 WiFi，无法测试", is_error=True)
            return
        if local_ip.startswith("192.168.4."):
            self._show_snackbar("电脑当前连着小车热点，请先连接教室局域网 WiFi",
                                is_error=True)
            return
        self._show_selftest_dialog(len(targets))

    def _show_selftest_dialog(self, target_count):
        self.selftest_mode_full_check = ft.Checkbox(
            label="完整档（额外行驶动作 + 自动抓网球）", value=False)
        self.selftest_mode_hint = ft.Text(
            "⚠ 完整档会让小车前后移动/转向并自动抓网球：请把网球放在小车正前方 "
            "30–60cm，移开周围障碍物。",
            size=11, color=ft.Colors.RED_700, visible=False)

        def on_mode_change(e):
            self.selftest_mode_hint.visible = bool(
                self.selftest_mode_full_check.value)
            self._push(self.selftest_mode_hint)

        self.selftest_mode_full_check.on_change = on_mode_change
        self.selftest_workers_dropdown = ft.Dropdown(
            label="并发数", value=str(config.SELFTEST_CONCURRENCY),
            width=110, dense=True,
            options=[ft.dropdown.Option(str(i)) for i in range(1, 6)],
        )
        content = ft.Container(width=460, content=ft.Column([
            ft.Text(f"目标 {target_count} 台（有内网 IP 且未忽略）", size=13),
            ft.Text("安全档：摄像头取帧/关闭、舵机往返、WiFi 扫描（不动轮子）",
                    size=12),
            self.selftest_mode_full_check,
            self.selftest_mode_hint,
            self.selftest_workers_dropdown,
        ], spacing=8, tight=True))

        dialog = ft.AlertDialog(
            title=ft.Text("批量自动测试"),
            content=content,
            actions=[
                ft.TextButton(content=ft.Text("取消"),
                              on_click=lambda e: self._close_dialog()),
                ft.FilledButton(content=ft.Text("开始测试"),
                                icon=ft.Icons.PLAY_ARROW,
                                on_click=lambda e: self._on_selftest_start()),
            ],
        )
        self._show_dialog(dialog)

    @report_errors
    def _on_selftest_start(self):
        mode = (selftest_core.MODE_FULL if self.selftest_mode_full_check.value
                else selftest_core.MODE_SAFE)
        try:
            workers = int(self.selftest_workers_dropdown.value
                          or config.SELFTEST_CONCURRENCY)
        except (TypeError, ValueError):
            workers = config.SELFTEST_CONCURRENCY
        workers = max(1, min(5, workers))
        self._close_dialog()
        self._start_selftest(mode, workers)

    def _start_selftest(self, mode, workers):
        targets = selftest_service.select_targets(self.devices)
        if not targets:
            self._show_snackbar("没有可测试的设备")
            return
        self._selftest_ran = True
        self._set_buttons_state(False)
        self.stop_btn.visible = True
        self.stop_btn.disabled = False
        self.is_running = True
        self.is_cancelled = False
        self.status_text.value = "正在批量测试..."
        self.progress_bar.value = 0
        self.progress_bar.visible = True
        mode_text = "完整档" if mode == selftest_core.MODE_FULL else "安全档"
        self._log(f"开始批量测试（{mode_text}，并发 {workers}，共 {len(targets)} 台）")
        self._push(self.stop_btn, self.status_text, self.progress_bar)

        batch_records = []

        def selftest_worker():
            try:
                summary = selftest_service.run_selftest(
                    list(targets),
                    mode=mode,
                    concurrency=workers,
                    on_device_start=lambda d, m: self._on_selftest_device_start(d, m),
                    on_item_done=lambda d, item: self._on_selftest_item_done(d, item),
                    on_device_done=lambda d, rec: self._on_selftest_device_done(
                        d, rec, batch_records),
                    on_log=lambda msg: self._on_batch_log(msg),
                    on_progress=lambda cur, total: self._on_progress(cur, total),
                    cancel_check=lambda: self.is_cancelled,
                )
            except Exception as ex:
                self._report_error("批量测试", ex)
                summary = {"pass": 0, "fail": 0, "unreachable": 0,
                           "cancelled": 0, "total": 0}
            self._on_selftest_complete(summary, batch_records)

        threading.Thread(target=selftest_worker, daemon=True).start()

    def _on_selftest_device_start(self, device, mode):
        mode_text = "完整档" if mode == selftest_core.MODE_FULL else "安全档"
        self._set_status(f"测试中: {device['ap_name']}")
        self._log(f"[测试] {device['ap_name']} 开始（{mode_text}）")

    def _on_selftest_item_done(self, device, item):
        state = {"pass": "通过", "fail": "失败", "skip": "跳过"}.get(
            item.get("status"), item.get("status"))
        suffix = f"（{item['error']}）" if item.get("error") else ""
        self._log(f"[测试] {device['ap_name']} · {item['name']}：{state}{suffix}")

    def _on_selftest_device_done(self, device, record, batch_records):
        batch_records.append({"device": device, "record": record})
        self._ui(self._apply_selftest_device_done, device)

    def _apply_selftest_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._refresh_device_list_ui()

    def _on_selftest_complete(self, summary, batch_records):
        self.is_running = False
        self.is_cancelled = False
        self._ui(self._apply_selftest_complete_ui, summary, batch_records)

    def _apply_selftest_complete_ui(self, summary, batch_records):
        # 统一在 UI 线程落盘：与逐台 _apply_selftest_device_done 的保存串行，
        # 避免 save_devices 并发写同一个 JSON。
        data_manager.save_devices(self.devices)
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)
        self._refresh_device_list_ui()
        message = (f"批量测试完成：通过 {summary.get('pass', 0)}，"
                   f"失败 {summary.get('fail', 0)}，"
                   f"不可达 {summary.get('unreachable', 0)}，"
                   f"取消 {summary.get('cancelled', 0)}")
        self._log(message)
        self._show_snackbar_ui(message)
```

- [ ] **Step 7: 跑冒烟确认通过**

Run: `python C:/Users/Dell/aka-tmp/gui_smoke.py`

Expected: 末尾输出 `selftest dialog smoke OK`，退出码 0

- [ ] **Step 8: 提交**

```bash
git add gui_flet.py
git commit -m "feat(selftest): GUI 入口、选项弹窗与批量 worker"
```

---

### Task 7: GUI 卡片徽标、详情区块、批次汇总与导出

**Files:**
- Modify: `gui_flet.py`（`_build_device_card` / `_show_device_detail` / `_apply_selftest_complete_ui` / 新增方法块）
- Modify: `C:/Users/Dell/aka-tmp/gui_smoke.py`（追加冒烟断言）

- [ ] **Step 1: 先追加冒烟断言并确认失败**

在 `C:/Users/Dell/aka-tmp/gui_smoke.py` 的 `print("selftest dialog smoke OK")` 之后追加：

```python
# ===== 批量自动测试：徽标 / 详情 / 汇总 =====
def walk(node):
    values = []
    if node is None:
        return values
    value = getattr(node, "value", None)
    if isinstance(value, str):
        values.append(value)
    content = getattr(node, "content", None)
    if content is not None and content is not node:
        values.extend(walk(content))
    for child in getattr(node, "controls", None) or []:
        values.extend(walk(child))
    return values


record = {
    "ts": 1795602070, "mode": "safe", "ip": "172.16.203.77",
    "mac": "c0:8b:27:aa:bb:77", "version": "0.8.0", "error": "",
    "items": [{"id": "camera_on", "name": "摄像头取帧", "group": "camera",
               "status": "pass", "elapsedMs": 800, "steps": [], "error": ""}],
    "summary": {"pass": 1, "fail": 0, "skip": 0, "total": 1, "ok": True},
}
app.devices = [{"ap_name": "chenlong-robot-selftest", "status": "success",
                "lan_ip": "172.16.203.77", "mac": "c0:8b:27:aa:bb:77",
                "ignored": False, "car_version": "0.8.0", "selftest": record}]
app._selftest_ran = True
app._refresh_device_list()
assert any("✅" in text for text in walk(app.device_list_view)), "卡片没有测试徽标"
app._show_device_detail(app.devices[0])
texts = "\n".join(t for t in walk(page.open_dialog) if isinstance(t, str))
assert "自动测试" in texts and "摄像头取帧" in texts, "详情没有自动测试区块"
app._close_dialog()
app._show_selftest_summary_dialog(
    {"pass": 1, "fail": 0, "unreachable": 0, "cancelled": 0, "total": 1},
    [{"device": app.devices[0], "record": record}])
assert page.open_dialog is not None, "批量测试汇总弹窗没有显示"
app._close_dialog()
print("selftest summary smoke OK")
```

Run: `python C:/Users/Dell/aka-tmp/gui_smoke.py`

Expected: FAIL（`✅` 断言或 `_show_selftest_summary_dialog` 不存在）

- [ ] **Step 2: 卡片徽标**

在 `_build_device_card` 的 `ota_badge` 代码块之后、`right_row = ft.Row(...)` 之前插入：

```python
        # 批量自动测试结果小标（与配网/OTA 状态无关）
        selftest_badge = None
        selftest_detail_btn = None
        selftest_record = device.get("selftest")
        if selftest_record:
            selftest_summary = selftest_record.get("summary") or {}
            selftest_error = (selftest_record.get("error") or "").strip()
            when = data_manager.format_selftest_ts(selftest_record)
            tip = (f"{when} · " if when else "") + (
                selftest_error or data_manager.selftest_result_text(selftest_record))
            if selftest_error.startswith("预检失败") or selftest_error == "不可达":
                selftest_badge = ft.Text(
                    "⛔ 不可测", size=11, color=ft.Colors.GREY_600,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            elif selftest_error == "已取消":
                selftest_badge = ft.Text(
                    "⚪ 已取消", size=11, color=ft.Colors.GREY_600,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            elif selftest_summary.get("ok"):
                selftest_badge = ft.Text(
                    f"✅ {selftest_summary.get('pass', 0)}/{selftest_summary.get('total', 0)}",
                    size=11, color=ft.Colors.GREEN,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            else:
                selftest_badge = ft.Text(
                    f"❌ {selftest_summary.get('fail', 0)}/{selftest_summary.get('total', 0)}",
                    size=11, color=ft.Colors.RED,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            selftest_detail_btn = ft.TextButton(
                content=ft.Text("🧪 详情", size=11),
                height=24,
                tooltip="查看自动测试详情",
                on_click=lambda e, d=device: self._show_device_detail(d),
            )
        elif self._selftest_ran:
            selftest_badge = ft.Text(
                "⚪ 未测", size=11, color=ft.Colors.GREY_600,
                weight=ft.FontWeight.W_500)
```

把 `right_row` 改为：

```python
        right_row = ft.Row(
            [c for c in (version_badge, reach_badge, ota_badge,
                         selftest_badge, selftest_detail_btn, chip)
             if c is not None],
            spacing=6)
```

- [ ] **Step 3: 详情弹窗新增「自动测试」区块**

在 `_show_device_detail` 的 `detail_content` 列表里，`ft.Text(f"最近日志: ...")` 之后、复制按钮 `ft.Row([...])` 之前插入：

```python
            ft.Divider(height=1),
            *self._selftest_detail_controls(device),
```

- [ ] **Step 4: 汇总弹窗替换（Task 6 的 snackbar 改为弹窗）**

`_apply_selftest_complete_ui` 末尾的两行：

```python
        self._log(message)
        self._show_snackbar_ui(message)
```

改为：

```python
        self._log(message)
        if summary.get("total", 0) == 0:
            self._show_snackbar_ui(message)
            return
        self._show_selftest_summary_dialog(summary, batch_records)
```

- [ ] **Step 5: 新增详情/汇总/导出方法**

在 Task 6 的 `_apply_selftest_complete_ui` 之后插入：

```python
    def _selftest_detail_controls(self, device):
        record = device.get("selftest")
        controls = [ft.Text("自动测试", size=14, weight=ft.FontWeight.W_600)]
        if not record:
            controls.append(ft.Text("尚未测试", size=13))
            return controls

        summary = record.get("summary") or {}
        error = (record.get("error") or "").strip()
        mode_text = "完整档" if record.get("mode") == selftest_core.MODE_FULL else "安全档"
        when = data_manager.format_selftest_ts(record) or "未知时间"
        controls.append(ft.Text(
            f"{when} · {mode_text} · {data_manager.selftest_result_text(record)}"
            f"（通过 {summary.get('pass', 0)} / 失败 {summary.get('fail', 0)}"
            f" / 跳过 {summary.get('skip', 0)}）", size=13))
        if error:
            controls.append(ft.Text(f"整车错误: {error}", size=12,
                                    color=ft.Colors.RED_400))
        icons = {"pass": "✅", "fail": "❌", "skip": "⏭"}
        colors = {"pass": ft.Colors.GREEN_700, "fail": ft.Colors.RED_600,
                  "skip": ft.Colors.GREY_600}
        for item in record.get("items") or []:
            status = item.get("status")
            text = (f"{icons.get(status, '•')} {item.get('name', '')}"
                    f"  {item.get('elapsedMs', 0)}ms")
            if item.get("error"):
                text += f"  {item['error']}"
            controls.append(ft.Text(text, size=12, color=colors.get(status)))
        controls.append(ft.TextButton(
            content=ft.Text("导出本车 JSON"),
            on_click=lambda e, d=device: self._export_selftest_single(d)))
        return controls

    def _show_selftest_summary_dialog(self, summary, batch_records):
        def counter(number, label, color):
            return ft.Column([
                ft.Text(f"{number}", size=36, weight=ft.FontWeight.BOLD,
                        color=color),
                ft.Text(label, size=12),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=0, tight=True)

        counts = ft.Row([
            counter(summary.get("pass", 0), "通过", ft.Colors.GREEN_600),
            ft.Container(width=24),
            counter(summary.get("fail", 0), "失败", ft.Colors.RED_600),
            ft.Container(width=24),
            counter(summary.get("unreachable", 0), "不可达", ft.Colors.GREY_600),
            ft.Container(width=24),
            counter(summary.get("cancelled", 0), "取消", ft.Colors.ORANGE_600),
        ], alignment=ft.MainAxisAlignment.CENTER)

        rows = []
        for entry in batch_records:
            record = entry.get("record") or {}
            failed = [item for item in record.get("items") or []
                      if item.get("status") == "fail"]
            error = (record.get("error") or "").strip()
            if not failed and not error:
                continue
            reason = error or "；".join(
                f"{item.get('name', '')}: {item.get('error') or '失败'}"
                for item in failed[:3])
            name = (entry.get("device") or {}).get("ap_name", "")
            rows.append(ft.Text(f"• {name}：{reason}",
                                size=12, color=ft.Colors.RED_400))
        if not rows:
            rows.append(ft.Text("全部通过", size=13,
                                color=ft.Colors.GREEN_600))

        content = ft.Column([
            counts,
            ft.Divider(height=1),
            ft.Container(width=520, height=240, content=ft.Column(
                rows, spacing=4, tight=True, scroll=ft.ScrollMode.AUTO)),
        ], spacing=8, tight=True)

        devices = [entry["device"] for entry in batch_records]
        actions = [
            ft.TextButton(content=ft.Text("关闭"),
                          on_click=lambda e: self._close_dialog()),
            ft.TextButton(content=ft.Text("导出批次 JSON"),
                          on_click=lambda e: self._export_selftest_batch_json(devices)),
            ft.TextButton(content=ft.Text("导出 CSV"),
                          on_click=lambda e: self._export_selftest_batch_csv(devices)),
        ]
        dialog = ft.AlertDialog(title=ft.Text("批量自动测试结果"),
                                content=content, actions=actions)
        self._show_dialog(dialog)

    def _ask_save_path(self, title, default_name, ext, type_label, pattern):
        from tkinter import filedialog, Tk
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        filepath = filedialog.asksaveasfilename(
            title=title, defaultextension=f".{ext}",
            filetypes=[(type_label, pattern)], initialfile=default_name)
        root.destroy()
        return filepath

    @report_errors
    def _export_selftest_single(self, device):
        if not device.get("selftest"):
            self._show_snackbar("这台车还没有测试结果")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出本车自动测试结果",
            f"selftest_{device.get('ap_name', 'car')}_{stamp}.json",
            "json", "JSON 文件", "*.json")
        if not path:
            return
        try:
            data_manager.export_selftest_json([device], path)
            self._log(f"已导出测试结果: {path}")
            self._show_snackbar(f"测试结果已导出到:\n{path}")
        except Exception as ex:
            self._show_snackbar(f"导出失败: {ex}", is_error=True)

    @report_errors
    def _export_selftest_batch_json(self, devices):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出批次自动测试结果", f"selftest_batch_{stamp}.json",
            "json", "JSON 文件", "*.json")
        if not path:
            return
        try:
            data_manager.export_selftest_json(devices, path)
            self._log(f"已导出批次测试结果: {path}")
            self._show_snackbar(f"批次测试结果已导出到:\n{path}")
        except Exception as ex:
            self._show_snackbar(f"导出失败: {ex}", is_error=True)

    @report_errors
    def _export_selftest_batch_csv(self, devices):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出批次自动测试结果（CSV）", f"selftest_batch_{stamp}.csv",
            "csv", "CSV 文件", "*.csv")
        if not path:
            return
        try:
            data_manager.export_selftest_csv(devices, path)
            self._log(f"已导出批次测试 CSV: {path}")
            self._show_snackbar(f"批次测试 CSV 已导出到:\n{path}")
        except Exception as ex:
            self._show_snackbar(f"导出失败: {ex}", is_error=True)
```

- [ ] **Step 6: 跑冒烟确认通过**

Run: `python C:/Users/Dell/aka-tmp/gui_smoke.py`

Expected: `selftest dialog smoke OK` 与 `selftest summary smoke OK`，退出码 0

- [ ] **Step 7: 提交**

```bash
git add gui_flet.py
git commit -m "feat(selftest): 卡片徽标、详情区块、批次汇总与导出"
```

---

### Task 8: README 与全量回归

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 使用说明加第 7 条**

在「找车」条目（第 6 条）之后、「## 使用环境」之前插入：

```markdown
7. **批量自动测试（可选）**：电脑连着教室 WiFi 时，点「批量测试」，默认「安全档」
   （不动轮子：摄像头取帧/关闭、舵机摆动后恢复、WiFi 扫描），勾选「完整档」会额外
   跑 8 组行驶动作和自动抓网球（请把网球放在小车正前方 30–60cm、移开障碍物）。
   并发默认 3 台（可调 1-5）。全程 API 判定、无人值守：动作失败会立即停止并跳过其余
   动作与抓球，摄像头/舵机/WiFi 继续。每台车完成后结果写入 `device_record.json`，
   卡片显示 `✅ 4/4` / `❌ 2/13` / `⛔ 不可测` 小标；详情里有逐项状态与「导出本车 JSON」；
   批次结束弹窗汇总并可导出批次 JSON/CSV。测试截图保存在 exe 同目录
   `selftest_snapshots/`。
```

- [ ] **Step 2: 配置表加四行**

在配置表 `FIND_CAR_STEP_DELAY` 那行之后插入：

```markdown
| `SELFTEST_CONCURRENCY` / `SELFTEST_SPEED` | 批量测试默认并发 / 行驶动作速度（%） | `3` / `30` |
| `SELFTEST_PROBE_TIMEOUT` / `SELFTEST_CAR_DEADLINE_SAFE` / `SELFTEST_CAR_DEADLINE_FULL` | 探测超时 / 安全档、完整档单台总时限（秒） | `3` / `120` / `900` |
| `SELFTEST_SNAPSHOT_MIN_BYTES` / `SELFTEST_SNAPSHOT_DIR` | 快照判有画面的最小字节 / 截图目录 | `10240` / `selftest_snapshots` |
| `SELFTEST_DEMO_TIMEOUT` / `SELFTEST_DEMO_PARAMS` | 抓球轮询上限（秒）/ 默认参数 | `90` / `300,25,25` |
```

- [ ] **Step 3: FAQ 加四条**

在「常见问题」末尾插入：

```markdown
- **批量测试提示「没有可测试的设备」**：需要有内网 IP 且未被忽略，先完成一次配网。
- **某台车显示「⛔ 不可测」**：3 秒探测不通或底盘未连接（`motor.connected=false`），
  悬停/详情可看原因；先确认电机驱动板连接与供电。
- **某台车「❌」但不确定哪项失败**：点击卡片打开详情，「自动测试」区块列出逐项状态和错误。
- **完整档抓球项被跳过（"未找到 tennis 模型"）**：车上 `demo/models/` 没有网球模型，
  先用网页 Demo 页上传/配置；其余项照常执行。
```

- [ ] **Step 4: 文件说明加两行**

在 `cloud_ota.py` 行之后插入：

```markdown
| `selftest_core.py` | 批量测试纯逻辑：两档项目定义、动作判定、快照校验、舵机摆动计划、汇总 |
| `selftest_service.py` | 批量测试编排：线程池并发、每车串行流程、超时/取消/收尾、结果落库 |
```

并把 `tests/` 一行描述末尾补上「、批量自动测试计划/判定/编排（假客户端）」。

- [ ] **Step 5: 全量单测**

Run: `python -m unittest discover -s tests -v`

Expected: `OK`（约 220 个用例）

- [ ] **Step 6: GUI 冒烟**

Run: `python C:/Users/Dell/aka-tmp/gui_smoke.py`

Expected: 末尾 `selftest dialog smoke OK`、`selftest summary smoke OK`，退出码 0

- [ ] **Step 7: 提交**

```bash
git add README.md
git commit -m "docs(selftest): README 使用说明与配置表"
```

---

### Task 9: 真机验收与打包

**Files:**
- Modify: `dist/CarConnect.exe`（构建产物，不提交到 git）
- Read: `C:/Users/Dell/aka-tmp/carconnect_live.py`（真 Flet 启动冒烟脚本）

- [ ] **Step 1: 重新打包**

```bash
python build_exe.py
```

Expected: 构建成功；`dist/CarConnect.exe` 生成（约 80MB）。若先备份旧版：

```bash
cp dist/CarConnect.exe dist/CarConnect.exe.old
```

- [ ] **Step 2: 真机安全档单台（172.16.203.25）**

在真机上打开 exe：连接教室 WiFi → 「验证连接」确认在线 → 「批量测试」→ 不勾完整档 → 并发 1 → 开始。

Expected：
- 4 项全部 `✅`；卡片显示 `✅ 4/4`；详情「自动测试」列出 4 项与耗时；
- `selftest_snapshots/` 下出现一张 `.jpg`，能正常打开；
- 结束后舵机回到测试前姿态（与网页 `/arm-angles` 显示的角度一致）。

- [ ] **Step 3: 安全档两台并发（.25 + .38）**

Expected：两台都完成、互不干扰；进度 `2/2`；汇总弹窗「通过 2」。

- [ ] **Step 4: 完整档单台（.25）**

把网球放在车正前方 30–60cm，移开障碍物，勾选完整档。

Expected：
- 8 行动作 + 摄像头 + 抓球 + 舵机 + WiFi 共 13 项；动作若失败立即停车（观察车轮停转）；
- 抓球无模型时显示 `⏭` 与「未找到 tennis 模型」，其余项照常。

- [ ] **Step 5: 中途取消**

完整档运行中点「中断操作」。

Expected：车停下、摄像头关闭、demo 停止；该车结果 `error=已取消`，未跑项为 `⏭ 已取消`；批次汇总「取消 1」。

- [ ] **Step 6: 不可达车**

把某条记录的 `lan_ip` 改成关机车的地址（或断开该车电源）再测试。

Expected：3 秒内 `error=不可达`、`items=[]`；卡片 `⛔ 不可测`；无任何动作下发。

- [ ] **Step 7: 老固件（如有 0.6 车）**

Expected：缺失接口项显示 `❌` 且错误为「固件不支持该接口（需升级）」，其余项照常执行。

- [ ] **Step 8: 记录开发日志**

```bash
node ~/.claude/session-log/session-log.mjs log "car-connect 批量自动测试实现完成：新增 selftest_core/selftest_service，car_api 接口封装、data_manager 结果字段与 JSON/CSV 导出、GUI 入口/徽标/详情/汇总/导出；单测与假 GUI 冒烟通过，exe 已重打包"
```

---

## 验收清单（对应 spec §5）

- [ ] `python -m unittest discover -s tests -v` 全绿（含新增 core/service/api/data 用例）。
- [ ] `python C:/Users/Dell/aka-tmp/gui_smoke.py` 输出两行 selftest smoke 且退出码 0。
- [ ] 安全档单台 4/4、截图落盘、舵机角度复原。
- [ ] 安全档两台并发互不干扰。
- [ ] 完整档 13 项按判定执行；动作失败立即 stop 且后续动作/抓球 skip。
- [ ] 取消后 stop + camera close + demo stop 均被调用，结果标记「已取消」。
- [ ] 不可达车 3 秒判定、无任何动作。
- [ ] 卡片徽标 `✅/❌/⚪ 未测/⛔ 不可测`、详情区块、批次汇总、本车 JSON、批次 JSON/CSV 导出均可用。
- [ ] `dist/CarConnect.exe` 重建并真机冒烟通过。
