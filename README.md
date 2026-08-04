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
