"""
IP 校正模块 — 配网接口返回的 IP 可能不是最终值，按 MAC 复核/纠正

小车 /api/wifi/connect 在仅关联成功（wpa_state=COMPLETED）时就返回，可能带回
上一次连接残留的 static 地址；之后 dhcpcd 续租、冲突检测还会改变地址。本模块
以 /api/system/info 的 wlan0 MAC 为准：先在记录的 IP 上直探，找不到再扫描同
网段，按 MAC 匹配出真实 IP。

注意 AIC8800 的 wlan0（AP）与 wlan1（STA）MAC 相差 1，ARP 里看到的是 wlan1，
所以匹配只能用 /api/system/info 返回的 wlan0 MAC。
"""
import ipaddress
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

import config
import data_manager
import wifi_manager


def normalize_mac(mac):
    """归一成 12 位小写十六进制；不是合法 MAC 返回空串。"""
    text = re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()
    return text if len(text) == 12 else ""


def subnet_prefix(ip):
    """取 /24 前缀（如 "172.16.203."）；非法 IPv4 返回空串。"""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    if addr.version != 4:
        return ""
    return ".".join(str(addr).split(".")[:3]) + "."


def _tcp_alive(ip, timeout=None):
    """TCP 连一下小车 HTTP 端口，超时/拒绝都算不可达。"""
    if timeout is None:
        timeout = config.IP_FIX_TCP_TIMEOUT
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((ip, config.ROBOT_PORT)) == 0
    except OSError:
        return False
    finally:
        sock.close()


def scan_alive_hosts(prefix, workers=None, cancel_check=None):
    """并发探测某 /24 网段的 TCP:80，返回存活 IP 列表。"""
    if not prefix:
        return []
    if workers is None:
        workers = config.IP_FIX_SCAN_WORKERS
    hosts = [f"{prefix}{i}" for i in range(1, 255)]
    alive = []
    executor = ThreadPoolExecutor(max_workers=workers)
    futures = {executor.submit(_tcp_alive, ip): ip for ip in hosts}
    try:
        for future in as_completed(futures):
            if cancel_check and cancel_check():
                break
            try:
                if future.result():
                    alive.append(futures[future])
            except Exception:
                pass
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    return alive


def _fetch_identity(ip):
    """读某 IP 上小车的 wlan0 MAC；不可达/非小车返回空串。"""
    url = f"http://{ip}:{config.ROBOT_PORT}{config.ROBOT_SYSTEM_INFO_ENDPOINT}"
    try:
        response = requests.get(url, timeout=config.IP_FIX_INFO_TIMEOUT)
        if response.status_code != 200:
            return ""
        data = response.json() or {}
        return normalize_mac(data.get("mac", ""))
    except (ValueError, requests.exceptions.RequestException):
        return ""


def select_fixable(devices):
    """可校正的设备：配网成功、未忽略、IP 有效且有 wlan0 MAC。"""
    result = []
    for device in devices or []:
        if device.get("ignored") or device.get("status") != "success":
            continue
        ip = (device.get("lan_ip") or "").strip()
        if not ip or ip == config.ROBOT_DEFAULT_IP:
            continue
        if not normalize_mac(device.get("mac")):
            continue
        result.append(device)
    return result


def fix_devices(devices, on_device_done=None, on_log=None, on_progress=None,
                on_complete=None, cancel_check=None,
                settle_seconds=None, workers=None):
    """
    按 MAC 复核/纠正一批已配网设备的内网 IP（原地修改 device）。

    Returns:
        dict: {"confirmed": int, "corrected": int, "not_found": int, "skipped": int}
    """
    def log(msg):
        data_manager.write_log(msg)
        if on_log:
            on_log(msg)

    if settle_seconds is None:
        settle_seconds = config.IP_FIX_SETTLE_SECONDS

    targets = select_fixable(devices)
    success_devices = [d for d in devices or []
                       if d.get("status") == "success" and not d.get("ignored")]
    skipped = len(success_devices) - len(targets)
    summary = {"confirmed": 0, "corrected": 0, "not_found": 0, "skipped": skipped}
    total = len(targets)
    done = 0

    if not targets:
        log("没有可校正 IP 的设备（需要配网成功并拿到设备 MAC）")
        if on_complete:
            on_complete(0, 0, 0, skipped)
        return summary

    log(f"开始校正 IP：共 {total} 台设备"
        + (f"（{skipped} 台缺 MAC/IP 已跳过）" if skipped else ""))

    def finish(device, note):
        nonlocal done
        data_manager.update_ip_fix(device, note)
        done += 1
        if on_progress:
            on_progress(done, total)
        if on_device_done:
            on_device_done(device)

    # 电脑刚连回教室 WiFi 时 DHCP/DNS 还没就绪，先等一小会儿
    waited = 0.0
    while waited < settle_seconds:
        if cancel_check and cancel_check():
            break
        step = min(0.5, settle_seconds - waited)
        time.sleep(step)
        waited += step
    if cancel_check and cancel_check():
        log("用户取消了 IP 校正")
        if on_complete:
            on_complete(0, 0, 0, skipped)
        return summary

    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    unresolved = []

    # 阶段 1：在记录的 IP 上直探（大多数情况一次就确认）
    for device in targets:
        if cancel_check and cancel_check():
            break
        ip = (device.get("lan_ip") or "").strip()
        if _fetch_identity(ip) == normalize_mac(device.get("mac")):
            data_manager.update_reachability(device, True, note="", checked_at=checked_at)
            summary["confirmed"] += 1
            log(f"  ✓ IP 已确认 [{device['ap_name']}] {ip}")
            finish(device, "已确认")
        else:
            unresolved.append(device)

    # 阶段 2：扫描同 /24，按 MAC 匹配出真实 IP
    if unresolved and not (cancel_check and cancel_check()):
        prefixes = []
        for device in unresolved:
            prefix = subnet_prefix((device.get("lan_ip") or "").strip())
            if prefix and prefix not in prefixes:
                prefixes.append(prefix)
        alive = []
        for prefix in prefixes:
            log(f"  扫描网段 {prefix}0/24 ...")
            alive.extend(scan_alive_hosts(prefix, workers=workers,
                                          cancel_check=cancel_check))
        log(f"  探测到 {len(alive)} 台存活主机，按 MAC 匹配...")
        by_mac = {}
        for ip in alive:
            if cancel_check and cancel_check():
                break
            mac = _fetch_identity(ip)
            if mac and mac not in by_mac:
                by_mac[mac] = ip

        for device in unresolved:
            if cancel_check and cancel_check():
                break
            mac = normalize_mac(device.get("mac"))
            old_ip = (device.get("lan_ip") or "").strip()
            new_ip = by_mac.get(mac, "")
            if new_ip and new_ip != old_ip:
                device["lan_ip"] = new_ip
                lan_mac = wifi_manager.resolve_mac_via_arp(new_ip)
                if lan_mac:
                    device["lan_mac"] = lan_mac
                data_manager.update_reachability(device, True, note="",
                                                 checked_at=checked_at)
                summary["corrected"] += 1
                log(f"  ✓ IP 已校正 [{device['ap_name']}] {old_ip} → {new_ip}")
                finish(device, f"已校正 {old_ip}→{new_ip}")
            elif new_ip:
                data_manager.update_reachability(device, True, note="",
                                                 checked_at=checked_at)
                summary["confirmed"] += 1
                log(f"  ✓ IP 已确认 [{device['ap_name']}] {new_ip}")
                finish(device, "已确认")
            else:
                summary["not_found"] += 1
                log(f"  ✗ 未找到 [{device['ap_name']}] MAC {device.get('mac')}")
                finish(device, "扫描未找到（可能离线）")

    line = (f"IP 校正完成: 确认 {summary['confirmed']} 台, "
            f"校正 {summary['corrected']} 台, 未找到 {summary['not_found']} 台")
    if skipped:
        line += f"，{skipped} 台跳过"
    log(line)
    if on_complete:
        on_complete(summary["confirmed"], summary["corrected"],
                    summary["not_found"], skipped)
    return summary
