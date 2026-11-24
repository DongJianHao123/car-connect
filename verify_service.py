"""
连接验证模块 — 电脑在教室局域网内时，逐个探测已配网小车是否在线

只做只读探测（GET /api/system/info），不改动小车的 WiFi 配置。
"""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

import config
import wifi_manager
import data_manager
import batch_service
import ota_package


def select_verifiable(devices):
    """可验证的设备：记录里有有效内网 IP（排除 AP 地址 / “获取中...”占位）。"""
    result = []
    for device in devices or []:
        ip = (device.get("lan_ip") or "").strip()
        if batch_service.is_valid_lan_ip(ip):
            result.append(device)
    return result


def _fetch_version(ip, timeout):
    """读 /api/ota/version 的当前固件版本；失败返回 ""（老固件可能没有该接口）。"""
    url = f"http://{ip}:{config.ROBOT_PORT}{config.ROBOT_OTA_VERSION_ENDPOINT}"
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code != 200:
            return ""
        return ota_package.normalize_version((response.json() or {}).get("version") or "")
    except (ValueError, requests.exceptions.RequestException):
        return ""


def _probe_device(ip, timeout):
    """
    探测单台小车的 HTTP 接口。

    Returns:
        (online: bool, mac: str, error: str, car_version: str)
    """
    url = f"http://{ip}:{config.ROBOT_PORT}{config.ROBOT_SYSTEM_INFO_ENDPOINT}"
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code != 200:
            return False, "", f"HTTP {response.status_code}", ""
        try:
            data = response.json()
        except ValueError:
            return False, "", "返回内容不是 JSON", ""
        mac = (data.get("mac") or "").strip()
        return True, mac, "", _fetch_version(ip, timeout)
    except requests.exceptions.Timeout:
        return False, "", "超时无响应", ""
    except requests.exceptions.ConnectionError:
        return False, "", "无法连接（未开机或不在同一网络）", ""
    except requests.exceptions.RequestException as e:
        return False, "", str(e), ""


def verify_devices(devices, on_device_done=None, on_log=None, on_progress=None,
                   on_complete=None, cancel_check=None,
                   timeout=None, max_workers=None):
    """
    并发验证一批设备是否在线（按记录里的 lan_ip 探测）。

    在线设备顺带补 AP MAC 与内网 MAC（ARP，尽力而为）。
    回调都在调用线程里串行执行，方便直接更新 GUI。

    Args:
        devices: list[dict] 设备列表（原地更新 reachable / checked_at 等）
        on_device_done(device): 每验证完一台
        on_log(message): 日志回调
        on_progress(current, total): 进度回调
        on_complete(online_count, offline_count, skipped_count): 全部完成
        cancel_check(): 返回 True 表示用户取消了操作
    """
    def log(msg):
        data_manager.write_log(msg)
        if on_log:
            on_log(msg)

    timeout = config.ROBOT_VERIFY_TIMEOUT if timeout is None else timeout
    max_workers = config.ROBOT_VERIFY_WORKERS if max_workers is None else max_workers

    targets = select_verifiable(devices)
    total = len(targets)
    skipped = len(devices) - total

    if total == 0:
        log("没有可验证的设备（需要先配网拿到内网 IP）")
        if on_complete:
            on_complete(0, 0, skipped)
        return

    log(f"开始验证连接：共 {total} 台设备待验证"
        + (f"（{skipped} 台无 IP 已跳过）" if skipped else ""))
    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    online = 0
    offline = 0
    completed = 0

    executor = ThreadPoolExecutor(max_workers=max_workers)
    futures = {
        executor.submit(_probe_device, (d.get("lan_ip") or "").strip(), timeout): d
        for d in targets
    }
    try:
        for future in as_completed(futures):
            device = futures[future]
            if cancel_check and cancel_check():
                log("用户取消了验证，停止等待剩余设备")
                break

            try:
                ok, mac, error, car_ver = future.result()
            except Exception as e:
                ok, mac, error, car_ver = False, "", str(e), ""

            ip = (device.get("lan_ip") or "").strip()
            car_ver = ota_package.normalize_version(car_ver)
            data_manager.update_reachability(device, ok, note=error, checked_at=checked_at)

            if ok:
                online += 1
                if mac and not device.get("mac"):
                    device["mac"] = mac
                if car_ver:
                    data_manager.update_car_version(device, car_ver, at=checked_at)
                log(f"  ✓ 在线 [{device['ap_name']}] {ip}"
                    + (f" 版本 {car_ver}" if car_ver else ""))
                if not device.get("lan_mac"):
                    lan_mac = wifi_manager.resolve_mac_via_arp(ip)
                    if lan_mac:
                        device["lan_mac"] = lan_mac
                        log(f"    内网 MAC: {lan_mac}")
            else:
                offline += 1
                log(f"  ✗ 离线 [{device['ap_name']}] {ip}: {error}")

            completed += 1
            if on_progress:
                on_progress(completed, total)
            if on_device_done:
                on_device_done(device)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    summary = f"验证完成: 在线 {online} 台, 离线 {offline} 台"
    if skipped:
        summary += f"，{skipped} 台无 IP 未验证"
    log(summary)
    if on_complete:
        on_complete(online, offline, skipped)
