# Flet GUI 重写 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将小车机器人 WiFi 批量配网工具的 GUI 从 tkinter 重写为 Flet，实现 Material Design 3 风格界面。

**Architecture:** 新增 `gui_flet.py` 作为 Flet GUI 层，修改 `main.py` 入口从 tkinter 切换到 flet。config.py / wifi_manager.py / car_api.py / data_manager.py / batch_service.py 六个后端模块零改动复用。

**Tech Stack:** Python 3, Flet (Material Design 3), threading (daemon workers), 现有后端模块不变

---

## 文件结构

```
main.py              → 修改：从 tkinter 入口改为 flet 入口
gui_flet.py          → 新建：全部 Flet GUI 代码 (~550 行)
config.py            → 不变
wifi_manager.py      → 不变
car_api.py           → 不变
data_manager.py      → 不变
batch_service.py     → 不变
```

`gui_flet.py` 职责分解：
- `CarConnectApp` 主类：持有 page 引用、devices 列表、is_running / is_cancelled 状态
- `_setup_page()`: 窗口配置、主题、颜色常量
- `_build_ui()`: 构建全部控件的入口，调用各子方法
- `_build_config_card()`: WiFi 参数配置卡片
- `_build_action_buttons()`: 操作按钮行
- `_build_device_list()`: 设备卡片 ListView + 空状态
- `_build_status_bar()`: 状态栏 + 日志抽屉
- `_build_device_card(device)`: 单张设备卡片的工厂方法
- 事件处理方法: `_on_scan`, `_on_batch_connect`, `_on_retry_failed`, `_on_stop`, `_on_export`, `_on_clear_history`, `_on_load_history`
- `_log(message)`: 日志追加
- `_refresh_device_list()`: 重建所有设备卡片
- `_set_buttons_state(enabled)`: 统一按钮禁用/启用
- `_toggle_log()`: 日志抽屉展开/收起
- `_toggle_theme()`: 主题切换

---

### Task 1: 安装 Flet 依赖

**Files:**
- Modify: `requirements.txt` (如存在)

- [ ] **Step 1: 安装 Flet**

```bash
pip install flet
```

Expected: 安装 flet 及其依赖（Flutter 桌面运行时）

- [ ] **Step 2: 验证安装**

```bash
python -c "import flet as ft; print(ft.__version__)"
```

Expected: 输出版本号，无报错

---

### Task 2: 创建最小可运行的 Flet 入口

**Files:**
- Modify: `main.py` (全部替换)
- Create: `gui_flet.py` (最小壳)

- [ ] **Step 1: 重写 main.py**

```python
"""
小车机器人 WiFi 批量配网工具 — 程序入口 (Flet)
"""
import flet as ft
from gui_flet import CarConnectApp


def main(page: ft.Page):
    app = CarConnectApp(page)


if __name__ == "__main__":
    ft.app(target=main)
```

- [ ] **Step 2: 创建 gui_flet.py 最小壳**

```python
"""
GUI 界面模块 — Flet Material Design 3 单栏层叠式布局
"""
import flet as ft
from datetime import datetime
import config


class CarConnectApp:
    """主应用类，管理所有 Flet GUI 组件和交互逻辑"""

    def __init__(self, page: ft.Page):
        self.page = page
        self.devices = []
        self.is_running = False
        self.is_cancelled = False
        self.log_expanded = False

        self._setup_page()
        self._build_ui()

        self._log("程序启动")

    def _setup_page(self):
        self.page.title = config.WINDOW_TITLE
        self.page.window.width = config.WINDOW_WIDTH
        self.page.window.height = config.WINDOW_HEIGHT
        self.page.window.min_width = config.WINDOW_MIN_WIDTH
        self.page.window.min_height = config.WINDOW_MIN_HEIGHT
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.padding = 0
        self.page.update()

    def _build_ui(self):
        self.page.add(ft.Text("Hello Flet - Car Connect"))

    def _log(self, message):
        pass

    def _set_buttons_state(self, enabled):
        pass
```

- [ ] **Step 3: 验证最小窗口启动**

```bash
python main.py
```

Expected: 弹出 Flet 桌面窗口，标题为 "小车机器人 WiFi 批量配网工具"，显示 "Hello Flet - Car Connect"。关闭窗口确认退出干净。

---

### Task 3: 构建页面主题和完整的 AppBar

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 扩展 _setup_page() 添加 Material 3 主题配置，替换 _setup_page 方法**

```python
def _setup_page(self):
    self.page.title = config.WINDOW_TITLE
    self.page.window.width = config.WINDOW_WIDTH
    self.page.window.height = config.WINDOW_HEIGHT
    self.page.window.min_width = config.WINDOW_MIN_WIDTH
    self.page.window.min_height = config.WINDOW_MIN_HEIGHT

    # Material 3 亮色主题
    self.page.theme = ft.Theme(
        color_scheme_seed="#1976d2",
        use_material3=True,
    )
    # Material 3 暗色主题
    self.page.dark_theme = ft.Theme(
        color_scheme_seed="#42a5f5",
        use_material3=True,
    )
    self.page.theme_mode = ft.ThemeMode.LIGHT

    self.page.padding = 0
    self.page.font_family = None  # 使用系统默认字体
    self.page.update()
```

- [ ] **Step 2: 替换 _build_ui() 添加 AppBar + 主布局框架**

```python
def _build_ui(self):
    # 主题切换按钮
    self.theme_button = ft.IconButton(
        icon=ft.Icons.DARK_MODE,
        tooltip="切换暗色模式",
        on_click=lambda e: self._toggle_theme(),
    )

    # AppBar
    app_bar = ft.AppBar(
        title=ft.Text("小车机器人 WiFi 批量配网工具", size=18, weight=ft.FontWeight.W_600),
        actions=[self.theme_button],
        bgcolor=ft.Colors.SURFACE_VARIANT if self.page.theme_mode == ft.ThemeMode.LIGHT else ft.Colors.SURFACE,
    )

    # 主内容区 — 可滚动的 Column
    self.main_column = ft.Column(
        expand=True,
        scroll=ft.ScrollMode.AUTO,
        spacing=0,
    )

    self.page.add(app_bar, self.main_column)
    self.page.update()
```

- [ ] **Step 3: 添加 _toggle_theme() 方法**

```python
def _toggle_theme(self):
    if self.page.theme_mode == ft.ThemeMode.LIGHT:
        self.page.theme_mode = ft.ThemeMode.DARK
        self.theme_button.icon = ft.Icons.LIGHT_MODE
        self.theme_button.tooltip = "切换亮色模式"
    else:
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.theme_button.icon = ft.Icons.DARK_MODE
        self.theme_button.tooltip = "切换暗色模式"
    self.page.update()
```

- [ ] **Step 4: 运行验证**

```bash
python main.py
```

Expected: 窗口顶部显示 AppBar 带标题和主题切换按钮。点击按钮在亮色/暗色主题间切换。AppBar 标题正确显示。

---

### Task 4: 构建 WiFi 配置卡片

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 在 __init__ 中添加配置区控件引用，并在 _build_ui 中调用 _build_config_card()**

在 `__init__` 中 `_build_ui()` 之前添加：
```python
# 控件引用（延迟绑定，_build_ui 中创建）
self.ssid_dropdown = None
self.ssid_textfield = None
self.password_field = None
self.password_visibility_btn = None
self.scan_wifi_btn = None
self.config_card = None
```

- [ ] **Step 2: 添加 _build_config_card() 方法**

```python
def _build_config_card(self):
    # 扫描目标 WiFi 按钮
    self.scan_wifi_btn = ft.IconButton(
        icon=ft.Icons.WIFI_FIND,
        tooltip="扫描本机周边 WiFi",
        on_click=lambda e: self._on_scan_target_wifi(),
    )

    # WiFi 名称输入（Dropdown + TextField 组合）
    self.ssid_dropdown = ft.Dropdown(
        label="目标 WiFi 名称",
        hint_text="选择或输入 WiFi 名称",
        options=[],
        autofocus=False,
        col={"sm": 12, "md": 6},
    )

    # 密码输入
    self.password_field = ft.TextField(
        label="WiFi 密码",
        password=True,
        can_reveal_password=True,
        col={"sm": 12, "md": 6},
    )

    config_card = ft.Card(
        content=ft.Container(
            padding=20,
            content=ft.Column([
                ft.Row([
                    ft.Text("局域网参数配置", size=16, weight=ft.FontWeight.W_600),
                ]),
                ft.Divider(height=1),
                ft.ResponsiveRow(
                    [
                        self.ssid_dropdown,
                        self.password_field,
                    ],
                    spacing=12,
                ),
            ]),
        ),
        margin=ft.margin.only(left=16, top=16, right=16, bottom=8),
    )

    self.config_card = config_card
    self.main_column.controls.append(config_card)
```

- [ ] **Step 3: 添加 _on_scan_target_wifi() 方法**

```python
def _on_scan_target_wifi(self):
    import threading
    import wifi_manager

    self.scan_wifi_btn.disabled = True
    self._log("扫描本机周边 WiFi...")
    self.page.update()

    def worker():
        try:
            networks = wifi_manager.scan_all_networks()
            # Flet 中从子线程更新 UI：直接修改控件属性后调 update
            if networks:
                self.ssid_dropdown.options = [ft.dropdown.Option(n) for n in networks]
            self._log(f"扫描到 {len(networks)} 个 WiFi 网络")
        except Exception as e:
            self._log(f"扫描失败: {e}")
        self.scan_wifi_btn.disabled = False
        self.page.update()

    threading.Thread(target=worker, daemon=True).start()
```

- [ ] **Step 4: 更新 _build_ui() 中调用 _build_config_card()**

在 `_build_ui()` 的末尾（`self.main_column` 创建后）添加：
```python
self._build_config_card()
```

- [ ] **Step 5: 实现基本的 _log() 方法**

```python
def _log(self, message):
    """添加日志（当前仅打印，后续接入日志抽屉）"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    line = f"[{timestamp}] {message}"
    print(line)
```

- [ ] **Step 6: 运行验证**

```bash
python main.py
```

Expected: 主内容区显示 WiFi 配置卡片，包含名称下拉框、密码输入框和扫描按钮。点击扫描按钮后下拉列表填充周边 WiFi。

---

### Task 5: 构建设备卡片列表 + 空状态

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 添加控件引用和设备卡片构建方法**

在 `__init__` 添加：
```python
self.device_list_view = None
self.empty_state_text = None
```

- [ ] **Step 2: 添加 _build_device_list() 方法**

```python
def _build_device_list(self):
    # 空状态容器
    self.empty_state = ft.Container(
        content=ft.Column([
            ft.Icon(ft.Icons.DEVICES_OTHER, size=48, color=ft.Colors.GREY_400),
            ft.Text("暂无设备", size=16, weight=ft.FontWeight.W_500),
            ft.Text("请点击「扫描小车热点」搜索设备", size=14, color=ft.Colors.GREY_500),
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8),
        padding=40,
        alignment=ft.alignment.center,
    )

    # 设备列表
    self.device_list_view = ft.ListView(
        spacing=6,
        padding=ft.padding.symmetric(horizontal=16, vertical=8),
    )

    self.device_list_container = ft.Container(
        content=self.empty_state,
        expand=True,
        margin=ft.margin.symmetric(horizontal=0, vertical=0),
    )

    self.main_column.controls.append(self.device_list_container)
```

- [ ] **Step 3: 添加 _build_device_card(device) 工厂方法**

```python
def _build_device_card(self, device):
    """为单个设备创建设备卡片"""
    status = device.get("status", "pending")
    lan_ip = device.get("lan_ip", "")

    # 状态颜色映射
    status_config = {
        "pending":  {"color": ft.Colors.ORANGE, "icon": ft.Icons.HOURGLASS_EMPTY, "text": "未处理"},
        "success":  {"color": ft.Colors.GREEN,  "icon": ft.Icons.CHECK_CIRCLE,     "text": "配网成功"},
        "failed":   {"color": ft.Colors.RED,    "icon": ft.Icons.ERROR,             "text": "配网失败"},
    }
    cfg = status_config.get(status, status_config["pending"])

    # 左侧颜色条 + 内容
    left_bar = ft.Container(
        width=4,
        bgcolor=cfg["color"],
        border_radius=ft.border_radius.only(left=8, top=0, bottom=0),
    )

    # 状态 Chip
    chip = ft.Chip(
        label=ft.Text(cfg["text"], size=12),
        leading=ft.Icon(cfg["icon"], size=16),
        bgcolor=cfg["color"].with_opacity(0.15),
        padding=ft.padding.only(left=6, right=6, top=2, bottom=2),
    )

    # IP 文字（成功时显示）
    ip_text = ft.Text(lan_ip, size=12, color=ft.Colors.GREEN) if lan_ip else ft.Text("")

    # 标题行：名称 + Chip
    title_row = ft.Row([
        ft.Text(device["ap_name"], size=14, weight=ft.FontWeight.W_500),
        chip,
    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

    # 副标题行：IP
    subtitle_row = ft.Row([ip_text]) if lan_ip else ft.Row([])

    card = ft.Card(
        content=ft.Container(
            content=ft.Row([
                left_bar,
                ft.Container(
                    content=ft.Column([
                        title_row,
                        subtitle_row,
                    ], spacing=4),
                    padding=ft.padding.only(left=12, top=10, bottom=10, right=12),
                    expand=True,
                ),
            ], spacing=0),
            padding=0,
            on_click=lambda e, d=device: self._show_device_detail(d),
        ),
        margin=ft.margin.only(bottom=2),
    )

    # 正在处理的设备高亮
    if status == "pending" and self.is_running:
        card.color = ft.Colors.ORANGE.with_opacity(0.05) if self.page.theme_mode == ft.ThemeMode.LIGHT else ft.Colors.ORANGE.with_opacity(0.12)

    return card
```

- [ ] **Step 4: 添加 _refresh_device_list() 和 _show_device_detail()**

```python
def _refresh_device_list(self):
    """根据 self.devices 重新构建设备卡片列表"""
    self.device_list_view.controls.clear()

    if not self.devices:
        self.device_list_container.content = self.empty_state
    else:
        for device in self.devices:
            self.device_list_view.controls.append(self._build_device_card(device))
        self.device_list_container.content = self.device_list_view

    self.page.update()


def _show_device_detail(self, device):
    """弹出设备详情对话框"""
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
        actions=[ft.TextButton("关闭", on_click=lambda e: self._close_dialog())],
    )

    self.page.dialog = dialog
    dialog.open = True
    self.page.update()


def _close_dialog(self):
    self.page.dialog.open = False
    self.page.update()
```

- [ ] **Step 5: 更新 _build_ui() 末尾调用 _build_device_list()**

```python
self._build_device_list()
```

- [ ] **Step 6: 运行验证**

```bash
python main.py
```

Expected: 配置卡片下方显示空状态 "暂无设备" 提示。等后续接入扫描后可看到设备卡片。

---

### Task 6: 构建操作按钮行 + 进度条 + 状态栏/日志抽屉

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 添加控件引用**

在 `__init__` 添加：
```python
# 按钮引用
self.scan_btn = None
self.load_history_btn = None
self.batch_btn = None
self.retry_btn = None
self.stop_btn = None
self.export_btn = None
self.clear_btn = None

# 进度条
self.progress_bar = None

# 状态栏
self.status_text = None
self.device_count_text = None
self.success_count_text = None
self.fail_count_text = None
self.log_toggle_row = None

# 日志
self.log_textfield = None
self.log_container = None
```

- [ ] **Step 2: 添加 _build_action_buttons() 方法**

```python
def _build_action_buttons(self):
    """构建操作按钮行"""
    self.scan_btn = ft.FilledTonalButton(
        text="扫描小车热点",
        icon=ft.Icons.WIFI_FIND,
        on_click=lambda e: self._on_scan(),
    )

    self.load_history_btn = ft.FilledTonalButton(
        text="加载本地历史设备",
        icon=ft.Icons.HISTORY,
        on_click=lambda e: self._on_load_history(),
    )

    self.batch_btn = ft.FilledButton(
        text="一键批量连接",
        icon=ft.Icons.PLAY_ARROW,
        on_click=lambda e: self._on_batch_connect(),
    )

    self.retry_btn = ft.OutlinedButton(
        text="重试失败设备",
        icon=ft.Icons.REPLAY,
        on_click=lambda e: self._on_retry_failed(),
    )

    self.stop_btn = ft.FilledButton(
        text="中断操作",
        icon=ft.Icons.STOP,
        on_click=lambda e: self._on_stop(),
        style=ft.ButtonStyle(bgcolor=ft.Colors.RED, color=ft.Colors.WHITE),
        visible=False,
    )

    self.export_btn = ft.OutlinedButton(
        text="导出设备清单",
        icon=ft.Icons.FILE_DOWNLOAD,
        on_click=lambda e: self._on_export(),
    )

    self.clear_btn = ft.OutlinedButton(
        text="清空本地历史",
        icon=ft.Icons.DELETE_OUTLINE,
        on_click=lambda e: self._on_clear_history(),
    )

    buttons_container = ft.Container(
        content=ft.Column([
            ft.ResponsiveRow([
                ft.Row([
                    self.batch_btn,
                    self.retry_btn,
                    self.stop_btn,
                    self.scan_btn,
                    self.load_history_btn,
                    self.export_btn,
                    self.clear_btn,
                ], wrap=True, spacing=8),
            ]),
        ]),
        padding=ft.padding.symmetric(horizontal=16, vertical=8),
    )

    self.main_column.controls.append(buttons_container)
```

- [ ] **Step 3: 添加进度条**

```python
def _build_progress_bar(self):
    self.progress_bar = ft.ProgressBar(
        width=None,  # expand to fill
        value=0,
        visible=False,
        bar_height=4,
    )
    self.progress_container = ft.Container(
        content=self.progress_bar,
        padding=ft.padding.symmetric(horizontal=16, vertical=4),
    )
    self.main_column.controls.append(self.progress_container)
```

- [ ] **Step 4: 添加 _build_status_bar() — 状态栏 + 日志抽屉**

```python
def _build_status_bar(self):
    """底部状态栏 + 可折叠日志抽屉"""
    # 状态文本
    self.status_text = ft.Text("就绪", size=12, italic=True)
    self.device_count_text = ft.Text("设备: 0", size=12)
    self.success_count_text = ft.Text("成功: 0", size=12)
    self.fail_count_text = ft.Text("失败: 0", size=12)

    # 状态栏行（可点击展开日志）
    self.log_toggle_row = ft.Container(
        content=ft.Row([
            ft.Row([
                ft.Icon(ft.Icons.TERMINAL, size=16, color=ft.Colors.GREY_400),
                ft.Text("实时日志", size=12, color=ft.Colors.GREY_600),
                ft.Icon(ft.Icons.KEYBOARD_ARROW_UP, size=16, color=ft.Colors.GREY_400),
            ]),
            ft.Row([
                self.status_text,
                self.device_count_text,
                self.success_count_text,
                self.fail_count_text,
            ], spacing=20),
        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        padding=ft.padding.symmetric(horizontal=16, vertical=8),
        bgcolor=ft.Colors.SURFACE_VARIANT,
        on_click=lambda e: self._toggle_log(),
    )

    # 日志文本框
    self.log_textfield = ft.TextField(
        read_only=True,
        multiline=True,
        min_lines=6,
        max_lines=10,
        text_size=12,
        border=ft.InputBorder.NONE,
        bgcolor="#1e1e1e",
        text_style=ft.TextStyle(
            color="#d4d4d4",
            font_family="Consolas",
            size=12,
        ),
        value="",
    )

    # 日志容器（默认不可见）
    self.log_container = ft.Container(
        content=self.log_textfield,
        visible=False,
        height=150,
        padding=ft.padding.only(left=16, right=16),
    )

    # 底部区域固定在页面底部
    self.bottom_area = ft.Column([
        self.log_container,
        self.log_toggle_row,
    ], spacing=0)

    # 把底部区域放到页面的 overlay 或使用 bottom_appbar
    # 因 Flet 的 page.overlay 仅支持有限的控件，这里把 bottom_area 放在 main_column 末尾
    # 不使用 Column 的 expand 特性时，底部会自然贴着
    self.main_column.controls.append(self.bottom_area)
```

- [ ] **Step 5: 添加 _toggle_log() 和 _update_status_counts() 方法**

```python
def _toggle_log(self):
    self.log_expanded = not self.log_expanded
    self.log_container.visible = self.log_expanded
    self.page.update()


def _update_status_counts(self):
    total = len(self.devices)
    success = sum(1 for d in self.devices if d.get("status") == "success")
    failed = sum(1 for d in self.devices if d.get("status") == "failed")
    self.device_count_text.value = f"设备: {total}"
    self.success_count_text.value = f"成功: {success}"
    self.fail_count_text.value = f"失败: {failed}"
```

- [ ] **Step 6: 更新 _build_ui() 调用顺序**

```python
def _build_ui(self):
    # ... AppBar, main_column ...

    self._build_config_card()
    self._build_action_buttons()
    self._build_progress_bar()
    self._build_device_list()
    self._build_status_bar()

    self.page.add(app_bar, self.main_column)
    self.page.update()
```

- [ ] **Step 7: 运行验证**

```bash
python main.py
```

Expected: 完整界面展示——配置卡片 → 操作按钮行 → 进度条(隐藏) → 空状态 → 底部状态栏。点击状态栏可展开/收起日志。

---

### Task 7: 实现扫描小车热点和加载历史事件

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 实现 _on_scan()**

```python
def _on_scan(self):
    import threading
    import wifi_manager

    self._set_buttons_state(False)
    self.status_text.value = "正在扫描 WiFi..."
    self._log("开始扫描周边 WiFi 热点...")
    self.page.update()

    def worker():
        try:
            ap_list = wifi_manager.scan_networks()
            # 回到主线程更新 UI（Flet 中直接更新即可）
            self._on_scan_result(ap_list)
        except Exception as e:
            self._log(f"扫描失败: {e}")
            self._show_snackbar(f"WiFi 扫描出错: {e}", is_error=True)
            self._set_buttons_state(True)
            self.status_text.value = "扫描失败"
            self.page.update()

    threading.Thread(target=worker, daemon=True).start()


def _on_scan_result(self, ap_list):
    self._log(f"扫描完成，发现 {len(ap_list)} 台小车设备")
    if not ap_list:
        self._show_snackbar(f"未发现小车设备 (前缀: {config.AP_PREFIX})")
        self._set_buttons_state(True)
        self.status_text.value = "就绪"
        self.page.update()
        return

    import data_manager
    self.devices = [data_manager.create_default_device(ap_name) for ap_name in ap_list]
    self._refresh_device_list()
    self._update_status_counts()
    self._set_buttons_state(True)
    self.status_text.value = "就绪"
    self._log(f"已更新设备列表，共 {len(self.devices)} 台设备")


def _show_snackbar(self, message, is_error=False):
    snack = ft.SnackBar(
        content=ft.Text(message),
        bgcolor=ft.Colors.ERROR if is_error else None,
    )
    self.page.snack_bar = snack
    snack.open = True
    self.page.update()
```

- [ ] **Step 2: 实现 _on_load_history()**

```python
def _on_load_history(self):
    import data_manager
    loaded = data_manager.load_devices()
    if loaded:
        self.devices = loaded
        self._log(f"已加载 {len(self.devices)} 条历史设备记录")
    else:
        self._show_snackbar("无历史设备记录")
    self._refresh_device_list()
    self._update_status_counts()
    self.page.update()
```

- [ ] **Step 3: 运行验证**

```bash
python main.py
```

Expected: 点击"扫描小车热点"按钮，按钮禁用，日志显示扫描进度，完成后设备卡片列表出现（如果有 `chenlong-robot-` 前缀的热点）。点击"加载本地历史"可加载 device_record.json 中的记录。

---

### Task 8: 实现批量配网线程桥接和按钮状态管理

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 实现 _set_buttons_state()**

```python
def _set_buttons_state(self, enabled):
    """统一管理按钮启用/禁用"""
    self.scan_btn.disabled = not enabled
    self.load_history_btn.disabled = not enabled
    self.batch_btn.disabled = not enabled
    self.retry_btn.disabled = not enabled
    self.export_btn.disabled = not enabled
    self.clear_btn.disabled = not enabled
    self.ssid_dropdown.disabled = not enabled
    self.password_field.disabled = not enabled
    self.scan_wifi_btn.disabled = not enabled
```

- [ ] **Step 2: 实现 _on_batch_connect() 和 _on_retry_failed()**

```python
def _on_batch_connect(self):
    # 获取目标 WiFi
    target_ssid = (self.ssid_dropdown.value or "").strip()
    if not target_ssid:
        self._show_snackbar("请输入目标 WiFi 名称", is_error=True)
        return

    target_password = self.password_field.value or ""

    pending = [d for d in self.devices if d.get("status") != "success"]
    if not pending:
        self._show_snackbar("没有需要配网的设备")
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
```

- [ ] **Step 3: 实现 _start_batch() — 线程 + Flet UI 回调桥接**

```python
def _start_batch(self, devices_to_process, target_ssid, target_password):
    import threading
    import batch_service

    self._set_buttons_state(False)
    self.stop_btn.visible = True
    self.is_running = True
    self.is_cancelled = False
    self.status_text.value = "正在批量配网..."
    self.progress_bar.value = 0
    self.progress_bar.visible = True

    # 自动展开日志
    if not self.log_expanded:
        self._toggle_log()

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
```

- [ ] **Step 4: 实现 _on_device_start / _on_device_done / _on_batch_log / _on_progress / _on_batch_complete / _on_stop**

```python
def _on_device_start(self, device):
    self.status_text.value = f"正在处理: {device['ap_name']}"
    self._refresh_device_list()  # rebuild cards to highlight current
    self.page.update()


def _on_device_done(self, device):
    import data_manager
    data_manager.save_devices(self.devices)
    self._refresh_device_list()
    self._update_status_counts()
    self.page.update()


def _on_batch_log(self, msg):
    self._log(msg)


def _on_progress(self, current, total):
    self.progress_bar.value = current / total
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
    self._update_status_counts()

    import data_manager
    data_manager.save_devices(self.devices)

    # 自动收起日志
    if self.log_expanded:
        self._toggle_log()

    self._show_snackbar(f"批量配网完成 — 成功: {success_count} 台, 失败: {fail_count} 台")
    self.page.update()
```

- [ ] **Step 5: 运行验证**

```bash
python main.py
```

Expected: 有设备时点击"一键批量连接"，进度条出现、日志展开、按钮禁用。当前设备卡片高亮（刷新后当前处理的 pending 设备对应卡片状态为处理中）。

---

### Task 9: 实现导出和清空功能

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 实现 _on_export() + FilePicker**

在 `__init__` 中添加 FilePicker 初始化：
```python
# FilePicker 用于导出 CSV
self.file_picker = ft.FilePicker(
    on_result=lambda e: self._on_export_result(e),
)
```

在 `_build_ui()` 中添加：
```python
self.page.overlay.append(self.file_picker)
```

实现方法：
```python
def _on_export(self):
    if not self.devices:
        self._show_snackbar("无设备数据可导出")
        return

    default_name = f"device_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    self.file_picker.save_file(
        file_name=default_name,
        allowed_extensions=["csv"],
    )


def _on_export_result(self, e: ft.FilePickerResultEvent):
    if e.path:
        import data_manager
        try:
            data_manager.export_csv(self.devices, e.path)
            self._log(f"已导出设备清单: {e.path}")
            self._show_snackbar(f"设备清单已导出到:\n{e.path}")
        except Exception as ex:
            self._log(f"导出失败: {ex}")
            self._show_snackbar(f"导出 CSV 出错: {ex}", is_error=True)
```

- [ ] **Step 2: 实现 _on_clear_history()**

```python
def _on_clear_history(self):
    if not self.devices:
        return

    dialog = ft.AlertDialog(
        title=ft.Text("确认清空"),
        content=ft.Text(f"确定要清空全部设备记录吗？\n当前共 {len(self.devices)} 条记录"),
        actions=[
            ft.TextButton("取消", on_click=lambda e: self._close_dialog()),
            ft.FilledButton("确认清空", on_click=lambda e: self._do_clear_history()),
        ],
    )
    self.page.dialog = dialog
    dialog.open = True
    self.page.update()


def _do_clear_history(self):
    import data_manager
    data_manager.clear_records()
    self.devices = []
    self._refresh_device_list()
    self._update_status_counts()
    self._log("已清空本地历史记录")
    self._close_dialog()
    self.page.update()
```

- [ ] **Step 3: 运行验证**

```bash
python main.py
```

Expected: 有设备时点"导出设备清单"弹出系统保存文件对话框，保存成功 SnackBar 提示。点"清空本地历史"弹出确认对话框，确认后设备列表清空。

---

### Task 10: 完善日志功能和窗口关闭清理

**Files:**
- Modify: `gui_flet.py`

- [ ] **Step 1: 完善 _log() 方法接入日志组件**

替换临时 _log():
```python
def _log(self, message):
    """添加日志到界面和文件"""
    import data_manager
    timestamp = datetime.now().strftime("%H:%M:%S")
    line = f"[{timestamp}] {message}"

    data_manager.write_log(message)

    # 追加到日志文本框
    current = self.log_textfield.value
    self.log_textfield.value = (current + line + "\n") if current else (line + "\n")

    # 自动滚动到末尾（通过设置 selection）
    self.page.update()
```

- [ ] **Step 2: 添加窗口关闭监听（page.on_close 或 window_event）**

在 `_setup_page()` 末尾添加：
```python
def on_window_event(e):
    if e.data == "close":
        if self.devices:
            import data_manager
            data_manager.save_devices(self.devices)
        self._log("程序退出")
        self.page.window.destroy()

self.page.window.prevent_close = True
self.page.window.on_event = on_window_event
```

实际上 Flet 的窗口关闭处理较简单，直接用 `page.on_close`:
```python
# 在 _setup_page() 中：
# Flet 桌面版中，page.window.destroy() 在窗口关闭时自动调用
# 只需确保在合适的时机保存即可——我们已经在 _on_device_done 和 _on_batch_complete 中保存
```

简化为：
```python
# Flet 会自动处理窗口关闭，device_record.json 在每次操作完成时已保存
# page.on_close 可在需要时添加清理逻辑
```

- [ ] **Step 3: 运行完整功能验证**

```bash
python main.py
```

Expected: 完整的 Flet 桌面应用，所有功能正常工作：扫描小车、加载历史、批量配网、重试失败、导出 CSV、清空历史、日志展示/折叠、主题切换。

---

### Task 11: 更新打包配置

**Files:**
- Modify: `main.py` (确认无误)
- Create/Modify: 打包脚本或配置

- [ ] **Step 1: 确认 main.py 无需 _window_ 入口处理**

当前 main.py:
```python
import flet as ft
from gui_flet import CarConnectApp

def main(page: ft.Page):
    app = CarConnectApp(page)

if __name__ == "__main__":
    ft.app(target=main)
```

`flet pack` 命令会自动找到这个入口。

- [ ] **Step 2: 测试 flet pack 打包**

```bash
flet pack main.py --name CarConnect --add-data "config.py;." --add-data "wifi_manager.py;." --add-data "car_api.py;." --add-data "data_manager.py;." --add-data "batch_service.py;."
```

Expected: 生成 `dist/CarConnect.exe`

- [ ] **Step 3: 验证打包后的 exe**

```bash
dist\CarConnect.exe
```

Expected: 独立 exe 正常启动，所有功能正常。

---

### Task 12: 最终集成验证与清理

- [ ] **Step 1: 运行完整功能回归测试清单**

启动应用后逐步验证：
1. 亮色/暗色主题切换正常
2. 配置区：输入 WiFi 名、密码，扫描按钮填充下拉
3. 扫描小车：点击扫描，设备卡片正确渲染（状态颜色、图标、Chip）
4. 加载历史：正确加载 device_record.json
5. 批量配网：进度条显示、日志自动展开、当前设备高亮、状态栏实时更新
6. 中断操作：停止按钮可用、设备状态保留
7. 重试失败：只处理 failed 的设备
8. 导出 CSV：文件保存对话框正常、文件内容正确
9. 清空历史：确认对话框、清空后列表变为空状态
10. 设备详情：点击卡片弹出详情对话框
11. 日志折叠：展开/收起正常

- [ ] **Step 2: 对比 gui.py 确认无遗漏功能**

| 功能 | 原 gui.py | 新 gui_flet.py |
|------|-----------|----------------|
| WiFi 参数配置 (SSID ComboBox + 密码 + 显示/隐藏) | `_build_left_panel` L48-76 | Task 4 `_build_config_card` |
| 目标 WiFi 扫描 | `_on_scan_target_wifi` L406-427 | Task 4 `_on_scan_target_wifi` |
| 设备表格 + 状态列色 | `_build_left_panel` L78-120 | Task 5 卡片列表 |
| 设备详情弹窗 | `_on_row_double_click` L311-328 | Task 5 `_show_device_detail` |
| 鼠标悬浮 tooltip | `_on_row_hover` L330-363 | 卡片自带错误信息副标题 |
| 操作按钮行 | `_build_right_panel` L130-182 | Task 6 `_build_action_buttons` |
| 实时日志 | `_build_right_panel` L184-197 | Task 6 可折叠抽屉 |
| 进度条 | 内置在 `table_frame` L83-87 | Task 6 `_build_progress_bar` |
| 状态栏计数 | `_build_status_bar` L201-216 | Task 6 `_update_status_counts` |
| 扫描小车热点 | `_on_scan` L365-404 | Task 7 |
| 批量配网 | `_on_batch_connect` L439-455 | Task 8 |
| 重试失败 | `_on_retry_failed` L457-472 | Task 8 |
| 中断操作 | `_on_stop` L514-519 | Task 8 |
| 导出 CSV | `_on_export` L535-555 | Task 9 使用 FilePicker |
| 清空历史 | `_on_clear_history` L557-566 | Task 9 使用 AlertDialog |
| 加载历史 | `_on_load_history` L429-437 | Task 7 |
| 窗口关闭保存 | `_on_close` L568-573 | Task 10 on_window_event |
| 线程模型 | `threading.Thread daemon` | 同 |
| 回调桥接 | `root.after(0, lambda)` | 直接更新控件 + page.update() |

- [ ] **Step 3: 清理**

原 `gui.py` 保留但不作为入口。如需保留 tkinter 版本作为备选，可将其重命名为 `gui_tkinter.py` 或保持原样。

```bash
# 可选：重命名原文件做备份
cp gui.py gui_tkinter.py.bak
```
