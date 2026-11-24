"""
找车服务 — 让指定小车的夹爪舵机开合两次，便于在一堆车里找到它。

只调用 /api/arm/angles/preview 移动夹爪那一个舵机，不执行完整抓取序列
（/api/control?action=grab 会俯身→夹取→抬臂，不是"找车信号"）。
"""
import time

import car_api
import config

_STEP_LABEL = {"gripper_open": "张开", "gripper_close": "闭合"}


def wiggle_gripper(ip, log=None, toggles=None, delay=None, timeout=None, sleep=None):
    """
    让小车夹爪按 开→合 循环 toggles 次。

    Args:
        ip: 小车内网 IP
        log: 日志回调（每步一条）
        toggles: 开合次数（默认 config.FIND_CAR_TOGGLES）
        delay: 相邻两步之间的等待秒数（默认 config.FIND_CAR_STEP_DELAY）
        timeout: 单次 HTTP 超时（默认走 car_api / config）
        sleep: 注入的 sleep 函数（测试用）

    Returns:
        (ok: bool, error: str)
    """
    toggles = config.FIND_CAR_TOGGLES if toggles is None else toggles
    delay = config.FIND_CAR_STEP_DELAY if delay is None else delay
    sleep = sleep or time.sleep

    info = (car_api.get_arm_angles(ip) if timeout is None
            else car_api.get_arm_angles(ip, timeout=timeout))
    if not info:
        return False, "无法读取机械臂角度（未开机或老固件没有该接口）"
    driver = info.get("driver") or ""
    angles = info.get("angles") or {}
    open_angle = angles.get("gripper_open")
    close_angle = angles.get("gripper_close")
    if open_angle is None or close_angle is None:
        return False, "角度配置缺少夹爪开合角度（gripper_open/gripper_close）"

    steps = ["gripper_open", "gripper_close"] * max(1, int(toggles))
    for index, key in enumerate(steps):
        value = open_angle if key == "gripper_open" else close_angle
        extra = {"driver": driver}
        if timeout is not None:
            extra["timeout"] = timeout
        ok, err = car_api.preview_arm_angle(ip, angles, key, int(value), **extra)
        if not ok:
            return False, f"第 {index + 1} 步（夹爪{_STEP_LABEL[key]}）失败：{err}"
        if log:
            log(f"  夹爪{_STEP_LABEL[key]}（{key}={int(value)}）")
        if index < len(steps) - 1:
            sleep(delay)
    return True, ""
