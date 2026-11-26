# car-connect 小车 IP 复制 + IP 校正 + 连接后自动取信息 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 配网接口返回的 IP 可能滞后/过期，工具要确认、自动校正并允许一键复制；同时连接成功即自动记录设备 MAC、固件版本与在线状态。

**Architecture:** 配网时（仍连小车热点）用 `/api/system/info` 的 `ip`（固件 `detect_local_ip()`，只认 DHCP 地址）轮询两次一致来确认 IP；批量结束电脑连回教室 WiFi 后，按设备 wlan0 MAC 先直探记录 IP、再并发扫描同 /24、以 `/api/system/info` 的 MAC 为准纠正；GUI 提供「校正 IP」按钮与卡片/详情复制。全程不改固件。

**Tech Stack:** Python 3 + Flet 0.86 GUI + requests + 标准库 `socket` / `ipaddress` / `concurrent.futures` / `unittest`。

设计文档：`docs/superpowers/specs/2026-11-24-ip-fix-copy-design.md`。
**约定：** 本计划不做 git 提交（用户未要求）；不做真机操作；所有命令在工具目录执行：

```bash
cd "E:/Project/工作空间/辰龙AI教育机器人/教学工具/car-connect-小车批量联网工具"
```

---

## 文件结构

| 文件 | 动作 | 职责 |
|------|------|------|
| `config.py` | 修改 | 7 个 IP 确认/校正常量 |
| `car_api.py` | 修改 | `is_lan_ip()` / `wait_stable_ip()` |
| `ip_fix_service.py` | 新建 | `normalize_mac` / `subnet_prefix` / `_tcp_alive` / `scan_alive_hosts` / `_fetch_identity` / `select_fixable` / `fix_devices` |
| `data_manager.py` | 修改 | `ip_fix_at` / `ip_fix_note` + `update_ip_fix` + CSV 两列 |
| `batch_service.py` | 修改 | 配网后取版本/稳定 IP/在线；批末自动校正 |
| `gui_flet.py` | 修改 | 复制按钮、校正按钮、详情行、帮助 |
| `tests/test_ip_fix.py` | 新建 | 上述纯逻辑与编排测试 |
| `README.md` | 修改 | 功能说明与 FAQ |

---

### Task 1: 常量 + `car_api.wait_stable_ip`

**Files:**
- Modify: `config.py:63-67`
- Modify: `car_api.py`（`_wait_robot_ip` 之后）
- Test: `tests/test_ip_fix.py`（新建）

- [ ] **Step 1: 写失败测试**

新建 `tests/test_ip_fix.py`：

```python
"""IP 确认 / 校正的纯逻辑测试（不触碰真实网络）。

运行: python -m unittest discover -s tests -v
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import car_api
import config


class WaitStableIpTest(unittest.TestCase):
    def _run(self, sequence, timeout=1.0):
        """按 sequence 依次返回 get_system_info 的结果，用完后重复最后一个。"""
        seq = list(sequence)

        def fake(_robot_ip=None, timeout=8):
            return seq.pop(0) if len(seq) > 1 else seq[0]

        with mock.patch.object(car_api, "get_system_info", side_effect=fake):
            with mock.patch.object(config, "IP_CONFIRM_TIMEOUT", timeout), \
                 mock.patch.object(config, "IP_CONFIRM_INTERVAL", 0.01), \
                 mock.patch.object(config, "IP_CONFIRM_STABLE_COUNT", 2):
                return car_api.wait_stable_ip(log=lambda m: None)

    def test_two_consecutive_same(self):
        self.assertEqual(self._run([{"ip": "172.16.203.5"}] * 2), "172.16.203.5")

    def test_ignores_first_transient_value(self):
        seq = [{"ip": "172.16.203.5"}, {"ip": "172.16.203.6"},
               {"ip": "172.16.203.6"}]
        self.assertEqual(self._run(seq), "172.16.203.6")

    def test_rejects_ap_self_ip(self):
        seq = [{"ip": "192.168.4.1"}, {"ip": "192.168.4.1"},
               {"ip": "172.16.203.7"}, {"ip": "172.16.203.7"}]
        self.assertEqual(self._run(seq), "172.16.203.7")

    def test_rejects_link_local(self):
        seq = [{"ip": "169.254.3.4"}, {"ip": "169.254.3.4"},
               {"ip": "172.16.203.8"}, {"ip": "172.16.203.8"}]
        self.assertEqual(self._run(seq), "172.16.203.8")

    def test_timeout_returns_empty(self):
        self.assertEqual(self._run([{"ip": ""}], timeout=0.1), "")

    def test_is_lan_ip(self):
        self.assertTrue(car_api.is_lan_ip("172.16.203.9"))
        self.assertFalse(car_api.is_lan_ip(""))
        self.assertFalse(car_api.is_lan_ip("192.168.4.1"))
        self.assertFalse(car_api.is_lan_ip("169.254.1.1"))
        self.assertFalse(car_api.is_lan_ip(car_api.IP_PENDING_TEXT))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
```
Expected: FAIL（`AttributeError: module 'car_api' has no attribute 'wait_stable_ip'`）

- [ ] **Step 3: 加常量**

`config.py` 在 `ROBOT_CONNECT_WAIT_TIMEOUT` 之后插入：

```python
# 配网后确认 IP 稳定：轮询 /api/system/info，连续 N 次读到同一地址才算数
IP_CONFIRM_TIMEOUT = 12
IP_CONFIRM_INTERVAL = 1.0
IP_CONFIRM_STABLE_COUNT = 2
# 「IP 校正」：电脑连回教室 WiFi 后先等 DHCP 就绪，再扫 /24
IP_FIX_SETTLE_SECONDS = 4
IP_FIX_SCAN_WORKERS = 48
IP_FIX_TCP_TIMEOUT = 0.6
IP_FIX_INFO_TIMEOUT = 2
```

- [ ] **Step 4: 实现 `is_lan_ip` / `wait_stable_ip`**

`car_api.py` 在 `_wait_robot_ip` 之后插入：

```python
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
```

- [ ] **Step 5: 跑测试确认通过**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
```
Expected: 6 tests OK。

---

### Task 2: `ip_fix_service.py`

**Files:**
- Create: `ip_fix_service.py`
- Modify: `tests/test_ip_fix.py`（追加测试类）

- [ ] **Step 1: 写失败测试（追加到 `tests/test_ip_fix.py`）**

```python
import ip_fix_service
import data_manager


def _device(name="chenlong-robot-1", ip="172.16.203.10",
            mac="38:7a:cc:9b:0a:de", **kw):
    d = data_manager.create_default_device(name)
    d.update({"status": "success", "lan_ip": ip, "mac": mac})
    d.update(kw)
    return d


class NormalizeMacTest(unittest.TestCase):
    def test_common_forms(self):
        want = "387acc9b0ade"
        for raw in ("38:7A:CC:9B:0A:DE", "38-7a-cc-9b-0a-de",
                    "387a.cc9b.0ade", " 387acc9b0ade "):
            self.assertEqual(ip_fix_service.normalize_mac(raw), want)

    def test_invalid(self):
        for raw in ("", "38:7a:cc", "zz:zz:zz:zz:zz:zz", None):
            self.assertEqual(ip_fix_service.normalize_mac(raw), "")


class SubnetPrefixTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(ip_fix_service.subnet_prefix("172.16.203.12"),
                         "172.16.203.")

    def test_invalid(self):
        for raw in ("", "172.16.203", "abc.def.1.2", "172.16.203.12/24"):
            self.assertEqual(ip_fix_service.subnet_prefix(raw), "")


class SelectFixableTest(unittest.TestCase):
    def test_filters(self):
        good = _device()
        devices = [
            good,
            _device("a", ignored=True),
            _device("b", status="failed"),
            _device("c", lan_ip="192.168.4.1"),
            _device("d", mac=""),
        ]
        self.assertEqual(ip_fix_service.select_fixable(devices), [good])


class FixDevicesTest(unittest.TestCase):
    def setUp(self):
        self.done = []
        self.progress = []
        self.logs = []

    def _run(self, devices, identities, alive=(), arp="", cancel=None):
        with mock.patch.object(ip_fix_service, "_fetch_identity",
                               side_effect=lambda ip: identities.get(ip, "")), \
             mock.patch.object(ip_fix_service, "scan_alive_hosts",
                               return_value=list(alive)), \
             mock.patch.object(ip_fix_service.wifi_manager,
                               "resolve_mac_via_arp", return_value=arp), \
             mock.patch.object(data_manager, "write_log"):
            return ip_fix_service.fix_devices(
                devices,
                on_device_done=self.done.append,
                on_log=self.logs.append,
                on_progress=lambda c, t: self.progress.append((c, t)),
                cancel_check=cancel,
                settle_seconds=0,
            )

    def test_direct_probe_confirms(self):
        d = _device(ip="172.16.203.10")
        summary = self._run([d], {"172.16.203.10": "387acc9b0ade"})
        self.assertEqual(summary["confirmed"], 1)
        self.assertEqual(d["lan_ip"], "172.16.203.10")
        self.assertEqual(d["ip_fix_note"], "已确认")
        self.assertTrue(d["reachable"])
        self.assertEqual(self.progress, [(1, 1)])
        self.assertEqual(self.done, [d])

    def test_scan_corrects_ip(self):
        d = _device(ip="172.16.203.10", lan_mac="38:7a:cc:9b:0a:df",
                    mac="38:7a:cc:9b:0a:de")
        identities = {"172.16.203.99": "387acc9b0ade"}
        summary = self._run([d], identities, alive=["172.16.203.99"],
                            arp="38:7a:cc:9b:0a:df")
        self.assertEqual(summary["corrected"], 1)
        self.assertEqual(d["lan_ip"], "172.16.203.99")
        self.assertEqual(d["ip_fix_note"], "已校正 172.16.203.10→172.16.203.99")
        self.assertTrue(d["reachable"])
        self.assertEqual(d["lan_mac"], "38:7a:cc:9b:0a:df")

    def test_not_found_keeps_ip(self):
        d = _device(ip="172.16.203.10")
        summary = self._run([d], {}, alive=[])
        self.assertEqual(summary["not_found"], 1)
        self.assertEqual(d["lan_ip"], "172.16.203.10")
        self.assertIn("未找到", d["ip_fix_note"])
        self.assertIsNone(d["reachable"])

    def test_skips_without_mac(self):
        d = _device(mac="")
        summary = self._run([d], {})
        self.assertEqual(summary["confirmed"] + summary["corrected"]
                         + summary["not_found"], 0)
        self.assertEqual(summary["skipped"], 1)

    def test_cancel_stops_immediately(self):
        d = _device()
        summary = self._run([d], {}, cancel=lambda: True)
        self.assertEqual(summary["confirmed"], 0)
        self.assertEqual(self.done, [])
```

- [ ] **Step 2: 跑测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
```
Expected: FAIL（`ModuleNotFoundError: No module named 'ip_fix_service'`）

- [ ] **Step 3: 实现 `ip_fix_service.py`**

```python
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
```

- [ ] **Step 4: 跑测试确认通过**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
```
Expected: Task 1 + Task 2 全部 OK。

---

### Task 3: `data_manager` 字段

**Files:**
- Modify: `data_manager.py:17-39`（默认记录）
- Modify: `data_manager.py:112-125`（CSV 列）
- Modify: `data_manager.py:176-190`（`update_car_version` 之后）
- Test: `tests/test_ip_fix.py`（追加）

- [ ] **Step 1: 写失败测试（追加）**

```python
class DataFieldsTest(unittest.TestCase):
    def test_default_and_update(self):
        d = data_manager.create_default_device("x")
        self.assertEqual(d["ip_fix_note"], "")
        self.assertEqual(d["ip_fix_at"], "")
        data_manager.update_ip_fix(d, "已确认")
        self.assertEqual(d["ip_fix_note"], "已确认")
        self.assertTrue(d["ip_fix_at"])

    def test_csv_has_columns(self):
        import csv
        import tempfile
        d = _device()
        data_manager.update_ip_fix(d, "已校正 1→2")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.csv")
            data_manager.export_csv([d], path)
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                row = next(csv.DictReader(f))
        self.assertEqual(row["ip_fix_note"], "已校正 1→2")
        self.assertTrue(row["ip_fix_at"])
```

- [ ] **Step 2: 跑测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -k DataFieldsTest -v
```
Expected: FAIL（KeyError `ip_fix_note` / `update_ip_fix` 不存在）

- [ ] **Step 3: 实现**

`create_default_device` 在 `"ota_at": ""` 后加：

```python
        "ip_fix_at": "",
        "ip_fix_note": "",
```

CSV `fieldnames` 在 `"ota_at", "last_log"` 之间加两列：

```python
                        "ota_status", "ota_version", "ota_note",
                        "ota_at", "ip_fix_at", "ip_fix_note", "last_log"],
```

`update_car_version` 之后新增：

```python
def update_ip_fix(device, note, at=""):
    """记录一次 IP 校正结果（不影响配网/在线/OTA 状态）。"""
    device["ip_fix_note"] = (note or "").strip()
    device["ip_fix_at"] = at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
```

- [ ] **Step 4: 跑测试确认通过**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
```

---

### Task 4: `batch_service` 接入

**Files:**
- Modify: `batch_service.py:1-15`（imports）
- Modify: `batch_service.py:93-156`（`_process_device`）
- Modify: `batch_service.py:317-338`（`run_batch` 收尾）
- Test: `tests/test_ip_fix.py`（追加编排测试）

- [ ] **Step 1: 写失败测试（追加）**

```python
class ProcessDeviceInfoTest(unittest.TestCase):
    """配网后应顺带记录版本、确认稳定 IP 并标记在线。"""

    def test_fetches_version_and_stable_ip(self):
        device = data_manager.create_default_device("chenlong-robot-1")
        wifi = mock.patch.object(batch_service.wifi_manager, "disconnect")
        connect_ap = mock.patch.object(batch_service.wifi_manager, "connect_ap")
        probe = mock.patch.object(batch_service.car_api, "probe_car")
        mac = mock.patch.object(batch_service.car_api, "get_system_mac",
                                return_value="38:7a:cc:9b:0a:de")
        ver = mock.patch.object(batch_service.car_api, "get_ota_version",
                                return_value={"version": "0.7.7"})
        status = mock.patch.object(batch_service.car_api, "get_wifi_status",
                                   return_value={})
        scan = mock.patch.object(batch_service.car_api, "scan_wifi_from_car",
                                 return_value={"list": [{"ssid": "cls"}]})
        send = mock.patch.object(batch_service.car_api, "send_wifi_config",
                                 return_value="172.16.203.5")
        stable = mock.patch.object(batch_service.car_api, "wait_stable_ip",
                                   return_value="172.16.203.6")
        with wifi, connect_ap, probe, mac, ver, status, scan, send, stable:
            result = batch_service._process_device(
                device, "cls", "", time.time() + 60, lambda m: None)
        self.assertEqual(result["ip"], "172.16.203.6")
        self.assertEqual(device["car_version"], "0.7.7")
        self.assertTrue(device["reachable"])
```

文件顶部需要 `import time`（测试文件里已 import? 需要加）。

- [ ] **Step 2: 跑测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -k ProcessDeviceInfoTest -v
```
Expected: FAIL（`get_ota_version` 未被调用 / `device["car_version"]` 为 "" / 结果 IP 仍是 .5）

- [ ] **Step 3: 实现**

`batch_service.py` imports 增加：

```python
import ip_fix_service
import ota_package
```

`_process_device` 在取 MAC 的代码块后加：

```python
    # 固件版本（老固件可能没有该接口）
    version = ota_package.normalize_version(
        (car_api.get_ota_version() or {}).get("version") or "")
    if version:
        data_manager.update_car_version(device, version)
        log(f"  固件版本: {version}")
    check_deadline()
```

在“已在目标 WiFi”分支返回前加：

```python
        data_manager.update_reachability(
            device, True, note="配网时确认（已在目标 WiFi）")
        return {"ip": status["ip"], "was_online": True}
```

`send_wifi_config` 之后加：

```python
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
```

`run_batch` 收尾（`_resolve_lan_macs(pending, log)` 之后）加：

```python
        if on_status:
            on_status("正在按 MAC 校正各车 IP...")
        ip_fix_service.fix_devices(
            pending,
            on_log=log,
            on_device_done=on_device_done,
            cancel_check=cancel_check,
        )
```

（整段已在 `try/except` 里：本机连不上目标 WiFi 时不会跑校正。）

- [ ] **Step 4: 跑测试**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
python -m unittest discover -s tests -v
```
Expected: 新增测试 OK；原有 125 个用例不回归。

---

### Task 5: GUI（复制 + 校正按钮 + 详情）

**Files:**
- Modify: `gui_flet.py:5-23`（import）
- Modify: `gui_flet.py:89-113`（`__init__` 控件引用）
- Modify: `gui_flet.py:482-544`（按钮与卡片）
- Modify: `gui_flet.py:609-775`（设备卡片复制按钮）
- Modify: `gui_flet.py:865-917`（详情弹窗）
- Modify: `gui_flet.py:987-1011`（按钮状态列表）
- Modify: `gui_flet.py:270-334`（帮助文案）
- 新增方法放在 `_on_verify_connect` 之后

- [ ] **Step 1: 写失败测试（追加到 `tests/test_ip_fix.py`）**

```python
import flet as ft
from unittest.mock import MagicMock


class GuiWiringTest(unittest.TestCase):
    """无窗口构造页面：复制/校正入口必须存在。"""

    def _app(self):
        from gui_flet import CarConnectApp

        page = MagicMock()
        page.window = MagicMock()
        page.session = None
        return CarConnectApp(page)

    def test_fix_button_exists(self):
        app = self._app()
        self.assertIsNotNone(app.fix_btn)
        self.assertEqual(app.fix_btn.content.value, "校正 IP")

    def test_card_has_copy_button(self):
        app = self._app()
        card = app._build_device_card(_device())
        row = card.content.content
        icons = [getattr(c, "icon", None) for c in row.controls]
        self.assertIn(ft.Icons.CONTENT_COPY, icons)
```

- [ ] **Step 2: 跑测试确认失败**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -k GuiWiringTest -v
```
Expected: FAIL（`fix_btn` 为 None / 卡片无复制按钮）

- [ ] **Step 3: 实现**

1. imports 加 `import ip_fix_service`。
2. `__init__` 在 `self.verify_btn = None` 后加 `self.fix_btn = None`。
3. `_build_button_controls` 在 `verify_btn` 与 `ota_btn` 之间加：

```python
        self.fix_btn = ft.OutlinedButton(
            content=ft.Text("校正 IP"),
            icon=ft.Icons.FIND_REPLACE,
            tooltip="按设备 MAC 复核各车内网 IP（电脑需连着教室 WiFi）",
            on_click=lambda e: self._on_fix_ip(),
        )
```

`btn_card` 的 Column 在 `self.verify_btn` 后加 `self.fix_btn`。

4. 两个按钮状态列表都加 `self.fix_btn`（`_set_buttons_state_ui`、`_set_scanning_state_ui`）。

5. 复制辅助方法（放在 `_show_snackbar` 之前）：

```python
    def _copy_text(self, text, label="内容"):
        """复制到系统剪贴板；完成后 SnackBar 提示。任意线程可调。"""
        text = (text or "").strip()
        if not text:
            self._show_snackbar(f"没有可复制的{label}")
            return

        async def do_copy():
            try:
                await self.page.clipboard.set(text)
                self._show_snackbar_ui(f"{label}已复制: {text}")
            except Exception as ex:
                data_manager.write_log(f"[复制失败] {label} {text}: {ex}")

        try:
            self.page.run_task(do_copy)
        except Exception as ex:
            # 无 session 的冒烟/测试环境
            data_manager.write_log(f"[复制不可用] {label} {text}: {ex}")
```

6. 设备卡片：在 `find_btn` 之前加复制按钮，并加进 Row：

```python
        copy_ip = (device.get("lan_ip") or "").strip() if not ignored else ""
        copy_btn = ft.IconButton(
            icon=ft.Icons.CONTENT_COPY,
            tooltip="复制内网 IP" if copy_ip else "暂无内网 IP",
            icon_size=18,
            disabled=not copy_ip,
            on_click=lambda e, ip=copy_ip: self._copy_text(ip, "内网 IP"),
        )
```

Row 改为：

```python
                content=ft.Row([
                    left_bar,
                    clickable,
                    copy_btn,
                    find_btn,
                    ignore_btn,
                ], spacing=0),
```

7. 详情弹窗：`OTA 说明` 行之后加两行，再加复制按钮行：

```python
            ft.Text(f"IP 校正: {device.get('ip_fix_note') or '未校正'}", size=14),
            ft.Text(f"校正时间: {device.get('ip_fix_at') or '无'}", size=14),
            ft.Text(f"最近日志: {device.get('last_log', '无')}", size=14),
            ft.Row([
                ft.TextButton(
                    content=ft.Text("复制 IP"),
                    on_click=lambda e, t=device.get("lan_ip"): self._copy_text(t or "", "内网 IP"),
                ),
                ft.TextButton(
                    content=ft.Text("复制 MAC"),
                    on_click=lambda e, t=device.get("mac"): self._copy_text(t or "", "设备 MAC"),
                ),
            ]),
        ], spacing=8, tight=True, scroll=ft.ScrollMode.AUTO)
```

（原来的“最近日志”行保留；注释 `17 行信息` 改成 `19 行信息`。）

8. 校正流程（放在 `_start_verify` 之前）：

```python
    @report_errors
    def _on_fix_ip(self):
        targets = ip_fix_service.select_fixable(self.devices)
        if not targets:
            self._show_snackbar("没有可校正的设备（需要先配网成功并拿到设备 MAC）")
            return
        local_ip = wifi_manager.get_interface_ip()
        if not local_ip:
            self._show_snackbar("电脑未连接 WiFi，无法校正", is_error=True)
            return
        if local_ip.startswith("192.168.4."):
            self._show_snackbar("电脑当前连着小车热点，请先连接教室局域网 WiFi", is_error=True)
            return
        self._start_fix_ip(local_ip, len(targets))

    def _start_fix_ip(self, local_ip, total):
        self._set_buttons_state(False)
        self.stop_btn.visible = True
        self.is_running = True
        self.is_cancelled = False
        self.status_text.value = "正在校正 IP..."
        self.progress_bar.value = 0
        self.progress_bar.visible = True
        self._log(f"开始校正 IP（本机 IP: {local_ip}，共 {total} 台）")
        self._push(self.stop_btn, self.status_text, self.progress_bar)

        def fix_worker():
            try:
                summary = ip_fix_service.fix_devices(
                    self.devices,
                    on_device_done=lambda d: self._on_verify_device_done(d),
                    on_log=lambda msg: self._on_batch_log(msg),
                    on_progress=lambda cur, t: self._on_progress(cur, t),
                    cancel_check=lambda: self.is_cancelled,
                )
            except Exception as ex:
                self._report_error("校正 IP", ex)
                summary = {"confirmed": 0, "corrected": 0,
                           "not_found": 0, "skipped": 0}
            self._on_fix_ip_complete(summary)

        threading.Thread(target=fix_worker, daemon=True).start()

    def _on_fix_ip_complete(self, summary):
        self.is_running = False
        self.is_cancelled = False
        data_manager.save_devices(self.devices)
        self._ui(self._apply_fix_ip_complete_ui, summary)

    def _apply_fix_ip_complete_ui(self, summary):
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)
        self._refresh_device_list_ui()
        msg = (f"IP 校正完成：确认 {summary.get('confirmed', 0)} 台，"
               f"校正 {summary.get('corrected', 0)} 台，"
               f"未找到 {summary.get('not_found', 0)} 台")
        if summary.get("skipped"):
            msg += f"，跳过 {summary['skipped']} 台"
        self._log(msg)
        self._show_snackbar_ui(msg)
```

9. 帮助文案，在“验证连接 / 批量 OTA / 找车（可选）”一节追加：

```python
                "· 校正 IP：按设备 MAC 复核每台车的真实内网 IP（配网接口返回的 IP"
                "可能滞后，批量结束会自动跑一轮）；卡片右侧按钮可一键复制 IP。",
```

并在“批量配网”一节追加：

```python
                "· 配网成功后会顺带记录设备 MAC、固件版本与在线状态，不必再点验证。",
```

- [ ] **Step 4: 跑测试**

```bash
python -m unittest discover -s tests -p "test_ip_fix.py" -v
```
Expected: 全部 OK。

---

### Task 6: 全量回归、README、打包

**Files:**
- Modify: `README.md`
- 重打包 `dist/CarConnect.exe`

- [ ] **Step 1: 全量单测**

```bash
python -m unittest discover -s tests -v
```
Expected: 全绿（原 125 + 新增）。

- [ ] **Step 2: 无窗口冒烟**

```bash
python - <<'EOF'
import os, sys
sys.path.insert(0, os.getcwd())
from unittest.mock import MagicMock
import data_manager
from gui_flet import CarConnectApp

page = MagicMock()
page.window = MagicMock()
page.session = None
app = CarConnectApp(page)
d = data_manager.create_default_device("chenlong-robot-1")
d.update({"status": "success", "lan_ip": "172.16.203.10", "mac": "38:7a:cc:9b:0a:de"})
app.devices = [d]
app._build_device_card(d)
print("smoke ok, fix_btn =", app.fix_btn.content.value)
EOF
```

Expected: `smoke ok, fix_btn = 校正 IP`，无异常。

- [ ] **Step 3: README**

在功能列表与 FAQ 里补充：

```markdown
### IP 复制与校正

- 批量配网接口返回的 IP 可能滞后（车机在“仅关联成功”时就回包，之后 DHCP 还会变），
  工具会在配网后轮询车机 `/api/system/info` 确认稳定 IP，批量结束再按设备 MAC 自动校正一轮。
- 设备卡片右侧复制按钮可一键复制内网 IP；设备详情里可复制 IP / MAC。
- 工具栏「校正 IP」可随时手动复核（电脑需连着教室 WiFi）。
- 配网成功即自动记录设备 MAC、固件版本与在线状态。
```

- [ ] **Step 4: 重打包**

```bash
python build_exe.py
```
Expected: `dist/CarConnect.exe` 生成，记录大小与 sha256。

- [ ] **Step 5: 记录**

```bash
node ~/.claude/session-log/session-log.mjs log "car-connect 新增 IP 复制与按 MAC 校正：配网后 /api/system/info 确认稳定 IP、批末自动扫描同网段纠正（wlan0 MAC 匹配）、卡片/详情复制、连接后自动记录 MAC/版本/在线；tests/test_ip_fix.py 覆盖"
```
