"""
批量配网业务模块 — 串行编排每台小车的配网流程
在独立线程中运行，通过回调函数与 GUI 通信
"""
import time
import config
import wifi_manager
import data_manager
import car_api
import ip_fix_service
import ota_package

# 固件接口拒绝的密码字符（英文双引号 + ASCII 控制字符）
_INVALID_PASSWORD_CHARS = '"'
# 每台车的尝试次数：首次 + 自动重试 1 次
_ATTEMPTS_PER_DEVICE = 2


def is_online_for_target(status, target_ssid):
    """
    小车是否已连着目标 WiFi 并拿到真实内网 IP（可跳过配网）。

    Args:
        status: /api/wifi/status 的返回 {"ssid": str, "ip": str}
        target_ssid: 本次目标 WiFi 名称
    Returns:
        bool
    """
    if not status:
        return False
    ssid = (status.get("ssid") or "").strip()
    ip = (status.get("ip") or "").strip()
    if not target_ssid or ssid != target_ssid.strip():
        return False
    if not ip or ip == config.ROBOT_DEFAULT_IP or ip == car_api.IP_PENDING_TEXT:
        return False
    return True


def select_pending(devices, target_ssid=None):
    """
    批量配网范围：非忽略，且尚未在本次目标 WiFi 上配网成功过的设备。

    - pending / failed → 总是纳入
    - success：记录里的 configured_ssid 与本次目标不同（或老记录没有该字段）
      → 视为需要重新配网；与本次目标相同 → 跳过
    - ignored → 永远排除

    Args:
        devices: list[dict] 设备记录
        target_ssid: 本次目标 WiFi；None/空表示沿用旧行为（排除所有 success）
    """
    target = (target_ssid or "").strip()
    result = []
    for device in devices:
        if device.get("ignored"):
            continue
        if device.get("status") != "success":
            result.append(device)
            continue
        if not target:
            continue
        if (device.get("configured_ssid") or "").strip() != target:
            result.append(device)
    return result


def select_failed(devices):
    """重试范围：失败且未被忽略的设备。"""
    return [d for d in devices
            if d.get("status") == "failed" and not d.get("ignored")]


def validate_target(target_ssid, target_password):
    """
    批量/重试前的本地校验，避免白跑一趟。
    Returns:
        str | None: 中文错误信息；通过返回 None
    """
    ssid = (target_ssid or "").strip()
    if not ssid:
        return "请输入目标 WiFi 名称"

    password = target_password or ""
    if any(ch == _INVALID_PASSWORD_CHARS or ord(ch) < 32 or ord(ch) == 127
           for ch in password):
        return "WiFi 密码不能包含英文双引号或控制字符"
    if password and len(password) < 8:
        return "WiFi 密码至少 8 位；开放网络请留空密码"
    if len(password) > 63:
        return "WiFi 密码最多 63 位"
    return None


def _process_device(device, target_ssid, target_password, deadline, log):
    """
    单台车的完整流程：断网 → 连 AP → 等 DHCP/探测 HTTP → 设备信息 → 扫描 → 下发配置。
    若小车已连着目标 WiFi，则跳过扫描/下发，只记录 IP。
    Returns:
        dict: {"ip": 内网 IP（或 "获取中..."）, "was_online": 配网前是否已在线}
    Raises:
        RuntimeError / requests 异常：任何一步失败
    """
    def check_deadline():
        if time.time() > deadline:
            raise RuntimeError(f"单台配网超过 {config.PER_DEVICE_TIMEOUT} 秒，已跳过")

    ap_name = device["ap_name"]

    log("  步骤1: 断开当前 WiFi 连接...")
    wifi_manager.disconnect()
    check_deadline()

    log(f"  步骤2: 连接小车 AP 热点: {ap_name}")
    wifi_manager.connect_ap(ap_name, log_callback=log)
    check_deadline()

    log("  步骤3: 探测小车 HTTP 接口...")
    car_api.probe_car(log_callback=log)
    check_deadline()

    # 设备信息：AP 网卡 MAC（wlan0），老固件没有此接口时留空
    mac = car_api.get_system_mac()
    if mac:
        device["mac"] = mac
        log(f"  设备 MAC: {mac}")
    check_deadline()

    # 固件版本（老固件可能没有该接口）
    version = ota_package.normalize_version(
        (car_api.get_ota_version() or {}).get("version") or "")
    if version:
        data_manager.update_car_version(device, version)
        log(f"  固件版本: {version}")
    check_deadline()

    # 预检：小车是否已连着目标 WiFi（是则跳过配网，只记录 IP）
    status = car_api.get_wifi_status()
    if is_online_for_target(status, target_ssid):
        log(f"  小车已在目标 WiFi，跳过配网（当前 IP: {status['ip']}）")
        data_manager.update_reachability(
            device, True, note="配网时确认（已在目标 WiFi）")
        return {"ip": status["ip"], "was_online": True}
    check_deadline()

    log("  步骤4: 让小车扫描周边 WiFi...")
    scan_data = car_api.scan_wifi_from_car(log_callback=log)
    check_deadline()

    target_found = any(
        net.get("ssid") == target_ssid for net in scan_data.get("list", [])
    )
    if not target_found:
        raise RuntimeError(
            f"小车看不到目标 WiFi '{target_ssid}'，"
            f"请确认小车在教室内、WiFi 名称正确且是 2.4G 频段"
        )
    log(f"  目标 WiFi '{target_ssid}' 在小车扫描范围内")

    log("  步骤5: 向小车发送 WiFi 配置...")
    lan_ip = car_api.send_wifi_config(
        ssid=target_ssid,
        password=target_password,
        log_callback=log,
    )
    check_deadline()

    # 接口在“仅关联成功”时就返回，可能带回旧地址：再等它稳定一次
    stable_ip = car_api.wait_stable_ip(log_callback=log)
    if stable_ip:
        if stable_ip != lan_ip:
            log(f"  IP 已稳定为 {stable_ip}（接口当时返回 {lan_ip}）")
        lan_ip = stable_ip
        data_manager.update_reachability(
            device, True, note="配网时经小车热点确认")
    else:
        log("  未能确认稳定 IP，先记录接口返回值")
        data_manager.update_ip_fix(device, "未确认（接口返回值未经稳定校验）")

    log(f"  小车返回内网 IP: {lan_ip}")
    return {"ip": lan_ip, "was_online": False}


def _resolve_lan_macs(devices, log):
    """
    用 ARP 反查本次成功设备在目标网络里的 MAC（尽力而为，失败不影响结果）。

    只处理本次 success、IP 有效（非 AP 地址/占位值）、尚无 lan_mac 的设备。
    """
    targets = [d for d in devices
               if d.get("status") == "success"
               and not d.get("lan_mac")
               and is_valid_lan_ip((d.get("lan_ip") or "").strip())]
    if not targets:
        return

    log(f"开始获取 {len(targets)} 台车的内网 MAC（ARP）...")
    ok = 0
    for device in targets:
        ip = device["lan_ip"].strip()
        mac = wifi_manager.resolve_mac_via_arp(ip)
        if mac:
            device["lan_mac"] = mac
            ok += 1
            log(f"  {ip} → {mac}")
        else:
            log(f"  {ip} 未取到内网 MAC")
    log(f"内网 MAC 获取完成: {ok}/{len(targets)} 台")


def is_valid_lan_ip(ip):
    """是否是有效的内网 IP（排除小车 AP 自身地址与“获取中...”占位值）。"""
    return bool(ip) and ip != config.ROBOT_DEFAULT_IP and ip != car_api.IP_PENDING_TEXT


def run_batch(devices, target_ssid, target_password,
              on_device_start=None, on_device_done=None,
              on_log=None, on_progress=None, on_complete=None,
              cancel_check=None, on_status=None):
    """
    串行执行批量配网流程
    每台设备: 断网 → 连 AP → 等 DHCP+探测 HTTP → 扫描 → 下发配置 → 更新状态 → 断开 AP
    单台失败自动重试一次；每台有 PER_DEVICE_TIMEOUT 总时限。

    Args:
        devices: list[dict] 设备列表（会被原地修改）
        target_ssid: 目标局域网 SSID
        target_password: 目标局域网密码
        on_device_start(device): 开始处理某台设备时的回调
        on_device_done(device): 处理完某台设备后的回调
        on_log(message): 日志回调
        on_progress(current, total): 进度回调
        on_complete(success_count, fail_count, online_count): 全部完成回调
        cancel_check(): 返回 True 表示用户取消了操作
        on_status(text): 收尾阶段（恢复本机网络/查 MAC）的状态文字回调，
            这段可能空转 10~20 秒，界面需要说明在等什么
    """
    def log(msg):
        data_manager.write_log(msg)
        if on_log:
            on_log(msg)

    # 筛选需要处理的设备（未忽略、且未在本次目标 WiFi 上配网成功过的）
    pending = select_pending(devices, target_ssid)
    total = len(pending)
    ignored_count = sum(1 for d in devices if d.get("ignored"))

    if total == 0:
        log("没有需要配网的设备")
        if on_complete:
            on_complete(0, 0, 0)
        return

    scope = f"开始批量配网，共 {total} 台设备待处理"
    if ignored_count:
        scope += f"（已忽略 {ignored_count} 台）"
    log(scope)
    start_time = time.time()

    success_count = 0
    fail_count = 0
    online_count = 0

    for idx, device in enumerate(pending):
        if cancel_check and cancel_check():
            log("用户取消了操作，停止配网")
            break

        ap_name = device["ap_name"]
        log(f"[{idx+1}/{total}] 开始处理: {ap_name}")

        if on_device_start:
            on_device_start(device)
        if on_progress:
            on_progress(idx + 1, total)

        device_start_time = time.time()
        deadline = device_start_time + config.PER_DEVICE_TIMEOUT
        last_error = None
        result = None

        for attempt in range(1, _ATTEMPTS_PER_DEVICE + 1):
            try:
                result = _process_device(device, target_ssid, target_password, deadline, log)
                last_error = None
                break
            except Exception as e:
                last_error = e
                elapsed = time.time() - device_start_time
                log(f"  第{attempt}次尝试失败（{elapsed:.1f}s）: {e}")
                try:
                    wifi_manager.disconnect()
                    time.sleep(1)
                except Exception:
                    pass
                if attempt < _ATTEMPTS_PER_DEVICE and not (cancel_check and cancel_check()):
                    log("  自动重试一次...")
                    time.sleep(3)

        if last_error is None:
            elapsed = time.time() - device_start_time
            lan_ip = result["ip"]
            was_online = bool(result.get("was_online"))
            if was_online:
                online_count += 1
                status_msg = f"已在线（目标 WiFi），获取IP {lan_ip}，耗时 {elapsed:.1f}s"
                log(f"  ✓ 已在线 [{ap_name}] → {lan_ip} (耗时 {elapsed:.1f}s)")
            else:
                status_msg = f"配网完成，获取IP {lan_ip}，耗时 {elapsed:.1f}s"
                log(f"  ✓ 配网成功 [{ap_name}] → {lan_ip} (耗时 {elapsed:.1f}s)")
            data_manager.update_device_status(
                device,
                status="success",
                lan_ip=lan_ip,
                mac=device.get("mac", ""),
                was_online=was_online,
                configured_ssid=target_ssid,
                log_msg=status_msg,
            )
            success_count += 1
        else:
            elapsed = time.time() - device_start_time
            data_manager.update_device_status(
                device,
                status="failed",
                log_msg=f"配网失败: {last_error}",
            )
            fail_count += 1
            log(f"  ✗ 配网失败 [{ap_name}]: {last_error} (耗时 {elapsed:.1f}s)")

        # 断开小车 AP 热点
        try:
            log("  断开小车 AP 热点")
            wifi_manager.disconnect()
            time.sleep(0.5)
        except Exception:
            pass

        if on_device_done:
            on_device_done(device)

    total_elapsed = time.time() - start_time
    summary = f"批量配网完成: 成功 {success_count} 台"
    if online_count:
        summary += f"（已在线 {online_count} 台）"
    summary += f", 失败 {fail_count} 台, 总耗时 {total_elapsed:.1f}s"
    log(summary)

    # 本机连接目标 WiFi，成功后用 ARP 反查各车在目标网络里的 MAC（尽力而为）
    if on_status:
        on_status("正在恢复电脑网络连接...")
    try:
        log(f"本机连接目标 WiFi: {target_ssid}...")
        wifi_manager.connect_to_wifi(target_ssid, target_password)
        log(f"本机已连接至 {target_ssid}")
        if on_status:
            on_status("正在查询各车内网 MAC...")
        _resolve_lan_macs(pending, log)
        # 配网接口返回的 IP 可能滞后/过期：连回教室网络后按 MAC 再核一遍
        if on_status:
            on_status("正在按 MAC 校正各车 IP...")
        ip_fix_service.fix_devices(
            pending,
            on_log=log,
            on_device_done=on_device_done,
            cancel_check=cancel_check,
        )
    except Exception as e:
        log(f"本机连接目标 WiFi 失败，跳过内网 MAC 获取与 IP 校正: {e}")

    if on_complete:
        on_complete(success_count, fail_count, online_count)
