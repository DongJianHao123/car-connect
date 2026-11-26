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

# 失败时的疑似原因（写进 item["hint"]，详情/汇总/CSV 展示）
HINT_ESP32 = "疑似 ESP32 固件未更新（不支持固定距离/角度指令）"
HINT_WIFI = "疑似 WiFi 固件故障"
HINT_CAMERA = "疑似摄像头故障"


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
        f"{'完整' if mode == selftest_core.MODE_FULL else '基础'}")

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
            "steps": [], "elapsedMs": 0, "error": "", "hint": ""}


def _set_skip(item, reason):
    item["status"] = "skip"
    item["error"] = reason


def _probe(client):
    """单次 3s 探测（spec §5：不可达须在 3 秒内判定，不重试）。"""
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
            if "distance" in params or "angle" in params:
                item["hint"] = HINT_ESP32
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
    if not ok:
        item["hint"] = HINT_CAMERA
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
    if not ok:
        item["hint"] = HINT_WIFI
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
