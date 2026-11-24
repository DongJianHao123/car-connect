# car-connect：OTA 实时进度与云端最新包 —— 设计文档

日期：2026-11-24
范围：`教学工具/car-connect-小车批量联网工具`（纯 Windows 工具，**不改固件、不改车端接口**）
状态：已与用户确认（卡片内进度条 + 阶段文字；OTA 对话框一键获取云端最新包；一并修复
408 等待策略与 OTA 失败快速判定）

## 1. 背景与目标

1. 批量 OTA 期间，设备列表只有静态「升级中」徽标，老师看不到每台车在预检、下载（几十 MB）、
   安装还是复核阶段；多台并发时无法判断谁卡住了。
2. 升级包目前只能选本地文件或手工粘贴 URL。云端已有 `featured` 版本接口和 OSS 直链，
   希望点一次按钮就自动查到最新版本并下载，避免手工找链接。
3. 对一份真实运行日志的分析暴露了两个高价值问题：
   - 配网时 `/api/wifi/connect` 返回 408 被立即当成失败，但车随后约 13 秒就连上了；
   - OTA 期间若车无法从电脑下载升级包（典型原因：Windows 防火墙没放行 18080），
     工具会空等 900 秒才超时，界面看起来像卡死。

目标：

1. 升级中的设备卡片实时显示 OTA 阶段和下载百分比；
2. OTA 对话框点一次即可获取并选中云端最新升级包；
3. 408 不再导致无谓重试/误判；OTA 下载失败能在秒级给出明确原因；
4. 不改变现有批量 OTA 的传输方式、版本过滤规则和结果记录。

## 2. 已核实的事实

| 事实 | 出处 / 验证 |
|------|-------------|
| `run_batch_ota` 的 `PackageServer` 已能按客户端 IP 发出 `start/progress/done/abort` 事件（含 `size/sent/pct/elapsed`），目前只用于日志 | `ota_service.py:192-287, 363-382` |
| `on_phase(device, phase)` 目前只有 `preflight/push/reboot_wait`，GUI 只更新状态栏，不刷新设备列表 | `ota_service.py:86-94, 117, 131`；`gui_flet.py:1621-1623` |
| 设备卡片在 `_ota_active` 时只显示「升级中」文本徽标 | `gui_flet.py:633-654` |
| 车侧引导脚本把过程写入 `$DIR/static/__ota_boot.log`，失败关键字包括 `download failed rc=…`、`size mismatch`、`sha256 mismatch`；工具目前只在超时/版本未变时读取 | `ota_service.py:40-63, 133-136` |
| `/api/wifi/connect` 失败返回 `408 {"error": "连接失败，请检查密码或信号"}`；真实日志中第一次 408 后约 13 秒第二次请求成功并返回 IP | `car_api.py:222-274`；2026-11-24 真机日志 |
| 云端 `GET https://api.chenlongrobot.com/api/user/robot-versions/featured` 返回 `{code:200, data:{versionNumber, imageUrl, releaseDate, softwareDesc, updatedAt, ...}}`；2026-11-24 实测 `v0.7.6`，`imageUrl` 直链 52,391,754 B，HTTP 200，无需鉴权 | 本机实测 |
| 云端包与本地 `v0.7.6` 包大小一致（52,391,754 B），下载后仍可用 `parse_package_version` 校验 | 本机实测 + `ota_package.py` |

## 3. 范围

**做：**

1. 设备卡片显示实时 OTA 阶段 + 下载进度；
2. OTA 对话框「获取云端最新包」按钮（查询 → 自动下载 → 回填路径/版本/信息）；
3. `send_wifi_config` 的 408 等待策略；
4. OTA 等待阶段读取车侧 boot 日志，下载/校验失败快速判定。

**不做：**

- 不改固件，不新增/修改车端接口；
- 不做断点续传、云端鉴权、后台自动升级；
- 不改现有 OTA 传输通道（PC HTTP 服务 + 1KB 引导脚本）与版本过滤规则；
- 不移除 `OTA_WAIT_TIMEOUT=900`（保留为最终兜底）；
- 不改配网/验证的结果判定语义。

## 4. 决策

| 决策点 | 结论 |
|--------|------|
| 进度展示位置 | 设备卡片内：3px 细进度条 + 阶段文字；结束恢复现有结果徽标 |
| 进度数据来源 | 下载阶段用 `PackageServer` 按客户端 IP 映射到 `lan_ip`；其余阶段用 `on_phase` |
| 进度事件粒度 | 2%（新增 `OTA_TRANSFER_EVENT_STEP`）；日志仍按 10% 打，避免刷屏 |
| 卡片刷新方式 | 原地更新进度条/文字控件并 `_push` 这两个控件；仅设备开始/结束时整表刷新 |
| 云端包入口 | OTA 对话框内「获取云端最新包」按钮；保留手工 URL / 本地文件 |
| 云端包落盘名 | `packages/chenlong-ota-v<版本>.bin`；同版本已存在且可解析则复用 |
| 云端与包内版本不一致 | 以包内 `VERSION` 为准，日志/信息行提示不一致 |
| 408 处理 | 先轮询 `/api/wifi/ip` 最多 20s，拿到真实 IP 即成功；仍为 AP 地址才重发 `/connect` |
| OTA 失败快速判定 | 等待阶段（前 10s 之后、尚未离线）读 boot 日志，命中失败关键字立即失败并提示防火墙/网络 |

## 5. 功能一：设备卡片实时 OTA 进度

### 5.1 状态模型（GUI）

```python
self._ota_states = {}            # ap_name -> {"phase": str, "pct": int|None,
                                 #              "sent": int, "size": int}
self._ota_progress_widgets = {}  # ap_name -> (ft.ProgressBar, ft.Text)
```

- `_build_device_card`：设备在 `_ota_states` 中时，在副标题下追加一行
  （进度条 + 文字），并把两个控件登记到 `_ota_progress_widgets`。
- `_refresh_device_list_ui`：重建前清空 `_ota_progress_widgets`，由新卡片重新登记。
- 进度回调按 `ap_name` 查表更新控件；查不到（卡片尚未重建/已结束）则直接跳过，
  不抛异常、不阻塞后续事件。

### 5.2 阶段与文案

| phase | 触发点 | 卡片文案 | 进度条 |
|-------|--------|----------|--------|
| `preflight` | 单台开始 | OTA：预检 | 不定（value=None） |
| `push` | 下发引导脚本前 | OTA：推送脚本 | 不定 |
| `reboot_wait` | 推送成功后开始轮询 | OTA：等待重启 | 不定 |
| `download` | 车开始从 PC 拉包 | OTA：下载 42%（22.0/52.4 MB） | 百分比 |
| `install` | 拉包完成（车即将安装） | OTA：安装中… | 不定 |
| `confirm` | 车已上报目标版本、5s 复核前 | OTA：复核版本 | 不定 |
| `download_failed` | 拉包连接中断 | OTA：下载中断 | 隐藏/红色文字 |

结束后由现有「已升级 / OTA失败 / 已最新」徽标呈现结果，进度行消失。

### 5.3 `ota_service.py` 改动

- `run_batch_ota(..., on_phase=None, on_transfer=None, ...)` 新增 `on_transfer`。
- 新增纯函数 `device_for_client(targets, client_ip)`：按 `lan_ip` 精确匹配设备；
  找不到返回 `None`（陌生客户端只打日志）。
- `handle_pkg_event(kind, info)`：
  - `start` → `on_phase(device, "download")` + `on_transfer(device, 0, 0, size)`；
  - `progress` → `on_transfer(device, pct, sent, size)`；日志仍按
    `OTA_TRANSFER_LOG_STEP=10`（每客户端独立记录下一个日志档位）；
  - `done` → `on_transfer(device, 100, size, size)` + `on_phase(device, "install")`；
  - `abort` → `on_phase(device, "download_failed")`（随后由 boot 日志快速判定给出失败原因）。
- `PackageServer` 进度事件步长改用 `config.OTA_TRANSFER_EVENT_STEP`（默认 2）；
  日志档位与事件档位解耦。
- `_upgrade_device` 在读到目标版本、进入 5s 复核前发 `phase("confirm")`。
- 所有回调仍在编排线程串行触发，GUI 侧自己走 `_ui`。

### 5.4 GUI 刷新与节流

- `_on_ota_phase(device, phase)` → `_ui(_apply_ota_phase_ui, ...)`：更新状态与控件，
  `_push(bar, label)`，并更新状态栏「正在升级: <车>（<阶段>）」。
- `_on_ota_transfer(device, pct, sent, size)` → `_ui(_apply_ota_transfer_ui, ...)`：
  更新状态与控件，`_push(bar, label)`；状态栏最多每 1 秒更新一次，避免多台并发时来回跳。
- `_on_ota_device_start`：写入初始状态（`preflight`）并整表刷新（创建进度行）。
- `_on_ota_device_done`：移除状态并整表刷新（徽标切换）。
- `_apply_ota_aborted_ui` / `_apply_ota_complete_ui`：清空 `_ota_states` 与
  `_ota_progress_widgets` 后再刷新。

## 6. 功能二：一键获取云端最新包

### 6.1 新模块 `cloud_ota.py`

```python
def parse_featured_response(payload) -> dict
# 纯函数，便于单测；返回 {"version", "url", "release_date", "notes"}；
# code != 200、data 缺失、imageUrl 非 http(s)、versionNumber 为空 → RuntimeError（中文）

def fetch_latest_release(url=None, timeout=None) -> dict
# GET config.CLOUD_OTA_CHECK_URL（可覆盖），非 200 / 非 JSON / 网络异常 → RuntimeError

def download_release(release, dest_dir=None, progress_callback=None) -> (path, reused)
# 目标名 packages/chenlong-ota-v<版本>.bin
# 已有同名文件且 parse_package_version 等于版本 → 直接复用（reused=True）
# 否则调用 ota_package.download_package(url, dest_dir, progress_callback)，
# 成功后 os.replace 成目标名；parse_package_version 失败 → 删除临时文件并报错
```

- 下载后再次解析包内版本；与 `release["version"]` 不一致时以包内版本为准，
  由 GUI 记录警告，不中断流程。
- 不覆盖用户已有同名文件内容（同版本复用；不同 URL 同版本视为同一包）。

### 6.2 配置（`config.py`）

```python
CLOUD_OTA_CHECK_URL = "https://api.chenlongrobot.com/api/user/robot-versions/featured"
CLOUD_OTA_TIMEOUT = 15
OTA_TRANSFER_EVENT_STEP = 2      # 界面进度事件步长（%）
OTA_BOOT_CHECK_AFTER = 10        # 推送后多少秒开始读车侧 boot 日志
ROBOT_CONNECT_WAIT_TIMEOUT = 20  # 408 后等待真实内网 IP 的时长（秒）
```

### 6.3 对话框流程

1. URL 行上方新增 `获取云端最新包`（云下载图标，FilledTonal）。
2. 点击后：禁用按钮、显示下载进度条、信息行「正在查询云端最新版本…」。
3. 后台线程执行：
   - `fetch_latest_release()` → 信息行「云端最新 v0.7.6（2026-11-23）：
     <softwareDesc 单行截断>」；目标版本为空时自动填云端版本；
   - `download_release(..., progress_callback)` → 复用现有下载进度条；
   - `_set_ota_package(path)` → 回填包路径、sha256/大小/包内版本；
   - 日志：复用/下载完成、云端版本与包内版本不一致警告。
4. 成功 snackbar「已获取云端最新包 vX」；失败 snackbar + 日志，按钮恢复。
5. 手工 URL 输入与本地文件选择保留不变。

### 6.4 错误与边界

| 场景 | 行为 |
|------|------|
| 云端返回非 200 / `code != 200` | 中文错误：`查询云端版本失败: HTTP xxx` / `云端返回错误: <message>` |
| 返回不是 JSON / 缺 `imageUrl` / 缺版本号 | 明确中文错误，不改动当前已选包 |
| 网络超时 / 证书失败 | `查询云端版本失败: <异常>`；不影响手工 URL/本地包 |
| 同版本本地包已存在 | 跳过下载，直接选中，日志说明 |
| 下载内容不是合法升级包 | 删除临时文件并报错 |
| 云端与包内版本不一致 | 以包内为准，信息行与日志提示 |
| 查询/下载期间对话框被关闭 | 回调用 `getattr` 保护控件；后台继续，日志仍有结果 |

## 7. 日志分析修复

### 7.1 `/api/wifi/connect` 408 等待策略（`car_api.py`）

- 408 后先轮询 `/api/wifi/ip`，最长 `ROBOT_CONNECT_WAIT_TIMEOUT=20s`：
  - 拿到非 `192.168.4.1`、非 `获取中...` 的 IP → 直接返回该 IP（车其实已连上）；
  - 超时 → 日志「小车仍未连上目标 WiFi，5 秒后重新下发配置」，再 POST 一次；
  - 第二次仍 408 → 抛原有固件错误（交给批量流程决定是否重试）。
- 日志文案由「连接失败，请检查密码或信号」改为「小车返回 408：仍在连接中，继续等待…」，
  避免误导。
- 轮询复用现有 `/api/wifi/ip` 逻辑；为 408 路径使用中性提示，不打印「已连上目标 WiFi」。

### 7.2 OTA 下载失败快速判定（`ota_service.py`）

- 等待循环中，当「尚未离线」且推送后超过 `OTA_BOOT_CHECK_AFTER=10s`：
  - 读 `get_ota_boot_log(ip)`；
  - 命中 `download failed` / `size mismatch` / `sha256 mismatch` → 立即返回
    `failed`，note 为：
    `车侧下载/校验失败：<最后一条命中行>；请确认 Windows 防火墙已放行 TCP 18080，且电脑与小车在同一网络`；
  - 未命中则继续正常轮询。
- 失败 note 仍可带上 boot 日志尾部，便于定位。
- 900s 总超时保留为最终兜底。

## 8. 测试计划

**新增单测**

- `tests/test_cloud_ota.py`
  - `parse_featured_response`：正常、`code != 200`、缺 `imageUrl`、缺版本、非 http URL；
  - `fetch_latest_release`：网络异常、非 JSON、非 200（mock requests）；
  - `download_release`：同版本复用（不触发下载）、下载后重命名、包内版本不一致、非法包。
- `tests/test_ota.py` 增补
  - `device_for_client` 按 `lan_ip` 映射、未知 IP 返回 None；
  - `run_batch_ota` 的 transfer 事件回调相位序列（start→download、progress、done→install、abort）；
  - boot 日志失败快速判定：车一直在线且版本不变 + boot 日志含 `download failed` →
    秒级失败且 note 含防火墙提示。
- `tests/test_car_connect.py` 增补
  - 408 后 `/api/wifi/ip` 返回真实 IP → 直接成功、不再发第二次 POST；
  - 408 后仍是 AP 地址 → 第二次 POST 成功；
  - 两次 408 → 抛错；日志包含「仍在连接中」。
- `tests/test_gui_repaint.py` 增补
  - `_ota_progress_row` 在下载阶段返回百分比进度条与文案；
  - `_apply_ota_transfer_ui` 原地更新并只推送进度条/文字两个控件；
  - 设备结束后进度行消失。

**回归**

- `python -m unittest discover -s tests -v`（现有 125 个必须全过）；
- `python C:/Users/Dell/aka-tmp/gui_smoke.py`（假 Page 全流程）；
- `python C:/Users/Dell/aka-tmp/carconnect_live.py`（真 Flet 启动、连续两次扫描、弹窗）；
- `python build_exe.py` 重打包，启动冒烟。

## 9. 涉及文件

| 文件 | 改动 |
|------|------|
| `cloud_ota.py` | 新增：云端版本查询、下载、落盘/复用 |
| `config.py` | 新增 5 个常量（云端 URL/超时、传输事件步长、boot 检查起点、408 等待时长） |
| `ota_service.py` | `on_transfer`、新增相位、IP→设备映射、事件/日志步长解耦、boot 日志快速失败 |
| `car_api.py` | 408 后等待 `/api/wifi/ip`，日志与重发策略 |
| `gui_flet.py` | 卡片进度行与原地刷新；OTA 对话框「获取云端最新包」；状态清空 |
| `tests/test_cloud_ota.py` | 新增 |
| `tests/test_ota.py` / `test_car_connect.py` / `test_gui_repaint.py` | 增补用例 |
| `README.md` | 新按钮、进度说明、云端接口、408 行为、失败提示 |

## 10. 风险与缓解

| 风险 | 缓解 |
|------|------|
| 频繁进度事件导致界面卡顿/闪烁 | 事件 2%、只推两个控件、不重建卡片；状态栏节流 1s |
| 多台并发时客户端 IP 与设备匹配错 | 精确匹配 `lan_ip`；未知 IP 只记日志 |
| 云端接口不可用或改了字段 | 中文错误 + 不影响本地文件/手工 URL；解析纯函数有单测 |
| 车侧旧 boot 日志误判 | 推送后 10s 才开始检查；脚本启动第一件事覆盖日志 |
| 防火墙失败提示误导 | note 同时给出「防火墙 18080 / 同一网络」两条排查项 |
| 408 等待拖长单台耗时 | 最多 20s；仍在 `PER_DEVICE_TIMEOUT=120s` 预算内 |
