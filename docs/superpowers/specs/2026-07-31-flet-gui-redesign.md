# Flet GUI 重设计 — 设计文档

## 概述

将小车机器人 WiFi 批量配网工具的 GUI 从 tkinter 重写为 Flet (Flutter)，实现 Material Design 3 风格的现代化界面。所有后端服务模块保持不变。

## 架构

```
main.py              → 入口，创建 flet.app()
gui_flet.py          → 新 GUI 层（替换 gui.py），Flet 控件 + 事件处理
config.py            → 不变
wifi_manager.py      → 不变
car_api.py           → 不变
data_manager.py      → 不变
batch_service.py     → 不变
```

Flet 使用 `ft.app(target=main)` 启动，GUI 运行在桌面窗口模式。所有后台操作仍在独立线程中执行，通过 `page.update()` 或控件属性更新来刷新 UI。

## 布局结构（方案 B — 单栏层叠式）

```
┌──────────────────────────────────────┐
│  AppBar: 标题 + 主题切换按钮          │
├──────────────────────────────────────┤
│  Card: WiFi 参数配置                  │
│  [SSID 输入框] [密码输入框] [扫描按钮] │
├──────────────────────────────────────┤
│  Row: [▶ 一键配网] [🔄 重试失败]      │
│       [📡 扫描小车] [📤 导出] [🗑 清空]│
├──────────────────────────────────────┤
│  LinearProgressBar: 配网进度          │
├──────────────────────────────────────┤
│  ListView: 设备卡片列表（可滚动）      │
│  ┌──────────────────────────────┐    │
│  │ ● chenlong-robot-001  [成功] │    │
│  │ ● chenlong-robot-002  [失败] │    │
│  │ ● chenlong-robot-003  [处理] │    │
│  └──────────────────────────────┘    │
├──────────────────────────────────────┤
│  状态栏: 📋 日志 ▸ | 就绪 | 设备:3   │
│  (点击展开日志抽屉)                   │
│  ┌──────────────────────────────┐    │
│  │ [10:23:01] 日志内容...        │    │
│  │ [10:23:15] ✓ 配网成功        │    │
│  └──────────────────────────────┘    │
└──────────────────────────────────────┘
```

## 主题

- 亮色/暗色双主题，通过 AppBar 中的 IconButton 手动切换
- 使用 Flet 的 `ft.Theme` 和 `ft.ThemeMode.LIGHT/DARK`
- Seed Color: 蓝色系（`#1976d2` / `#42a5f5`），Material 3 自动生成调色板
- 暗色主题下卡片背景色 `#1e1e1e`，亮色下 `#ffffff`

## 组件映射

| tkinter 原组件 | Flet 新组件 |
|---------------|------------|
| `ttk.LabelFrame` + 配置 | `ft.Card` + `ft.Column` |
| `ttk.Combobox` | `ft.Dropdown` + `ft.TextField` |
| `ttk.Entry` | `ft.TextField(password=True)` |
| `ttk.Checkbutton` "显示密码" | `ft.IconButton` (visibility toggle) |
| `ttk.Button` 普通 | `ft.ElevatedButton` |
| `ttk.Button` 主操作 | `ft.FilledButton` |
| `ttk.Button` 危险操作 | `ft.FilledButton` (红色) |
| `ttk.Treeview` | `ft.ListView` + 自定义 Card |
| `ttk.Progressbar` | `ft.ProgressBar` |
| `tk.Text` (日志) | `ft.TextField(read_only=True, multiline=True)` |
| `ttk.Label` 状态栏 | `ft.Text` |
| `messagebox.showinfo/showwarning/showerror` | `ft.AlertDialog` / `ft.SnackBar` |
| `filedialog.asksaveasfilename` | `ft.FilePicker` |

## 交互行为

### 设备卡片
- 左侧 3px 颜色条：橙色=处理中、绿色=成功、红色=失败
- 状态图标：🔄/✅/❌ 对应三种状态
- Chip 标签显示状态文字 + IP
- 点击卡片弹出 `ft.AlertDialog` 显示详情（失败次数、最近日志）

### 日志抽屉
- 默认收起：状态栏只显示 "📋 实时日志 ▸"
- 点击状态栏展开：从底部滑出日志区域（`ft.TextField`，暗色终端风格）
- 批处理开始自动展开，结束后自动收起
- 展开高度约 150px，挤占设备列表空间

### 批处理交互
- 点击"一键配网"后：配置区禁用、进度条归零、日志自动展开
- 当前处理的设备卡片高亮（背景色变化）+ 滚动到可见区域
- 每完成一台更新对应卡片状态 + 进度条 + 状态栏计数
- "中断操作"按钮变为可用（红色），其余按钮禁用
- 完成后 SnackBar 提示结果，日志自动收起

### 弹窗
- 参数校验失败 → `SnackBar("请输入目标 WiFi 名称")`
- 操作确认（如清空） → `ft.AlertDialog` 确认/取消
- 导出文件 → `ft.FilePicker` 选择路径

## 空状态

- 无设备时：显示居中提示 "暂无设备，请点击「扫描小车热点」搜索设备"
- 历史为空时：SnackBar 提示 "无历史设备记录"

## 线程模型

保持不变：所有耗时操作在 `threading.Thread(daemon=True)` 中执行。区别在于 UI 更新方式：
- tkinter: `root.after(0, callback)`
- Flet: 直接更新控件属性后调用 `page.update()`，或在控件上调用 `.update()`

## 窗口配置

- 默认尺寸: 900×700
- 最小尺寸: 500×600
- 标题: "小车机器人 WiFi 批量配网工具"
- 打包: `flet pack` 替代 PyInstaller

## 不需要变更的文件

- `config.py` — 直接 import
- `wifi_manager.py` — 直接 import
- `car_api.py` — 直接 import
- `data_manager.py` — 直接 import
- `batch_service.py` — 直接 import，回调签名不变
- `device_record.json` / `log.txt` — 数据文件不变

## 新增文件

- `gui_flet.py` — 新的 Flet GUI 模块（约 500-600 行）
- `main.py` — 修改入口，从 tkinter 切换到 flet
- `CarConnect.spec` — 更新打包配置或替换为 `flet pack` 命令
