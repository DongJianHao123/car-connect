"""
小车接口模块 — 与小车上位机 HTTP 通信
"""
import time
import requests
import config


def send_wifi_config(robot_ip=None, ssid="", password="", log_callback=None):
    """
    向小车发送 WiFi 配置参数，获取小车在内网分配的 IP 地址

    接口: POST http://{robot_ip}:{port}/connect
    请求体: {"ssid": "...", "password": "..."}
    响应体: {"ip": "172.16.x.x"}

    Args:
        robot_ip: 小车 IP 地址，默认使用 config.ROBOT_DEFAULT_IP
        ssid: 目标局域网 WiFi 名称
        password: 目标局域网 WiFi 密码（可为空字符串）
        log_callback: 可选的日志回调函数，接收字符串参数

    Returns:
        str: 小车返回的局域网 IP 地址

    Raises:
        requests.exceptions.RequestException: 网络请求失败
        ValueError: 响应 JSON 中缺少 ip 字段
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    if robot_ip is None:
        robot_ip = config.ROBOT_DEFAULT_IP

    url = f"http://{robot_ip}:{config.ROBOT_PORT}{config.ROBOT_CONNECT_ENDPOINT}"

    payload = {
        "ssid": ssid,
        "password": password,
    }

    log(f"  请求接口: POST {url}")
    log(f"  请求体: {payload}")

    last_error = None
    for attempt in range(1, 4):
        try:
            response = requests.post(
                url,
                json=payload,
                timeout=config.CAR_API_TIMEOUT,
            )
            log(f"  响应状态码: {response.status_code}")

            response.raise_for_status()
            data = response.json()
            log(f"  响应体: {data}")

            # 从响应中提取 ip
            lan_ip = data.get("ip", "")
            if not lan_ip:
                raise ValueError(f"小车返回数据中未包含 ip 字段，响应内容: {data}")

            return lan_ip

        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response else "?"
            log(f"  第{attempt}次请求 HTTP {status}: {e}")
            last_error = f"小车接口返回 {status} 错误"
            if status == 408 and attempt < 3:
                log(f"  小车连目标 WiFi 超时，等待后重试...")
                time.sleep(5)
            else:
                break

        except requests.exceptions.Timeout:
            log(f"  第{attempt}次请求超时 ({config.CAR_API_TIMEOUT}秒)")
            last_error = f"请求小车接口超时 ({config.CAR_API_TIMEOUT}秒): {url}"
            if attempt < 3:
                log(f"  等待 3 秒后重试...")
                time.sleep(3)

        except requests.exceptions.ConnectionError:
            log(f"  第{attempt}次无法连接小车 (WiFi 可能尚未就绪)")
            last_error = f"无法连接小车接口: {url}，请确认小车 AP 已连接且接口服务已启动"
            if attempt < 3:
                wait = attempt * 2
                log(f"  等待 {wait} 秒后重试...")
                time.sleep(wait)

    raise requests.exceptions.ConnectionError(last_error)


def scan_wifi_from_car(robot_ip=None, log_callback=None):
    """
    让小车扫描周边 WiFi 网络（扫描两次，以第二次结果为准，硬件原因第一次不全）

    接口: GET http://{robot_ip}:{port}/scan
    响应体: {"connected": "...", "list": [{"id":"...", "ssid":"...", "signal":-48, "secured":true}, ...]}

    Args:
        robot_ip: 小车 IP 地址，默认使用 config.ROBOT_DEFAULT_IP
        log_callback: 可选的日志回调函数

    Returns:
        dict: 第二次扫描结果 {"connected": str, "list": list}

    Raises:
        requests.exceptions.RequestException: 网络请求失败
    """
    def log(msg):
        if log_callback:
            log_callback(msg)

    if robot_ip is None:
        robot_ip = config.ROBOT_DEFAULT_IP

    url = f"http://{robot_ip}:{config.ROBOT_PORT}{config.ROBOT_SCAN_ENDPOINT}"

    def _do_scan(scan_num):
        log(f"  第{scan_num}次扫描: GET {url}")
        response = requests.get(url, timeout=config.CAR_API_TIMEOUT)
        log(f"  响应状态码: {response.status_code}")
        response.raise_for_status()
        return response.json()

    def _scan_pair():
        """执行一次扫描对（预热 + 正式），返回正式扫描结果"""
        # 第一次扫描（预热，结果不全，丢弃）
        _do_scan(1)
        # 第二次扫描（以此次结果为准）
        return _do_scan(2)

    last_error = None
    for round_num in range(1, 3):
        try:
            data = _scan_pair()

            networks = data.get("list", [])
            connected = data.get("connected", "")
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
