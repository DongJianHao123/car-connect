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

# 基础档 = 最小移动验证（前进/后退 10cm + 左右转 90°）+ 摄像头/舵机/WiFi。
# 动作项一定要排在前面：动作失败后 _run_car 会把后续动作与自动抓球标记跳过，
# 但摄像头/舵机/WiFi 仍继续测。
_SAFE_IDS = ["motion_move_cm", "motion_turn_90",
             "camera_on", "camera_off", "arm_roundtrip", "wifi_scan"]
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
