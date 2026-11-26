"""
小车机器人 WiFi 批量配网工具 — 配置常量
所有可调参数集中在此文件，修改后无需遍历代码
"""
import os
import sys

# ==================== WiFi 热点识别 ====================
# 小车 AP 热点名称前缀，扫描到的 WiFi 以此开头则判定为小车设备
AP_PREFIX = "chenlong-robot"

# ==================== 小车接口配置 ====================
# 小车 AP 热点默认分配的 IP 地址（连接小车 AP 后，小车在此 IP 上运行 HTTP 服务）
ROBOT_DEFAULT_IP = "192.168.4.1"
# 小车 HTTP 服务端口
ROBOT_PORT = 80
# 小车接口路径（与固件 capp 的 routes/wifi.cpp 一致）
ROBOT_SCAN_ENDPOINT = "/api/wifi/scan"
ROBOT_CONNECT_ENDPOINT = "/api/wifi/connect"
# 查询小车当前局域网 IP（/connect 返回“获取中...”时轮询它）
ROBOT_IP_ENDPOINT = "/api/wifi/ip"
# 查询小车当前连接的 WiFi（{ssid, ip}），用于判断“配网前已在线”
ROBOT_STATUS_ENDPOINT = "/api/wifi/status"
# 查询小车系统信息（{ip, mac}），mac 为 AP 网卡（wlan0）
ROBOT_SYSTEM_INFO_ENDPOINT = "/api/system/info"
# 查询固件版本（/api/ota/version → {version, updated, package_version, service}）
ROBOT_OTA_VERSION_ENDPOINT = "/api/ota/version"
# 上传引导脚本（multipart，第一个 part 即文件；请求体上限 32MB）
ROBOT_OTA_UPDATE_ENDPOINT = "/api/ota/update"
# 机械臂角度（读车上保存的夹爪开合角度）
ROBOT_ARM_ANGLES_ENDPOINT = "/api/arm/angles"
# 只把一个舵机转到指定角度（找车：动夹爪，不跑完整抓取序列）
ROBOT_ARM_PREVIEW_ENDPOINT = "/api/arm/angles/preview"

# ==================== 超时与重试配置 ====================
# WiFi 扫描的最长等待（秒）：完全没发现匹配设备时才等满这段时间
WIFI_SCAN_TIMEOUT = 5
# 发现首批匹配后继续等待补全的时间（秒）：Windows 扫描约 1.5s 刷新完缓存，
# 留给晚到的热点一个窗口，避免只看到缓存里的一两台
WIFI_SCAN_SETTLE = 1.5
# 触发 WlanScan 后轮询可见网络列表的间隔（秒）；结果变化时立即回调
WIFI_SCAN_POLL_INTERVAL = 0.25
# 扫描过程中重新触发 WlanScan 的间隔（秒）；Windows 对扫描有节流
WIFI_SCAN_RETRIGGER_INTERVAL = 4
# 连接小车 AP 热点后等待 DHCP 分配 IP 的最大时间（秒）
WIFI_IP_WAIT_TIMEOUT = 10
# 检测 IP 分配的轮询间隔（秒）
WIFI_IP_CHECK_INTERVAL = 0.5
# 拿到 IP 后探测小车 HTTP 服务（TCP 连接 80 端口）
CAR_HTTP_PROBE_TIMEOUT = 2
CAR_HTTP_PROBE_RETRY = 5
CAR_HTTP_PROBE_INTERVAL = 0.5
# 连接小车 AP 失败时的最大重试次数
WIFI_CONNECT_RETRY = 3
# 每次重试连接的间隔（秒）
WIFI_CONNECT_INTERVAL = 2
# netsh 发起连接后，确认真正关联上热点（SSID 匹配）的最长等待（秒）
WIFI_AP_ASSOC_WAIT = 8
# 小车 HTTP 接口请求超时（秒），小车连目标 WiFi 需要时间，不宜太短
CAR_API_TIMEOUT = 45
# 单台小车配网的总超时时间（秒），超时后跳过进入下一台
PER_DEVICE_TIMEOUT = 120
# /connect 返回“获取中...”后，轮询 /api/wifi/ip 等真实内网 IP 的超时（秒）
ROBOT_IP_WAIT_TIMEOUT = 15
# /api/wifi/connect 返回 408 后，等待车拿到真实内网 IP 的时长（秒）；
# 超时仍没拿到才重新下发配置
ROBOT_CONNECT_WAIT_TIMEOUT = 20
# 配网后确认 IP 稳定：轮询 /api/system/info，连续 N 次读到同一地址才算数
IP_CONFIRM_TIMEOUT = 12
IP_CONFIRM_INTERVAL = 1.0
IP_CONFIRM_STABLE_COUNT = 2
# 「IP 校正」：电脑连回教室 WiFi 后先等 DHCP 就绪，再扫 /24
IP_FIX_SETTLE_SECONDS = 4
IP_FIX_SCAN_WORKERS = 48
IP_FIX_TCP_TIMEOUT = 0.6
IP_FIX_INFO_TIMEOUT = 2
# 「验证连接」单台小车的 HTTP 探测超时（秒）
ROBOT_VERIFY_TIMEOUT = 3
# 「验证连接」并发探测台数
ROBOT_VERIFY_WORKERS = 8
# 「找车」单次 HTTP 请求超时（秒）
FIND_CAR_TIMEOUT = 3
# 「找车」夹爪相邻两次动作之间的等待（秒）
FIND_CAR_STEP_DELAY = 0.6
# 「找车」夹爪开合次数（1 次 = 开→合）
FIND_CAR_TOGGLES = 2
# 「批量 OTA」PC 升级源端口（需放行 Windows 防火墙入站 TCP）
OTA_PORT = 18080
# 预检读版本 / 轮询版本的单次超时（秒）
OTA_PREFLIGHT_TIMEOUT = 3
# 推送引导脚本的请求超时（秒）
OTA_UPLOAD_TIMEOUT = 30
# 等待车重启时的版本轮询间隔（秒）
OTA_POLL_INTERVAL = 3
# 单台车等待升级完成的上限（秒）
OTA_WAIT_TIMEOUT = 900
# 读到目标版本后复核前的等待（秒）
OTA_VERSION_CONFIRM_DELAY = 5
# 默认并发台数（界面可调 1-10）
OTA_MAX_WORKERS = 10
# 等待重启期间的心跳日志间隔（秒）：状态变化立即打，否则每 N 秒一条（0 = 每次都打）
OTA_POLL_LOG_INTERVAL = 15
# 拉包日志的进度步长（百分比）
OTA_TRANSFER_LOG_STEP = 10
# 设备卡片进度事件的百分比步长（拉包日志仍按 OTA_TRANSFER_LOG_STEP）
OTA_TRANSFER_EVENT_STEP = 2
# 推送引导脚本后多少秒开始读车侧 boot 日志（下载/校验失败快速判定）
OTA_BOOT_CHECK_AFTER = 10

# 云端最新 OTA 版本接口（featured，无需鉴权）
CLOUD_OTA_CHECK_URL = "https://api.chenlongrobot.com/api/user/robot-versions/featured"
# 查询云端版本的 HTTP 超时（秒）
CLOUD_OTA_TIMEOUT = 15

# ==================== 文件路径配置 ====================
def _app_dir():
    """程序运行目录：打包成 exe 后取 exe 所在目录，否则取脚本所在目录。

    PyInstaller 单文件包运行时 __file__ 指向临时解压目录（_MEIPASS），
    直接用它会让设备记录/日志落在临时目录里、退出即丢。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


# 程序运行目录（exe 所在目录或脚本所在目录）
BASE_DIR = _app_dir()
# 设备数据 JSON 文件路径
DEVICE_RECORD_FILE = os.path.join(BASE_DIR, "device_record.json")
# 日志文件路径
LOG_FILE = os.path.join(BASE_DIR, "log.txt")
# 升级包下载目录（URL 方式下载到这里）
PACKAGES_DIR = os.path.join(BASE_DIR, "packages")

# ==================== 批量自动测试 ====================
# 车与车之间的默认并发数（选项面板可调 1-10）
SELFTEST_CONCURRENCY = 10
# 每台车开始前探测 /api/system/info 的超时（秒）
SELFTEST_PROBE_TIMEOUT = 3
# 单台车总时限（秒）：基础档 / 完整档
# 基础档含 2 组动作（10cm 往返 + 90° 往返，每步超时 35s），最坏 140s 才走完动作，
# 留出摄像头/舵机/WiFi 的时间余量。
SELFTEST_CAR_DEADLINE_SAFE = 240
SELFTEST_CAR_DEADLINE_FULL = 900
# 行驶动作速度（%）——/api/control 的 speed
SELFTEST_SPEED = 30
# 快照判「有画面」的最小 JPEG 字节数
SELFTEST_SNAPSHOT_MIN_BYTES = 10240
# 打开摄像头后等首帧的最长时间（秒，每秒轮询一次快照）
SELFTEST_CAMERA_FRAME_WAIT = 8
# 测试截图保存目录（与 exe 同目录）
SELFTEST_SNAPSHOT_DIR = os.path.join(BASE_DIR, "selftest_snapshots")
# 自动抓网球轮询上限（秒）
SELFTEST_DEMO_TIMEOUT = 90
# 自动抓网球默认参数（与网页 Demo 页一致）
SELFTEST_DEMO_PARAMS = {"target_size": 300, "speed": 25, "turn_speed": 25}


def resource_path(name):
    """随程序打包的资源文件路径（单文件 exe 时在 _MEIPASS 解压目录里）"""
    base = getattr(sys, "_MEIPASS", None) or BASE_DIR
    return os.path.join(base, name)

# ==================== GUI 配置 ====================
# 默认窗口尺寸
WINDOW_WIDTH = 900
WINDOW_HEIGHT = 680
# 最小窗口尺寸
WINDOW_MIN_WIDTH = 700
WINDOW_MIN_HEIGHT = 500
# 窗口标题
WINDOW_TITLE = "辰龙AI教育机器人WIFI批量配网工具"
# 日志台最多保留的行数（写入 log.txt 的日志不受影响）
LOG_VIEW_MAX_LINES = 1000
