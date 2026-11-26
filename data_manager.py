"""
数据持久化模块 — JSON 设备记录存取、CSV 导出、日志文件写入
"""
import json
import csv
import os
import shutil
import threading
import time
from datetime import datetime
import config

# 扫描/配网/验证等多个后台线程都会写同一个日志文件；不加锁时各自 open("a") 的
# 写位置会互相覆盖，导致整行丢失或时间戳/前缀被截断（exe 冒烟曾实测到）。
_log_lock = threading.Lock()


def create_default_device(ap_name):
    """创建一条默认设备记录"""
    return {
        "ap_name": ap_name,
        "status": "pending",
        "lan_ip": "",
        "mac": "",
        "lan_mac": "",
        "configured_ssid": "",
        "ignored": False,
        "was_online": False,
        "fail_count": 0,
        "reachable": None,
        "reachable_note": "",
        "checked_at": "",
        "car_version": "",
        "car_version_at": "",
        "ota_status": "",
        "ota_version": "",
        "ota_note": "",
        "ota_at": "",
        "ip_fix_at": "",
        "ip_fix_note": "",
        "selftest": None,
        "last_log": f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 扫描发现设备",
    }


def merge_scan_result(existing, ap_list):
    """
    把本次扫描到的热点合并到已有记录上（按 ap_name 匹配）。

    已存在的设备保留历史字段（状态/IP/MAC/忽略标记等），只对本次新出现的热点
    创建默认记录；顺序按本次扫描结果。这样重新扫描不会丢掉"已忽略"等手工状态。
    Args:
        existing: list[dict] 之前的设备记录
        ap_list: list[str] 本次扫描到的热点名称
    Returns:
        list[dict]: 合并后的设备记录（按 ap_list 顺序）
    """
    by_name = {d.get("ap_name"): d for d in (existing or [])}
    merged = []
    for ap_name in ap_list:
        record = by_name.get(ap_name)
        merged.append(record if record is not None else create_default_device(ap_name))
    return merged


def load_devices():
    """
    从 JSON 文件加载设备列表
    Returns:
        list[dict]: 设备记录列表，文件不存在或损坏返回空列表
    """
    if not os.path.exists(config.DEVICE_RECORD_FILE):
        return []

    try:
        with open(config.DEVICE_RECORD_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        return data
    except json.JSONDecodeError:
        # JSON 损坏：备份旧文件，返回空列表
        backup_path = config.DEVICE_RECORD_FILE + ".bak"
        try:
            shutil.copy2(config.DEVICE_RECORD_FILE, backup_path)
        except Exception:
            pass
        return []
    except Exception:
        return []


def save_devices(devices):
    """
    保存设备列表到 JSON 文件
    Args:
        devices: list[dict] 设备记录列表
    """
    with open(config.DEVICE_RECORD_FILE, "w", encoding="utf-8") as f:
        json.dump(devices, f, ensure_ascii=False, indent=2)


def clear_records():
    """删除设备记录 JSON 文件"""
    if os.path.exists(config.DEVICE_RECORD_FILE):
        os.remove(config.DEVICE_RECORD_FILE)


def export_csv(devices, filepath):
    """
    导出设备列表到 CSV 文件
    Args:
        devices: list[dict] 设备记录列表
        filepath: 导出的 CSV 文件路径
    """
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


def update_device_status(device, status, lan_ip="", log_msg="",
                         mac="", lan_mac="", was_online=None,
                         configured_ssid=None):
    """
    更新单条设备记录的状态
    Args:
        device: dict 设备记录
        status: 新状态 "success" | "failed"
        lan_ip: 局域网 IP（成功时填入）
        log_msg: 日志消息
        mac: AP 网卡 MAC（拿到才写）
        lan_mac: 目标网络 MAC（ARP 反查到才写）
        was_online: 配网前是否已在线；None 表示不改
        configured_ssid: 本次配网成功写入的目标 WiFi；None 表示不改
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    device["status"] = status
    if lan_ip:
        device["lan_ip"] = lan_ip
    if mac:
        device["mac"] = mac
    if lan_mac:
        device["lan_mac"] = lan_mac
    if was_online is not None:
        device["was_online"] = bool(was_online)
    if configured_ssid is not None:
        device["configured_ssid"] = (configured_ssid or "").strip()
    if status == "failed":
        device["fail_count"] = device.get("fail_count", 0) + 1
    device["last_log"] = f"{now} {log_msg}"


def update_reachability(device, reachable, note="", checked_at=""):
    """
    记录一次「验证连接」结果（不影响配网状态 status）。

    Args:
        device: dict 设备记录
        reachable: bool 是否在线
        note: 离线原因（在线时传空）
        checked_at: 验证时间字符串
    """
    device["reachable"] = bool(reachable)
    device["reachable_note"] = note or ""
    if checked_at:
        device["checked_at"] = checked_at


def update_car_version(device, version, at=""):
    """
    记录探测到的小车当前固件版本（不影响配网/在线/OTA 状态）。

    Args:
        device: dict 设备记录
        version: 版本号（空值不覆盖已有记录）
        at: 查询时间字符串，默认当前时间
    """
    version = (version or "").strip()
    if not version:
        return
    device["car_version"] = version
    device["car_version_at"] = at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def update_ip_fix(device, note, at=""):
    """记录一次 IP 校正结果（不影响配网/在线/OTA 状态）。"""
    device["ip_fix_note"] = (note or "").strip()
    device["ip_fix_at"] = at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def update_ota_result(device, status, version="", note="", at=""):
    """记录一次批量 OTA 结果（不影响配网状态 status）。"""
    device["ota_status"] = status
    device["ota_version"] = version or ""
    device["ota_note"] = note or ""
    device["ota_at"] = at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")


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
    """失败项名称（带疑似原因），用中文分号连接。"""
    if not record:
        return ""
    names = []
    for item in record.get("items") or []:
        if item.get("status") != "fail":
            continue
        name = item.get("name") or item.get("id") or ""
        hint = (item.get("hint") or "").strip()
        names.append(f"{name}（{hint}）" if hint else name)
    return "；".join(names)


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
                "完整档" if record.get("mode") == "full" else "基础档",
                selftest_result_text(record),
                summary.get("pass", 0),
                summary.get("fail", 0),
                selftest_failed_names(record),
            ])


def write_log(message):
    """
    追加写入日志文件
    Args:
        message: 日志消息（不含时间戳，会自动添加）
    """
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"[{timestamp}] {message}\n"
    try:
        with _log_lock:
            with open(config.LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass
