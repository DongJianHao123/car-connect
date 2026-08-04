"""
小车机器人 WiFi 批量配网工具 — 配置常量
所有可调参数集中在此文件，修改后无需遍历代码
"""
import os

# ==================== WiFi 热点识别 ====================
# 小车 AP 热点名称前缀，扫描到的 WiFi 以此开头则判定为小车设备
AP_PREFIX = "chenlong-robot"

# ==================== 小车接口配置 ====================
# 小车 AP 热点默认分配的 IP 地址（连接小车 AP 后，小车在此 IP 上运行 HTTP 服务）
ROBOT_DEFAULT_IP = "192.168.4.1"
# 小车 HTTP 服务端口
ROBOT_PORT = 80
# 小车接收 WiFi 配置的接口路径
ROBOT_SCAN_ENDPOINT = "/scan"
ROBOT_CONNECT_ENDPOINT = "/connect"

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
# 小车 HTTP 接口请求超时（秒），小车连目标 WiFi 需要时间，不宜太短
CAR_API_TIMEOUT = 45
# 单台小车配网的总超时时间（秒），超时后跳过进入下一台
PER_DEVICE_TIMEOUT = 120
# 连接小车 AP 后，轮询验证 SSID 的超时（秒）
WIFI_CONNECT_VERIFY_TIMEOUT = 8

# ==================== 静态 IP 备选配置 ====================
# 当小车 AP 无 DHCP 服务时，为本机无线网卡配置的静态 IP（需与小车同网段）
ROBOT_SUBNET_STATIC_IP = "192.168.4.100"
ROBOT_SUBNET_MASK = "255.255.255.0"
# DHCP 快速检测超时（秒），超时后改用静态 IP
WIFI_DHCP_CHECK_TIMEOUT = 5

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
WINDOW_TITLE = "辰龙AI教育机器人WIFI批量配网工具"
# 表格列宽
TABLE_COL_AP_NAME = 280
TABLE_COL_STATUS = 80
TABLE_COL_LAN_IP = 140
# 高亮行背景色
HIGHLIGHT_COLOR = "#FFF3CD"
