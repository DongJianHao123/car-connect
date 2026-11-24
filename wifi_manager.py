"""
WiFi 管理模块 — 封装 Windows WiFi 操作
通过 subprocess 调用 netsh wlan 命令实现扫描、连接、断开、获取 IP
通过 ctypes 调用 WlanScan API 主动触发 WiFi 刷新
"""
import ctypes
from ctypes import wintypes
import socket
import subprocess
import sys
import re
import time
import os
import tempfile
import config

# 打包成无控制台的 exe（--noconsole）后，每启动一次 netsh/ipconfig 这类控制台程序，
# 系统都会给子进程新建一个控制台窗口 → 屏幕上闪黑框（ipconfig /renew 要等几秒，最明显）。
# CREATE_NO_WINDOW 让子进程完全不创建窗口；非 Windows 下传 0 无影响。
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# ==================== WlanScan 触发的结构体 ====================
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]

class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", GUID),
        ("strInterfaceDescription", wintypes.WCHAR * 256),
        ("isState", wintypes.DWORD),
    ]

class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wintypes.DWORD),
        ("dwIndex", wintypes.DWORD),
        ("InterfaceInfo", WLAN_INTERFACE_INFO * 1),
    ]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [
        ("uSSIDLength", wintypes.ULONG),
        ("ucSSID", ctypes.c_ubyte * 32),
    ]


class WLAN_AVAILABLE_NETWORK(ctypes.Structure):
    _fields_ = [
        ("strProfileName", wintypes.WCHAR * 256),
        ("dot11Ssid", DOT11_SSID),
        ("dot11BssType", wintypes.DWORD),
        ("uNumberOfBssids", wintypes.ULONG),
        ("bNetworkConnectable", wintypes.BOOL),
        ("wlanNotConnectableReason", wintypes.DWORD),
        ("uNumberOfPhyTypes", wintypes.ULONG),
        ("dot11PhyTypes", wintypes.DWORD * 8),
        ("bMorePhyTypes", wintypes.BOOL),
        ("wlanSignalQuality", wintypes.ULONG),
        ("bSecurityEnabled", wintypes.BOOL),
        ("dot11DefaultAuthAlgorithm", wintypes.DWORD),
        ("dot11DefaultCipherAlgorithm", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("dwReserved", wintypes.DWORD),
    ]


class WLAN_AVAILABLE_NETWORK_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wintypes.DWORD),
        ("dwIndex", wintypes.DWORD),
        ("Network", WLAN_AVAILABLE_NETWORK * 1),
    ]


def trigger_wifi_scan():
    """
    调用 Windows WlanScan API 主动触发 WiFi 扫描刷新
    效果等同于打开 WiFi 控制面板
    Returns:
        bool: 触发成功返回 True
    """
    try:
        wlanapi = ctypes.windll.wlanapi
        WLAN_CLIENT_VERSION_VISTA = 2

        # 打开 WLAN 句柄
        h_client = wintypes.HANDLE()
        negotiated = wintypes.DWORD()
        ret = wlanapi.WlanOpenHandle(
            WLAN_CLIENT_VERSION_VISTA, None,
            ctypes.byref(negotiated), ctypes.byref(h_client)
        )
        if ret != 0:
            return False

        try:
            # 获取无线网卡列表
            p_iface_list = ctypes.c_void_p()
            ret = wlanapi.WlanEnumInterfaces(h_client, None, ctypes.byref(p_iface_list))
            if ret != 0:
                return False

            try:
                # 取第一个无线网卡，触发扫描
                iface_list = ctypes.cast(p_iface_list, ctypes.POINTER(WLAN_INTERFACE_INFO_LIST))
                if iface_list.contents.dwNumberOfItems > 0:
                    iface_guid = iface_list.contents.InterfaceInfo[0].InterfaceGuid
                    wlanapi.WlanScan(h_client, ctypes.byref(iface_guid), None, None, None)
            finally:
                wlanapi.WlanFreeMemory(p_iface_list)
        finally:
            wlanapi.WlanCloseHandle(h_client, None)

        return True
    except Exception:
        return False

# 开放式热点（无密码）的 WLAN 配置文件模板
_WLAN_PROFILE_TEMPLATE_OPEN = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
    <name>{ssid}</name>
    <SSIDConfig>
        <SSID>
            <name>{ssid}</name>
        </SSID>
    </SSIDConfig>
    <connectionType>ESS</connectionType>
    <connectionMode>manual</connectionMode>
    <MSM>
        <security>
            <authEncryption>
                <authentication>open</authentication>
                <encryption>none</encryption>
            </authEncryption>
        </security>
    </MSM>
</WLANProfile>"""

# 加密热点（WPA2-PSK）的 WLAN 配置文件模板
_WLAN_PROFILE_TEMPLATE_SECURED = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
    <name>{ssid}</name>
    <SSIDConfig>
        <SSID>
            <name>{ssid}</name>
        </SSID>
    </SSIDConfig>
    <connectionType>ESS</connectionType>
    <connectionMode>auto</connectionMode>
    <MSM>
        <security>
            <authEncryption>
                <authentication>WPA2PSK</authentication>
                <encryption>AES</encryption>
                <useOneX>false</useOneX>
            </authEncryption>
            <sharedKey>
                <keyType>passPhrase</keyType>
                <protected>false</protected>
                <keyMaterial>{password}</keyMaterial>
            </sharedKey>
        </security>
    </MSM>
</WLANProfile>"""

def _parse_network_ssids(output):
    """
    从 `netsh wlan show networks` 输出解析 SSID 列表（纯函数）。

    按行首锚定 "SSID N :"，避免把 BSSID 行收进来；隐藏网络是空值，
    直接跳过（旧正则把 'SSID 5 : ' 后面的换行也吞掉，会造出假 SSID）。
    """
    names = []
    for line in output.replace("\r\n", "\n").splitlines():
        match = re.match(r"\s*SSID\s+\d+\s*:(.*)$", line)
        if not match:
            continue
        name = match.group(1).strip()
        if name:
            names.append(name)
    return names


def _decode_ssid_bytes(raw):
    """把 WLAN API 返回的 SSID 原始字节解码成字符串（NUL 截断，UTF-8）。"""
    if not raw:
        return ""
    raw = bytes(raw).split(b"\x00", 1)[0]
    return raw.decode("utf-8", errors="replace")


def _read_ssids_via_wlanapi():
    """
    用 Windows WLAN API 直接读缓存里的可见 WiFi 列表（毫秒级）。

    `netsh wlan show networks` 要启动进程、偶尔会卡几秒到十几秒（单次
    subprocess 超时 10s，多次叠加就能超过半分钟）。WlanGetAvailableNetworkList
    只读内存缓存，长尾可控；SSID 是原始字节，按 UTF-8 解码能正确还原中文
    （netsh 输出按 GBK 解码会乱码）。

    Returns:
        list[str] | None: SSID 列表；API 不可用/失败返回 None（调用方回退 netsh）
    """
    if sys.platform != "win32":
        return None
    try:
        wlanapi = ctypes.windll.wlanapi
        h_client = wintypes.HANDLE()
        negotiated = wintypes.DWORD()
        ret = wlanapi.WlanOpenHandle(
            2, None, ctypes.byref(negotiated), ctypes.byref(h_client))
        if ret != 0:
            return None
        try:
            p_iface_list = ctypes.c_void_p()
            ret = wlanapi.WlanEnumInterfaces(h_client, None, ctypes.byref(p_iface_list))
            if ret != 0:
                return None
            try:
                iface_list = ctypes.cast(
                    p_iface_list, ctypes.POINTER(WLAN_INTERFACE_INFO_LIST))
                if iface_list.contents.dwNumberOfItems == 0:
                    return []
                iface_guid = iface_list.contents.InterfaceInfo[0].InterfaceGuid
                p_network_list = ctypes.c_void_p()
                ret = wlanapi.WlanGetAvailableNetworkList(
                    h_client, ctypes.byref(iface_guid), 0, None,
                    ctypes.byref(p_network_list))
                if ret != 0:
                    return None
                try:
                    header = ctypes.cast(
                        p_network_list, ctypes.POINTER(WLAN_AVAILABLE_NETWORK_LIST))
                    base = ctypes.cast(p_network_list, ctypes.c_void_p).value
                    array = ctypes.cast(
                        base + WLAN_AVAILABLE_NETWORK_LIST.Network.offset,
                        ctypes.POINTER(WLAN_AVAILABLE_NETWORK))
                    names = []
                    for i in range(header.contents.dwNumberOfItems):
                        ssid = array[i].dot11Ssid
                        name = _decode_ssid_bytes(
                            bytes(ssid.ucSSID[:ssid.uSSIDLength]))
                        if name:
                            names.append(name)
                    return names
                finally:
                    wlanapi.WlanFreeMemory(p_network_list)
            finally:
                wlanapi.WlanFreeMemory(p_iface_list)
        finally:
            wlanapi.WlanCloseHandle(h_client, None)
    except Exception:
        return None


def _read_ssids_via_netsh():
    """
    回退路径：用 `netsh wlan show networks` 读取可见 WiFi（兜底，偶发很慢）。

    Raises:
        RuntimeError: 网卡不可用或命令执行失败
    """
    try:
        result = _run_cmd(
            ["netsh", "wlan", "show", "networks"],
            config.WIFI_SCAN_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("WiFi 扫描超时，请检查网卡状态")
    except FileNotFoundError:
        raise RuntimeError("未找到 netsh 命令，请确认当前系统为 Windows")

    if result.returncode != 0:
        raise RuntimeError(f"WiFi 扫描失败: {result.stderr.strip()}")
    return _parse_network_ssids(result.stdout)


def _read_visible_ssids():
    """
    读取 Windows 当前缓存的可见 WiFi 列表。

    优先走 WLAN API（快、不会卡）；API 不可用时才回退 netsh。
    API 返回空列表表示"确实没有可见网络"，此时不再走慢的 netsh。
    """
    names = _read_ssids_via_wlanapi()
    if names is not None:
        return names
    return _read_ssids_via_netsh()


def _poll_scan(read_ssids, is_match, trigger, timeout,
               poll_interval=None, retrigger_interval=None,
               clock=None, sleep=None, on_update=None, settle=None,
               log=None):
    """
    触发一次扫描后轮询可见列表，发现匹配项即回调/返回（纯函数，便于测试）。

    固定 sleep 再读一次太慢：Windows 缓存通常 1 秒左右刷新完成，
    但有时要等下一轮扫描。轮询可以在结果出现的第一时间取到；
    长时间没结果就按 retrigger_interval 再触发一次（Windows 有扫描节流）。

    Args:
        on_update: 可选回调 f(list[str])；匹配结果每次变化时调用（含首次
                   空快照），供 GUI 渐进刷新。
        settle: 发现首批匹配后继续等待补全的时间（秒）。None 表示一出现
                匹配就返回（旧行为）；设置后给晚到的热点留一个补全窗口。
        log: 可选回调 f(str)；记录扫描参数、每次触发、结果变化和结束原因，
             用于排错（GUI 接到日志台/日志文件）。

    Returns:
        list[str]: 匹配项（升序去重）；超时返回 []
    """
    poll_interval = config.WIFI_SCAN_POLL_INTERVAL if poll_interval is None else poll_interval
    retrigger_interval = (config.WIFI_SCAN_RETRIGGER_INTERVAL
                          if retrigger_interval is None else retrigger_interval)
    clock = time.monotonic if clock is None else clock
    sleep = time.sleep if sleep is None else sleep

    def emit(message):
        if log is not None:
            log(message)

    def brief(names):
        shown = "、".join(names[:8])
        return shown + ("…" if len(names) > 8 else "")

    settle_desc = "关闭" if settle is None else "%gs" % settle
    emit("扫描参数: 超时 %gs，补全窗口 %s，轮询 %gs"
         % (timeout, settle_desc, poll_interval))

    ok = trigger()
    start = clock()
    deadline = start + timeout
    last_trigger = start
    last_snapshot = None
    first_match_at = None
    first_read_ms = None
    trigger_count = 1
    emit("触发 WLAN 扫描 #1 @ 0.00s（%s）"
         % ("成功" if ok is not False else "失败"))

    while True:
        read_started = clock()
        try:
            names = read_ssids()
        except Exception as exc:
            emit("读取可见列表失败: %r" % (exc,))
            raise
        matched = sorted({s for s in names if is_match(s)})
        now = clock()
        if first_read_ms is None:
            first_read_ms = (now - read_started) * 1000
            emit("首次读取可见列表: %.2fms，可见 %d 个，匹配 %d 个"
                 % (first_read_ms, len(names), len(matched)))

        if matched != last_snapshot:
            previous = last_snapshot or []
            added = [s for s in matched if s not in previous]
            removed = [s for s in previous if s not in matched]
            last_snapshot = matched
            if matched and first_match_at is None:
                first_match_at = now
            if on_update is not None:
                on_update(matched)
            if added or removed:
                parts = ["%d 个" % len(matched)]
                if added:
                    parts.append("新增 %d: %s" % (len(added), brief(added)))
                if removed:
                    parts.append("消失 %d: %s" % (len(removed), brief(removed)))
                emit("结果更新 @ %.2fs: %s" % (now - start, "，".join(parts)))

        if matched and (settle is None or now - first_match_at >= settle):
            emit("扫描结束（补全窗口已到）: 总耗时 %.2fs，最终 %d 个"
                 % (now - start, len(matched)))
            return matched
        if now >= deadline:
            emit("扫描结束（超时 %gs）: 总耗时 %.2fs，最终 %d 个"
                 % (timeout, now - start, len(matched)))
            return matched
        if now - last_trigger >= retrigger_interval:
            ok = trigger()
            trigger_count += 1
            last_trigger = now
            emit("触发 WLAN 扫描 #%d @ %.2fs（%s）"
                 % (trigger_count, now - start,
                    "成功" if ok is not False else "失败"))
        sleep(poll_interval)


def scan_networks(on_update=None, log=None):
    """
    扫描周边 WiFi 网络，过滤匹配 AP_PREFIX 前缀的设备

    先读缓存并回调（已有结果几乎立即出现），再触发扫描持续补全：
    发现首批匹配后最多再等 WIFI_SCAN_SETTLE 秒，完全没发现则等
    WIFI_SCAN_TIMEOUT 秒。
    Args:
        on_update: 可选回调 f(list[str])，匹配结果变化时调用（用于渐进刷新）
        log: 可选回调 f(str)，扫描过程诊断日志
    Returns:
        list[str]: 匹配前缀的热点名称列表（已升序排序）
    Raises:
        RuntimeError: 网卡不可用或命令执行失败
    """
    return _poll_scan(
        read_ssids=_read_visible_ssids,
        is_match=lambda s: s.startswith(config.AP_PREFIX),
        trigger=trigger_wifi_scan,
        timeout=config.WIFI_SCAN_TIMEOUT,
        on_update=on_update,
        settle=config.WIFI_SCAN_SETTLE,
        log=log,
    )


# 看起来像 MAC 的条目（部分环境下 Windows 会把 BSSID 混进可见网络列表）
_MAC_LIKE_RE = re.compile(r"^([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$")


def _filter_network_names(names):
    """去重排序并剔除 MAC 形态的条目（纯函数，便于测试）。"""
    return [s for s in sorted(set(names)) if not _MAC_LIKE_RE.match(s)]


def scan_all_networks(on_update=None, log=None):
    """
    扫描周边所有 WiFi 网络（不过滤），用于目标 WiFi 下拉选择

    先回调缓存结果（下拉框立即有内容），再触发扫描补全；发现首批结果后
    最多再等 settle 秒，完全没有可见网络时最多等 3 秒。
    Args:
        on_update: 可选回调 f(list[str])，网络列表变化时调用
        log: 可选回调 f(str)，扫描过程诊断日志
    Returns:
        list[str]: 所有 SSID 列表（已去重排序）
    """
    def emit(names):
        if on_update is not None:
            on_update(_filter_network_names(names))

    try:
        ssids = _poll_scan(
            read_ssids=_read_visible_ssids,
            is_match=lambda s: True,
            trigger=trigger_wifi_scan,
            timeout=min(3.0, config.WIFI_SCAN_TIMEOUT),
            on_update=emit if on_update is not None else None,
            settle=config.WIFI_SCAN_SETTLE,
            log=log,
        )
    except RuntimeError:
        return []

    return _filter_network_names(ssids)


def _run_cmd(args, timeout):
    """统一执行 netsh/ipconfig，GBK 解码（中文 Windows 输出），且不弹控制台窗口"""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="gbk",
        errors="replace",
        creationflags=_CREATE_NO_WINDOW,
    )


def get_wlan_adapter_name():
    """
    读取无线网卡名称（中文系统通常为 "WLAN"，也可能是 "Wi-Fi"/"无线网络连接"）
    Returns:
        str: 网卡名称，取不到返回空字符串
    """
    try:
        result = _run_cmd(["netsh", "wlan", "show", "interfaces"], 10)
        match = re.search(r"^\s*(?:名称|Name)\s*:\s*(.+)$", result.stdout, re.MULTILINE)
        if match:
            return match.group(1).strip()
    except Exception:
        pass
    return ""


def renew_dhcp(log_callback=None):
    """
    强制重新获取 DHCP 租约。

    切换 WiFi 后 Windows 经常继续沿用上一个网络的旧 IP（DHCP 服务器已不可达，
    旧租约又没到期），导致连上小车热点后仍然 ping 不通 192.168.4.1。
    先 release 丢弃旧租约，再 renew 向小车 dnsmasq 要新地址；失败不抛异常，
    由后续 IP 轮询 / HTTP 探测兜底。
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    adapter = get_wlan_adapter_name()
    extra = [adapter] if adapter else []
    log(f"    刷新 DHCP 租约{f'（网卡 {adapter}）' if adapter else ''}...")
    for action, timeout in (("release", 10), ("renew", 30)):
        try:
            _run_cmd(["ipconfig", f"/{action}", *extra], timeout)
        except Exception as e:
            log(f"    ipconfig /{action} 未完成: {e}")


def connect_ap(ssid, log_callback=None):
    """
    连接到指定的 WiFi 热点（开放式网络）
    自动创建临时 WLAN 配置文件以支持未保存过的热点，连接后等待 DHCP 并探测 HTTP
    Args:
        ssid: 热点名称
        log_callback: 可选日志回调
    Returns:
        bool: 连接成功返回 True
    Raises:
        RuntimeError: 连接失败、DHCP 未拿到 IP 或小车 HTTP 服务不可达
    """
    def log(msg):
        if log_callback:
            log_callback(msg)
    # 先为开放热点创建临时 WLAN 配置文件
    profile_file = os.path.join(tempfile.gettempdir(), f"_car_connect_{ssid}.xml")
    try:
        xml_content = _WLAN_PROFILE_TEMPLATE_OPEN.format(ssid=ssid)
        with open(profile_file, "w", encoding="utf-8") as f:
            f.write(xml_content)

        # 添加配置文件
        _run_cmd(["netsh", "wlan", "add", "profile", f"filename={profile_file}"], 10)
    except Exception:
        pass
    finally:
        # 清理临时文件
        try:
            os.remove(profile_file)
        except OSError:
            pass

    cmd = ["netsh", "wlan", "connect", f"name={ssid}"]
    last_error = None

    for attempt in range(1, config.WIFI_CONNECT_RETRY + 1):
        try:
            result = _run_cmd(cmd, config.WIFI_CONNECT_INTERVAL + 5)
            output = result.stdout + result.stderr
            # 检查连接结果
            if "已成功" in output or "success" in output.lower() or result.returncode == 0:
                # netsh 返回成功只代表“开始关联”，还要确认真连上了；
                # 有时 Windows 会被已保存的自动连接网络抢回去。
                log("    等待小车热点关联完成...")
                if _wait_ssid(ssid, config.WIFI_AP_ASSOC_WAIT):
                    break
                last_error = "关联后又切回了其它 WiFi（Windows 自动重连），正在重试"
                log(f"    {last_error}")
            else:
                last_error = output.strip() or f"返回码 {result.returncode}"
        except subprocess.TimeoutExpired:
            last_error = f"连接超时 (尝试 {attempt}/{config.WIFI_CONNECT_RETRY})"

        if attempt < config.WIFI_CONNECT_RETRY:
            time.sleep(config.WIFI_CONNECT_INTERVAL)
    else:
        raise RuntimeError(f"连接热点 '{ssid}' 失败: {last_error}")

    # 必须换到小车网段的 IP 再发 HTTP，否则 Windows 会报 WinError 10051
    # （向无法连接的网络尝试套接字操作）。切换网络后先强制刷新 DHCP。
    renew_dhcp(log_callback=log)
    log("    等待 Windows 从热点获取 IP...")
    wait_for_ip(log_callback=log, expected_prefix=_ap_subnet_prefix())
    wait_for_http(config.ROBOT_DEFAULT_IP, config.ROBOT_PORT, log_callback=log)
    return True


def _ap_subnet_prefix():
    """小车热点所在网段前缀，例如 "192.168.4."（由 ROBOT_DEFAULT_IP 推导）"""
    parts = config.ROBOT_DEFAULT_IP.split(".")
    return ".".join(parts[:3]) + "." if len(parts) == 4 else ""


def _wait_ssid(ssid, timeout):
    """轮询确认当前连接的 SSID，避免 netsh 报成功但其实没连上"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if get_current_ssid() == ssid:
            return True
        time.sleep(0.5)
    return False


def disconnect():
    """
    断开当前连接的 WiFi
    Returns:
        bool: 操作成功返回 True
    """
    try:
        _run_cmd(["netsh", "wlan", "disconnect"], 10)
        time.sleep(1)
        return True
    except Exception:
        # 断开连接失败不抛异常，可能本身就没连接
        return True


def connect_to_wifi(ssid, password=""):
    """
    连接到指定的 WiFi 热点（自动判断开放/加密）
    Args:
        ssid: WiFi 名称
        password: WiFi 密码，为空则按开放网络处理
    Returns:
        bool: 连接成功返回 True
    Raises:
        RuntimeError: 连接失败
    """
    # 根据是否有密码选择模板
    if password:
        template = _WLAN_PROFILE_TEMPLATE_SECURED
        xml_content = template.format(ssid=ssid, password=password)
    else:
        template = _WLAN_PROFILE_TEMPLATE_OPEN
        xml_content = template.format(ssid=ssid)

    # 创建临时配置文件
    profile_file = os.path.join(tempfile.gettempdir(), f"_car_target_wifi_{ssid}.xml")
    try:
        with open(profile_file, "w", encoding="utf-8") as f:
            f.write(xml_content)
        _run_cmd(["netsh", "wlan", "add", "profile", f"filename={profile_file}"], 10)
    finally:
        try:
            os.remove(profile_file)
        except OSError:
            pass

    # 连接
    for attempt in range(1, config.WIFI_CONNECT_RETRY + 1):
        try:
            result = _run_cmd(
                ["netsh", "wlan", "connect", f"name={ssid}"],
                config.WIFI_CONNECT_INTERVAL + 5,
            )
            output = result.stdout + result.stderr
            if "已成功" in output or "success" in output.lower() or result.returncode == 0:
                time.sleep(1)
                renew_dhcp()  # 丢掉小车热点的旧租约，换成教室网段的 IP
                try:
                    wait_for_ip(timeout=config.WIFI_IP_WAIT_TIMEOUT)
                except RuntimeError:
                    pass  # 教室 WiFi 可能暂时没发 IP，不影响批量配网结果
                return True
        except subprocess.TimeoutExpired:
            pass

        if attempt < config.WIFI_CONNECT_RETRY:
            time.sleep(config.WIFI_CONNECT_INTERVAL)

    raise RuntimeError(f"连接目标 WiFi '{ssid}' 失败")


_ARP_MAC_RE = re.compile(r"(?:[0-9a-fA-F]{2}[-:]){5}[0-9a-fA-F]{2}")
# Windows 占位/组播 MAC，ARP 表里常见但不是真实网卡
_ARP_FAKE_MACS = ("ff:ff:ff:ff:ff:ff",)


def _parse_arp_mac(output, ip):
    """
    从 `arp -a <ip>` 输出里取该 IP 的 MAC（纯函数，便于测试）。
    Returns:
        str: "aa:bb:cc:dd:ee:ff"（小写冒号分隔）；找不到返回空字符串
    """
    ip_re = re.compile(rf"(?<![\d.]){re.escape(ip)}(?![\d.])")
    for line in output.replace("\r\n", "\n").splitlines():
        if not ip_re.search(line):
            continue
        match = _ARP_MAC_RE.search(line)
        if not match:
            continue
        mac = match.group(0).replace("-", ":").lower()
        if mac in _ARP_FAKE_MACS or mac.startswith("01:00:5e"):
            continue
        return mac
    return ""


def resolve_mac_via_arp(ip, log_callback=None):
    """
    用 ARP 反查某个 IP 的 MAC（电脑需已连在同一二层网络）。

    先 ping 一下触发 ARP 解析，再查 arp 表；查不到返回空字符串。
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    try:
        _run_cmd(["ping", "-n", "1", "-w", "500", ip], 5)
    except Exception:
        pass
    try:
        result = _run_cmd(["arp", "-a", ip], 5)
    except Exception as e:
        log(f"    查询 ARP 失败: {e}")
        return ""
    return _parse_arp_mac(result.stdout, ip)


def _parse_wlan_ipv4(output):
    """
    从 ipconfig 输出里取出无线网卡的 IPv4 地址（纯函数，便于测试）。

    按"适配器段落标题"切分输出（标题行顶格、以冒号结尾）。系统可能同时存在
    多个无线段落（例如 Wi-Fi Direct 虚拟适配器 "无线局域网适配器 本地连接* 1:"，
    排在真网卡前面且没有 IPv4），所以逐个段落检查，取第一个真正带 IPv4 的。
    Returns:
        str: IP 地址；没有返回空字符串
    """
    output = output.replace("\r\n", "\n")
    for match in re.finditer(
        r"^(\S[^\n]*):\n(.*?)(?=^\S[^\n]*:\n|\Z)", output, re.MULTILINE | re.DOTALL
    ):
        name, body = match.group(1), match.group(2)
        if not name.startswith(("无线局域网适配器", "Wi-Fi", "Wireless LAN adapter")):
            continue
        ip_match = re.search(r"IPv4 地址[^:]*:\s*([\d.]+)", body)
        if not ip_match:
            # 备选：英文系统 "IPv4 Address"
            ip_match = re.search(r"IPv4 Address[^:]*:\s*([\d.]+)", body)
        if ip_match:
            return ip_match.group(1)
    return ""


def get_interface_ip():
    """
    获取当前无线网卡分配的 IPv4 地址
    Returns:
        str: IP 地址字符串，未获取到返回空字符串
    """
    try:
        result = _run_cmd(["ipconfig"], 10)
        return _parse_wlan_ipv4(result.stdout)
    except Exception:
        return ""


def wait_for_ip(timeout=None, log_callback=None, expected_prefix=None):
    """
    轮询等待无线网卡获取到有效的 IPv4 地址
    Args:
        timeout: 超时时间（秒），默认使用 config.WIFI_IP_WAIT_TIMEOUT
        log_callback: 可选日志回调，用于输出每次轮询的 IP 检测结果
        expected_prefix: 只接受以此开头的 IP（如 "192.168.4."），
                         用于排除上一个网络残留的旧租约
    Returns:
        str: 获取到的 IP 地址
    Raises:
        RuntimeError: 超时未获取到有效 IP
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    if timeout is None:
        timeout = config.WIFI_IP_WAIT_TIMEOUT

    start = time.time()
    attempt = 0
    while time.time() - start < timeout:
        attempt += 1
        ip = get_interface_ip()
        elapsed = time.time() - start

        if ip:
            if ip.startswith("169.254"):
                log(f"    第{attempt}次检测 [{elapsed:.1f}s]: {ip} (链路本地地址，无DHCP)")
            elif ip.startswith("0."):
                log(f"    第{attempt}次检测 [{elapsed:.1f}s]: {ip} (无效IP)")
            elif expected_prefix and not ip.startswith(expected_prefix):
                log(f"    第{attempt}次检测 [{elapsed:.1f}s]: {ip} (不是小车网段，等待新租约)")
            else:
                log(f"    第{attempt}次检测 [{elapsed:.1f}s]: {ip} (有效)")
                return ip
        else:
            log(f"    第{attempt}次检测 [{elapsed:.1f}s]: 未获取到 IP")

        time.sleep(config.WIFI_IP_CHECK_INTERVAL)

    target = f" {expected_prefix}x" if expected_prefix else ""
    raise RuntimeError(
        f"等待 DHCP 分配 IP 超时 ({timeout}秒)，没拿到{target}地址；请确认小车热点已连上"
    )


def wait_for_http(host=None, port=None, retries=None, log_callback=None):
    """
    拿到 IP 后再探测小车 HTTP 服务（TCP 连接 80 端口）。
    只等 IP 不探测时，Windows 偶发“向一个无法连接的网络尝试套接字操作”(10051)。
    Args:
        host: 小车 IP，默认 config.ROBOT_DEFAULT_IP
        port: 端口，默认 config.ROBOT_PORT
        retries: 探测次数，默认 config.CAR_HTTP_PROBE_RETRY
        log_callback: 可选日志回调
    Returns:
        bool: 可达返回 True
    Raises:
        RuntimeError: 超过探测次数仍不可达
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    if host is None:
        host = config.ROBOT_DEFAULT_IP
    if port is None:
        port = config.ROBOT_PORT
    if retries is None:
        retries = config.CAR_HTTP_PROBE_RETRY

    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            with socket.create_connection((host, port), timeout=config.CAR_HTTP_PROBE_TIMEOUT):
                log(f"    小车 HTTP 服务可达 ({host}:{port})")
                return True
        except OSError as e:
            last_error = str(e)
            if attempt < retries:
                time.sleep(config.CAR_HTTP_PROBE_INTERVAL)
    raise RuntimeError(
        f"连上小车热点后无法访问 http://{host}:{port}（{last_error}），请重试或检查小车是否死机"
    )


def get_current_ssid():
    """
    获取当前连接的 WiFi 名称
    Returns:
        str: SSID 名称，未连接返回空字符串
    """
    try:
        result = _run_cmd(["netsh", "wlan", "show", "interfaces"], 10)
        # 必须锚定行首，否则会先匹配到 BSSID 行
        match = re.search(r"^\s*SSID\s*:\s*(.+)$", result.stdout, re.MULTILINE)
        if match:
            ssid = match.group(1).strip()
            return ssid
        return ""
    except Exception:
        return ""
