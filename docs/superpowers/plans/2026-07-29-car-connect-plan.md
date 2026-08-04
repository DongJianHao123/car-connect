# 小车机器人 WiFi 批量配网工具 — 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建一个 Python tkinter 桌面应用，通过 Windows WiFi 命令行和 HTTP 接口实现小车机器人 WiFi 批量配网。

**Architecture:** 模块化分层 — config 常量层 → wifi/data/api 基础服务层 → batch_service 业务编排层 → gui 展示层 → main 入口。所有耗时操作在独立线程执行，通过回调更新 GUI。

**Tech Stack:** Python 3.10+, tkinter, subprocess (netsh wlan), requests, PyInstaller

**Spec:** `docs/superpowers/specs/2026-07-29-car-connect-design.md`

---

## 文件结构

```
car-connect/
├── config.py              # 常量配置
├── wifi_manager.py        # Windows WiFi 操作
├── data_manager.py        # JSON/CSV 文件读写
├── car_api.py             # 小车 HTTP 接口占位
├── batch_service.py       # 串行配网业务编排
├── gui.py                 # tkinter GUI
├── main.py                # 程序入口
└── README.md              # 使用说明
```

---

### Task 1: 配置常量模块 `config.py`

**Files:**
- Create: `config.py`

所有可配置参数集中在一个文件，后续修改只需编辑此文件。

- [ ] **Step 1: 写入 config.py**

```python
"""
小车机器人 WiFi 批量配网工具 — 配置常量
所有可调参数集中在此文件，修改后无需遍历代码
"""
import os

# ==================== WiFi 热点识别 ====================
# 小车 AP 热点名称前缀，扫描到的 WiFi 以此开头则判定为小车设备
AP_PREFIX = "chenlong-roboot-"

# ==================== 小车接口配置 ====================
# 小车 AP 热点默认分配的 IP 地址（连接小车 AP 后，小车在此 IP 上运行 HTTP 服务）
ROBOT_DEFAULT_IP = "192.168.4.1"
# 小车 HTTP 服务端口
ROBOT_PORT = 80
# 小车接收 WiFi 配置的接口路径
ROBOT_ENDPOINT = "/api/configure"

# ==================== 超时与重试配置 ====================
# WiFi 扫描等待时间（秒）
WIFI_SCAN_TIMEOUT = 15
# 连接小车 AP 热点后等待 DHCP 分配 IP 的最大时间（秒）
WIFI_IP_WAIT_TIMEOUT = 10
# 检测 IP 分配的轮询间隔（秒）
WIFI_IP_CHECK_INTERVAL = 0.5
# 连接小车 AP 失败时的最大重试次数
WIFI_CONNECT_RETRY = 3
# 每次重试连接的间隔（秒）
WIFI_CONNECT_INTERVAL = 2
# 小车 HTTP 接口请求超时（秒）
CAR_API_TIMEOUT = 5
# 单台小车配网的总超时时间（秒），超时后跳过进入下一台
PER_DEVICE_TIMEOUT = 30

# ==================== 文件路径配置 ====================
# 程序运行目录（exe 所在目录或脚本所在目录）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 设备数据 JSON 文件路径
DEVICE_RECORD_FILE = os.path.join(BASE_DIR, "device_record.json")
# 日志文件路径
LOG_FILE = os.path.join(BASE_DIR, "log.txt")

# ==================== GUI 配置 ====================
# 默认窗口尺寸
WINDOW_WIDTH = 900
WINDOW_HEIGHT = 680
# 最小窗口尺寸
WINDOW_MIN_WIDTH = 700
WINDOW_MIN_HEIGHT = 500
# 窗口标题
WINDOW_TITLE = "小车机器人 WiFi 批量配网工具"
# 表格列宽
TABLE_COL_AP_NAME = 280
TABLE_COL_STATUS = 80
TABLE_COL_LAN_IP = 140
# 高亮行背景色
HIGHLIGHT_COLOR = "#FFF3CD"
```

- [ ] **Step 2: 验证 Python 语法无错误**

```bash
python -c "import config; print('config.py OK')"
```

---

### Task 2: WiFi 管理模块 `wifi_manager.py`

**Files:**
- Create: `wifi_manager.py`

封装所有 Windows WiFi 操作（扫描、连接、断开、获取IP），通过 `subprocess` 调用 `netsh wlan` 命令。

- [ ] **Step 1: 写入 wifi_manager.py**

```python
"""
WiFi 管理模块 — 封装 Windows WiFi 操作
通过 subprocess 调用 netsh wlan 命令实现扫描、连接、断开、获取 IP
"""
import subprocess
import re
import time
import config


def scan_networks():
    """
    扫描周边所有 WiFi 网络，过滤匹配 AP_PREFIX 前缀的设备
    Returns:
        list[str]: 匹配前缀的热点名称列表（已升序排序）
    Raises:
        RuntimeError: 网卡不可用或命令执行失败
    """
    try:
        result = subprocess.run(
            ["netsh", "wlan", "show", "networks", "mode=bssid"],
            capture_output=True,
            text=True,
            timeout=config.WIFI_SCAN_TIMEOUT,
            encoding="gbk",
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("WiFi 扫描超时，请检查网卡状态")
    except FileNotFoundError:
        raise RuntimeError("未找到 netsh 命令，请确认当前系统为 Windows")

    if result.returncode != 0:
        raise RuntimeError(f"WiFi 扫描失败: {result.stderr.strip()}")

    output = result.stdout
    # 匹配所有 SSID 行，格式: "SSID N : <name>"
    ssids = re.findall(r"SSID\s+\d+\s*:\s*(.+)", output)
    # 过滤匹配前缀的热点，去重并排序
    matched = sorted(set(ssid.strip() for ssid in ssids if ssid.strip().startswith(config.AP_PREFIX)))
    return matched


def connect_ap(ssid):
    """
    连接到指定的 WiFi 热点（无密码的开放式网络）
    Args:
        ssid: 热点名称
    Returns:
        bool: 连接成功返回 True
    Raises:
        RuntimeError: 连接失败
    """
    # 先尝试直接连接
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
            )
            output = result.stdout + result.stderr
            # 检查连接结果
            if "已成功" in output or "success" in output.lower() or result.returncode == 0:
                # 等待一小段时间让连接稳定
                time.sleep(1)
                return True

            last_error = output.strip() or f"返回码 {result.returncode}"
        except subprocess.TimeoutExpired:
            last_error = f"连接超时 (尝试 {attempt}/{config.WIFI_CONNECT_RETRY})"

        if attempt < config.WIFI_CONNECT_RETRY:
            time.sleep(config.WIFI_CONNECT_INTERVAL)

    raise RuntimeError(f"连接热点 '{ssid}' 失败: {last_error}")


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
        )
        time.sleep(1)
        return True
    except Exception:
        # 断开连接失败不抛异常，可能本身就没连接
        return True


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


def wait_for_ip(timeout=None):
    """
    轮询等待无线网卡获取到有效的 IPv4 地址
    Args:
        timeout: 超时时间（秒），默认使用配置中的值
    Returns:
        str: 获取到的 IP 地址
    Raises:
        RuntimeError: 超时未获取到 IP
    """
    if timeout is None:
        timeout = config.WIFI_IP_WAIT_TIMEOUT

    # 先稍等让 DHCP 有时间分配
    time.sleep(2)

    start = time.time()
    while time.time() - start < timeout:
        ip = get_interface_ip()
        # 排除未分配 IP 的情况（0.0.0.0 或 169.254.x.x 自动配置地址）
        if ip and not ip.startswith("0.") and not ip.startswith("169.254"):
            return ip
        time.sleep(config.WIFI_IP_CHECK_INTERVAL)

    raise RuntimeError(f"等待获取 IP 地址超时 ({timeout}秒)")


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
        )
        match = re.search(r"SSID\s*:\s*(.+)", result.stdout)
        if match:
            ssid = match.group(1).strip()
            return ssid
        return ""
    except Exception:
        return ""
```

- [ ] **Step 2: 验证语法**

```bash
python -c "import wifi_manager; print('wifi_manager.py OK')"
```

---

### Task 3: 数据持久化模块 `data_manager.py`

**Files:**
- Create: `data_manager.py`

设备数据的 JSON 存取、CSV 导出、日志文件写入。

- [ ] **Step 1: 写入 data_manager.py**

```python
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
```

- [ ] **Step 2: 验证语法**

```bash
python -c "import data_manager; print('data_manager.py OK')"
```

---

### Task 4: 小车接口模块 `car_api.py`

**Files:**
- Create: `car_api.py`

HTTP POST 请求占位，后续对接真实小车接口时修改此文件即可。

- [ ] **Step 1: 写入 car_api.py**

```python
"""
小车接口模块 — 与小车上位机 HTTP 通信
当前为占位代码，标注 TODO 处为后续对接真实接口的修改点
"""
import requests
import config


def send_wifi_config(robot_ip=None, ssid="", password=""):
    """
    向小车发送 WiFi 配置参数，获取小车在内网分配的 IP 地址

    TODO: 对接真实小车接口时，修改 URL 拼接方式和请求/响应格式
          当前默认: POST http://{robot_ip}:{port}{endpoint}
          请求体: {"ssid": "...", "password": "..."}
          响应体: {"lan_ip": "192.168.1.xxx", ...}

    Args:
        robot_ip: 小车 IP 地址，默认使用 config.ROBOT_DEFAULT_IP
        ssid: 目标局域网 WiFi 名称
        password: 目标局域网 WiFi 密码（可为空字符串）

    Returns:
        str: 小车返回的局域网 IP 地址

    Raises:
        requests.exceptions.RequestException: 网络请求失败
        ValueError: 响应 JSON 中缺少 lan_ip 字段
    """
    if robot_ip is None:
        robot_ip = config.ROBOT_DEFAULT_IP

    url = f"http://{robot_ip}:{config.ROBOT_PORT}{config.ROBOT_ENDPOINT}"

    payload = {
        "ssid": ssid,
        "password": password,
    }

    try:
        response = requests.post(
            url,
            json=payload,
            timeout=config.CAR_API_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()

        # 从响应中提取 lan_ip
        lan_ip = data.get("lan_ip", "")
        if not lan_ip:
            raise ValueError("小车返回数据中未包含 lan_ip 字段")

        return lan_ip

    except requests.exceptions.Timeout:
        raise requests.exceptions.Timeout(
            f"请求小车接口超时 ({config.CAR_API_TIMEOUT}秒): {url}"
        )
    except requests.exceptions.ConnectionError:
        raise requests.exceptions.ConnectionError(
            f"无法连接小车接口: {url}，请确认小车 AP 已连接且接口服务已启动"
        )
```

- [ ] **Step 2: 验证语法**

```bash
python -c "import car_api; print('car_api.py OK')"
```

---

### Task 5: 批量配网业务模块 `batch_service.py`

**Files:**
- Create: `batch_service.py`

串行配网编排逻辑，在独立线程中运行，通过回调函数将状态变更传回 GUI 线程。

- [ ] **Step 1: 写入 batch_service.py**

```python
"""
批量配网业务模块 — 串行编排每台小车的配网流程
在独立线程中运行，通过回调函数与 GUI 通信
"""
import time
import traceback
from datetime import datetime
import config
import wifi_manager
import data_manager
import car_api


def run_batch(devices, target_ssid, target_password,
              on_device_start=None, on_device_done=None,
              on_log=None, on_progress=None, on_complete=None):
    """
    串行执行批量配网流程
    每台设备: 断开当前WiFi → 连接小车AP → 等待IP → 发WiFi配置 → 接收IP → 更新状态 → 断开AP

    Args:
        devices: list[dict] 设备列表（会被原地修改）
        target_ssid: 目标局域网 SSID
        target_password: 目标局域网密码
        on_device_start(device): 开始处理某台设备时的回调
        on_device_done(device): 处理完某台设备后的回调
        on_log(message): 日志回调
        on_progress(current, total): 进度回调
        on_complete(success_count, fail_count): 全部完成回调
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

            # 步骤3: 等待网卡获取 IP
            log(f"  步骤3: 等待获取 IP 地址...")
            local_ip = wifi_manager.wait_for_ip()
            log(f"  网卡获取 IP: {local_ip}")

            # 步骤4-5: 发送 WiFi 配置，接收小车返回 IP
            log(f"  步骤4-5: 向小车发送 WiFi 配置...")
            lan_ip = car_api.send_wifi_config(
                robot_ip=config.ROBOT_DEFAULT_IP,
                ssid=target_ssid,
                password=target_password,
            )
            log(f"  小车返回内网 IP: {lan_ip}")

            # 步骤6: 更新状态为成功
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

        # 步骤7: 断开小车 AP 热点
        try:
            log(f"  步骤7: 断开小车 AP 热点")
            wifi_manager.disconnect()
            time.sleep(0.5)
        except Exception:
            pass

        if on_device_done:
            on_device_done(device)

    total_elapsed = time.time() - start_time
    summary = f"批量配网完成: 成功 {success_count} 台, 失败 {fail_count} 台, 总耗时 {total_elapsed:.1f}s"
    log(summary)

    if on_complete:
        on_complete(success_count, fail_count)
```

- [ ] **Step 2: 验证语法**

```bash
python -c "import batch_service; print('batch_service.py OK')"
```

---

### Task 6: tkinter GUI 模块 `gui.py`

**Files:**
- Create: `gui.py`

左右分栏布局，4 个功能区域 + 底部状态栏。所有操作通过线程执行，GUI 通过 `root.after()` 接收回调更新。

- [ ] **Step 1: 写入 gui.py**

```python
"""
GUI 界面模块 — tkinter 左右分栏布局
4个区域: 参数配置 | 操作按钮 | 设备表格 | 实时日志
"""
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import datetime
import config
import wifi_manager
import data_manager
import batch_service


class CarConnectApp:
    """主应用类，管理所有 GUI 组件和交互逻辑"""

    def __init__(self, root):
        self.root = root
        self.root.title(config.WINDOW_TITLE)
        self.root.geometry(f"{config.WINDOW_WIDTH}x{config.WINDOW_HEIGHT}")
        self.root.minsize(config.WINDOW_MIN_WIDTH, config.WINDOW_MIN_HEIGHT)

        # 数据状态
        self.devices = []          # 设备列表
        self.is_running = False    # 是否正在执行操作

        # 加载本地历史设备
        self.devices = data_manager.load_devices()

        # 构建界面
        self._build_left_panel()
        self._build_right_panel()
        self._build_status_bar()

        # 刷新表格
        self._refresh_table()

        # 窗口关闭处理
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ==================== 左栏 ====================

    def _build_left_panel(self):
        """构建左侧区域（参数配置 + 设备表格）"""
        left_frame = ttk.Frame(self.root, padding=(10, 10, 5, 10))
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # --- 区域1: 局域网参数配置 ---
        config_frame = ttk.LabelFrame(left_frame, text="局域网参数配置", padding=10)
        config_frame.pack(fill=tk.X, pady=(0, 10))

        # WiFi名称
        ttk.Label(config_frame, text="目标 WiFi 名称：").grid(row=0, column=0, sticky=tk.W, pady=4)
        self.ssid_var = tk.StringVar()
        self.ssid_entry = ttk.Entry(config_frame, textvariable=self.ssid_var, width=30)
        self.ssid_entry.grid(row=0, column=1, sticky=tk.EW, pady=4, padx=(5, 0))

        # WiFi密码
        ttk.Label(config_frame, text="WiFi 密码：").grid(row=1, column=0, sticky=tk.W, pady=4)
        self.password_var = tk.StringVar()
        self.password_entry = ttk.Entry(config_frame, textvariable=self.password_var, width=30, show="*")
        self.password_entry.grid(row=1, column=1, sticky=tk.EW, pady=4, padx=(5, 0))

        # 显示密码复选框
        self.show_pwd_var = tk.BooleanVar()
        ttk.Checkbutton(
            config_frame, text="显示", variable=self.show_pwd_var,
            command=self._toggle_password_visibility
        ).grid(row=1, column=2, padx=5)

        config_frame.columnconfigure(1, weight=1)

        # --- 区域2: 设备列表 ---
        table_frame = ttk.LabelFrame(left_frame, text="设备列表", padding=5)
        table_frame.pack(fill=tk.BOTH, expand=True)

        # 进度条
        self.progress_var = tk.IntVar()
        self.progress_bar = ttk.Progressbar(
            table_frame, variable=self.progress_var, mode="determinate"
        )
        self.progress_bar.pack(fill=tk.X, pady=(0, 5))

        # 表格 + 滚动条
        tree_container = ttk.Frame(table_frame)
        tree_container.pack(fill=tk.BOTH, expand=True)

        columns = ("ap_name", "status", "lan_ip")
        self.tree = ttk.Treeview(tree_container, columns=columns, show="headings", height=10)

        self.tree.heading("ap_name", text="热点名称")
        self.tree.heading("status", text="配网状态")
        self.tree.heading("lan_ip", text="内网IP")

        self.tree.column("ap_name", width=config.TABLE_COL_AP_NAME, minwidth=150)
        self.tree.column("status", width=config.TABLE_COL_STATUS, minwidth=60, anchor=tk.CENTER)
        self.tree.column("lan_ip", width=config.TABLE_COL_LAN_IP, minwidth=100, anchor=tk.CENTER)

        # 滚动条
        tree_scroll = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # 高亮标签
        self.tree.tag_configure("active", background=config.HIGHLIGHT_COLOR)
        self.tree.tag_configure("success", foreground="green")
        self.tree.tag_configure("failed", foreground="red")

        # 双击查看详情
        self.tree.bind("<Double-1>", self._on_row_double_click)
        # 鼠标悬浮提示
        self.tree.bind("<Motion>", self._on_row_hover)
        self.tooltip_window = None

    # ==================== 右栏 ====================

    def _build_right_panel(self):
        """构建右侧区域（操作按钮 + 实时日志）"""
        right_frame = ttk.Frame(self.root, padding=(5, 10, 10, 10))
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=False)
        right_frame.config(width=350)

        # --- 区域3: 操作按钮 ---
        btn_frame = ttk.LabelFrame(right_frame, text="操作控制", padding=10)
        btn_frame.pack(fill=tk.X, pady=(0, 10))

        # 按钮样式需要先创建 ttk.Style
        self._setup_button_styles()

        self.scan_btn = ttk.Button(
            btn_frame, text="扫描小车热点", command=self._on_scan,
            style="Primary.TButton"
        )
        self.scan_btn.pack(fill=tk.X, pady=2)

        self.load_btn = ttk.Button(
            btn_frame, text="加载本地历史设备", command=self._on_load_history
        )
        self.load_btn.pack(fill=tk.X, pady=2)

        ttk.Separator(btn_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        self.batch_btn = ttk.Button(
            btn_frame, text="▶ 一键批量连接", command=self._on_batch_connect,
            style="Accent.TButton"
        )
        self.batch_btn.pack(fill=tk.X, pady=2)

        self.retry_btn = ttk.Button(
            btn_frame, text="⟳ 重试失败设备", command=self._on_retry_failed,
            style="Warn.TButton"
        )
        self.retry_btn.pack(fill=tk.X, pady=2)

        ttk.Separator(btn_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        self.export_btn = ttk.Button(
            btn_frame, text="导出设备清单", command=self._on_export
        )
        self.export_btn.pack(fill=tk.X, pady=2)

        self.clear_btn = ttk.Button(
            btn_frame, text="清空本地历史", command=self._on_clear_history,
            style="Danger.TButton"
        )
        self.clear_btn.pack(fill=tk.X, pady=2)

        # --- 区域4: 实时日志 ---
        log_frame = ttk.LabelFrame(right_frame, text="实时日志", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = tk.Text(
            log_frame, wrap=tk.WORD, state=tk.DISABLED,
            font=("Consolas", 9), bg="#1e1e1e", fg="#d4d4d4",
            relief=tk.FLAT, borderwidth=0
        )
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    # ==================== 底部状态栏 ====================

    def _build_status_bar(self):
        """底部状态栏"""
        status_frame = ttk.Frame(self.root, relief=tk.SUNKEN, padding=(10, 3))
        status_frame.pack(side=tk.BOTTOM, fill=tk.X)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(status_frame, textvariable=self.status_var).pack(side=tk.LEFT)

        self.device_count_var = tk.StringVar(value="设备: 0")
        ttk.Label(status_frame, textvariable=self.device_count_var).pack(side=tk.RIGHT, padx=(15, 0))

        self.fail_count_var = tk.StringVar(value="失败: 0")
        ttk.Label(status_frame, textvariable=self.fail_count_var).pack(side=tk.RIGHT, padx=(15, 0))

        self.success_count_var = tk.StringVar(value="成功: 0")
        ttk.Label(status_frame, textvariable=self.success_count_var).pack(side=tk.RIGHT, padx=(15, 0))

    def _setup_button_styles(self):
        """配置自定义按钮样式"""
        style = ttk.Style()
        # 主操作按钮
        style.configure("Primary.TButton", font=("", 9))
        # 强调按钮（批量连接）
        style.configure("Accent.TButton", font=("", 10, "bold"))
        # 警告按钮（重试）
        style.configure("Warn.TButton", font=("", 9))
        # 危险按钮（清空）
        style.configure("Danger.TButton", font=("", 9))

    # ==================== 表格刷新 ====================

    def _refresh_table(self, highlight_device=None):
        """刷新表格数据和状态栏"""
        # 清空表格
        for item in self.tree.get_children():
            self.tree.delete(item)

        # 填充数据
        for device in self.devices:
            status = device.get("status", "pending")
            status_display = {
                "pending": "未处理",
                "success": "配网成功",
                "failed": "配网失败",
            }.get(status, status)

            tags = []
            if status == "success":
                tags.append("success")
            elif status == "failed":
                tags.append("failed")

            item_id = self.tree.insert(
                "", tk.END,
                values=(device["ap_name"], status_display, device.get("lan_ip", "")),
                tags=tuple(tags),
            )

            # 高亮当前处理设备
            if highlight_device and device["ap_name"] == highlight_device["ap_name"]:
                self.tree.item(item_id, tags=tuple(tags) + ("active",))

        # 更新状态栏
        total = len(self.devices)
        success = sum(1 for d in self.devices if d.get("status") == "success")
        failed = sum(1 for d in self.devices if d.get("status") == "failed")

        self.device_count_var.set(f"设备: {total}")
        self.success_count_var.set(f"成功: {success}")
        self.fail_count_var.set(f"失败: {failed}")

    def _find_device_by_ap_name(self, ap_name):
        """根据热点名称查找设备在列表中的索引"""
        for i, d in enumerate(self.devices):
            if d["ap_name"] == ap_name:
                return i, d
        return -1, None

    # ==================== 日志 ====================

    def _log(self, message):
        """添加日志到界面和文件"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}\n"

        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, line)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    # ==================== 按钮状态管理 ====================

    def _set_buttons_state(self, enabled):
        """统一管理按钮启用/禁用"""
        state = tk.NORMAL if enabled else tk.DISABLED
        self.scan_btn.configure(state=state)
        self.load_btn.configure(state=state)
        self.batch_btn.configure(state=state)
        self.retry_btn.configure(state=state)
        self.export_btn.configure(state=state)
        self.clear_btn.configure(state=state)
        self.ssid_entry.configure(state=state)
        self.password_entry.configure(state=state)

    # ==================== 事件处理 ====================

    def _toggle_password_visibility(self):
        """切换密码显示/隐藏"""
        if self.show_pwd_var.get():
            self.password_entry.configure(show="")
        else:
            self.password_entry.configure(show="*")

    def _on_row_double_click(self, event):
        """双击表格行查看详情"""
        selection = self.tree.selection()
        if not selection:
            return
        item = selection[0]
        values = self.tree.item(item, "values")
        ap_name = values[0]
        _, device = self._find_device_by_ap_name(ap_name)
        if device:
            detail = (
                f"热点名称: {device['ap_name']}\n"
                f"配网状态: {device.get('status', '')}\n"
                f"内网IP: {device.get('lan_ip', '未获取')}\n"
                f"失败次数: {device.get('fail_count', 0)}\n"
                f"最近日志: {device.get('last_log', '')}"
            )
            messagebox.showinfo("设备详情", detail)

    def _on_row_hover(self, event):
        """鼠标悬浮显示 tooltip（失败次数和日志）"""
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            self._hide_tooltip()
            return

        values = self.tree.item(row_id, "values")
        ap_name = values[0]
        _, device = self._find_device_by_ap_name(ap_name)
        if device:
            tooltip_text = f"失败次数: {device.get('fail_count', 0)} | {device.get('last_log', '')}"
            self._show_tooltip(event.x_root + 15, event.y_root + 10, tooltip_text)
        else:
            self._hide_tooltip()

    def _show_tooltip(self, x, y, text):
        """显示浮动提示"""
        self._hide_tooltip()
        self.tooltip_window = tw = tk.Toplevel(self.root)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            tw, text=text, justify=tk.LEFT,
            background="#ffffe0", relief=tk.SOLID, borderwidth=1,
            font=("", 8), wraplength=400,
        )
        label.pack()

    def _hide_tooltip(self):
        """隐藏浮动提示"""
        if self.tooltip_window:
            self.tooltip_window.destroy()
            self.tooltip_window = None

    def _on_scan(self):
        """扫描小车热点"""
        self._set_buttons_state(False)
        self.status_var.set("正在扫描 WiFi...")
        self._log("开始扫描周边 WiFi 热点...")

        def scan_worker():
            try:
                ap_list = wifi_manager.scan_networks()
                self.root.after(0, lambda: self._on_scan_result(ap_list))
            except Exception as e:
                self.root.after(0, lambda: self._on_scan_error(str(e)))

        threading.Thread(target=scan_worker, daemon=True).start()

    def _on_scan_result(self, ap_list):
        """扫描完成回调"""
        self._log(f"扫描完成，发现 {len(ap_list)} 台小车设备")

        if not ap_list:
            messagebox.showinfo("扫描结果", f"未扫描到小车设备热点\n匹配前缀: {config.AP_PREFIX}")
            self._set_buttons_state(True)
            self.status_var.set("就绪")
            return

        # 合并新扫描的设备到设备列表（已有设备保留状态）
        existing_names = {d["ap_name"] for d in self.devices}
        for ap_name in ap_list:
            if ap_name not in existing_names:
                self.devices.append(data_manager.create_default_device(ap_name))

        # 保存
        data_manager.save_devices(self.devices)
        self._refresh_table()
        self._set_buttons_state(True)
        self.status_var.set("就绪")
        self._log(f"已更新设备列表，共 {len(self.devices)} 台设备")

    def _on_scan_error(self, error_msg):
        """扫描失败回调"""
        self._log(f"扫描失败: {error_msg}")
        messagebox.showerror("扫描失败", f"WiFi 扫描出错:\n{error_msg}")
        self._set_buttons_state(True)
        self.status_var.set("扫描失败")

    def _on_load_history(self):
        """加载本地历史设备"""
        loaded = data_manager.load_devices()
        if loaded:
            self.devices = loaded
            self._log(f"已加载 {len(self.devices)} 条历史设备记录")
        else:
            self._log("无历史设备记录")
        self._refresh_table()

    def _on_batch_connect(self):
        """一键批量连接"""
        # 校验参数
        target_ssid = self.ssid_var.get().strip()
        if not target_ssid:
            messagebox.showwarning("参数校验", "请输入目标 WiFi 名称")
            return

        target_password = self.password_var.get()

        # 筛选待处理设备
        pending = [d for d in self.devices if d.get("status") != "success"]
        if not pending:
            messagebox.showinfo("提示", "没有需要配网的设备（所有设备均已配网成功）")
            return

        self._start_batch(pending, target_ssid, target_password)

    def _on_retry_failed(self):
        """重试失败设备"""
        # 校验参数
        target_ssid = self.ssid_var.get().strip()
        if not target_ssid:
            messagebox.showwarning("参数校验", "请输入目标 WiFi 名称")
            return

        target_password = self.password_var.get()

        failed = [d for d in self.devices if d.get("status") == "failed"]
        if not failed:
            messagebox.showinfo("提示", "没有配网失败的设备")
            return

        self._start_batch(failed, target_ssid, target_password)

    def _start_batch(self, devices_to_process, target_ssid, target_password):
        """启动批量配网线程"""
        self._set_buttons_state(False)
        self.is_running = True
        self.status_var.set("正在批量配网...")
        self.progress_var.set(0)
        self.progress_bar.configure(maximum=len(devices_to_process))

        self._log(f"开始批量配网，目标 WiFi: {target_ssid}，设备数: {len(devices_to_process)}")

        def batch_worker():
            batch_service.run_batch(
                self.devices,
                target_ssid,
                target_password,
                on_device_start=lambda d: self.root.after(0, lambda: self._on_device_start(d)),
                on_device_done=lambda d: self.root.after(0, lambda: self._on_device_done(d)),
                on_log=lambda msg: self.root.after(0, lambda m=msg: self._log(m)),
                on_progress=lambda cur, total: self.root.after(0, lambda: self._on_progress(cur, total)),
                on_complete=lambda s, f: self.root.after(0, lambda: self._on_batch_complete(s, f)),
            )

        threading.Thread(target=batch_worker, daemon=True).start()

    def _on_device_start(self, device):
        """开始处理某台设备 — 高亮行"""
        self.status_var.set(f"正在处理: {device['ap_name']}")
        self._refresh_table(highlight_device=device)

    def _on_device_done(self, device):
        """处理完一台设备 — 刷新表格并保存"""
        data_manager.save_devices(self.devices)

    def _on_progress(self, current, total):
        """更新进度条"""
        self.progress_var.set(current)

    def _on_batch_complete(self, success_count, fail_count):
        """批量配网完成"""
        self._set_buttons_state(True)
        self.is_running = False
        self.progress_var.set(0)
        self._refresh_table()
        self.status_var.set("就绪")
        data_manager.save_devices(self.devices)

        msg = f"批量配网完成\n成功: {success_count} 台\n失败: {fail_count} 台"
        messagebox.showinfo("操作完成", msg)

    def _on_export(self):
        """导出设备清单到 CSV"""
        if not self.devices:
            messagebox.showinfo("提示", "无设备数据可导出")
            return

        default_name = f"device_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        filepath = filedialog.asksaveasfilename(
            title="导出设备清单",
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv")],
            initialfile=default_name,
        )
        if filepath:
            try:
                data_manager.export_csv(self.devices, filepath)
                self._log(f"已导出设备清单: {filepath}")
                messagebox.showinfo("导出成功", f"设备清单已导出到:\n{filepath}")
            except Exception as e:
                self._log(f"导出失败: {e}")
                messagebox.showerror("导出失败", f"导出 CSV 出错:\n{e}")

    def _on_clear_history(self):
        """清空本地历史记录"""
        if not self.devices:
            return
        confirm = messagebox.askyesno("确认清空", f"确定要清空全部设备记录吗？\n当前共 {len(self.devices)} 条记录")
        if confirm:
            data_manager.clear_records()
            self.devices = []
            self._refresh_table()
            self._log("已清空本地历史记录")

    def _on_close(self):
        """窗口关闭时保存数据"""
        if self.devices:
            data_manager.save_devices(self.devices)
        self._log("程序退出")
        self.root.destroy()
```

- [ ] **Step 2: 验证语法**

```bash
python -c "import gui; print('gui.py OK')"
```

---

### Task 7: 程序入口 `main.py`

**Files:**
- Create: `main.py`

程序启动入口，初始化 GUI 主循环。

- [ ] **Step 1: 写入 main.py**

```python
"""
小车机器人 WiFi 批量配网工具 — 程序入口
"""
import tkinter as tk
from gui import CarConnectApp


def main():
    root = tk.Tk()
    app = CarConnectApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 启动程序验证 GUI 可正常打开**

```bash
python main.py
```
验证窗口正常显示，点击关闭按钮正常退出。

---

### Task 8: README.md

**Files:**
- Create: `README.md`

使用说明、依赖安装、打包命令、常量修改说明。

- [ ] **Step 1: 写入 README.md**

````markdown
# 小车机器人 WiFi 批量配网工具

基于 Python + tkinter 的 Windows 桌面应用，用于批量配置 `chenlong-roboot-` 前缀小车设备的 WiFi 连接参数。

## 运行环境

- Windows 10/11
- Python 3.10+（如使用 exe 则无需安装）
- 无线网卡（用于扫描和连接 WiFi）

## 依赖安装

```bash
pip install requests
```

## 运行

```bash
python main.py
```

## 打包为独立 exe

```bash
# 安装打包工具
pip install pyinstaller

# 打包（无控制台窗口）
pyinstaller --onefile --noconsole --clean --name "CarConnect" main.py

# 打包（保留控制台窗口，便于调试）
pyinstaller --onefile --clean --name "CarConnect" main.py
```

打包后 `dist/CarConnect.exe` 即为独立可执行文件，双击运行。

## 使用教程

1. **配置目标 WiFi**：在左侧输入框填入小车需要连接到的局域网 WiFi 名称和密码
2. **扫描设备**：点击"扫描小车热点"按钮，程序会扫描周边所有 `chenlong-roboot-` 前缀的热点
3. **批量配网**：点击"一键批量连接"，程序将串行处理每台小车
4. **查看结果**：表格中会显示每台设备的配网状态和获取到的内网 IP
5. **导出数据**：点击"导出设备清单"将数据保存为 CSV 文件

## 常量修改说明

所有可配置参数集中在 `config.py` 文件中，修改后无需遍历其他代码：

| 常量 | 说明 | 默认值 |
|------|------|--------|
| `AP_PREFIX` | 小车热点前缀 | `chenlong-roboot-` |
| `ROBOT_DEFAULT_IP` | 小车 AP 默认 IP | `192.168.4.1` |
| `ROBOT_PORT` | 小车 HTTP 端口 | `80` |
| `ROBOT_ENDPOINT` | 小车接口路径 | `/api/configure` |
| `WIFI_CONNECT_RETRY` | WiFi 连接重试次数 | `3` |
| `WIFI_IP_WAIT_TIMEOUT` | 等待 IP 超时(秒) | `10` |
| `CAR_API_TIMEOUT` | 小车接口超时(秒) | `5` |
| `PER_DEVICE_TIMEOUT` | 单台配网总超时(秒) | `30` |

## 小车接口对接

小车接口代码在 `car_api.py`，当前为 HTTP POST 占位：

```
POST http://{robot_ip}:{port}/api/configure
请求体: {"ssid": "...", "password": "..."}
响应体: {"lan_ip": "192.168.1.xxx", ...}
```

对接真实小车接口时，修改 `car_api.py` 中的 URL 拼接和响应解析逻辑即可。

## 文件说明

| 文件 | 说明 |
|------|------|
| `config.py` | 常量配置 |
| `wifi_manager.py` | Windows WiFi 操作 |
| `data_manager.py` | 设备数据存取 |
| `car_api.py` | 小车接口通信 |
| `batch_service.py` | 批量配网业务 |
| `gui.py` | tkinter 界面 |
| `main.py` | 程序入口 |
````

---

### Task 9: 集成验证

**Files:**
- Verify: 所有模块可正常导入、GUI 可启动

- [ ] **Step 1: 验证所有模块导入无误**

```bash
python -c "
import config
import wifi_manager
import data_manager
import car_api
import batch_service
import gui
print('All modules imported successfully')
"
```

- [ ] **Step 2: 验证 GUI 可启动**

```bash
python main.py
```
手动验证：
- 窗口正常显示（左右布局）
- 4个区域均可见
- 点击各个按钮有对应反馈
- 关闭窗口正常退出
```
