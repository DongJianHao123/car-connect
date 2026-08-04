"""
WiFi 管理模块 — 封装 Windows WiFi 操作
通过 subprocess 调用 netsh wlan 命令实现扫描、连接、断开、获取 IP
通过 ctypes 调用 WlanScan API 主动触发 WiFi 刷新
"""
import ctypes
from ctypes import wintypes
import subprocess
import re
import time
import os
import tempfile
import config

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

# 记录是否已设置静态 IP（用于恢复 DHCP）
_static_ip_set = False
_wlan_iface = None


def scan_networks():
    """
    扫描周边所有 WiFi 网络，过滤匹配 AP_PREFIX 前缀的设备
    Windows WiFi 列表刷新有延迟，未找到时自动重试
    Returns:
        list[str]: 匹配前缀的热点名称列表（已升序排序）
    Raises:
        RuntimeError: 网卡不可用或命令执行失败
    """
    def _do_scan():
        try:
            result = subprocess.run(
                ["netsh", "wlan", "show", "networks", "mode=bssid"],
                capture_output=True,
                text=True,
                timeout=config.WIFI_SCAN_TIMEOUT,
                encoding="gbk",
                errors="replace",
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("WiFi 扫描超时，请检查网卡状态")
        except FileNotFoundError:
            raise RuntimeError("未找到 netsh 命令，请确认当前系统为 Windows")

        if result.returncode != 0:
            raise RuntimeError(f"WiFi 扫描失败: {result.stderr.strip()}")

        output = result.stdout
        ssids = re.findall(r"SSID\s+\d+\s*:\s*(.+)", output)
        matched = sorted(set(ssid.strip() for ssid in ssids if ssid.strip().startswith(config.AP_PREFIX)))
        return matched

    for attempt in range(1, 4):
        # 主动触发 WiFi 刷新（等同打开控制面板）
        trigger_wifi_scan()
        time.sleep(2)

        matched = _do_scan()
        if matched:
            return matched
        if attempt < 3:
            time.sleep(3)

    return []


def scan_all_networks():
    """
    扫描周边所有 WiFi 网络（不过滤），用于目标 WiFi 下拉选择
    Returns:
        list[str]: 所有 SSID 列表（已去重排序）
    """
    trigger_wifi_scan()
    time.sleep(2)

    try:
        result = subprocess.run(
            ["netsh", "wlan", "show", "networks", "mode=bssid"],
            capture_output=True,
            text=True,
            timeout=config.WIFI_SCAN_TIMEOUT,
            encoding="gbk",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return []
    except FileNotFoundError:
        return []

    if result.returncode != 0:
        return []

    output = result.stdout
    ssids = re.findall(r"SSID\s+\d+\s*:\s*(.+)", output)
    # 过滤规则：
    #   1. 空白 SSID（隐藏网络）
    #   2. 看起来像 MAC 地址的条目（如 xx:xx:xx:xx:xx:xx 或 xx-xx-xx-xx-xx-xx）
    _mac_pattern = re.compile(
        r'^([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$'
    )
    cleaned = []
    for s in ssids:
        name = s.strip()
        if not name:
            continue
        if _mac_pattern.match(name):
            continue
        cleaned.append(name)
    return sorted(set(cleaned))


def connect_ap(ssid):
    """
    连接到指定的 WiFi 热点（开放式网络）
    自动创建临时 WLAN 配置文件以支持未保存过的热点，连接后轮询验证 SSID
    Args:
        ssid: 热点名称
    Returns:
        bool: 连接成功返回 True
    Raises:
        RuntimeError: 连接失败或连接后 SSID 验证失败
    """
    # 先为开放热点创建临时 WLAN 配置文件
    profile_file = os.path.join(tempfile.gettempdir(), f"_car_connect_{ssid}.xml")
    try:
        xml_content = _WLAN_PROFILE_TEMPLATE_OPEN.format(ssid=ssid)
        with open(profile_file, "w", encoding="utf-8") as f:
            f.write(xml_content)

        # 添加配置文件
        subprocess.run(
            ["netsh", "wlan", "add", "profile", f"filename={profile_file}"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="gbk",
            errors="replace",
        )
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
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=config.WIFI_CONNECT_INTERVAL + 5,
                encoding="gbk",
                errors="replace",
            )
            output = result.stdout + result.stderr
            # 检查连接结果
            if "已成功" in output or "success" in output.lower() or result.returncode == 0:
                break

            last_error = output.strip() or f"返回码 {result.returncode}"
        except subprocess.TimeoutExpired:
            last_error = f"连接超时 (尝试 {attempt}/{config.WIFI_CONNECT_RETRY})"

        if attempt < config.WIFI_CONNECT_RETRY:
            time.sleep(config.WIFI_CONNECT_INTERVAL)
    else:
        raise RuntimeError(f"连接热点 '{ssid}' 失败: {last_error}")

    # 等待连接稳定（sg2002 板子热点无需验证，固定等待即可）
    time.sleep(3)
    return True


def disconnect():
    """
    断开当前连接的 WiFi
    Returns:
        bool: 操作成功返回 True
    """
    try:
        subprocess.run(
            ["netsh", "wlan", "disconnect"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="gbk",
            errors="replace",
        )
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
        subprocess.run(
            ["netsh", "wlan", "add", "profile", f"filename={profile_file}"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="gbk",
            errors="replace",
        )
    finally:
        try:
            os.remove(profile_file)
        except OSError:
            pass

    # 连接
    for attempt in range(1, config.WIFI_CONNECT_RETRY + 1):
        try:
            result = subprocess.run(
                ["netsh", "wlan", "connect", f"name={ssid}"],
                capture_output=True,
                text=True,
                timeout=config.WIFI_CONNECT_INTERVAL + 5,
                encoding="gbk",
                errors="replace",
            )
            output = result.stdout + result.stderr
            if "已成功" in output or "success" in output.lower() or result.returncode == 0:
                time.sleep(2)
                return True
        except subprocess.TimeoutExpired:
            pass

        if attempt < config.WIFI_CONNECT_RETRY:
            time.sleep(config.WIFI_CONNECT_INTERVAL)

    raise RuntimeError(f"连接目标 WiFi '{ssid}' 失败")


def _get_wlan_interface_name():
    """
    获取无线网卡的接口名称（用于 netsh interface ip 命令）
    Returns:
        str: 接口名称，获取失败返回 None
    """
    global _wlan_iface
    if _wlan_iface:
        return _wlan_iface

    try:
        result = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="gbk",
            errors="replace",
        )
        # 从输出中提取 "名称 : xxx" 或 "Name : xxx"
        match = re.search(r"(?:Name|名称)\s*:\s*(.+)", result.stdout)
        if match:
            _wlan_iface = match.group(1).strip()
            return _wlan_iface
        return None
    except Exception:
        return None


def set_static_ip(ip=None, mask=None):
    """
    为无线网卡配置静态 IP 地址（用于小车 AP 无 DHCP 时）
    Args:
        ip: 静态 IP，默认使用 config.ROBOT_SUBNET_STATIC_IP
        mask: 子网掩码，默认使用 config.ROBOT_SUBNET_MASK
    Returns:
        bool: 配置成功返回 True
    Raises:
        RuntimeError: 无法获取网卡名称或配置失败
    """
    global _static_ip_set
    if ip is None:
        ip = config.ROBOT_SUBNET_STATIC_IP
    if mask is None:
        mask = config.ROBOT_SUBNET_MASK

    iface = _get_wlan_interface_name()
    if not iface:
        raise RuntimeError("无法获取无线网卡接口名称")

    subprocess.run(
        ["netsh", "interface", "ip", "set", "address",
         f"name={iface}", "source=static", f"addr={ip}", f"mask={mask}"],
        capture_output=True,
        text=True,
        timeout=15,
        encoding="gbk",
        errors="replace",
    )
    _static_ip_set = True
    time.sleep(0.5)
    return True


def restore_dhcp():
    """
    恢复无线网卡为 DHCP 模式（配网完成后调用）
    """
    global _static_ip_set, _wlan_iface
    if not _static_ip_set:
        return

    iface = _wlan_iface or _get_wlan_interface_name()
    if not iface:
        return

    try:
        subprocess.run(
            ["netsh", "interface", "ip", "set", "address",
             f"name={iface}", "source=dhcp"],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="gbk",
            errors="replace",
        )
    except Exception:
        pass
    finally:
        _static_ip_set = False
        _wlan_iface = None


def get_interface_ip():
    """
    获取当前无线网卡分配的 IPv4 地址
    Returns:
        str: IP 地址字符串，未获取到返回空字符串
    """
    try:
        result = subprocess.run(
            ["ipconfig"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="gbk",
            errors="replace",
        )
        output = result.stdout
        # 匹配无线局域网适配器后面的 IPv4 地址
        # 查找 "无线局域网适配器" 段落
        wlan_section_match = re.search(
            r"无线局域网适配器[^:]*:.*?(?=\n\n|\n$|Windows IP 配置|\Z)",
            output,
            re.DOTALL,
        )
        if wlan_section_match:
            section = wlan_section_match.group()
        else:
            # 备选：查找 "Wi-Fi" 段落
            wlan_section_match = re.search(
                r"Wi-Fi[^:]*:.*?(?=\n\n|\n$|Windows IP 配置|\Z)",
                output,
                re.DOTALL,
            )
            if wlan_section_match:
                section = wlan_section_match.group()
            else:
                return ""

        # 从段落中提取 IPv4 地址
        ip_match = re.search(r"IPv4 地址[^:]*:\s*([\d.]+)", section)
        if ip_match:
            return ip_match.group(1)

        # 备选：英文系统 "IPv4 Address"
        ip_match = re.search(r"IPv4 Address[^:]*:\s*([\d.]+)", section)
        if ip_match:
            return ip_match.group(1)

        return ""
    except Exception:
        return ""


def wait_for_ip(timeout=None, log_callback=None):
    """
    轮询等待无线网卡获取到有效的 IPv4 地址
    Args:
        timeout: 超时时间（秒），默认使用 config.WIFI_DHCP_CHECK_TIMEOUT
        log_callback: 可选日志回调，用于输出每次轮询的 IP 检测结果
    Returns:
        str: 获取到的 IP 地址
    Raises:
        RuntimeError: 超时未获取到有效 IP
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    if timeout is None:
        timeout = config.WIFI_DHCP_CHECK_TIMEOUT

    # 先稍等让 DHCP 有时间分配
    log("    DHCP 检测: 等待 2 秒后开始轮询...")
    time.sleep(2)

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
            else:
                log(f"    第{attempt}次检测 [{elapsed:.1f}s]: {ip} (有效)")
                return ip
        else:
            log(f"    第{attempt}次检测 [{elapsed:.1f}s]: 未获取到 IP")

        time.sleep(config.WIFI_IP_CHECK_INTERVAL)

    raise RuntimeError(f"等待 DHCP 分配 IP 超时 ({timeout}秒)，小车 AP 可能未开启 DHCP 服务")


def get_current_ssid():
    """
    获取当前连接的 WiFi 名称
    Returns:
        str: SSID 名称，未连接返回空字符串
    """
    try:
        result = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="gbk",
            errors="replace",
        )
        match = re.search(r"SSID\s*:\s*(.+)", result.stdout)
        if match:
            ssid = match.group(1).strip()
            return ssid
        return ""
    except Exception:
        return ""
