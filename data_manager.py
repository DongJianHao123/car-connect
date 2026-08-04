"""
数据持久化模块 — JSON 设备记录存取、CSV 导出、日志文件写入
"""
import json
import csv
import os
import shutil
from datetime import datetime
import config


def create_default_device(ap_name):
    """创建一条默认设备记录"""
    return {
        "ap_name": ap_name,
        "status": "pending",
        "lan_ip": "",
        "fail_count": 0,
        "last_log": f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 扫描发现设备",
    }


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
            fieldnames=["ap_name", "status", "lan_ip", "fail_count", "last_log"],
            extrasaction="ignore",
        )
        writer.writeheader()
        for d in devices:
            writer.writerow(d)


def update_device_status(device, status, lan_ip="", log_msg=""):
    """
    更新单条设备记录的状态
    Args:
        device: dict 设备记录
        status: 新状态 "success" | "failed"
        lan_ip: 局域网 IP（成功时填入）
        log_msg: 日志消息
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    device["status"] = status
    if lan_ip:
        device["lan_ip"] = lan_ip
    if status == "failed":
        device["fail_count"] += 1
    device["last_log"] = f"{now} {log_msg}"


def write_log(message):
    """
    追加写入日志文件
    Args:
        message: 日志消息（不含时间戳，会自动添加）
    """
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}\n"
    try:
        with open(config.LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass
