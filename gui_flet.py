"""
GUI 界面模块 — Flet Material Design 3 左右分栏布局
小车机器人 WiFi 批量配网工具
"""
import asyncio
import functools
import os
import threading
import time
import traceback
import uuid
import flet as ft
from datetime import datetime
import config
import wifi_manager
import data_manager
import batch_service
import verify_service
import ota_package
import ota_service
import cloud_ota
import locate_service
import ip_fix_service
import selftest_core
import selftest_service


def report_errors(method):
    """事件处理器兜底：异常写进日志台（exe 无控制台，否则错误被静默吞掉）。"""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as ex:
            self._report_error(method.__name__, ex)
    return wrapper


_OTA_PHASE_LABELS = {
    "preflight": "OTA：预检",
    "push": "OTA：推送脚本",
    "reboot_wait": "OTA：等待重启",
    "install": "OTA：安装中…",
    "confirm": "OTA：复核版本",
    "download_failed": "OTA：下载中断",
}


def ota_phase_text(state):
    """设备卡片进度行文字；state 为空返回空串。"""
    if not state:
        return ""
    phase = state.get("phase") or ""
    if phase == "download":
        pct = state.get("pct")
        if pct is None:
            return "OTA：下载"
        size = state.get("size") or 0
        sent = state.get("sent") or 0
        return (f"OTA：下载 {pct}%（{sent / 1048576:.1f}/"
                f"{size / 1048576:.1f} MB）")
    return _OTA_PHASE_LABELS.get(phase, f"OTA：{phase}")


def ota_phase_short(state):
    text = ota_phase_text(state)
    return text[4:] if text.startswith("OTA：") else text


def ota_bar_value(state):
    """下载阶段返回 0-1 进度；其余阶段 None（不定进度条）。"""
    if not state or state.get("phase") != "download":
        return None
    pct = state.get("pct")
    if pct is None:
        return None
    return max(0, min(100, int(pct))) / 100


class CarConnectApp:
    """主应用类，管理所有 Flet GUI 组件和交互逻辑"""

    _selftest_ran = False  # 单测无窗口构造（object.__new__）也要有默认值

    def __init__(self, page: ft.Page):
        self.page = page
        self.devices = []
        self.is_running = False
        self.is_cancelled = False
        # 扫描单飞锁：避免连点重复扫描，也防止扫描线程和批量流程互相踩
        self._scanning = False
        self._scanning_target = False

        # 控件引用（在 _build_* 方法中延迟创建）
        self.theme_button = None
        self.ssid_dropdown = None
        self.password_field = None
        self.scan_wifi_btn = None
        self.scan_btn = None
        self.load_history_btn = None
        self.batch_btn = None
        self.retry_btn = None
        self.verify_btn = None
        self.fix_btn = None
        self.stop_btn = None
        self.export_btn = None
        self.clear_btn = None
        self.progress_bar = None
        self.status_text = None
        self.device_count_text = None
        self.success_count_text = None
        self.fail_count_text = None
        self.ignored_count_text = None
        self.log_textfield = None
        self.device_list_view = None
        self.empty_state = None
        self.device_list_container = None
        self.file_picker = None

        # 批量 OTA 状态
        self.ota_btn = None
        self.selftest_btn = None
        self._selftest_ran = False
        self.ota_cloud_btn = None
        self._ota_active = set()
        self._ota_states = {}
        self._ota_progress_widgets = {}
        self._last_ota_status_at = 0.0
        self.ota_package_path = ""
        self.ota_package_sha = ""
        self.ota_package_size = 0
        self.ota_package_version = ""
        self.ota_target_version = ""
        self.ota_force = False
        self.ota_workers = config.OTA_MAX_WORKERS
        self._ota_local_ip = ""

        # 找车：正在晃动夹爪的设备（ap_name 集合，防连点）
        self._finding = set()

        self._setup_page()
        self._build_ui()
        self._log("程序启动")

    # ==================== UI 线程调度 ====================

    def _ui_loop(self):
        """取 Flet 事件循环（无 session 的测试/冒烟环境返回 None）。"""
        try:
            return self.page.session.connection.loop
        except Exception:
            return None

    def _ui(self, fn, *args, **kwargs):
        """把 UI 操作调度到 Flet 事件循环线程执行。

        后台线程直接 page.update() 时不会唤醒事件循环：flet 0.86 的
        Connection.send_message 只是把消息 put_nowait 进 asyncio.Queue，
        而 put_nowait 不写自唤醒管道，循环会一直停在 selector 上，直到下一次
        与客户端交互才把更新刷出去——实测扫描结果因此延迟 2~3 分钟才显示。
        call_soon_threadsafe 会唤醒事件循环，更新立即生效。
        """
        loop = self._ui_loop()
        if loop is None:
            fn(*args, **kwargs)
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            fn(*args, **kwargs)
        else:
            loop.call_soon_threadsafe(functools.partial(fn, *args, **kwargs))

    def _push(self, *controls):
        """把指定控件（含子树）的状态推送给客户端。须在事件循环线程调用。

        page.update() 不带参数会重算整页补丁；日志越长、设备越多越慢。
        高频更新（日志/进度/状态/单个按钮）只推对应控件。
        """
        self.page.update(*controls)

    def _set_status(self, text):
        self._ui(self._apply_status, text)

    def _apply_status(self, text):
        self.status_text.value = text
        self._push(self.status_text)

    def _set_progress(self, value):
        self._ui(self._apply_progress, value)

    def _apply_progress(self, value):
        self.progress_bar.value = value
        self._push(self.progress_bar)

    # ==================== 页面配置 ====================

    def _setup_page(self):
        self.page.title = config.WINDOW_TITLE
        self.page.window.width = config.WINDOW_WIDTH
        self.page.window.height = config.WINDOW_HEIGHT
        self.page.window.min_width = config.WINDOW_MIN_WIDTH
        self.page.window.min_height = config.WINDOW_MIN_HEIGHT

        self.page.theme = ft.Theme(color_scheme_seed="#1976d2")
        self.page.dark_theme = ft.Theme(color_scheme_seed="#42a5f5")
        self.page.theme_mode = ft.ThemeMode.LIGHT

        self.page.padding = 0
        self.page.bgcolor = ft.Colors.SURFACE
        self.page.font_family = None
        self.page.window.icon = config.resource_path("logo.ico")
        self.page.update()

    # ==================== 主题切换 ====================

    def _toggle_theme(self, e):
        if self.page.theme_mode == ft.ThemeMode.LIGHT:
            self.page.theme_mode = ft.ThemeMode.DARK
            self.theme_button.icon = ft.Icons.LIGHT_MODE
            self.theme_button.tooltip = "切换亮色模式"
        else:
            self.page.theme_mode = ft.ThemeMode.LIGHT
            self.theme_button.icon = ft.Icons.DARK_MODE
            self.theme_button.tooltip = "切换暗色模式"
        self.page.update()

    # ==================== 界面构建入口 ====================

    def _build_ui(self):
        self.theme_button = ft.IconButton(
            icon=ft.Icons.DARK_MODE,
            tooltip="切换暗色模式",
            on_click=self._toggle_theme,
        )

        self.help_button = ft.IconButton(
            icon=ft.Icons.HELP_OUTLINE,
            tooltip="使用说明",
            on_click=lambda e: self._show_help_dialog(),
        )

        app_bar = ft.AppBar(
            title=ft.Text("辰龙AI教育机器人WIFI批量配网工具", size=18, weight=ft.FontWeight.W_600),
            actions=[self.help_button, self.theme_button],
        )

        # FilePicker — Flet 0.86 中此控件有兼容问题，改用 tkinter 备选
        self.file_picker = None

        # 左栏 — WiFi 配置 + 设备列表
        left_panel = self._build_left_panel()

        # 右栏 — 操作按钮 + 日志
        right_panel = self._build_right_panel()

        # 主布局：左右分栏
        main_row = ft.Row([
            left_panel,
            ft.Container(width=1, bgcolor=ft.Colors.OUTLINE_VARIANT),
            right_panel,
        ], expand=True, spacing=0)

        # 底部状态栏
        status_bar = self._build_status_bar()

        self.page.add(app_bar, main_row, status_bar)
        self.page.update()

        # 启动后自动扫描 WiFi 列表，确保下拉框有数据（on_click 也可触发刷新）
        self._on_scan_target_wifi()

    # ==================== 使用说明弹窗 ====================

    @report_errors
    def _show_help_dialog(self):
        def section(title, lines):
            return ft.Column([
                ft.Text(title, size=15, weight=ft.FontWeight.W_600),
                *[ft.Text(line, size=13) for line in lines],
            ], spacing=4, tight=True)

        content = ft.Column([
            ft.Text("三步完成批量配网", size=17, weight=ft.FontWeight.W_700),
            ft.Text("1. 在「局域网参数配置」里选教室 WiFi（点「扫描局域网WIFI」可刷新"
                    "列表），填密码；开放网络密码留空。", size=13),
            ft.Text("2. 给小车通电，点「扫描小车热点」，列表会列出所有 "
                    f"{config.AP_PREFIX}- 开头的热点。", size=13),
            ft.Text("3. 点「批量配网」，工具逐台处理，结束后弹窗汇总成功/失败台数和原因。",
                    size=13),
            ft.Divider(height=1),

            section("扫描与设备列表", [
                "· 扫描小车热点：只列出本机可见的 chenlong-robot- 前缀热点。",
                "· 加载本地历史：从 device_record.json 读回上次记录的设备。",
                "· 眼睛按钮：忽略/恢复某台车。被忽略的车不参与批量配网和重试。",
                "· 铃铛按钮：找车——让该车夹爪张开→闭合两次（需已配网拿到内网 IP）。",
                "· 点击设备卡片可查看详情（IP、MAC、版本、验证/OTA 记录等）。",
            ]),
            ft.Divider(height=1),

            section("批量配网", [
                "· 每台车依次：断开本机 WiFi → 连小车热点 → 等 DHCP/探测接口 → "
                "让小车扫描并连接教室 WiFi → 取内网 IP。",
                "· 若小车配网前已经连着目标 WiFi，则只记录 IP，不重复下发。",
                "· 单台失败会自动重试一次；单台总时限 120 秒，超时跳过不影响其它车。",
                "· 配过某台 WiFi 后，设备会记住「已配 WiFi」。切换到另一个 WiFi 再"
                "点批量配网时，这些车会自动重新配上新 WiFi。",
                "· 中途点「停止」：当前这台跑完/超时后停止后续设备。",
                "· 配网期间本机会在教室 WiFi 和小车热点之间来回切换，暂时无法上网，"
                "结束后会自动连回教室 WiFi。",
                "· 配网成功后会顺带记录设备 MAC、固件版本与在线状态，不必再点验证。",
            ]),
            ft.Divider(height=1),

            section("验证连接 / 校正 IP / 批量 OTA / 找车（可选）", [
                "· 验证连接：电脑连着教室 WiFi 时，并发只读探测每台车的内网 IP，"
                "卡片显示在线/离线；只读探测，不改小车 WiFi 配置。",
                "· 校正 IP：按设备 MAC 复核每台车的真实内网 IP（配网接口返回的 IP"
                "可能滞后，批量结束会自动跑一轮）；卡片右侧按钮可一键复制 IP。",
                "· 批量 OTA：选升级包（本地文件或 URL），逐台推送升级，可调并发 1-10。"
                "首次使用需放行防火墙入站 TCP 18080。",
                "· 找车：让指定小车夹爪开合两次，便于在一堆车里找到它。",
            ]),
            ft.Divider(height=1),

            section("常见问题", [
                "· 扫描不到小车：确认小车已通电；先确认目标 WiFi 是 2.4G 频段。",
                "· 提示小车看不到目标 WiFi：小车离路由器太远、目标是 5G，或名称选错。",
                "· 提示连上热点后无法访问 192.168.4.1：重试；反复失败请重启小车。",
                "· 本机频繁跳回教室 WiFi：在系统 WiFi 设置里暂时关掉教室 WiFi 的"
                "「自动连接」，配完再打开。",
                "· OTA 第一台就失败：Windows 防火墙拦截入站 18080，放行后重试。",
            ]),
        ], spacing=10, scroll=ft.ScrollMode.AUTO, tight=True)

        dialog = ft.AlertDialog(
            title=ft.Text("使用说明"),
            content=ft.Container(content=content, width=640, height=520),
            actions=[ft.TextButton(content=ft.Text("关闭"),
                                  on_click=lambda e: self._close_dialog())],
        )
        self._show_dialog(dialog)

    # ==================== 左栏 ====================

    def _build_left_panel(self):
        self._build_config_controls()
        self._build_device_list_controls()

        left_col = ft.Column([
            self.config_card,
            self.progress_container,
            self.device_list_container,
        ], expand=True, spacing=0)

        return ft.Container(
            content=left_col,
            expand=True,
            padding=ft.Padding(left=8, top=8, right=4, bottom=0),
        )

    def _build_config_controls(self):
        self.scan_wifi_btn = ft.TextButton(
            content=ft.Text("扫描局域网WIFI"),
            icon=ft.Icons.WIFI_FIND,
            on_click=lambda e: self._on_scan_target_wifi(),
            style=ft.ButtonStyle(padding=ft.Padding(left=8, top=4, right=8, bottom=4)),
        )

        self.ssid_dropdown = ft.Dropdown(
            label="目标 WiFi 名称",
            hint_text="点击选择或输入 WiFi 名称",
            options=[],
            editable=True,  # 扫描不到时也能手动输入（hint 一直写着“选择或输入”）
            autofocus=False,
            content_padding=ft.Padding(left=12, top=8, right=12, bottom=8),
        )

        self.password_field = ft.TextField(
            label="WiFi 密码",
            password=True,
            can_reveal_password=True,
            content_padding=ft.Padding(left=12, top=8, right=12, bottom=8),
        )

        self.config_card = ft.Card(
            content=ft.Container(
                padding=ft.Padding(left=16, top=12, right=16, bottom=12),
                content=ft.Column([
                    ft.Row([
                        ft.Text("局域网参数配置", size=15, weight=ft.FontWeight.W_600),
                        self.scan_wifi_btn,
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ft.Divider(height=1),
                    self.ssid_dropdown,
                    self.password_field,
                ], spacing=8),
            ),
            margin=ft.Margin(left=0, top=0, right=0, bottom=6),
        )

        # 进度条
        self.progress_bar = ft.ProgressBar(
            width=None,
            value=0,
            visible=False,
            bar_height=4,
            color=ft.Colors.BLUE,
        )
        self.progress_container = ft.Container(
            content=self.progress_bar,
            padding=ft.Padding(left=4, top=0, right=4, bottom=4),
        )

    def _build_device_list_controls(self):
        # 扫描和加载按钮（放在设备列表标题栏）
        self.scan_btn = ft.TextButton(
            content=ft.Text("扫描小车热点"),
            icon=ft.Icons.WIFI_FIND,
            on_click=lambda e: self._on_scan(),
            style=ft.ButtonStyle(padding=ft.Padding(left=8, top=4, right=8, bottom=4)),
        )

        self.load_history_btn = ft.TextButton(
            content=ft.Text("加载本地历史"),
            icon=ft.Icons.HISTORY,
            on_click=lambda e: self._on_load_history(),
            style=ft.ButtonStyle(padding=ft.Padding(left=8, top=4, right=8, bottom=4)),
        )

        self.empty_state = ft.Container(
            content=ft.Column([
                ft.Icon(ft.Icons.DEVICES_OTHER, size=48, color=ft.Colors.GREY_400),
                ft.Text("暂无设备", size=16, weight=ft.FontWeight.W_500),
                ft.Text("请点击「扫描小车热点」搜索设备", size=14, color=ft.Colors.GREY_500),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8),
            padding=40,
            alignment=ft.Alignment(0, 0),
        )

        self.device_list_view = ft.ListView(
            spacing=4,
            padding=ft.Padding(left=0, top=4, right=0, bottom=4),
        )

        # 设备列表内容容器（Card 内部）
        self.device_list_inner = ft.Container(
            content=self.empty_state,
            expand=True,
        )

        # 设备列表卡片
        self.device_list_container = ft.Card(
            content=ft.Container(
                padding=ft.Padding(left=16, top=10, right=16, bottom=10),
                content=ft.Column([
                    ft.Row([
                        ft.Text("设备列表", size=15, weight=ft.FontWeight.W_600),
                        ft.Row([
                            self.load_history_btn,
                            self.scan_btn,
                        ], spacing=4),
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ft.Divider(height=1),
                    self.device_list_inner,
                ], expand=True, spacing=4),
                expand=True,
            ),
            expand=True,
            margin=ft.Margin(left=0, top=0, right=0, bottom=0),
        )

    # ==================== 右栏 ====================

    def _build_right_panel(self):
        self._build_button_controls()
        self._build_log_controls()

        right_col = ft.Column([
            self.btn_card,
            self.log_card,
        ], expand=True, spacing=6)

        return ft.Container(
            content=right_col,
            width=300,
            padding=ft.Padding(left=4, top=8, right=8, bottom=0),
        )

    def _build_button_controls(self):
        self.batch_btn = ft.FilledButton(
            content=ft.Text("一键批量连接"),
            icon=ft.Icons.PLAY_ARROW,
            on_click=lambda e: self._on_batch_connect(),
        )

        self.retry_btn = ft.OutlinedButton(
            content=ft.Text("重试失败设备"),
            icon=ft.Icons.REPLAY,
            on_click=lambda e: self._on_retry_failed(),
        )

        self.verify_btn = ft.OutlinedButton(
            content=ft.Text("验证连接"),
            icon=ft.Icons.NETWORK_CHECK,
            on_click=lambda e: self._on_verify_connect(),
        )

        self.fix_btn = ft.OutlinedButton(
            content=ft.Text("校正 IP"),
            icon=ft.Icons.FIND_REPLACE,
            tooltip="按设备 MAC 复核各车内网 IP（电脑需连着教室 WiFi）",
            on_click=lambda e: self._on_fix_ip(),
        )

        self.ota_btn = ft.OutlinedButton(
            content=ft.Text("批量 OTA"),
            icon=ft.Icons.SYSTEM_UPDATE_ALT,
            on_click=lambda e: self._on_ota_click(),
        )

        self.selftest_btn = ft.OutlinedButton(
            content=ft.Text("批量测试"),
            icon=ft.Icons.SCIENCE,
            tooltip="对在线小车批量执行自动测试（基础档/完整档）",
            on_click=lambda e: self._on_selftest_click(),
        )

        self.stop_btn = ft.FilledButton(
            content=ft.Text("中断操作"),
            icon=ft.Icons.STOP,
            on_click=lambda e: self._on_stop(),
            style=ft.ButtonStyle(bgcolor=ft.Colors.RED, color=ft.Colors.WHITE),
            visible=False,
        )

        self.export_btn = ft.OutlinedButton(
            content=ft.Text("导出设备清单"),
            icon=ft.Icons.FILE_DOWNLOAD,
            on_click=lambda e: self._on_export(),
        )

        self.clear_btn = ft.OutlinedButton(
            content=ft.Text("清空本地历史"),
            icon=ft.Icons.DELETE_OUTLINE,
            on_click=lambda e: self._on_clear_history(),
        )

        self.btn_card = ft.Card(
            content=ft.Container(
                padding=ft.Padding(left=12, top=10, right=12, bottom=10),
                content=ft.Column([
                    ft.Text("操作控制", size=15, weight=ft.FontWeight.W_600),
                    ft.Divider(height=1),
                    self.batch_btn,
                    self.retry_btn,
                    self.verify_btn,
                    self.fix_btn,
                    self.ota_btn,
                    self.selftest_btn,
                    self.stop_btn,
                    ft.Divider(height=1),
                    self.export_btn,
                    self.clear_btn,
                ], spacing=6),
            ),
            margin=ft.Margin(left=0, top=0, right=0, bottom=0),
        )

    def _build_log_controls(self):
        self.log_textfield = ft.TextField(
            read_only=True,
            multiline=True,
            min_lines=1,
            border=ft.InputBorder.NONE,
            text_style=ft.TextStyle(
                color="#d4d4d4",
                font_family="Consolas",
                size=12,
            ),
            value="",
            expand=True,
        )

        # 用 Container 包裹 TextField 来实现撑满的黑色背景
        self.log_container_wrapper = ft.Container(
            content=self.log_textfield,
            bgcolor="#1e1e1e",
            border_radius=ft.BorderRadius(4, 4, 4, 4),
            padding=ft.Padding(left=4, top=4, right=4, bottom=4),
            expand=True,
        )

        self.log_card = ft.Card(
            content=ft.Container(
                padding=ft.Padding(left=8, top=8, right=8, bottom=8),
                content=ft.Column([
                    ft.Text("实时日志", size=15, weight=ft.FontWeight.W_600),
                    ft.Divider(height=1),
                    self.log_container_wrapper,
                ], expand=True, spacing=4),
                expand=True,
            ),
            expand=True,
            margin=ft.Margin(left=0, top=0, right=0, bottom=0),
        )

    # ==================== 底部状态栏 ====================

    def _build_status_bar(self):
        self.status_text = ft.Text("就绪", size=12, italic=True)
        self.device_count_text = ft.Text("设备: 0", size=12)
        self.success_count_text = ft.Text("成功: 0", size=12)
        self.fail_count_text = ft.Text("失败: 0", size=12)
        self.ignored_count_text = ft.Text("忽略: 0", size=12)

        return ft.Container(
            content=ft.Row([
                self.status_text,
                ft.Row([
                    self.device_count_text,
                    self.success_count_text,
                    self.fail_count_text,
                    self.ignored_count_text,
                ], spacing=20),
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            padding=ft.Padding(left=16, top=6, right=16, bottom=6),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
        )

    # ==================== 设备卡片 ====================

    def _build_device_card(self, device):
        status = device.get("status", "pending")
        lan_ip = device.get("lan_ip", "")
        lan_mac = device.get("lan_mac", "")
        ignored = bool(device.get("ignored"))
        was_online = bool(device.get("was_online")) and status == "success"

        status_config = {
            "pending": {"color": ft.Colors.ORANGE, "icon": ft.Icons.HOURGLASS_EMPTY, "text": "未处理"},
            "success": {"color": ft.Colors.GREEN,  "icon": ft.Icons.CHECK_CIRCLE,     "text": "配网成功"},
            "failed":  {"color": ft.Colors.RED,    "icon": ft.Icons.ERROR,             "text": "配网失败"},
        }
        cfg = status_config.get(status, status_config["pending"])

        if ignored:
            bar_color = ft.Colors.GREY_500
            chip_text, chip_icon = "已忽略", ft.Icons.VISIBILITY_OFF
            title_color = ft.Colors.GREY_500
            subtitle = ft.Text("不参与配网", size=12, color=ft.Colors.GREY_500)
        else:
            title_color = None
            if was_online:
                bar_color = ft.Colors.GREEN
                chip_text, chip_icon = "已在线", ft.Icons.CHECK_CIRCLE
            else:
                bar_color = cfg["color"]
                chip_text, chip_icon = cfg["text"], cfg["icon"]
            if status == "success":
                parts = [p for p in (lan_ip, lan_mac) if p]
                subtitle = ft.Text(" · ".join(parts), size=12, color=cfg["color"])
            else:
                subtitle = ft.Text(lan_ip, size=12, color=cfg["color"]) if lan_ip else ft.Text("")

        left_bar = ft.Container(
            width=4,
            bgcolor=bar_color,
            border_radius=ft.BorderRadius(top_left=8, top_right=0, bottom_left=8, bottom_right=0),
        )

        chip = ft.Chip(
            label=ft.Text(chip_text, size=11),
            leading=ft.Icon(chip_icon, size=14),
            bgcolor=ft.Colors.with_opacity(0.15, bar_color),
            padding=ft.Padding(left=4, top=1, right=4, bottom=1),
        )

        # 当前固件版本小标（来自「验证连接」或批量 OTA 的探测结果）
        version_badge = None
        car_version = (device.get("car_version") or "").strip()
        if car_version:
            version_at = device.get("car_version_at") or ""
            version_badge = ft.Text(
                f"v{car_version}", size=11, color=ft.Colors.INDIGO,
                weight=ft.FontWeight.W_500,
                tooltip="当前固件版本" + (f"（查询于 {version_at}）" if version_at else ""),
            )

        # 连接验证结果小标（与配网状态无关，只是最近一次验证的结果）
        reach_badge = None
        reachable = device.get("reachable")
        if reachable is not None:
            reach_color = ft.Colors.GREEN if reachable else ft.Colors.RED
            checked_at = device.get("checked_at", "")
            reach_badge = ft.Text(
                ("在线 " if reachable else "离线 ") + checked_at[11:16],
                size=11,
                color=reach_color,
                weight=ft.FontWeight.W_500,
                tooltip=("验证在线" if reachable else "验证离线") + (f"（{checked_at}）" if checked_at else ""),
            )

        # 批量 OTA 结果小标（与配网状态无关）
        ota_badge = None
        ota_status = device.get("ota_status") or ""
        if device["ap_name"] in self._ota_active:
            ota_badge = ft.Text("升级中", size=11, color=ft.Colors.ORANGE,
                                weight=ft.FontWeight.W_500)
        elif ota_status:
            ota_cfg = {
                "success": ("已升级", ft.Colors.GREEN),
                "failed": ("OTA失败", ft.Colors.RED),
                "skipped_latest": ("已最新", ft.Colors.GREY),
                "skipped_newer": ("版本较新", ft.Colors.BLUE_GREY),
                "interrupted": ("OTA中断", ft.Colors.ORANGE),
            }.get(ota_status)
            if ota_cfg:
                note = device.get("ota_note") or ""
                at = device.get("ota_at") or ""
                ota_badge = ft.Text(
                    ota_cfg[0], size=11, color=ota_cfg[1],
                    weight=ft.FontWeight.W_500,
                    tooltip=(note + (f"（{at}）" if at else "")).strip() or None,
                )

        # 批量自动测试结果小标（与配网/OTA 状态无关）
        selftest_badge = None
        selftest_detail_btn = None
        selftest_record = device.get("selftest")
        if selftest_record:
            selftest_summary = selftest_record.get("summary") or {}
            selftest_error = (selftest_record.get("error") or "").strip()
            when = data_manager.format_selftest_ts(selftest_record)
            tip = (f"{when} · " if when else "") + (
                selftest_error or data_manager.selftest_result_text(selftest_record))
            if selftest_error.startswith("预检失败") or selftest_error == "不可达":
                selftest_badge = ft.Text(
                    "⛔ 不可测", size=11, color=ft.Colors.GREY_600,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            elif selftest_error == "已取消":
                selftest_badge = ft.Text(
                    "⚪ 已取消", size=11, color=ft.Colors.GREY_600,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            elif selftest_summary.get("ok"):
                selftest_badge = ft.Text(
                    f"✅ {selftest_summary.get('pass', 0)}/{selftest_summary.get('total', 0)}",
                    size=11, color=ft.Colors.GREEN,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            else:
                selftest_badge = ft.Text(
                    f"❌ {selftest_summary.get('fail', 0)}/{selftest_summary.get('total', 0)}",
                    size=11, color=ft.Colors.RED,
                    weight=ft.FontWeight.W_500, tooltip=tip)
            selftest_detail_btn = ft.TextButton(
                content=ft.Text("🧪 测试详情", size=11),
                height=24,
                tooltip="查看自动测试详情",
                on_click=lambda e, d=device: self._show_selftest_detail(d),
            )
        elif self._selftest_ran:
            selftest_badge = ft.Text(
                "⚪ 未测", size=11, color=ft.Colors.GREY_600,
                weight=ft.FontWeight.W_500)

        right_row = ft.Row(
            [c for c in (version_badge, reach_badge, ota_badge,
                         selftest_badge, chip)
             if c is not None],
            spacing=6)

        title_row = ft.Row([
            ft.Text(device["ap_name"], size=13, weight=ft.FontWeight.W_500, color=title_color),
            right_row,
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

        info_controls = [title_row, subtitle]
        ota_state = self._ota_states.get(device["ap_name"])
        if ota_state is not None:
            bar = ft.ProgressBar(value=ota_bar_value(ota_state), bar_height=3,
                                 color=ft.Colors.ORANGE, expand=True)
            label = ft.Text(
                ota_phase_text(ota_state), size=11,
                color=(ft.Colors.RED
                       if ota_state.get("phase") == "download_failed"
                       else ft.Colors.ORANGE_700))
            self._ota_progress_widgets[device["ap_name"]] = (bar, label)
            info_controls.append(ft.Row(
                [bar, label], spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER))
        info_column = ft.Column(info_controls, spacing=2)

        clickable = ft.Container(
            content=info_column,
            padding=ft.Padding(left=10, top=8, right=10, bottom=8),
            expand=True,
            on_click=lambda e, d=device: self._show_device_detail(d),
        )

        ignore_btn = ft.IconButton(
            icon=ft.Icons.VISIBILITY_OFF if not ignored else ft.Icons.VISIBILITY,
            tooltip="忽略此设备（不参与配网）" if not ignored else "恢复参与配网",
            icon_size=18,
            disabled=self.is_running,
            on_click=lambda e, d=device: self._on_toggle_ignore(d),
        )

        copy_ip = (lan_ip or "").strip() if not ignored else ""
        copy_btn = ft.IconButton(
            icon=ft.Icons.CONTENT_COPY,
            tooltip="复制内网 IP" if copy_ip else "暂无内网 IP",
            icon_size=18,
            disabled=not copy_ip,
            on_click=lambda e, ip=copy_ip: self._copy_text(ip, "内网 IP"),
        )

        # 找车只需小车回一次 HTTP（毫秒级），夹爪开合是后台动画：不长时间禁用按钮，
        # 只用橙色图标表示「开合中」，避免车早已响应、按钮却还灰着。
        finding = device["ap_name"] in self._finding
        find_btn = ft.IconButton(
            icon=ft.Icons.NOTIFICATIONS_ACTIVE,
            tooltip="正在让夹爪开合…" if finding else "找车：让夹爪开合两次",
            icon_size=18,
            icon_color=ft.Colors.ORANGE if finding else None,
            disabled=self.is_running,
            on_click=lambda e, d=device: self._on_find_car(d),
        )

        card_bg = None
        if ignored:
            card_bg = ft.Colors.with_opacity(0.04, ft.Colors.GREY)
        elif status == "pending" and self.is_running:
            card_bg = ft.Colors.with_opacity(0.08, ft.Colors.ORANGE)

        # 详情按钮必须在 clickable 容器之外：Flet 里父 Container 的 on_click
        # 会抢走子按钮的手势，放里面点了没反应（实测）。
        card = ft.Card(
            content=ft.Container(
                content=ft.Row([
                    c for c in (
                        left_bar,
                        clickable,
                        selftest_detail_btn,
                        copy_btn,
                        find_btn,
                        ignore_btn,
                    ) if c is not None
                ], spacing=0),
                padding=0,
                bgcolor=card_bg,
            ),
            margin=ft.Margin(left=0, top=0, right=0, bottom=2),
        )

        return card

    def _refresh_device_list(self, highlight_device=None):
        self._ui(self._refresh_device_list_ui, highlight_device)

    def _refresh_device_list_ui(self, highlight_device=None):
        self.device_list_view.controls.clear()
        self._ota_progress_widgets = {}

        if not self.devices:
            self.device_list_inner.content = self.empty_state
        else:
            for device in self.devices:
                self.device_list_view.controls.append(self._build_device_card(device))
            self.device_list_inner.content = self.device_list_view

        self._update_status_counts()
        self._push(self.device_list_inner, self.device_count_text,
                   self.success_count_text, self.fail_count_text,
                   self.ignored_count_text)

    @report_errors
    def _on_toggle_ignore(self, device):
        if self.is_running:
            self._show_snackbar("配网进行中，无法修改忽略状态")
            return
        device["ignored"] = not device.get("ignored", False)
        data_manager.save_devices(self.devices)
        action = "已忽略" if device["ignored"] else "已恢复"
        self._log(f"{action}设备: {device['ap_name']}")
        self._refresh_device_list()

    # ==================== 找车 ====================

    @report_errors
    def _on_find_car(self, device):
        if self.is_running:
            self._show_snackbar("正在进行其他操作，稍后再试")
            return
        name = device["ap_name"]
        if name in self._finding:
            self._show_snackbar("这台车正在开合夹爪，请稍候")
            return
        ip = (device.get("lan_ip") or "").strip()
        if not batch_service.is_valid_lan_ip(ip):
            self._show_snackbar("这台车还没有可用的内网 IP，请先配网", is_error=True)
            return
        self._finding.add(name)
        self._log(f"找车: {name}（{ip}）夹爪开合两次…")
        self._refresh_device_list()
        threading.Thread(target=self._find_car_worker, args=(device,),
                         daemon=True).start()

    def _find_car_worker(self, device):
        name = device["ap_name"]
        ip = (device.get("lan_ip") or "").strip()
        ok, err, failure = False, "", None
        try:
            ok, err = locate_service.wiggle_gripper(ip, log=self._log)
        except Exception as ex:
            failure = ex

        # 先解除「开合中」标记并刷新按钮，再写日志/弹提示：
        # 否则按钮恢复会排在日志补丁之后，被大段日志文本拖慢。
        self._finding.discard(name)
        try:
            self._refresh_device_list()
        except Exception as ex:
            # 后台线程里的异常不会被 report_errors 兜住，必须自己落盘，别静默
            data_manager.write_log(f"[错误] 找车后刷新设备列表失败: {ex}")
            try:
                self._ui(self.page.update)
            except Exception:
                pass

        if failure is not None:
            self._report_error(self._find_car_worker.__name__, failure)
            return
        if ok:
            self._log(f"找车完成: {name}（{ip}）夹爪已开合两次")
            self._show_snackbar(f"已让 {name} 的夹爪开合两次")
        else:
            self._log(f"找车失败: {name}（{ip}）: {err}")
            self._show_snackbar(f"找车失败：{err}", is_error=True)

    @report_errors
    def _on_find_car_from_detail(self, device):
        self._close_dialog()
        self._on_find_car(device)

    def _show_device_detail(self, device):
        status_map = {"pending": "未处理", "success": "配网成功", "failed": "配网失败"}
        status_text = status_map.get(device.get("status"), "未处理")
        if device.get("status") == "success" and device.get("was_online"):
            status_text = "已在线（跳过配网）"
        ignored_text = "已忽略（不参与配网）" if device.get("ignored") else "参与配网"
        reachable = device.get("reachable")
        if reachable is None:
            verify_text = "未验证"
        else:
            verify_text = "在线" if reachable else "离线"
        verify_note = device.get("reachable_note") or "无"
        ota_map = {"success": "升级成功", "failed": "升级失败",
                   "skipped_latest": "已是最新", "skipped_newer": "版本更高，已跳过",
                   "interrupted": "已中断"}
        ota_text = ota_map.get(device.get("ota_status") or "", "未升级")

        detail_content = ft.Column([
            ft.Text(f"热点名称: {device['ap_name']}", size=14),
            ft.Text(f"配网状态: {status_text}", size=14),
            ft.Text(f"忽略状态: {ignored_text}", size=14),
            ft.Text(f"内网IP: {device.get('lan_ip') or '未获取'}", size=14),
            ft.Text(f"已配 WiFi: {device.get('configured_ssid') or '未记录'}", size=14),
            ft.Text(f"设备MAC(AP): {device.get('mac') or '未获取'}", size=14),
            ft.Text(f"内网MAC: {device.get('lan_mac') or '未获取'}", size=14),
            ft.Text(f"失败次数: {device.get('fail_count', 0)}", size=14),
            ft.Text(f"验证状态: {verify_text}", size=14),
            ft.Text(f"离线原因: {verify_note}", size=14),
            ft.Text(f"上次验证: {device.get('checked_at') or '无'}", size=14),
            ft.Text(f"当前版本: {device.get('car_version') or '未知'}", size=14),
            ft.Text(f"版本查询时间: {device.get('car_version_at') or '无'}", size=14),
            ft.Text(f"OTA 状态: {ota_text}", size=14),
            ft.Text(f"目标版本: {device.get('ota_version') or '无'}", size=14),
            ft.Text(f"OTA 时间: {device.get('ota_at') or '无'}", size=14),
            ft.Text(f"OTA 说明: {device.get('ota_note') or '无'}", size=14),
            ft.Text(f"IP 校正: {device.get('ip_fix_note') or '未校正'}", size=14),
            ft.Text(f"校正时间: {device.get('ip_fix_at') or '无'}", size=14),
            ft.Text(f"最近日志: {device.get('last_log', '无')}", size=14),
            ft.Divider(height=1),
            *self._selftest_detail_controls(device),
            ft.Row([
                ft.TextButton(
                    content=ft.Text("复制 IP"),
                    on_click=lambda e, t=device.get("lan_ip"):
                    self._copy_text(t or "", "内网 IP"),
                ),
                ft.TextButton(
                    content=ft.Text("复制 MAC"),
                    on_click=lambda e, t=device.get("mac"):
                    self._copy_text(t or "", "设备 MAC"),
                ),
            ]),
        ], spacing=8, tight=True, scroll=ft.ScrollMode.AUTO)

        dialog = ft.AlertDialog(
            title=ft.Text("设备详情"),
            # 19 行信息在 500px 高的窗口里会溢出：给内容限高并允许滚动
            content=ft.Container(width=460, height=360, content=detail_content),
            actions=[
                ft.TextButton(
                    content=ft.Text("找车（夹爪开合两次）"),
                    on_click=lambda e, d=device: self._on_find_car_from_detail(d),
                ),
                ft.TextButton(content=ft.Text("关闭"),
                              on_click=lambda e: self._close_dialog()),
            ],
        )

        self._show_dialog(dialog)

    def _show_selftest_detail(self, device):
        """卡片「🧪 测试详情」：只弹自动测试结果，不混设备信息。"""
        dialog = ft.AlertDialog(
            title=ft.Text(f"测试详情 · {device['ap_name']}"),
            content=ft.Container(width=460, height=360, content=ft.Column(
                self._selftest_detail_controls(device), spacing=8,
                tight=True, scroll=ft.ScrollMode.AUTO)),
            actions=[ft.TextButton(content=ft.Text("关闭"),
                                   on_click=lambda e: self._close_dialog())],
        )
        self._show_dialog(dialog)

    def _show_dialog(self, dialog):
        self._ui(self._show_dialog_ui, dialog)

    def _show_dialog_ui(self, dialog):
        """Flet 0.86 只认 page.show_dialog；旧版的 page.dialog 赋值会被静默忽略。"""
        if hasattr(self.page, "show_dialog"):
            self.page.show_dialog(dialog)
        else:
            self.page.dialog = dialog
            dialog.open = True
            self.page.update()

    def _close_dialog(self):
        self._ui(self._close_dialog_ui)

    def _close_dialog_ui(self):
        if hasattr(self.page, "pop_dialog"):
            self.page.pop_dialog()
        else:
            self.page.dialog.open = False
            self.page.update()

    def _report_error(self, where, ex):
        trace = "".join(traceback.format_exception(type(ex), ex, ex.__traceback__))
        data_manager.write_log(f"[错误] {where}\n{trace}")
        self._log(f"出错（{where}）: {type(ex).__name__}: {ex}")
        try:
            self._show_snackbar(f"操作出错: {ex}（详见日志）", is_error=True)
        except Exception:
            pass

    def _update_status_counts(self):
        total = len(self.devices)
        success = sum(1 for d in self.devices if d.get("status") == "success")
        failed = sum(1 for d in self.devices
                     if d.get("status") == "failed" and not d.get("ignored"))
        ignored = sum(1 for d in self.devices if d.get("ignored"))
        self.device_count_text.value = f"设备: {total}"
        self.success_count_text.value = f"成功: {success}"
        self.fail_count_text.value = f"失败: {failed}"
        self.ignored_count_text.value = f"忽略: {ignored}"

    # ==================== 日志 ====================

    def _log(self, message):
        # 毫秒时间戳：扫描/连接时序排错时需要精确到亚秒。
        # 时间戳/落盘在调用线程立即完成（保证与真实事件时刻一致），
        # 只有日志台的控件更新调度到事件循环线程。
        timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        line = f"[{timestamp}] {message}"
        data_manager.write_log(message)
        self._ui(self._append_log_line, line)

    def _append_log_line(self, line):
        current = self.log_textfield.value
        text = (current + line + "\n") if current else (line + "\n")
        # 只保留最近 N 行：每加一行都要把整段文本推给客户端，无限增长会越来越慢
        lines = text.split("\n")
        if len(lines) > config.LOG_VIEW_MAX_LINES + 1:
            text = "\n".join(lines[-config.LOG_VIEW_MAX_LINES:])
        self.log_textfield.value = text
        self._push(self.log_textfield)

    # ==================== 按钮状态管理 ====================

    def _set_buttons_state(self, enabled):
        self._ui(self._set_buttons_state_ui, enabled)

    def _set_buttons_state_ui(self, enabled):
        controls = [
            self.scan_btn, self.load_history_btn, self.batch_btn,
            self.retry_btn, self.verify_btn, self.fix_btn, self.ota_btn,
            self.selftest_btn,
            self.export_btn, self.clear_btn, self.ssid_dropdown,
            self.password_field, self.scan_wifi_btn,
        ]
        for c in controls:
            c.disabled = not enabled
        self._push(*controls)

    def _set_scanning_state(self, scanning):
        self._ui(self._set_scanning_state_ui, scanning)

    def _set_scanning_state_ui(self, scanning):
        """扫描期间只禁用会与扫描结果冲突的操作，导出/查看/输入仍可用。"""
        controls = [
            self.scan_btn, self.load_history_btn, self.batch_btn,
            self.retry_btn, self.verify_btn, self.fix_btn, self.ota_btn,
            self.selftest_btn,
            self.clear_btn, self.scan_wifi_btn,
        ]
        for c in controls:
            c.disabled = scanning
        self.scan_wifi_btn.disabled = scanning or self._scanning_target
        self._push(*controls)

    # ==================== 剪贴板 ====================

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

    # ==================== SnackBar ====================

    def _show_snackbar(self, message, is_error=False):
        self._ui(self._show_snackbar_ui, message, is_error)

    def _show_snackbar_ui(self, message, is_error=False):
        # Flet 控件按值比较：内容相同的 SnackBar 会被判为「已在对话框中」
        # （pop_dialog 只置 open=False，不从栈里移除），show_dialog 直接抛异常，
        # 同一条提示第二次就弹不出来。给每条提示一个唯一 key 绕开值比较。
        snack = ft.SnackBar(
            key=f"snack-{uuid.uuid4().hex}",
            content=ft.Text(message),
            bgcolor=ft.Colors.ERROR if is_error else None,
        )
        self._show_dialog_ui(snack)

    # ==================== 事件: 扫描目标 WiFi ====================

    @report_errors
    def _on_scan_target_wifi(self):
        if self._scanning_target:
            return
        self._scanning_target = True
        self.scan_wifi_btn.disabled = True
        # 显示加载状态
        self.ssid_dropdown.hint_text = "正在扫描..."
        self.ssid_dropdown.options = [ft.dropdown.Option("__loading__", text="正在扫描...")]
        self._log("扫描本机周边 WiFi...")
        self._push(self.scan_wifi_btn, self.ssid_dropdown)

        found = set()

        def progress(networks):
            # 后台线程回调：缓存结果先填进下拉框，后续扫描到的新网络继续补全
            if not networks:
                return
            found.update(networks)
            self._ui(self._apply_ssid_options, sorted(found), "选择或输入 WiFi 名称")

        def worker():
            try:
                networks = wifi_manager.scan_all_networks(
                    on_update=progress, log=self._log)
                merged = sorted(found | set(networks))
                if merged:
                    self._ui(self._apply_ssid_options, merged,
                             "选择或输入 WiFi 名称")
                    self._log(f"扫描到 {len(merged)} 个 WiFi 网络")
                else:
                    self._ui(self._apply_ssid_options, [], "未扫描到 WiFi 网络")
                    self._log("未扫描到 WiFi 网络")
            except Exception as e:
                self._log(f"扫描失败: {e}")
                self._ui(self._apply_ssid_options, [], "扫描失败，点击重试")
            finally:
                self._scanning_target = False
                # 主扫描还在跑时保持禁用，避免两个扫描并发
                self._ui(self._apply_scan_wifi_done)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ssid_options(self, names, hint_text):
        self.ssid_dropdown.options = [ft.dropdown.Option(n) for n in names]
        self.ssid_dropdown.hint_text = hint_text
        self._push(self.ssid_dropdown)

    def _apply_scan_wifi_done(self):
        self.scan_wifi_btn.disabled = self._scanning
        self._push(self.scan_wifi_btn)

    # ==================== 事件: 扫描小车热点 ====================

    @report_errors
    def _on_scan(self):
        if self._scanning:
            return
        self._scanning = True
        self._set_scanning_state(True)
        self.status_text.value = "正在扫描 WiFi..."
        self._log("开始扫描周边 WiFi 热点...")
        self._push(self.status_text)

        # 累计本次扫描发现过的设备（快照可能短暂变少，不能只信最后一次）
        found = set()

        def progress(matched):
            # 后台线程回调：发现就立即上屏，按钮状态留到扫描结束统一恢复
            new_names = [s for s in matched if s not in found]
            if new_names:
                found.update(new_names)
                self.devices = data_manager.merge_scan_result(
                    self.devices, sorted(found))
                self._refresh_device_list()
                self._log(f"  发现 {len(new_names)} 台新设备: {', '.join(new_names)}")
            self._set_status(f"扫描中... 已发现 {len(found)} 台")

        def worker():
            try:
                ap_list = wifi_manager.scan_networks(
                    on_update=progress, log=self._log)
                self._on_scan_result(sorted(found | set(ap_list)))
            except Exception as e:
                err_msg = str(e)
                self._log(f"扫描失败: {err_msg}")
                self._show_snackbar(f"WiFi 扫描出错: {err_msg}", is_error=True)
                self._set_status("扫描失败")
            finally:
                self._scanning = False
                self._set_scanning_state(False)

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_result(self, ap_list):
        self._ui(self._apply_scan_result, ap_list)

    def _apply_scan_result(self, ap_list):
        self._log(f"扫描完成，发现 {len(ap_list)} 台小车设备")
        self.status_text.value = "就绪"
        self._push(self.status_text)

        if not ap_list:
            self._show_snackbar_ui(
                f"未扫描到小车设备热点\n匹配前缀: {config.AP_PREFIX}")
            return

        # 与已有记录合并：保留状态/IP/MAC/忽略标记，只新增本次新出现的热点
        self.devices = data_manager.merge_scan_result(self.devices, ap_list)
        self._refresh_device_list_ui()
        self._log(f"已更新设备列表，共 {len(self.devices)} 台设备")

    # ==================== 事件: 加载历史 ====================

    @report_errors
    def _on_load_history(self):
        loaded = data_manager.load_devices()
        if loaded:
            self.devices = loaded
            self._log(f"已加载 {len(self.devices)} 条历史设备记录")
        else:
            self._show_snackbar("无历史设备记录")
        self._refresh_device_list()

    # ==================== 事件: 批量配网 ====================

    @report_errors
    def _on_batch_connect(self):
        target_ssid = (self.ssid_dropdown.value or "").strip()
        if not target_ssid:
            self._show_snackbar("请输入目标 WiFi 名称", is_error=True)
            return

        target_password = self.password_field.value or ""

        error = batch_service.validate_target(target_ssid, target_password)
        if error:
            self._show_snackbar(error, is_error=True)
            return

        pending = batch_service.select_pending(self.devices, target_ssid)
        if not pending:
            if self.devices and all(d.get("ignored") for d in self.devices):
                self._show_snackbar("没有需要配网的设备（所有设备均已忽略）")
            else:
                self._show_snackbar(
                    f"没有需要配网的设备（所有设备均已连接 {target_ssid}）")
            return

        self._start_batch(pending, target_ssid, target_password)

    @report_errors
    def _on_retry_failed(self):
        target_ssid = (self.ssid_dropdown.value or "").strip()
        if not target_ssid:
            self._show_snackbar("请输入目标 WiFi 名称", is_error=True)
            return

        target_password = self.password_field.value or ""

        error = batch_service.validate_target(target_ssid, target_password)
        if error:
            self._show_snackbar(error, is_error=True)
            return

        failed = batch_service.select_failed(self.devices)
        if not failed:
            self._show_snackbar("没有配网失败的设备")
            return

        self._start_batch(failed, target_ssid, target_password)

    def _start_batch(self, devices_to_process, target_ssid, target_password):
        self._set_buttons_state(False)
        self.stop_btn.visible = True
        self.is_running = True
        self.is_cancelled = False
        self.status_text.value = "正在批量配网..."
        self.progress_bar.value = 0
        self.progress_bar.visible = True

        self._log(f"开始批量配网，目标 WiFi: {target_ssid}，设备数: {len(devices_to_process)}")
        self._push(self.stop_btn, self.status_text, self.progress_bar)

        def batch_worker():
            batch_service.run_batch(
                self.devices,
                target_ssid,
                target_password,
                on_device_start=lambda d: self._on_device_start(d),
                on_device_done=lambda d: self._on_device_done(d),
                on_log=lambda msg: self._on_batch_log(msg),
                on_progress=lambda cur, total: self._on_progress(cur, total),
                on_complete=lambda s, f, o: self._on_batch_complete(s, f, o),
                cancel_check=lambda: self.is_cancelled,
                on_status=self._set_status,
            )

        threading.Thread(target=batch_worker, daemon=True).start()

    def _on_device_start(self, device):
        self._set_status(f"正在处理: {device['ap_name']}")
        self._refresh_device_list()

    def _on_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._refresh_device_list()

    def _on_batch_log(self, msg):
        self._log(msg)

    def _on_progress(self, current, total):
        self._set_progress(current / total if total > 0 else 0)

    @report_errors
    def _on_stop(self):
        self.is_cancelled = True
        self.stop_btn.disabled = True
        self.status_text.value = "正在中断..."
        self._log("用户请求中断操作...")
        self._push(self.stop_btn, self.status_text)

    def _on_batch_complete(self, success_count, fail_count, online_count=0):
        self.is_running = False
        self.is_cancelled = False
        data_manager.save_devices(self.devices)
        self._ui(self._apply_batch_complete_ui,
                 success_count, fail_count, online_count)

    def _apply_batch_complete_ui(self, success_count, fail_count,
                                 online_count=0):
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)

        self._refresh_device_list_ui()

        if success_count + fail_count == 0:
            self._show_snackbar_ui("已中断，未处理任何设备")
            return
        self._show_result_dialog(success_count, fail_count, online_count)

    def _show_result_dialog(self, success_count, fail_count, online_count=0):
        """批量结束后的结果汇总（大字号计数 + 失败原因 + 重试入口）"""
        failed = [d for d in self.devices
                  if d.get("status") == "failed" and not d.get("ignored")]
        rows = []
        for d in failed[:6]:
            reason = d.get("last_log", "") or "未知原因"
            if len(reason) > 60:
                reason = reason[:60] + "…"
            rows.append(ft.Text(f"• {d['ap_name']}：{reason}", size=12, color=ft.Colors.RED_400))
        if len(failed) > 6:
            rows.append(ft.Text(f"…还有 {len(failed) - 6} 台，详见设备列表", size=12, color=ft.Colors.RED_400))
        if not rows:
            rows.append(ft.Text("全部成功", size=13, color=ft.Colors.GREEN_600))

        def counter(number, label, color):
            return ft.Column([
                ft.Text(f"{number}", size=44, weight=ft.FontWeight.BOLD, color=color),
                ft.Text(label, size=13),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=0, tight=True)

        summary_rows = [
            ft.Row([
                counter(success_count, "成功（台）", ft.Colors.GREEN_600),
                ft.Container(width=40),
                counter(fail_count, "失败（台）", ft.Colors.RED_600),
            ], alignment=ft.MainAxisAlignment.CENTER),
        ]
        if online_count:
            summary_rows.append(ft.Text(
                f"其中 {online_count} 台已在目标 WiFi（仅记录 IP/MAC，未重新配网）",
                size=12, color=ft.Colors.GREEN_700,
            ))

        content = ft.Column([
            *summary_rows,
            ft.Divider(height=1),
            *rows,
        ], spacing=8, tight=True)

        actions = [ft.TextButton(content=ft.Text("关闭"), on_click=lambda e: self._close_dialog())]
        if fail_count > 0:
            actions.append(
                ft.FilledButton(content=ft.Text("重试失败"), on_click=self._on_retry_from_dialog)
            )

        dialog = ft.AlertDialog(title=ft.Text("配网结果"), content=content, actions=actions)
        self._show_dialog(dialog)

    @report_errors
    def _on_retry_from_dialog(self, e):
        self._close_dialog()
        self._on_retry_failed()

    # ==================== 事件: 校正 IP ====================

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

    # ==================== 事件: 验证连接 ====================

    @report_errors
    def _on_verify_connect(self):
        targets = verify_service.select_verifiable(self.devices)
        if not targets:
            self._show_snackbar("没有可验证的设备（需要先配网拿到内网 IP）")
            return

        local_ip = wifi_manager.get_interface_ip()
        if not local_ip:
            self._show_snackbar("电脑未连接 WiFi，无法验证", is_error=True)
            return
        if local_ip.startswith("192.168.4."):
            self._show_snackbar("电脑当前连着小车热点，请先连接教室局域网 WiFi", is_error=True)
            return

        self._start_verify(local_ip)

    def _start_verify(self, local_ip):
        self._set_buttons_state(False)
        self.stop_btn.visible = True
        self.is_running = True
        self.is_cancelled = False
        self.status_text.value = "正在验证连接..."
        self.progress_bar.value = 0
        self.progress_bar.visible = True
        self._log(f"开始验证连接（本机 IP: {local_ip}，共 {len(verify_service.select_verifiable(self.devices))} 台）")
        self._push(self.stop_btn, self.status_text, self.progress_bar)

        def verify_worker():
            verify_service.verify_devices(
                self.devices,
                on_device_done=lambda d: self._on_verify_device_done(d),
                on_log=lambda msg: self._on_batch_log(msg),
                on_progress=lambda cur, total: self._on_progress(cur, total),
                on_complete=lambda o, f, s: self._on_verify_complete(o, f, s),
                cancel_check=lambda: self.is_cancelled,
            )

        threading.Thread(target=verify_worker, daemon=True).start()

    def _on_verify_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._refresh_device_list()

    def _on_verify_complete(self, online, offline, skipped):
        self.is_running = False
        self.is_cancelled = False
        data_manager.save_devices(self.devices)
        self._ui(self._apply_verify_complete_ui, online, offline, skipped)

    def _apply_verify_complete_ui(self, online, offline, skipped):
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)

        self._refresh_device_list_ui()

        if online + offline == 0:
            self._show_snackbar_ui("已中断，未验证任何设备")
            return
        self._show_verify_dialog(online, offline, skipped)

    def _show_verify_dialog(self, online, offline, skipped):
        """验证结束后的汇总（在线/离线计数 + 离线车与原因）"""
        rows = []
        for d in [x for x in self.devices if x.get("reachable") is False][:6]:
            reason = d.get("reachable_note") or "未知原因"
            rows.append(ft.Text(
                f"• {d['ap_name']} ({d.get('lan_ip') or '无IP'})：{reason}",
                size=12, color=ft.Colors.RED_400,
            ))
        offline_total = sum(1 for d in self.devices if d.get("reachable") is False)
        if offline_total > 6:
            rows.append(ft.Text(f"…还有 {offline_total - 6} 台，详见设备列表",
                                size=12, color=ft.Colors.RED_400))
        if not rows:
            rows.append(ft.Text("全部在线", size=13, color=ft.Colors.GREEN_600))

        def counter(number, label, color):
            return ft.Column([
                ft.Text(f"{number}", size=44, weight=ft.FontWeight.BOLD, color=color),
                ft.Text(label, size=13),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=0, tight=True)

        summary = [
            ft.Row([
                counter(online, "在线（台）", ft.Colors.GREEN_600),
                ft.Container(width=40),
                counter(offline, "离线（台）", ft.Colors.RED_600),
            ], alignment=ft.MainAxisAlignment.CENTER),
        ]
        if skipped:
            summary.append(ft.Text(f"{skipped} 台没有内网 IP，未参与验证",
                                   size=12, color=ft.Colors.ORANGE_700))

        content = ft.Column([*summary, ft.Divider(height=1), *rows], spacing=8, tight=True)
        dialog = ft.AlertDialog(
            title=ft.Text("验证结果"),
            content=content,
            actions=[ft.TextButton(content=ft.Text("关闭"), on_click=lambda e: self._close_dialog())],
        )
        self._show_dialog(dialog)

    # ==================== 事件: 批量自动测试 ====================

    @report_errors
    def _on_selftest_click(self):
        if self.is_running:
            self._show_snackbar("操作进行中，请稍后再试")
            return
        targets = selftest_service.select_targets(self.devices)
        if not targets:
            self._show_snackbar("没有可测试的设备（需要有内网 IP 且未被忽略）")
            return
        local_ip = wifi_manager.get_interface_ip()
        if not local_ip:
            self._show_snackbar("电脑未连接 WiFi，无法测试", is_error=True)
            return
        if local_ip.startswith("192.168.4."):
            self._show_snackbar("电脑当前连着小车热点，请先连接教室局域网 WiFi",
                                is_error=True)
            return
        self._show_selftest_dialog(len(targets))

    def _show_selftest_dialog(self, target_count):
        self.selftest_mode_full_check = ft.Checkbox(
            label="完整档（额外定时动作 + 抓取放下 + 自动抓网球）", value=False)
        self.selftest_mode_hint = ft.Text(
            "⚠ 完整档还会做 2s 定时动作、抓取放下，并自动抓网球：请把网球放在小车"
            "正前方 30–60cm，移开周围障碍物。",
            size=11, color=ft.Colors.RED_700, visible=False)

        def on_mode_change(e):
            self.selftest_mode_hint.visible = bool(
                self.selftest_mode_full_check.value)
            self._push(self.selftest_mode_hint)

        self.selftest_mode_full_check.on_change = on_mode_change
        self.selftest_workers_dropdown = ft.Dropdown(
            label="并发数", value=str(config.SELFTEST_CONCURRENCY),
            width=110, dense=True,
            options=[ft.dropdown.Option(str(i)) for i in range(1, 11)],
        )
        content = ft.Container(width=460, content=ft.Column([
            ft.Text(f"目标 {target_count} 台（有内网 IP 且未忽略）", size=13),
            ft.Text("基础档：前进/后退 10cm、左转/右转 90° + 摄像头取帧/关闭、"
                    "舵机往返（末尾抓取一次）", size=12),
            ft.Text("⚠ 两档都会让小车动：请把小车放在空旷处，前方留出至少 30cm，"
                    "移开周围障碍物。",
                    size=11, color=ft.Colors.RED_700),
            self.selftest_mode_full_check,
            self.selftest_mode_hint,
            self.selftest_workers_dropdown,
        ], spacing=8, tight=True))

        dialog = ft.AlertDialog(
            title=ft.Text("批量自动测试"),
            content=content,
            actions=[
                ft.TextButton(content=ft.Text("取消"),
                              on_click=lambda e: self._close_dialog()),
                ft.FilledButton(content=ft.Text("开始测试"),
                                icon=ft.Icons.PLAY_ARROW,
                                on_click=lambda e: self._on_selftest_start()),
            ],
        )
        self._show_dialog(dialog)

    @report_errors
    def _on_selftest_start(self):
        mode = (selftest_core.MODE_FULL if self.selftest_mode_full_check.value
                else selftest_core.MODE_SAFE)
        try:
            workers = int(self.selftest_workers_dropdown.value
                          or config.SELFTEST_CONCURRENCY)
        except (TypeError, ValueError):
            workers = config.SELFTEST_CONCURRENCY
        workers = max(1, min(10, workers))
        self._close_dialog()
        self._start_selftest(mode, workers)

    def _start_selftest(self, mode, workers):
        targets = selftest_service.select_targets(self.devices)
        if not targets:
            self._show_snackbar("没有可测试的设备")
            return
        self._selftest_ran = True
        self._set_buttons_state(False)
        self.stop_btn.visible = True
        self.stop_btn.disabled = False
        self.is_running = True
        self.is_cancelled = False
        self.status_text.value = "正在批量测试..."
        self.progress_bar.value = 0
        self.progress_bar.visible = True
        mode_text = "完整档" if mode == selftest_core.MODE_FULL else "基础档"
        self._log(f"开始批量测试（{mode_text}，并发 {workers}，共 {len(targets)} 台）")
        self._push(self.stop_btn, self.status_text, self.progress_bar)

        batch_records = []

        def selftest_worker():
            try:
                summary = selftest_service.run_selftest(
                    list(targets),
                    mode=mode,
                    concurrency=workers,
                    on_device_start=lambda d, m: self._on_selftest_device_start(d, m),
                    on_item_done=lambda d, item: self._on_selftest_item_done(d, item),
                    on_device_done=lambda d, rec: self._on_selftest_device_done(
                        d, rec, batch_records),
                    on_log=lambda msg: self._on_batch_log(msg),
                    on_progress=lambda cur, total: self._on_progress(cur, total),
                    cancel_check=lambda: self.is_cancelled,
                )
            except Exception as ex:
                self._report_error("批量测试", ex)
                summary = {"pass": 0, "fail": 0, "unreachable": 0,
                           "cancelled": 0, "total": 0}
            self._on_selftest_complete(summary, batch_records)

        threading.Thread(target=selftest_worker, daemon=True).start()

    def _on_selftest_device_start(self, device, mode):
        mode_text = "完整档" if mode == selftest_core.MODE_FULL else "基础档"
        self._set_status(f"测试中: {device['ap_name']}")
        self._log(f"[测试] {device['ap_name']} 开始（{mode_text}）")

    def _on_selftest_item_done(self, device, item):
        state = {"pass": "通过", "fail": "失败", "skip": "跳过"}.get(
            item.get("status"), item.get("status"))
        suffix = f"（{item['error']}）" if item.get("error") else ""
        self._log(f"[测试] {device['ap_name']} · {item['name']}：{state}{suffix}")

    def _on_selftest_device_done(self, device, record, batch_records):
        batch_records.append({"device": device, "record": record})
        self._ui(self._apply_selftest_device_done, device)

    def _apply_selftest_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._refresh_device_list_ui()

    def _on_selftest_complete(self, summary, batch_records):
        self.is_running = False
        self.is_cancelled = False
        self._ui(self._apply_selftest_complete_ui, summary, batch_records)

    def _apply_selftest_complete_ui(self, summary, batch_records):
        # 统一在 UI 线程落盘：与逐台 _apply_selftest_device_done 的保存串行，
        # 避免 save_devices 并发写同一个 JSON。
        data_manager.save_devices(self.devices)
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)
        self._refresh_device_list_ui()
        message = (f"批量测试完成：通过 {summary.get('pass', 0)}，"
                   f"失败 {summary.get('fail', 0)}，"
                   f"不可达 {summary.get('unreachable', 0)}，"
                   f"取消 {summary.get('cancelled', 0)}")
        self._log(message)
        if summary.get("total", 0) == 0:
            self._show_snackbar_ui(message)
            return
        self._show_selftest_summary_dialog(summary, batch_records)

    def _selftest_detail_controls(self, device):
        record = device.get("selftest")
        controls = [ft.Text("自动测试", size=14, weight=ft.FontWeight.W_600)]
        if not record:
            controls.append(ft.Text("尚未测试", size=13))
            return controls

        summary = record.get("summary") or {}
        error = (record.get("error") or "").strip()
        mode_text = "完整档" if record.get("mode") == selftest_core.MODE_FULL else "基础档"
        when = data_manager.format_selftest_ts(record) or "未知时间"
        controls.append(ft.Text(
            f"{when} · {mode_text} · {data_manager.selftest_result_text(record)}"
            f"（通过 {summary.get('pass', 0)} / 失败 {summary.get('fail', 0)}"
            f" / 跳过 {summary.get('skip', 0)}）", size=13))
        if error:
            controls.append(ft.Text(f"整车错误: {error}", size=12,
                                    color=ft.Colors.RED_400))
        icons = {"pass": "✅", "fail": "❌", "skip": "⏭"}
        colors = {"pass": ft.Colors.GREEN_700, "fail": ft.Colors.RED_600,
                  "skip": ft.Colors.GREY_600}
        for item in record.get("items") or []:
            status = item.get("status")
            text = (f"{icons.get(status, '•')} {item.get('name', '')}"
                    f"  {item.get('elapsedMs', 0)}ms")
            if item.get("error"):
                text += f"  {item['error']}"
            controls.append(ft.Text(text, size=12, color=colors.get(status)))
            if item.get("hint"):
                controls.append(ft.Text(f"    {item['hint']}", size=11,
                                        color=ft.Colors.ORANGE_700))
        controls.append(ft.TextButton(
            content=ft.Text("导出本车 JSON"),
            on_click=lambda e, d=device: self._export_selftest_single(d)))
        return controls

    def _show_selftest_summary_dialog(self, summary, batch_records):
        def counter(number, label, color):
            return ft.Column([
                ft.Text(f"{number}", size=36, weight=ft.FontWeight.BOLD,
                        color=color),
                ft.Text(label, size=12),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=0, tight=True)

        counts = ft.Row([
            counter(summary.get("pass", 0), "通过", ft.Colors.GREEN_600),
            ft.Container(width=24),
            counter(summary.get("fail", 0), "失败", ft.Colors.RED_600),
            ft.Container(width=24),
            counter(summary.get("unreachable", 0), "不可达", ft.Colors.GREY_600),
            ft.Container(width=24),
            counter(summary.get("cancelled", 0), "取消", ft.Colors.ORANGE_600),
        ], alignment=ft.MainAxisAlignment.CENTER)

        def fail_text(item):
            text = f"{item.get('name', '')}: {item.get('error') or '失败'}"
            if item.get("hint"):
                text += f"（{item['hint']}）"
            return text

        rows = []
        for entry in batch_records:
            record = entry.get("record") or {}
            failed = [item for item in record.get("items") or []
                      if item.get("status") == "fail"]
            error = (record.get("error") or "").strip()
            if not failed and not error:
                continue
            reason = error or "；".join(fail_text(item) for item in failed[:3])
            name = (entry.get("device") or {}).get("ap_name", "")
            rows.append(ft.Text(f"• {name}：{reason}",
                                size=12, color=ft.Colors.RED_400))
        if not rows:
            rows.append(ft.Text("全部通过", size=13,
                                color=ft.Colors.GREEN_600))

        content = ft.Column([
            counts,
            ft.Divider(height=1),
            ft.Container(width=520, height=240, content=ft.Column(
                rows, spacing=4, tight=True, scroll=ft.ScrollMode.AUTO)),
        ], spacing=8, tight=True)

        devices = [entry["device"] for entry in batch_records]
        actions = [
            ft.TextButton(content=ft.Text("关闭"),
                          on_click=lambda e: self._close_dialog()),
            ft.TextButton(content=ft.Text("导出批次 JSON"),
                          on_click=lambda e: self._export_selftest_batch_json(devices)),
            ft.TextButton(content=ft.Text("导出 CSV"),
                          on_click=lambda e: self._export_selftest_batch_csv(devices)),
        ]
        dialog = ft.AlertDialog(title=ft.Text("批量自动测试结果"),
                                content=content, actions=actions)
        self._show_dialog(dialog)

    def _ask_save_path(self, title, default_name, ext, type_label, pattern):
        from tkinter import filedialog, Tk
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        filepath = filedialog.asksaveasfilename(
            title=title, defaultextension=f".{ext}",
            filetypes=[(type_label, pattern)], initialfile=default_name)
        root.destroy()
        return filepath

    @report_errors
    def _export_selftest_single(self, device):
        if not device.get("selftest"):
            self._show_snackbar("这台车还没有测试结果")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出本车自动测试结果",
            f"selftest_{device.get('ap_name', 'car')}_{stamp}.json",
            "json", "JSON 文件", "*.json")
        if not path:
            return
        try:
            data_manager.export_selftest_json([device], path)
            self._log(f"已导出测试结果: {path}")
            self._show_snackbar(f"测试结果已导出到:\n{path}")
        except Exception as ex:
            self._show_snackbar(f"导出失败: {ex}", is_error=True)

    @report_errors
    def _export_selftest_batch_json(self, devices):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出批次自动测试结果", f"selftest_batch_{stamp}.json",
            "json", "JSON 文件", "*.json")
        if not path:
            return
        try:
            data_manager.export_selftest_json(devices, path)
            self._log(f"已导出批次测试结果: {path}")
            self._show_snackbar(f"批次测试结果已导出到:\n{path}")
        except Exception as ex:
            self._show_snackbar(f"导出失败: {ex}", is_error=True)

    @report_errors
    def _export_selftest_batch_csv(self, devices):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出批次自动测试结果（CSV）", f"selftest_batch_{stamp}.csv",
            "csv", "CSV 文件", "*.csv")
        if not path:
            return
        try:
            data_manager.export_selftest_csv(devices, path)
            self._log(f"已导出批次测试 CSV: {path}")
            self._show_snackbar(f"批次测试 CSV 已导出到:\n{path}")
        except Exception as ex:
            self._show_snackbar(f"导出失败: {ex}", is_error=True)

    # ==================== 事件: 批量 OTA ====================

    @report_errors
    def _on_ota_click(self):
        if self.is_running:
            self._show_snackbar("操作进行中，请稍后再试")
            return
        targets = ota_service.select_ota_targets(self.devices)
        if not targets:
            self._show_snackbar("没有可升级的设备（需要有内网 IP 且未被忽略）")
            return
        local_ip = wifi_manager.get_interface_ip()
        if not local_ip:
            self._show_snackbar("电脑未连接 WiFi，无法开始批量 OTA", is_error=True)
            return
        if local_ip.startswith("192.168.4."):
            self._show_snackbar("电脑当前连着小车热点，请先连接教室局域网 WiFi", is_error=True)
            return
        self._show_ota_dialog(local_ip, len(targets))

    def _show_ota_dialog(self, local_ip, target_count):
        self._ota_local_ip = local_ip
        self.ota_path_field = ft.TextField(
            label="本地升级包路径", value=self.ota_package_path or "", dense=True,
            content_padding=ft.Padding(left=12, top=8, right=12, bottom=8), expand=True,
        )
        browse_btn = ft.TextButton(content=ft.Text("浏览…"), icon=ft.Icons.FOLDER_OPEN,
                                   on_click=lambda e: self._on_ota_browse())
        self.ota_url_field = ft.TextField(
            label="或填升级包 URL（由本机下载一次）", dense=True,
            content_padding=ft.Padding(left=12, top=8, right=12, bottom=8), expand=True,
        )
        self.ota_download_btn = ft.OutlinedButton(
            content=ft.Text("下载到本地"), icon=ft.Icons.DOWNLOAD,
            on_click=lambda e: self._on_ota_download_url())
        self.ota_cloud_btn = ft.FilledTonalButton(
            content=ft.Text("获取云端最新包"), icon=ft.Icons.CLOUD_DOWNLOAD,
            on_click=lambda e: self._on_ota_fetch_cloud())
        self.ota_download_progress = ft.ProgressBar(value=0, visible=False, bar_height=4)
        self.ota_info_text = ft.Text(self._ota_info_line(), size=12, color=ft.Colors.GREY_700)
        self.ota_version_field = ft.TextField(
            label="目标版本", value=self.ota_target_version or "", dense=True, width=150,
            content_padding=ft.Padding(left=12, top=8, right=12, bottom=8),
        )
        self.ota_workers_dropdown = ft.Dropdown(
            label="并发数", value=str(self.ota_workers), width=110, dense=True,
            options=[ft.dropdown.Option(str(i)) for i in range(1, 11)],
        )
        self.ota_force_check = ft.Checkbox(
            label="强制重装（同版本/更高版本也重刷）", value=self.ota_force)

        content = ft.Container(width=560, content=ft.Column([
            ft.Text(f"待升级 {target_count} 台（有内网 IP 且未忽略）", size=13),
            ft.Row([self.ota_cloud_btn]),
            ft.Row([self.ota_path_field, browse_btn], spacing=6),
            ft.Row([self.ota_url_field, self.ota_download_btn], spacing=6),
            self.ota_download_progress,
            self.ota_info_text,
            ft.Row([self.ota_version_field, self.ota_workers_dropdown], spacing=8),
            self.ota_force_check,
            ft.Text(f"本机 {local_ip}:{config.OTA_PORT}；首次使用请允许 Windows "
                    f"防火墙放行入站 TCP {config.OTA_PORT}", size=11, color=ft.Colors.ORANGE_700),
        ], spacing=8, tight=True))

        dialog = ft.AlertDialog(
            title=ft.Text("批量 OTA"),
            content=content,
            actions=[
                ft.TextButton(content=ft.Text("取消"), on_click=lambda e: self._close_dialog()),
                ft.FilledButton(content=ft.Text("开始升级"),
                                icon=ft.Icons.ROCKET_LAUNCH,
                                on_click=lambda e: self._on_ota_start()),
            ],
        )
        self._show_dialog(dialog)

    def _ota_info_line(self):
        if not self.ota_package_path or not os.path.exists(self.ota_package_path):
            return "尚未选择升级包"
        size_mb = self.ota_package_size / (1024 * 1024)
        version = self.ota_package_version or "无法识别（请手工填写目标版本）"
        return (f"包: {os.path.basename(self.ota_package_path)} · {size_mb:.1f} MB"
                f" · 版本 {version} · sha256 {self.ota_package_sha[:16]}")

    @report_errors
    def _on_ota_browse(self, e=None):
        from tkinter import filedialog, Tk
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        filepath = filedialog.askopenfilename(
            title="选择升级包", filetypes=[("所有文件", "*.*")])
        root.destroy()
        if filepath:
            self._set_ota_package(filepath)

    def _set_ota_package(self, path):
        if not os.path.isfile(path):
            self._show_snackbar("升级包文件不存在", is_error=True)
            return
        try:
            version = ota_package.parse_package_version(path)
            sha = ota_package.sha256_file(path)
            size = os.path.getsize(path)
        except OSError as ex:
            self._show_snackbar(f"读取升级包失败: {ex}", is_error=True)
            return
        self.ota_package_path = path
        self.ota_package_sha = sha
        self.ota_package_size = size
        self.ota_package_version = version or ""

        def apply_ui():
            if getattr(self, "ota_path_field", None) is not None:
                self.ota_path_field.value = path
            if version and not (self.ota_version_field.value or "").strip():
                self.ota_version_field.value = version
            self.ota_info_text.value = self._ota_info_line()
            self._push(self.ota_path_field, self.ota_version_field,
                       self.ota_info_text)
        self._ui(apply_ui)

        if version:
            self._log(f"已选择升级包: {os.path.basename(path)}（版本 {version}，sha256 {sha[:16]}）")
        else:
            self._log(f"已选择升级包: {os.path.basename(path)}（无法识别版本，请手工填写）")

    @report_errors
    def _on_ota_download_url(self):
        url = (self.ota_url_field.value or "").strip()
        if not url:
            self._show_snackbar("请填写升级包 URL", is_error=True)
            return
        self.ota_download_btn.disabled = True
        self.ota_download_progress.visible = True
        self.ota_download_progress.value = 0
        self._push(self.ota_download_btn, self.ota_download_progress)

        def worker():
            try:
                path = ota_package.download_package(
                    url, progress_callback=self._on_ota_download_progress)
                self._log(f"升级包已下载: {path}")
                self._set_ota_package(path)
            except Exception as ex:
                self._log(f"下载升级包失败: {ex}")
                self._show_snackbar(f"下载失败: {ex}", is_error=True)
            finally:
                self._ui(self._apply_ota_download_done)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_ota_download_done(self):
        self.ota_download_btn.disabled = False
        self.ota_download_progress.visible = False
        self._push(self.ota_download_btn, self.ota_download_progress)

    def _on_ota_download_progress(self, received, total):
        # 下载包 50MB 左右、每 64KB 回调一次：只推进度条，避免整页重算
        self._ui(self._apply_ota_download_progress, received, total)

    def _apply_ota_download_progress(self, received, total):
        self.ota_download_progress.value = (received / total) if total else None
        self._push(self.ota_download_progress)

    @report_errors
    def _on_ota_fetch_cloud(self):
        btn = getattr(self, "ota_cloud_btn", None)
        progress = getattr(self, "ota_download_progress", None)
        info = getattr(self, "ota_info_text", None)
        if btn is not None:
            btn.disabled = True
        if progress is not None:
            progress.visible = True
            progress.value = None
        if info is not None:
            info.value = "正在查询云端最新版本…"
        self._push(*[c for c in (btn, progress, info) if c is not None])

        def worker():
            try:
                release = cloud_ota.fetch_latest_release()
                self._ui(self._apply_cloud_release_info, release)
                path, reused = cloud_ota.download_release(
                    release, progress_callback=self._on_ota_download_progress)
                self._log(("复用已有升级包: " if reused
                           else "云端升级包已下载: ") + path)
                self._set_ota_package(path)
                self._ui(self._apply_cloud_target_version, release)
                self._show_snackbar(f"已获取云端最新包 {release['version']}")
            except Exception as ex:
                self._log(f"获取云端升级包失败: {ex}")
                self._show_snackbar(f"获取云端包失败: {ex}", is_error=True)
            finally:
                self._ui(self._apply_cloud_fetch_done)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_cloud_release_info(self, release):
        notes = (release.get("notes") or "").splitlines()
        first = notes[0][:60] if notes else ""
        text = f"云端最新 {release['version']}"
        if release.get("release_date"):
            text += f"（{release['release_date']}）"
        if first:
            text += f"：{first}"
        info = getattr(self, "ota_info_text", None)
        if info is not None:
            info.value = text
            self._push(info)

    def _apply_cloud_target_version(self, release):
        version_field = getattr(self, "ota_version_field", None)
        package_version = self.ota_package_version or ""
        if version_field is not None and not (version_field.value or "").strip():
            version_field.value = package_version or release.get("version", "")
            self._push(version_field)
        cloud_version = release.get("version") or ""
        if (package_version and cloud_version
                and ota_package.compare_versions(package_version,
                                                 cloud_version) != 0):
            self._log(f"注意：云端版本 {cloud_version} 与包内版本 "
                      f"{package_version} 不一致，以包内版本为准")
            info = getattr(self, "ota_info_text", None)
            if info is not None:
                info.value = (f"注意：云端 {cloud_version} 与包内 "
                              f"{package_version} 不一致，以包内为准")
                self._push(info)

    def _apply_cloud_fetch_done(self):
        btn = getattr(self, "ota_cloud_btn", None)
        progress = getattr(self, "ota_download_progress", None)
        if btn is not None:
            btn.disabled = False
        if progress is not None:
            progress.visible = False
        self._push(*[c for c in (btn, progress) if c is not None])

    @report_errors
    def _on_ota_start(self):
        path = (self.ota_path_field.value or "").strip()
        if not path or not os.path.isfile(path):
            self._show_snackbar("请选择升级包文件", is_error=True)
            return
        try:
            sha = ota_package.sha256_file(path)
        except OSError as ex:
            self._show_snackbar(f"读取升级包失败: {ex}", is_error=True)
            return
        if path == self.ota_package_path and self.ota_package_sha and sha != self.ota_package_sha:
            self._show_snackbar("升级包文件已变化，请重新选择", is_error=True)
            return
        target = (self.ota_version_field.value or "").strip()
        if not target:
            self._show_snackbar("请填写目标版本（可从包内自动识别）", is_error=True)
            return
        try:
            workers = int(self.ota_workers_dropdown.value or "1")
        except ValueError:
            workers = 1
        workers = max(1, min(10, workers))
        force = bool(self.ota_force_check.value)
        targets = ota_service.select_ota_targets(self.devices)
        if not targets:
            self._show_snackbar("没有可升级的设备", is_error=True)
            return

        self.ota_package_path = path
        self.ota_package_sha = sha
        self.ota_package_size = os.path.getsize(path)
        self.ota_target_version = target
        self.ota_force = force
        self.ota_workers = workers
        self._close_dialog()
        self._start_ota(path, target, self.ota_package_size, sha, force, workers, targets)

    def _start_ota(self, path, target_version, size, sha, force, workers, devices_to_process):
        self._set_buttons_state(False)
        self.stop_btn.visible = True
        self.is_running = True
        self.is_cancelled = False
        self.status_text.value = "正在批量 OTA..."
        self.progress_bar.value = 0
        self.progress_bar.visible = True
        self._ota_active = {d["ap_name"] for d in devices_to_process}
        self._ota_states = {}
        self._ota_progress_widgets = {}
        self._last_ota_status_at = 0.0
        self._log(f"开始批量 OTA：目标版本 {target_version}，共 {len(devices_to_process)} 台，"
                  f"并发 {workers}")
        self._push(self.stop_btn, self.status_text, self.progress_bar)
        self._refresh_device_list()

        def worker():
            try:
                ota_service.run_batch_ota(
                    devices_to_process, path, target_version,
                    force=force, local_ip=self._ota_local_ip, max_workers=workers,
                    on_device_start=self._on_ota_device_start,
                    on_device_done=self._on_ota_device_done,
                    on_phase=self._on_ota_phase,
                    on_transfer=self._on_ota_transfer,
                    on_log=self._on_batch_log,
                    on_progress=self._on_progress,
                    on_complete=self._on_ota_complete,
                    cancel_check=lambda: self.is_cancelled,
                )
            except OSError as ex:
                self._log(f"启动升级源服务失败: {ex}")
                self._show_snackbar(
                    f"端口 {config.OTA_PORT} 被占用或无法监听，请关闭占用程序后重试",
                    is_error=True)
                self._on_ota_aborted()
            except Exception as ex:
                self._log(f"批量 OTA 出错: {ex}")
                self._show_snackbar(f"批量 OTA 出错: {ex}", is_error=True)
                self._on_ota_aborted()

        threading.Thread(target=worker, daemon=True).start()

    def _on_ota_device_start(self, device):
        self._ui(self._apply_ota_device_start_ui, device)

    def _apply_ota_device_start_ui(self, device):
        name = device["ap_name"]
        self._ota_states[name] = {"phase": "preflight", "pct": None,
                                  "sent": 0, "size": 0}
        self.status_text.value = f"正在升级: {name}（预检）"
        self._push(self.status_text)
        self._refresh_device_list_ui()

    def _on_ota_phase(self, device, phase):
        self._ui(self._apply_ota_phase_ui, device, phase)

    def _apply_ota_phase_ui(self, device, phase):
        name = device["ap_name"]
        state = self._ota_states.get(name)
        if state is None:
            return
        state["phase"] = phase
        if phase != "download":
            state["pct"] = None
        self._update_ota_progress_widgets(name)
        self.status_text.value = f"正在升级: {name}（{ota_phase_short(state)}）"
        self._push(self.status_text)

    def _on_ota_transfer(self, device, pct, sent, size):
        self._ui(self._apply_ota_transfer_ui, device, pct, sent, size)

    def _apply_ota_transfer_ui(self, device, pct, sent, size):
        name = device["ap_name"]
        state = self._ota_states.get(name)
        if state is None:
            return
        state.update(phase="download", pct=pct, sent=sent, size=size)
        self._update_ota_progress_widgets(name)
        now = time.time()
        if now - self._last_ota_status_at >= 1.0:
            self._last_ota_status_at = now
            self.status_text.value = (
                f"正在升级: {name}（{ota_phase_short(state)}）")
            self._push(self.status_text)

    def _update_ota_progress_widgets(self, name):
        widgets = self._ota_progress_widgets.get(name)
        state = self._ota_states.get(name)
        if not widgets or not state:
            return
        bar, label = widgets
        bar.value = ota_bar_value(state)
        label.value = ota_phase_text(state)
        label.color = (ft.Colors.RED if state.get("phase") == "download_failed"
                       else ft.Colors.ORANGE_700)
        self._push(bar, label)

    def _on_ota_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._ui(self._apply_ota_device_done_ui, device)

    def _apply_ota_device_done_ui(self, device):
        name = device["ap_name"]
        self._ota_active.discard(name)
        self._ota_states.pop(name, None)
        self._refresh_device_list_ui()

    def _on_ota_aborted(self):
        self.is_running = False
        self.is_cancelled = False
        self._ota_active = set()
        self._ui(self._apply_ota_aborted_ui)

    def _apply_ota_aborted_ui(self):
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)
        self._ota_states.clear()
        self._refresh_device_list_ui()

    def _on_ota_complete(self, success, failed, latest, newer, interrupted):
        self.is_running = False
        self.is_cancelled = False
        self._ota_active = set()
        data_manager.save_devices(self.devices)
        self._ui(self._apply_ota_complete_ui,
                 success, failed, latest, newer, interrupted)

    def _apply_ota_complete_ui(self, success, failed, latest, newer,
                               interrupted):
        self._set_buttons_state_ui(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"
        self._push(self.stop_btn, self.progress_bar, self.status_text)
        self._ota_states.clear()
        self._refresh_device_list_ui()

        if success + failed + latest + newer + interrupted == 0:
            self._show_snackbar_ui("已中断，未升级任何设备")
            return
        self._show_ota_result_dialog(success, failed, latest, newer, interrupted)

    def _show_ota_result_dialog(self, success, failed, latest, newer, interrupted):
        rows = []
        for d in [x for x in self.devices if x.get("ota_status") == "failed"][:6]:
            note = d.get("ota_note") or "未知原因"
            if len(note) > 60:
                note = note[:60] + "…"
            rows.append(ft.Text(f"• {d['ap_name']}：{note}", size=12,
                                color=ft.Colors.RED_400))
        failed_total = sum(1 for x in self.devices if x.get("ota_status") == "failed")
        if failed_total > 6:
            rows.append(ft.Text(f"…还有 {failed_total - 6} 台，详见设备列表",
                                size=12, color=ft.Colors.RED_400))
        if not rows:
            rows.append(ft.Text("没有失败的设备", size=13, color=ft.Colors.GREEN_600))

        def counter(number, label, color):
            return ft.Column([
                ft.Text(f"{number}", size=36, weight=ft.FontWeight.BOLD, color=color),
                ft.Text(label, size=12),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=0, tight=True)

        summary = ft.Row([
            counter(success, "成功", ft.Colors.GREEN_600),
            ft.Container(width=24),
            counter(failed, "失败", ft.Colors.RED_600),
            ft.Container(width=24),
            counter(latest, "已最新", ft.Colors.GREY_600),
            ft.Container(width=24),
            counter(interrupted, "中断", ft.Colors.ORANGE_600),
        ], alignment=ft.MainAxisAlignment.CENTER)
        extra = []
        if newer:
            extra.append(ft.Text(f"{newer} 台版本高于目标，按防降级策略跳过",
                                 size=12, color=ft.Colors.BLUE_GREY))

        content = ft.Column([summary, *extra, ft.Divider(height=1), *rows],
                            spacing=8, tight=True)
        actions = [ft.TextButton(content=ft.Text("关闭"),
                                 on_click=lambda e: self._close_dialog())]
        if failed_total > 0 and self.ota_package_path:
            actions.append(ft.FilledButton(content=ft.Text("重试失败"),
                                           on_click=self._on_ota_retry_from_dialog))

        dialog = ft.AlertDialog(title=ft.Text("批量 OTA 结果"), content=content,
                                actions=actions)
        self._show_dialog(dialog)

    @report_errors
    def _on_ota_retry_from_dialog(self, e):
        self._close_dialog()
        failed_devices = [d for d in self.devices
                          if d.get("ota_status") == "failed" and not d.get("ignored")]
        if not failed_devices:
            self._show_snackbar("没有失败的设备")
            return
        self._start_ota(self.ota_package_path, self.ota_target_version,
                        self.ota_package_size, self.ota_package_sha,
                        self.ota_force, self.ota_workers, failed_devices)

    # ==================== 事件: 导出 ====================

    @report_errors
    def _on_export(self):
        if not self.devices:
            self._show_snackbar("无设备数据可导出")
            return

        self._log(f"导出设备清单，共 {len(self.devices)} 条记录...")

        # 优先用 FilePicker（Flet），不行则用 tkinter 备选
        if self.file_picker is not None:
            default_name = f"device_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            self.file_picker.save_file(
                file_name=default_name,
                allowed_extensions=["csv"],
            )
        else:
            self._export_fallback()

    def _on_export_result(self, e):
        if e is None or not e.path:
            if e is None:
                self._export_fallback()
            else:
                self._log("用户取消导出")
            return
        try:
            data_manager.export_csv(self.devices, e.path)
            self._log(f"已导出设备清单: {e.path}")
            self._show_snackbar(f"设备清单已导出到:\n{e.path}")
        except Exception as ex:
            self._log(f"导出失败: {ex}")
            self._show_snackbar(f"导出 CSV 出错: {ex}", is_error=True)

    def _export_fallback(self):
        """tkinter 文件对话框备选方案"""
        from tkinter import filedialog, Tk
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        default_name = f"device_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        filepath = filedialog.asksaveasfilename(
            title="导出设备清单",
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv")],
            initialfile=default_name,
        )
        root.destroy()
        if filepath:
            try:
                data_manager.export_csv(self.devices, filepath)
                self._log(f"已导出设备清单: {filepath}")
                self._show_snackbar(f"设备清单已导出到:\n{filepath}")
            except Exception as ex:
                self._log(f"导出失败: {ex}")
                self._show_snackbar(f"导出 CSV 出错: {ex}", is_error=True)
        else:
            self._log("用户取消导出")

    # ==================== 事件: 清空历史 ====================

    @report_errors
    def _on_clear_history(self):
        if not self.devices:
            self._show_snackbar("没有可清空的记录")
            return

        def on_confirm(e):
            self._close_dialog()
            data_manager.clear_records()
            self.devices = []
            self._refresh_device_list()
            self._log("已清空本地历史记录")

        dialog = ft.AlertDialog(
            title=ft.Text("确认清空"),
            content=ft.Text(f"确定要清空全部设备记录吗？\n当前共 {len(self.devices)} 条记录"),
            actions=[
                ft.TextButton(content=ft.Text("取消"), on_click=lambda e: self._close_dialog()),
                ft.TextButton(content=ft.Text("确认清空"), on_click=on_confirm),
            ],
        )
        self._show_dialog(dialog)

