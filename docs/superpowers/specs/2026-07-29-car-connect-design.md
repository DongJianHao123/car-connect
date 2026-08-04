# 小车机器人 WiFi 批量配网工具 — 设计文档

## 概述

Python + tkinter 桌面应用，通过 Windows WiFi 操作和 Http 接口，实现对 `chenlong-roboot-` 前缀的小车 AP 热点进行批量 WiFi 配网。最终通过 PyInstaller 打包为独立 Windows exe。

## 技术栈

- Python 3.10+，GUI 使用标准库 tkinter
- Windows WiFi 操作通过 `netsh wlan` 子进程调用
- 网络请求使用 `requests` 库
- 打包工具 PyInstaller
- 零额外数据库，数据存储使用 JSON 文件

## 模块职责

### `config.py` — 配置常量中心

所有可调参数集中定义，一处修改全局生效：

- 热点前缀 `chenlong-roboot-`
- 小车 AP 默认 IP `192.168.4.1`，端口 `80`，接口路径 `/api/configure`
- 各类超时时间、重试次数、等待间隔
- 文件路径（`device_record.json`、`log.txt`）

### `wifi_manager.py` — Windows WiFi 操作

通过 `subprocess` 调用 Windows 原生命令，零额外依赖：

- `scan_networks()` — 调用 `netsh wlan show networks mode=bssid`，过滤前缀
- `connect_ap(ssid)` — `netsh wlan connect name="xxx"`
- `disconnect()` — `netsh wlan disconnect`
- `get_current_connection()` — 获取当前连接状态
- `get_interface_ip()` — 获取网卡分配的 IP

### `data_manager.py` — 数据持久化

- `load_devices()` → 从 `device_record.json` 读取
- `save_devices(devices)` → 写入 JSON
- `export_csv(devices, path)` → 导出 CSV
- `clear_records()` → 删除 JSON 文件
- 损坏 JSON 自动备份（`.bak`）并新建空数据

### `car_api.py` — 小车接口占位

- `send_wifi_config(robot_ip, ssid, password)` → HTTP POST 占位
- 请求体 `{"ssid": "...", "password": "..."}`，返回中提取 `lan_ip`
- IP、端口、路径均可配置

### `batch_service.py` — 配网业务编排

- `run_batch(devices, ssid, password, callbacks)` — 主流程
- 每台设备串行执行 7 步：断当前 → 连 AP → 等 IP → 发配置 → 收 IP → 更新 → 断 AP
- 在独立线程中运行，通过回调更新 GUI

### `gui.py` — tkinter 界面

左右分栏布局（左 60% / 右 40%）+ 底部状态栏，4 个功能区域。

## GUI 布局

```
┌─────────────────────────────────────────────────────────────┐
│  小车机器人 WiFi 批量配网工具                                │
├────────────────────────────┬────────────────────────────────┤
│  【区域1：局域网参数配置】    │  【区域3：操作控制】              │
│  目标 WiFi：[__________]   │  [ 扫描小车热点 ]                │
│  WiFi密码：[__________]   │  [ 加载本地历史设备 ]            │
│                            │  ────────────────               │
│                            │  [ ▶ 一键批量连接 ] (主C2A)     │
├────────────────────────────┤  [ ⟳ 重试失败设备 ]            │
│  【区域2：设备列表】          │  ────────────────               │
│  进度条：[████░░░] 45%      │  [ 导出设备清单 ]               │
│  ┌──────────┬──────┬──────┐│  [ 清空本地历史 ] (警告色)     │
│  │热点名称  │状态   │内网IP││                                │
│  │          │      │      │├────────────────────────────────┤
│  │          │      │      ││  【区域4：实时日志】              │
│  │          │      │      ││  不可编辑，自动滚底              │
│  │          │      │      ││                                │
│  └──────────┴──────┴──────┘│                                │
├────────────────────────────┴────────────────────────────────┤
│  状态栏：就绪 | 设备:5 | 成功:3 | 失败:2                      │
└─────────────────────────────────────────────────────────────┘
```

- 默认窗口 900×680，最小 700×500
- 表格 3 列（热点名称、状态、内网IP），失败次数与日志通过 tooltip/双击查看
- 当前处理行高亮（`#FFF3CD`）

## 数据模型

```python
device = {
    "ap_name": "chenlong-roboot-a1b2c3",
    "status": "pending",      # pending | success | failed
    "lan_ip": "",
    "fail_count": 0,
    "last_log": ""
}
```

## 设备状态机

```
pending ──→ success
  │
  └──→ failed ──→ (重试) ──→ success / failed(fail_count++)
```

## 线程模型

- GUI 保持在主线程
- 批量配网在独立工作线程运行（单线程，确保串行）
- 工作线程通过 `root.after()` 回调更新 GUI
- 操作期间所有按钮禁用，完成或异常后恢复

## 容错与错误处理

- 单台失败不阻断整体流程，try/except 包裹每台设备
- 所有异常不崩溃程序，捕获后打印日志
- 日志同时写入 `log.txt` 文件（追加模式）
- JSON 文件损坏时自动备份并新建
- 局域网参数为空时弹窗提示
- 无设备/无匹配热点时弹窗提示

## 打包

```bash
pip install requests pyinstaller
pyinstaller --onefile --noconsole --clean --name "CarConnect" main.py
```

生成 `CarConnect.exe`，双击运行，`device_record.json` 在 exe 同级目录自动创建。

## 项目文件结构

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
