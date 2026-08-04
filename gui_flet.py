"""
GUI 界面模块 — Flet Material Design 3 左右分栏布局
小车机器人 WiFi 批量配网工具
"""
import threading
import flet as ft
from datetime import datetime
import config
import wifi_manager
import data_manager
import batch_service


class CarConnectApp:
    """主应用类，管理所有 Flet GUI 组件和交互逻辑"""

    def __init__(self, page: ft.Page):
        self.page = page
        self.devices = []
        self.is_running = False
        self.is_cancelled = False

        # 控件引用（在 _build_* 方法中延迟创建）
        self.theme_button = None
        self.ssid_dropdown = None
        self.password_field = None
        self.scan_wifi_btn = None
        self.scan_btn = None
        self.load_history_btn = None
        self.batch_btn = None
        self.retry_btn = None
        self.stop_btn = None
        self.export_btn = None
        self.clear_btn = None
        self.progress_bar = None
        self.status_text = None
        self.device_count_text = None
        self.success_count_text = None
        self.fail_count_text = None
        self.log_textfield = None
        self.device_list_view = None
        self.empty_state = None
        self.device_list_container = None
        self.file_picker = None

        self._setup_page()
        self._build_ui()
        self._log("程序启动")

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
        self.page.window.icon = "logo.png"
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

        app_bar = ft.AppBar(
            title=ft.Text("辰龙AI教育机器人WIFI批量配网工具", size=18, weight=ft.FontWeight.W_600),
            actions=[self.theme_button],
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

        return ft.Container(
            content=ft.Row([
                self.status_text,
                ft.Row([
                    self.device_count_text,
                    self.success_count_text,
                    self.fail_count_text,
                ], spacing=20),
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            padding=ft.Padding(left=16, top=6, right=16, bottom=6),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
        )

    # ==================== 设备卡片 ====================

    def _build_device_card(self, device):
        status = device.get("status", "pending")
        lan_ip = device.get("lan_ip", "")

        status_config = {
            "pending": {"color": ft.Colors.ORANGE, "icon": ft.Icons.HOURGLASS_EMPTY, "text": "未处理"},
            "success": {"color": ft.Colors.GREEN,  "icon": ft.Icons.CHECK_CIRCLE,     "text": "配网成功"},
            "failed":  {"color": ft.Colors.RED,    "icon": ft.Icons.ERROR,             "text": "配网失败"},
        }
        cfg = status_config.get(status, status_config["pending"])

        left_bar = ft.Container(
            width=4,
            bgcolor=cfg["color"],
            border_radius=ft.BorderRadius(top_left=8, top_right=0, bottom_left=8, bottom_right=0),
        )

        chip = ft.Chip(
            label=ft.Text(cfg["text"], size=11),
            leading=ft.Icon(cfg["icon"], size=14),
            bgcolor=ft.Colors.with_opacity(0.15, cfg["color"]),
            padding=ft.Padding(left=4, top=1, right=4, bottom=1),
        )

        ip_text = ft.Text(lan_ip, size=12, color=cfg["color"]) if lan_ip else ft.Text("")

        title_row = ft.Row([
            ft.Text(device["ap_name"], size=13, weight=ft.FontWeight.W_500),
            chip,
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

        subtitle_row = ft.Row([ip_text]) if lan_ip else ft.Row([])

        card_bg = None
        if status == "pending" and self.is_running:
            card_bg = ft.Colors.with_opacity(0.08, ft.Colors.ORANGE)

        card = ft.Card(
            content=ft.Container(
                content=ft.Row([
                    left_bar,
                    ft.Container(
                        content=ft.Column([
                            title_row,
                            subtitle_row,
                        ], spacing=2),
                        padding=ft.Padding(left=10, top=8, right=10, bottom=8),
                        expand=True,
                    ),
                ], spacing=0),
                padding=0,
                bgcolor=card_bg,
                on_click=lambda e, d=device: self._show_device_detail(d),
            ),
            margin=ft.Margin(left=0, top=0, right=0, bottom=2),
        )

        return card

    def _refresh_device_list(self, highlight_device=None):
        self.device_list_view.controls.clear()

        if not self.devices:
            self.device_list_inner.content = self.empty_state
        else:
            for device in self.devices:
                self.device_list_view.controls.append(self._build_device_card(device))
            self.device_list_inner.content = self.device_list_view

        self._update_status_counts()
        self.page.update()

    def _show_device_detail(self, device):
        detail_content = ft.Column([
            ft.Text(f"热点名称: {device['ap_name']}", size=14),
            ft.Text(f"配网状态: {device.get('status', '未处理')}", size=14),
            ft.Text(f"内网IP: {device.get('lan_ip', '未获取')}", size=14),
            ft.Text(f"失败次数: {device.get('fail_count', 0)}", size=14),
            ft.Text(f"最近日志: {device.get('last_log', '无')}", size=14),
        ], spacing=8, tight=True)

        dialog = ft.AlertDialog(
            title=ft.Text("设备详情"),
            content=detail_content,
            actions=[ft.TextButton(content=ft.Text("关闭"), on_click=lambda e: self._close_dialog())],
        )

        self.page.dialog = dialog
        dialog.open = True
        self.page.update()

    def _close_dialog(self):
        self.page.dialog.open = False
        self.page.update()

    def _update_status_counts(self):
        total = len(self.devices)
        success = sum(1 for d in self.devices if d.get("status") == "success")
        failed = sum(1 for d in self.devices if d.get("status") == "failed")
        self.device_count_text.value = f"设备: {total}"
        self.success_count_text.value = f"成功: {success}"
        self.fail_count_text.value = f"失败: {failed}"

    # ==================== 日志 ====================

    def _log(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}"
        data_manager.write_log(message)
        current = self.log_textfield.value
        self.log_textfield.value = (current + line + "\n") if current else (line + "\n")
        self.page.update()

    # ==================== 按钮状态管理 ====================

    def _set_buttons_state(self, enabled):
        self.scan_btn.disabled = not enabled
        self.load_history_btn.disabled = not enabled
        self.batch_btn.disabled = not enabled
        self.retry_btn.disabled = not enabled
        self.export_btn.disabled = not enabled
        self.clear_btn.disabled = not enabled
        self.ssid_dropdown.disabled = not enabled
        self.password_field.disabled = not enabled
        self.scan_wifi_btn.disabled = not enabled

    # ==================== SnackBar ====================

    def _show_snackbar(self, message, is_error=False):
        snack = ft.SnackBar(
            content=ft.Text(message),
            bgcolor=ft.Colors.ERROR if is_error else None,
        )
        self.page.snack_bar = snack
        snack.open = True
        self.page.update()

    # ==================== 事件: 扫描目标 WiFi ====================

    def _on_scan_target_wifi(self):
        self.scan_wifi_btn.disabled = True
        # 显示加载状态
        self.ssid_dropdown.hint_text = "正在扫描..."
        self.ssid_dropdown.options = [ft.dropdown.Option("__loading__", text="正在扫描...")]
        self._log("扫描本机周边 WiFi...")
        self.page.update()

        def worker():
            try:
                networks = wifi_manager.scan_all_networks()
                if networks:
                    self.ssid_dropdown.options = [ft.dropdown.Option(n) for n in networks]
                    self.ssid_dropdown.hint_text = "选择或输入 WiFi 名称"
                else:
                    self.ssid_dropdown.options = []
                    self.ssid_dropdown.hint_text = "未扫描到 WiFi 网络"
                self._log(f"扫描到 {len(networks)} 个 WiFi 网络")
            except Exception as e:
                self._log(f"扫描失败: {e}")
                self.ssid_dropdown.options = []
                self.ssid_dropdown.hint_text = "扫描失败，点击重试"
            self.scan_wifi_btn.disabled = False
            self.page.update()

        threading.Thread(target=worker, daemon=True).start()

    # ==================== 事件: 扫描小车热点 ====================

    def _on_scan(self):
        self._set_buttons_state(False)
        self.status_text.value = "正在扫描 WiFi..."
        self._log("开始扫描周边 WiFi 热点...")
        self.page.update()

        def worker():
            try:
                ap_list = wifi_manager.scan_networks()
                self._on_scan_result(ap_list)
            except Exception as e:
                err_msg = str(e)
                self._log(f"扫描失败: {err_msg}")
                self._show_snackbar(f"WiFi 扫描出错: {err_msg}", is_error=True)
                self._set_buttons_state(True)
                self.status_text.value = "扫描失败"
                self.page.update()

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_result(self, ap_list):
        self._log(f"扫描完成，发现 {len(ap_list)} 台小车设备")

        if not ap_list:
            self._show_snackbar(f"未扫描到小车设备热点\n匹配前缀: {config.AP_PREFIX}")
            self._set_buttons_state(True)
            self.status_text.value = "就绪"
            self.page.update()
            return

        self.devices = [data_manager.create_default_device(ap_name) for ap_name in ap_list]
        self._refresh_device_list()
        self._set_buttons_state(True)
        self.status_text.value = "就绪"
        self._log(f"已更新设备列表，共 {len(self.devices)} 台设备")

    # ==================== 事件: 加载历史 ====================

    def _on_load_history(self):
        loaded = data_manager.load_devices()
        if loaded:
            self.devices = loaded
            self._log(f"已加载 {len(self.devices)} 条历史设备记录")
        else:
            self._show_snackbar("无历史设备记录")
        self._refresh_device_list()

    # ==================== 事件: 批量配网 ====================

    def _on_batch_connect(self):
        target_ssid = (self.ssid_dropdown.value or "").strip()
        if not target_ssid:
            self._show_snackbar("请输入目标 WiFi 名称", is_error=True)
            return

        target_password = self.password_field.value or ""

        pending = [d for d in self.devices if d.get("status") != "success"]
        if not pending:
            self._show_snackbar("没有需要配网的设备（所有设备均已配网成功）")
            return

        self._start_batch(pending, target_ssid, target_password)

    def _on_retry_failed(self):
        target_ssid = (self.ssid_dropdown.value or "").strip()
        if not target_ssid:
            self._show_snackbar("请输入目标 WiFi 名称", is_error=True)
            return

        target_password = self.password_field.value or ""

        failed = [d for d in self.devices if d.get("status") == "failed"]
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
        self.page.update()

        def batch_worker():
            batch_service.run_batch(
                self.devices,
                target_ssid,
                target_password,
                on_device_start=lambda d: self._on_device_start(d),
                on_device_done=lambda d: self._on_device_done(d),
                on_log=lambda msg: self._on_batch_log(msg),
                on_progress=lambda cur, total: self._on_progress(cur, total),
                on_complete=lambda s, f: self._on_batch_complete(s, f),
                cancel_check=lambda: self.is_cancelled,
            )

        threading.Thread(target=batch_worker, daemon=True).start()

    def _on_device_start(self, device):
        self.status_text.value = f"正在处理: {device['ap_name']}"
        self._refresh_device_list()

    def _on_device_done(self, device):
        data_manager.save_devices(self.devices)
        self._refresh_device_list()

    def _on_batch_log(self, msg):
        self._log(msg)

    def _on_progress(self, current, total):
        self.progress_bar.value = current / total if total > 0 else 0
        self.page.update()

    def _on_stop(self):
        self.is_cancelled = True
        self.stop_btn.disabled = True
        self.status_text.value = "正在中断..."
        self._log("用户请求中断操作...")
        self.page.update()

    def _on_batch_complete(self, success_count, fail_count):
        self._set_buttons_state(True)
        self.stop_btn.visible = False
        self.stop_btn.disabled = False
        self.is_running = False
        self.is_cancelled = False
        self.progress_bar.value = 0
        self.progress_bar.visible = False
        self.status_text.value = "就绪"

        self._refresh_device_list()
        data_manager.save_devices(self.devices)

        self._show_snackbar(f"批量配网完成 — 成功: {success_count} 台, 失败: {fail_count} 台")
        self.page.update()

    # ==================== 事件: 导出 ====================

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

    def _on_clear_history(self):
        if not self.devices:
            return

        def on_confirm(e):
            self.page.dialog.open = False
            self.page.update()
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
        self.page.dialog = dialog
        dialog.open = True
        self.page.update()

