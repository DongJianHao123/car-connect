"""
批量配网业务模块 — 串行编排每台小车的配网流程
在独立线程中运行，通过回调函数与 GUI 通信
"""
import time
import traceback
import config
import wifi_manager
import data_manager
import car_api


def run_batch(devices, target_ssid, target_password,
              on_device_start=None, on_device_done=None,
              on_log=None, on_progress=None, on_complete=None,
              cancel_check=None):
    """
    串行执行批量配网流程
    每台设备: 断开当前WiFi → 连接小车AP → 小车扫描WiFi → 发WiFi配置 → 接收IP → 更新状态 → 断开AP

    Args:
        devices: list[dict] 设备列表（会被原地修改）
        target_ssid: 目标局域网 SSID
        target_password: 目标局域网密码
        on_device_start(device): 开始处理某台设备时的回调
        on_device_done(device): 处理完某台设备后的回调
        on_log(message): 日志回调
        on_progress(current, total): 进度回调
        on_complete(success_count, fail_count): 全部完成回调
        cancel_check(): 返回 True 表示用户取消了操作
    """
    def log(msg):
        data_manager.write_log(msg)
        if on_log:
            on_log(msg)

    # 筛选需要处理的设备（未处理或失败，不包含已成功的）
    pending = [d for d in devices if d.get("status") != "success"]
    total = len(pending)

    if total == 0:
        log("没有需要配网的设备")
        if on_complete:
            on_complete(0, 0)
        return

    log(f"开始批量配网，共 {total} 台设备待处理")
    start_time = time.time()

    success_count = 0
    fail_count = 0

    for idx, device in enumerate(pending):
        # 检查是否取消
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
        lan_ip = ""

        try:
            # 步骤1: 断开当前 WiFi
            log(f"  步骤1: 断开当前 WiFi 连接...")
            wifi_manager.disconnect()
            time.sleep(1)

            # 步骤2: 连接小车 AP 热点
            log(f"  步骤2: 连接小车 AP 热点: {ap_name}")
            wifi_manager.connect_ap(ap_name)

            # 步骤3: 让小车扫描周边 WiFi
            log(f"  步骤3: 让小车扫描周边 WiFi...")
            scan_data = car_api.scan_wifi_from_car(
                robot_ip=config.ROBOT_DEFAULT_IP,
                log_callback=log,
            )
            # 检查目标 WiFi 是否在扫描列表中
            target_found = any(
                net.get("ssid") == target_ssid
                for net in scan_data.get("list", [])
            )
            if target_found:
                log(f"  目标 WiFi '{target_ssid}' 在小车扫描范围内")
            else:
                log(f"  警告: 目标 WiFi '{target_ssid}' 未出现在小车扫描列表中")

            # 步骤4: 向小车发送 WiFi 配置
            log(f"  步骤4: 向小车发送 WiFi 配置...")
            lan_ip = car_api.send_wifi_config(
                robot_ip=config.ROBOT_DEFAULT_IP,
                ssid=target_ssid,
                password=target_password,
                log_callback=log,
            )
            log(f"  小车返回内网 IP: {lan_ip}")

            # 步骤5: 更新状态为成功
            elapsed = time.time() - device_start_time
            data_manager.update_device_status(
                device,
                status="success",
                lan_ip=lan_ip,
                log_msg=f"配网完成，获取IP {lan_ip}，耗时 {elapsed:.1f}s",
            )
            success_count += 1
            log(f"  ✓ 配网成功 [{ap_name}] → {lan_ip} (耗时 {elapsed:.1f}s)")

        except Exception as e:
            elapsed = time.time() - device_start_time
            error_msg = str(e)
            data_manager.update_device_status(
                device,
                status="failed",
                log_msg=f"配网失败: {error_msg}",
            )
            fail_count += 1
            log(f"  ✗ 配网失败 [{ap_name}]: {error_msg}")
            traceback.print_exc()

        # 步骤6: 断开小车 AP 热点
        try:
            log(f"  步骤6: 断开小车 AP 热点")
            wifi_manager.disconnect()
            time.sleep(0.5)
        except Exception:
            pass

        if on_device_done:
            on_device_done(device)

    total_elapsed = time.time() - start_time
    summary = f"批量配网完成: 成功 {success_count} 台, 失败 {fail_count} 台, 总耗时 {total_elapsed:.1f}s"
    log(summary)

    # 步骤7: 本机连接目标 WiFi
    try:
        log(f"本机连接目标 WiFi: {target_ssid}...")
        wifi_manager.connect_to_wifi(target_ssid, target_password)
        log(f"本机已连接至 {target_ssid}")
    except Exception as e:
        log(f"本机连接目标 WiFi 失败: {e}")

    if on_complete:
        on_complete(success_count, fail_count)
