"""
小车接口模块 — 与小车 capp 的 HTTP 通信

接口定义见固件 capp/src/routes/wifi.cpp：
  GET  /api/wifi/scan     扫描周边 WiFi
  POST /api/wifi/connect  下发 WiFi 配置（成功 200 {"ip": "..."}；失败 408 {"error": "..."}）
  GET  /api/wifi/ip       查询当前局域网 IP
"""
import time
import requests
import config

# /connect 成功但小车还没拿到 DHCP 地址时，接口返回的占位值
IP_PENDING_TEXT = "获取中..."
# 未连上目标 WiFi 时，/api/wifi/ip 会回落到小车 AP 自己的地址
_AP_SELF_IP = "192.168.4.1"


def decode_ssid(raw):
    """
    把 wpa_cli 的 \\xHH 转义还原成 UTF-8，并去掉 NUL 等控制字符。

    旧版 capp（2026-11-03 之前构建）不做解码，/api/wifi/scan 原样返回
    "\\xe7\\xb1\\xb3..."；新版返回真实中文。不含 \\x 的输入原样返回（幂等）。
    """
    raw = raw or ""
    if "\\x" not in raw:
        return _strip_control(raw)

    out = bytearray()
    i, n = 0, len(raw)
    while i < n:
        if (raw[i] == "\\" and i + 3 < n and raw[i + 1] in "xX"
                and all(c in "0123456789abcdefABCDEF" for c in raw[i + 2:i + 4])):
            out.append(int(raw[i + 2:i + 4], 16))
            i += 4
            continue
        out.extend(raw[i].encode("utf-8", errors="replace"))
        i += 1
    return _strip_control(out.decode("utf-8", errors="replace"))


def _strip_control(text):
    return "".join(ch for ch in text if ord(ch) >= 32 and ord(ch) != 127)


def _base_url(robot_ip=None):
    if robot_ip is None:
        robot_ip = config.ROBOT_DEFAULT_IP
    return f"http://{robot_ip}:{config.ROBOT_PORT}"


def _json_or_empty(response):
    try:
        return response.json()
    except ValueError:
        return {}


def _error_text(response):
    """优先取固件返回的中文 error 字段。"""
    msg = (_json_or_empty(response).get("error") or "").strip()
    return msg if msg else f"HTTP {response.status_code}"


def _request_json(method, robot_ip, endpoint, timeout, params=None, body=None):
    """
    通用 JSON 请求，供批量自动测试的多个接口复用。

    Returns:
        (status, data, error)：连接/超时 status=0；404 的 error 统一成升级提示。
    """
    url = f"{_base_url(robot_ip)}{endpoint}"
    try:
        if method == "GET":
            response = requests.get(url, params=params, timeout=timeout)
        else:
            response = requests.post(url, params=params, json=body, timeout=timeout)
    except requests.exceptions.Timeout:
        return 0, {}, f"超时（{timeout}s）"
    except requests.exceptions.ConnectionError:
        return 0, {}, "无法连接（未开机或不在同一网络）"
    except requests.exceptions.RequestException as e:
        return 0, {}, str(e)

    data = _json_or_empty(response)
    if 200 <= response.status_code < 300:
        return response.status_code, data, ""
    if response.status_code == 404:
        return 404, data, "固件不支持该接口（需升级）"
    return response.status_code, data, _error_text(response)


def _wait_robot_ip(robot_ip, log, timeout=None, timeout_message=None):
    """轮询 /api/wifi/ip 拿到真实内网 IP；超时返回空串。"""
    if timeout is None:
        timeout = config.ROBOT_IP_WAIT_TIMEOUT
    url = f"{_base_url(robot_ip)}{config.ROBOT_IP_ENDPOINT}"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = requests.get(url, timeout=5)
            data = _json_or_empty(response) if response.status_code == 200 else {}
            ip = (data.get("ip") or "").strip()
            if ip and ip != _AP_SELF_IP and ip != IP_PENDING_TEXT:
                log(f"  轮询到小车内网 IP: {ip}")
                return ip
        except requests.exceptions.RequestException:
            pass
        time.sleep(1)
    if timeout_message:
        log(timeout_message)
    else:
        log(f"  小车已连上目标 WiFi，但 {timeout} 秒内没取到内网 IP")
    return ""


def is_lan_ip(ip):
    """是否是可用于访问小车的内网 IP（排除 AP 自身地址、占位值、链路本地）。"""
    ip = (ip or "").strip()
    if not ip or ip == _AP_SELF_IP or ip == IP_PENDING_TEXT:
        return False
    return not ip.startswith("169.254.")


def wait_stable_ip(robot_ip=None, log_callback=None, timeout=None,
                   interval=None, stable_count=None):
    """
    轮询 /api/system/info，等小车报出一个稳定的内网 IP。

    /api/wifi/connect 在 wpa_state=COMPLETED（仅关联成功）时就返回，可能带回上一次
    连接残留的 static 地址；/api/system/info 用的是 detect_local_ip()（只认 DHCP
    dynamic 地址，地址不明时返回空），所以这里的非空值才可信。连续 stable_count
    次读到同一个值才返回；超时返回空串。
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    if timeout is None:
        timeout = config.IP_CONFIRM_TIMEOUT
    if interval is None:
        interval = config.IP_CONFIRM_INTERVAL
    if stable_count is None:
        stable_count = config.IP_CONFIRM_STABLE_COUNT
    stable_count = max(1, int(stable_count))

    deadline = time.time() + timeout
    last_ip, streak = "", 0
    while time.time() < deadline:
        ip = (get_system_info(robot_ip).get("ip") or "").strip()
        if is_lan_ip(ip):
            if ip == last_ip:
                streak += 1
            else:
                last_ip, streak = ip, 1
            if streak >= stable_count:
                log(f"  小车内网 IP 已稳定: {ip}")
                return ip
        else:
            last_ip, streak = "", 0
        time.sleep(interval)
    log(f"  {timeout} 秒内未确认稳定内网 IP")
    return ""


def get_wifi_status(robot_ip=None):
    """
    查询小车当前连接的 WiFi 与 IP（判断“配网前已在线”用）

    Returns:
        dict: {"ssid": str, "ip": str}；接口不可用/超时返回 {}
    """
    url = f"{_base_url(robot_ip)}{config.ROBOT_STATUS_ENDPOINT}"
    try:
        response = requests.get(url, timeout=8)
        if response.status_code != 200:
            return {}
        data = _json_or_empty(response)
        return {
            "ssid": decode_ssid(data.get("ssid") or ""),
            "ip": (data.get("ip") or "").strip(),
        }
    except requests.exceptions.RequestException:
        return {}


def get_system_info(robot_ip=None, timeout=8):
    """
    查询小车的系统信息（/api/system/info：{ip, mac}）

    Returns:
        dict: 成功返回 {"ip": str, "mac": str}；接口不可用/老固件返回 {}
    """
    url = f"{_base_url(robot_ip)}{config.ROBOT_SYSTEM_INFO_ENDPOINT}"
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code != 200:
            return {}
        data = _json_or_empty(response)
        return {
            "ip": (data.get("ip") or "").strip(),
            "mac": (data.get("mac") or "").strip(),
        }
    except requests.exceptions.RequestException:
        return {}


def get_system_mac(robot_ip=None):
    """
    查询小车设备 MAC（/api/system/info 的 mac，AP 网卡 wlan0）

    Returns:
        str: MAC 字符串；接口不可用/老固件返回空串
    """
    return get_system_info(robot_ip).get("mac", "")


def get_arm_angles(robot_ip=None, timeout=None):
    """
    读取机械臂角度配置（/api/arm/angles：{driver, angles}）。

    angles 里含 gripper_open / gripper_close（老师校准过的夹爪开合角度）。

    Returns:
        dict: 成功返回 {"driver": str, "angles": dict}；接口不可用/老固件返回 {}
    """
    if timeout is None:
        timeout = config.FIND_CAR_TIMEOUT
    url = f"{_base_url(robot_ip)}{config.ROBOT_ARM_ANGLES_ENDPOINT}"
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code != 200:
            return {}
        data = _json_or_empty(response)
        angles = data.get("angles")
        if not isinstance(angles, dict):
            return {}
        return {"driver": (data.get("driver") or "").strip(), "angles": angles}
    except requests.exceptions.RequestException:
        return {}


def preview_arm_angle(robot_ip, angles, key, value, driver=None, timeout=None):
    """
    只把一个舵机转到指定角度（/api/arm/angles/preview）。

    用于「找车」：key 传 "gripper_open"/"gripper_close"，只动夹爪舵机，
    不执行 /api/control 的完整抓取序列（不会俯身/抬臂）。angles 原样回传车上的
    当前配置，接口内部会归一化后保存，避免覆盖校准值。

    Returns:
        (ok: bool, error: str)
    """
    if timeout is None:
        timeout = config.FIND_CAR_TIMEOUT
    payload = {"key": key, "value": int(value), "angles": angles}
    if driver:
        payload["driver"] = driver
    url = f"{_base_url(robot_ip)}{config.ROBOT_ARM_PREVIEW_ENDPOINT}"
    try:
        response = requests.post(url, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        return False, "超时无响应"
    except requests.exceptions.ConnectionError:
        return False, "无法连接（未开机或不在同一网络）"
    except requests.exceptions.RequestException as e:
        return False, str(e)
    if response.status_code == 200:
        return True, ""
    return False, _error_text(response)


def probe_car(robot_ip=None, log_callback=None):
    """
    确认小车 HTTP 服务可达（连上热点后最先调用，报错更明确）

    Raises:
        RuntimeError: 重试后仍不可达
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    url = f"{_base_url(robot_ip)}{config.ROBOT_IP_ENDPOINT}"
    last_error = ""
    for attempt in range(1, 4):
        try:
            response = requests.get(url, timeout=5)
            if response.status_code == 200:
                data = _json_or_empty(response)
                log(f"  小车 HTTP 在线，当前 IP: {data.get('ip') or '未知'}")
                return True
            last_error = _error_text(response)
        except requests.exceptions.RequestException as e:
            last_error = str(e)
        if attempt < 3:
            time.sleep(1)
    raise RuntimeError(f"小车 HTTP 接口无响应（{url}）：{last_error}")


def send_wifi_config(robot_ip=None, ssid="", password="", log_callback=None):
    """
    向小车下发 WiFi 配置，返回小车在目标网络中的 IP

    接口: POST http://{robot_ip}:{port}/api/wifi/connect
    请求体: {"ssid": "...", "password": "..."}
    响应体: {"ip": "172.16.x.x"}；失败 408 {"error": "连接失败，请检查密码或信号"}

    Returns:
        str: 小车内网 IP；DHCP 未完成时返回 "获取中..."

    Raises:
        RuntimeError: 小车返回错误或接口不可达（错误信息为固件中文原因）
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    url = f"{_base_url(robot_ip)}{config.ROBOT_CONNECT_ENDPOINT}"
    payload = {"ssid": ssid, "password": password}
    log(f"  请求接口: POST {url}")
    log(f"  请求体: {payload}")

    last_error = None
    for attempt in range(1, 3):
        try:
            response = requests.post(url, json=payload, timeout=config.CAR_API_TIMEOUT)
            log(f"  响应状态码: {response.status_code}")

            if response.status_code == 200:
                data = _json_or_empty(response)
                lan_ip = (data.get("ip") or "").strip()
                log(f"  响应体: {data}")
                if lan_ip and lan_ip != IP_PENDING_TEXT:
                    return lan_ip
                # 小车已关联目标 WiFi，但 DHCP 还没完成
                return _wait_robot_ip(robot_ip, log) or IP_PENDING_TEXT

            reason = _error_text(response)
            last_error = reason
            if response.status_code == 408 and attempt < 2:
                wait = config.ROBOT_CONNECT_WAIT_TIMEOUT
                log(f"  小车返回 408：仍在连接中，等待最多 {wait} 秒…")
                lan_ip = _wait_robot_ip(
                    robot_ip, log, timeout=wait,
                    timeout_message="  小车仍未连上目标 WiFi，5 秒后重新下发配置")
                if lan_ip:
                    return lan_ip
                time.sleep(5)
                continue
            raise RuntimeError(reason)

        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_error = f"请求小车接口失败: {e}"
            log(f"  第{attempt}次请求失败: {e}")
            if attempt < 2:
                time.sleep(3)

    raise RuntimeError(last_error or "小车接口无响应")


def scan_wifi_from_car(robot_ip=None, log_callback=None):
    """
    让小车扫描周边 WiFi 网络（扫描两次，以第二次结果为准，硬件原因第一次不全）

    接口: GET http://{robot_ip}:{port}/api/wifi/scan
    响应体: {"connected": "...", "list": [{"id":"...", "ssid":"...", "signal":-48, "secured":true}, ...]}

    Returns:
        dict: {"connected": str, "list": list}（ssid 已解码为真实中文）

    Raises:
        requests.exceptions.RequestException: 网络请求失败
        RuntimeError: 接口返回非 JSON 或固件不支持
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    url = f"{_base_url(robot_ip)}{config.ROBOT_SCAN_ENDPOINT}"

    def _do_scan(scan_num):
        log(f"  第{scan_num}次扫描: GET {url}")
        response = requests.get(url, timeout=config.CAR_API_TIMEOUT)
        log(f"  响应状态码: {response.status_code}")
        response.raise_for_status()
        try:
            return response.json()
        except ValueError:
            raise RuntimeError(
                f"小车扫描接口返回了非 JSON 内容（HTTP {response.status_code}），"
                f"请确认小车固件版本（需要 0.6 及以上）"
            )

    def _scan_pair():
        """执行一次扫描对（预热 + 正式），返回正式扫描结果"""
        _do_scan(1)
        return _do_scan(2)

    last_error = None
    for round_num in range(1, 3):
        try:
            data = _scan_pair()

            networks = []
            for net in data.get("list", []):
                ssid = decode_ssid(net.get("ssid", ""))
                if not ssid:
                    continue  # 隐藏网络（全 NUL）不参与匹配
                net["ssid"] = ssid
                networks.append(net)
            connected = decode_ssid(data.get("connected", ""))
            data["list"] = networks
            data["connected"] = connected

            log(f"  扫描完成: 共 {len(networks)} 个 WiFi, 当前连接: {connected or '无'}")
            for net in networks:
                name = net.get("ssid", "?")
                sig = net.get("signal", "?")
                sec = "加密" if net.get("secured") else "开放"
                log(f"    {name} (信号: {sig}dBm, {sec})")

            return data

        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_error = e
            log(f"  第{round_num}轮扫描失败: {e}")
            if round_num < 2:
                log(f"  等待 5 秒后重试...")
                time.sleep(5)

    if isinstance(last_error, requests.exceptions.Timeout):
        raise requests.exceptions.Timeout(
            f"小车扫描 WiFi 超时 ({config.CAR_API_TIMEOUT}秒): {url}"
        )
    raise requests.exceptions.ConnectionError(
        f"无法连接小车接口: {url}，请确认小车 AP 已连接且接口服务已启动"
    )


def get_ota_version(robot_ip=None, timeout=None):
    """
    查询小车固件版本。

    Returns:
        dict: 成功 {"version": str, "updated": ..., ...}；不可达/老固件返回 {}
    """
    if timeout is None:
        timeout = config.OTA_PREFLIGHT_TIMEOUT
    url = f"{_base_url(robot_ip)}{config.ROBOT_OTA_VERSION_ENDPOINT}"
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code != 200:
            return {}
        return _json_or_empty(response)
    except requests.exceptions.RequestException:
        return {}


def post_ota_bootstrap(robot_ip, script_bytes, filename="ota-bootstrap.sh", timeout=None):
    """
    向小车推送引导脚本（multipart，第一个 part 即文件，脚本约 1KB）。

    Returns:
        (ok: bool, error: str)
    """
    if timeout is None:
        timeout = config.OTA_UPLOAD_TIMEOUT
    url = f"{_base_url(robot_ip)}{config.ROBOT_OTA_UPDATE_ENDPOINT}"
    try:
        response = requests.post(
            url,
            files={"file": (filename, script_bytes, "application/octet-stream")},
            timeout=timeout,
        )
    except requests.exceptions.RequestException as e:
        return False, f"无法连接: {e}"
    if response.status_code == 200:
        return True, ""
    if response.status_code == 404:
        return False, "固件不支持 OTA 接口"
    return False, _error_text(response)


def get_ota_boot_log(robot_ip=None, timeout=3):
    """取回车侧引导脚本日志（static/__ota_boot.log）；失败返回空串。"""
    ip = robot_ip or config.ROBOT_DEFAULT_IP
    url = f"http://{ip}:{config.ROBOT_PORT}/__ota_boot.log"
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code != 200:
            return ""
        return response.text or ""
    except requests.exceptions.RequestException:
        return ""


# ==================== 批量自动测试接口 ====================

def control(robot_ip, action, speed=None, distance=None, angle=None,
            time_ms=None, timeout=35):
    """GET /api/control?action=...（distance/angle 优先于 time，与固件一致）。"""
    params = {"action": action}
    if speed is not None:
        params["speed"] = int(speed)
    if distance is not None:
        params["distance"] = distance
    elif angle is not None:
        params["angle"] = angle
    elif time_ms is not None and time_ms > 0:
        params["time"] = int(time_ms)
    return _request_json("GET", robot_ip, "/api/control", timeout, params=params)


def get_motor_status(robot_ip=None, timeout=5):
    """GET /api/motor/status；失败返回 {}。"""
    status, data, _ = _request_json("GET", robot_ip, "/api/motor/status", timeout)
    return data if status == 200 else {}


def camera_open(robot_ip=None, timeout=8):
    return _request_json("POST", robot_ip, "/api/camera/open", timeout, body={})


def camera_close(robot_ip=None, timeout=8):
    return _request_json("POST", robot_ip, "/api/camera/close", timeout, body={})


def get_camera_status(robot_ip=None, timeout=5):
    return _request_json("GET", robot_ip, "/api/camera/status", timeout)


def get_camera_snapshot(robot_ip=None, timeout=10):
    return _request_json("GET", robot_ip, "/api/camera/snapshot", timeout)


def demo_init(robot_ip, params, timeout=15):
    return _request_json("POST", robot_ip, "/api/demo/init", timeout, body=params)


def get_demo_status(robot_ip=None, timeout=5):
    return _request_json("GET", robot_ip, "/api/demo/status", timeout)


def demo_stop(robot_ip=None, timeout=8):
    return _request_json("POST", robot_ip, "/api/demo/stop", timeout, body={})


def get_demo_list(robot_ip=None, timeout=8):
    return _request_json("GET", robot_ip, "/api/demo/list", timeout)


def set_arm_angles(robot_ip, driver, angles, timeout=8):
    """POST /api/arm/angles 写回完整角度配置。Returns: (ok, error)。"""
    status, _, error = _request_json(
        "POST", robot_ip, "/api/arm/angles", timeout,
        body={"driver": driver, "angles": angles})
    return 200 <= status < 300, error
