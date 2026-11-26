# car-connect：批量自动测试（集成 /self-test）—— 设计文档

日期：2026-11-26
范围：`教学工具/car-connect-小车批量联网工具`（纯 Windows 工具，不改固件、不改网页端）
状态：已与用户确认（两档合一、默认 3 台并发、结果卡片+汇总+导出、WiFi 只扫描不切网、PC 端 Python 复刻）

## 1. 背景与目标

小车控制台网页 `/self-test` 已经能做单台自动测试（`frontend/src/selftest/`），但它：

- 必须一台一台在浏览器里点，40 台车点不完；
- 结果只落在该车浏览器的 `localStorage`，老师收不到汇总；
- 网页端原来的「人工确认画面 / 人工确认夹起」环节无法批量。

本工具（car-connect）已经有每台车的内网 IP、MAC、版本和并发探测能力。目标：

1. 在工具里一键对选中的车**批量下发自动测试**，结果回写到每台车的记录；
2. 测试**分两档**：默认「安全档」（不动轮子，纯接口 + 摄像头 + 舵机回位 + WiFi 扫描）；「完整档」额外跑 8 项行驶动作 + 自动抓网球，需显式勾选；
3. 全程 **API 判定、无人值守**，不再有人工确认项（与网页端「全自动」模式语义一致）；
4. 结果以**设备卡片徽标 + 详情弹窗 + 批次汇总 + JSON/CSV 导出**呈现。

**不改固件**：所需接口在现网 0.6 及以上固件全部存在（另见 §4.2 老固件降级）。

## 2. 现有可复用能力

### 2.1 网页端自测的语义（PC 端复刻的规格来源）

来源：`小车代码/AKA-00/frontend/src/selftest/{core,client,runner}.ts`。

| 项目 | 网页端做法 | 判定 |
|------|-----------|------|
| 行驶 8 行 | 7 组成对动作 + 抓取/释放 | 串行执行，HTTP 2xx 且 `completed===true` |
| 摄像头开 | `POST /api/camera/open` 后 8s 内能取到帧 | 无人值守模式自动 pass |
| 摄像头关 | `POST /api/camera/close` | 接口成功 |
| 自动抓网球 | 先 `/api/demo/list` 确认有 tennis 模型，`POST /api/demo/init` + 轮询 `/api/demo/status` 90s | 终态 `done` 即 pass（全自动）；无模型 → skip |
| 舵机往返 | 读角度 → preview 摆几次 → 逆序 preview 恢复 → `POST /api/arm/angles` 写回 → 重读比对 | 恢复后角度与原始一致 |
| WiFi | 扫描 → 连接固定 SSID → 验证 | 本工具**只扫描不切网** |
| 前置检查 | `/api/motor/status` 不通过则整体中止 | 失败记 `aborted` |

两档合一 = 把网页端的「必测组」与「可选组」重新切成 **安全档（默认）/ 完整档（勾选）**，判定逻辑不变。

### 2.2 工具里已有的接口封装

| 函数 | 接口 | 用途 |
|------|------|------|
| `car_api.probe_car` | `GET /api/system/info` | 可达性（3s 超时） |
| `car_api.get_system_info` | `GET /api/system/info` | IP + wlan0 MAC |
| `car_api.get_ota_version` | `GET /api/ota/version` | 固件版本（预检展示） |
| `car_api.get_arm_angles` | `GET /api/arm/angles` | `{driver, angles}` |
| `car_api.preview_arm_angle` | `POST /api/arm/angles/preview` | 舵机预演 |
| `car_api.scan_wifi_from_car` | `GET /api/wifi/scan` | WiFi 扫描（含 `decode_ssid`） |

需要新增的封装见 §3.1。

## 3. 设计

### 3.1 模块划分与边界

新增两个模块，把「纯逻辑」与「网络编排」拆开，便于单测：

| 模块 | 职责 | 依赖边界 |
|------|------|---------|
| **`selftest_core.py`**（新） | 纯逻辑：测试项定义（两档）、`classify_control`、快照校验、舵机摆动计划与角度比对、汇总统计 | 不 import `requests` / `config` / `gui_flet`；可被 `unittest` 直接跑 |
| **`selftest_service.py`**（新） | 编排：线程池并发、每车串行流程、超时、取消、回调；不 import `flet` | 依赖 `selftest_core` + `car_api` + `data_manager` |

改动既有文件：

| 文件 | 动作 |
|------|------|
| `car_api.py` | 新增约 10 个接口封装：`control`、`get_motor_status`、`camera_open/close/status/snapshot`、`demo_init/status/stop`、`set_arm_angles`（POST `/api/arm/angles`，舵机恢复与收尾写回）。已有 `get_arm_angles`、`preview_arm_angle`、`scan_wifi_from_car` 直接复用 |
| `config.py` | 新增 `SELFTEST_*` 常量（§3.7） |
| `data_manager.py` | 设备记录新增 `selftest` 字段 + `update_selftest(device, record)`；CSV 导出追加三列（时间/结论/失败项） |
| `gui_flet.py` | 工具栏「批量测试」按钮；选项面板；卡片测试徽标；详情「自动测试」区块；批次汇总 + 导出 |

### 3.2 测试项定义（两档）

**档位**：`safe`（默认，不动轮子）与 `full`（安全档全部 + 行驶 + 抓球）。执行顺序固定，WiFi 扫描放最后。

**预检（不计分）**

| 检查 | 失败后果 |
|------|---------|
| `GET /api/system/info`（3s 探测，即可达性） | 整车 `unreachable`：`selftest.error="不可达"`，不执行任何测试项 |
| `GET /api/motor/status` 且 `motor.connected===true` | 整车 `precheck_failed`：`error="预检失败：底盘未连接（motor.connected=false）"`，不执行任何测试项 |
| `GET /api/ota/version` | 仅取版本号写入结果；失败（老固件无此接口）记空串，**不中止** |

**安全档（safe）**

| id | 名称 | 步骤 | 判定 |
|----|------|------|------|
| `camera_on` | 摄像头取帧 | `POST /api/camera/open` → `GET /api/camera/snapshot` | 接口 2xx、JSON 含非空 `image`（base64），解码后 **≥ `SELFTEST_SNAPSHOT_MIN_BYTES`（10KB）**；截图存 `selftest_snapshots/<mac>-<ts>.jpg` |
| `camera_off` | 摄像头关闭 | `POST /api/camera/close` → `GET /api/camera/status` | close 2xx 且 status 的 `camera_on === false` |
| `arm_roundtrip` | 舵机往返 | 读角度 → `plan_arm_sweep`（zp10s ±40 / sts3215 ±400，底座+腕部摆动 + 夹爪 open→close）→ 逐个 `preview` 执行 → **逆序 `preview` 恢复** → `POST /api/arm/angles` 写回原始值 → 重读角度 | 摆动与恢复步骤全部 2xx，且重读角度与原始值 `canonical_json` 一致；`finally` 无论如何再写回一次原始角度 |
| `wifi_scan` | WiFi 扫描 | `GET /api/wifi/scan`（复用 `scan_wifi_from_car`，含 `decode_ssid`） | 接口 2xx 且解析出 ≥1 个非空 SSID 的网络 → pass；`detail` 记录网络数量，以及是否含当前连接 SSID；**任何情况下都不发起 connect** |

**完整档追加（full）**

| id | 名称 | 步骤 | 判定 |
|----|------|------|------|
| `motion` ×8 | 前进/后退 10cm、前进/后退 2s、左/右转 30°/60°/90°/180°、左/右转 2s、抓取→放下 | 逐条 `GET /api/control?...`，串行（速度取 `config.SELFTEST_SPEED`，默认 30） | 每条 2xx 且 `completed===true`；任一失败立即 `GET /api/control?action=stop`，该行记 fail |
| `demo_grab` | 自动抓网球 | 先 `GET /api/demo/list` 确认有 `tennis` 模型 → `POST /api/demo/init {action:grab,model:tennis,mode:once,target_size,speed,turn_speed,wait:false}` → 每秒轮询 `/api/demo/status` | 无 tennis 模型 → `skip("未找到 tennis 模型")`；终态 `done` → pass；`failed`/`aborted`/超时 90s → fail（超时先 `POST /api/demo/stop`） |

`demo_grab` 默认参数与网页端一致：`target_size=300, speed=25, turn_speed=25`（`selftest_core.normalize_demo_params` 收敛到合法区间）。
**前提提示**：选中完整档时，选项面板显示红字提醒「请把网球放在小车正前方 30–60cm，移开周围障碍物」。

### 3.3 执行模型

- **并发**：`ThreadPoolExecutor`，车与车之间并行，默认 `SELFTEST_CONCURRENCY=3`，可在选项面板下拉 1–5。
  同一台车内部**严格串行**（动作有物理依赖）。
- **前置**：每车先 3s 探测（复用 `car_api.probe_car`）；不可达 → 直接记 `unreachable`，**不发任何动作**。
- **超时**：单台总时限取 `config.SELFTEST_CAR_DEADLINE_SAFE/FULL`（120 / 900 秒）；单接口沿用网页端超时
  （动作 `distance/angle` 35s、`time` 7s、快照 10s、demo 轮询 90s）。
- **取消**：工具栏「停止测试」置取消事件 → 正在跑的车在下一个检查点执行收尾（`GET /api/control?action=stop`、
  `POST /api/camera/close`、`POST /api/demo/stop`）后记 `error="已取消"`；已排队的车不再开始。
- **回调**（与 `verify_service`/`ip_fix_service` 同风格）：
  `on_device_start(device, mode)`、`on_item_done(device, item)`、`on_device_done(device, record)`、
  `on_log(msg)`、`on_progress(done, total)`、`on_complete(summary)`、`cancel_check()`。
- **落库**：每台车完成立即 `data_manager.update_selftest` 写盘，**不等整批**（中途取消也保留已完成的结果）。

### 3.4 错误处理

| 情况 | 处理 |
|------|------|
| 探测失败（3s） | 整车 `unreachable`：`error="不可达"`，`items=[]`，不执行任何测试项，批末汇总单列 |
| 底盘未连接（预检） | 整车 `precheck_failed`：`error="预检失败：底盘未连接（motor.connected=false）"`，`items=[]` |
| 接口 404 | 该测试项 `fail`，`error="固件不支持该接口（需升级）"`，其余项照常执行 |
| 接口 5xx / 连接错误 | 该项 `fail`，记录 error 文本；不自动重试 |
| 预检 GET 偶发失败 | **仅 GET 类预检允许重试 1 次**（间隔 1s）；动作类不重试 |
| 动作失败（motion 行） | 立即 `stop`；该行 `fail`，**剩余 motion 行与 `demo_grab` 记 `skip("前一项动作失败，已跳过")`**；摄像头/舵机/WiFi 照常执行 |
| 单台超时 | 收尾后 `error="已超时"`，已完成项保留其状态，未跑项 `skip("已超时")` |
| 舵机恢复失败 | `arm_roundtrip` fail 并在 `steps.detail` 标红「角度未恢复，请人工检查！」；不阻断后续项 |
| 抓球超时 | 先 `demo stop`，再记 fail |
| 取消 | 见 §3.3；未跑项 `skip("已取消")` |

**中止粒度**：只有「不可达 / 预检失败」才整车中止（无任何项执行）。动作失败不中断整车——只跳过依赖动作
的后续项（剩余动作 + 抓球），摄像头/舵机/WiFi 继续，与网页端全自动模式「不链式跳过其它模块」一致，但更保守。

### 3.5 结果模型

每台车 `device_record.json` 新增 `selftest` 字段（只保留最近一次）：

```json
{
  "ts": 1795602070,
  "mode": "safe",
  "ip": "172.16.203.25",
  "mac": "c0:8b:27:a9:da:22",
  "version": "0.8.0",
  "error": "",
  "items": [
    {
      "id": "camera_on", "name": "摄像头取帧", "group": "camera",
      "status": "pass", "elapsedMs": 1830,
      "steps": [{"name": "打开摄像头", "ok": true, "elapsedMs": 620, "detail": "", "error": ""}],
      "error": ""
    }
  ],
  "summary": {"pass": 1, "fail": 0, "skip": 0, "total": 1, "ok": true}
}
```

（示例只列 1 项；实际安全档 4 项、完整档 13 项。）

- `error`：整车级错误，`""`（正常）/ `不可达` / `预检失败：…` / `已取消` / `已超时`。
- `items[].status ∈ {pass, fail, skip}`；`skip` = 未执行（未选档位 / 无 tennis 模型 / 动作失败后跳过 / 取消），不计入 pass/fail。
- `summary.ok = fail == 0 && pass > 0`；`total` = 档位计划项数（safe 4 / full 13）。
- 每车只保留最近一次；老记录缺 `selftest` 一律 `.get("selftest")`，不迁移。

**导出**

| 格式 | 内容 |
|------|------|
| JSON | 整批 `[{name, ip, mac, version, selftest}]`，含完整 `items/steps` |
| CSV | 每车一行：`名称,IP,MAC,版本,测试时间,档位,结论,通过数,失败数,失败项` |

### 3.6 GUI

- **入口**：工具栏「🧪 批量测试」按钮 → 弹出选项面板（Flet `page.show_dialog`）：
  - 档位：安全档（默认）/ 完整档（勾选，附红字网球提示）
  - 并发：1–5（默认 3）
  - 目标范围：全部「有内网 IP 且未被忽略」的设备（与批量 OTA 同口径），面板显示「目标 N 台」；
    没有可测设备时直接 SnackBar 提示，不弹面板
  - 按钮：开始 / 取消
- **进度**：复用现有批量任务区：`进度 x/N`、日志逐条滚动（`on_log`）、「停止测试」按钮。
- **卡片徽标**：设备卡片状态行追加小徽标 —— `✅ 4/4`、`❌ 2/13`、`⚪ 未测`、`⛔ 不可测`（不可达/预检失败，
  悬停显示 `error` 原因）；有 `selftest` 时追加「🧪 详情」点击打开。
- **详情弹窗**：新增「自动测试」区块，列出最近一次的时间/档位/结论/逐项状态/耗时/错误，底部「导出本车 JSON」。
- **批次汇总**：测试结束弹窗显示 `通过 N / 失败 M / 不可达 K / 取消 J`，按失败原因分组列出车名；
  底部「导出批次 JSON」「导出 CSV」。
- 所有控件更新遵循既有规则：`_ui` 线程 + `_push(*controls)`（`page.update(*controls)`），不用无参 `page.update()`。

### 3.7 新增常量（`config.py`）

| 常量 | 默认 | 用途 |
|------|------|------|
| `SELFTEST_CONCURRENCY` | 3 | 车与车并行数（选项面板可调 1–5） |
| `SELFTEST_PROBE_TIMEOUT` | 3 | 前置探测超时（秒） |
| `SELFTEST_CAR_DEADLINE_SAFE` | 120 | 安全档单台总时限（秒） |
| `SELFTEST_CAR_DEADLINE_FULL` | 900 | 完整档单台总时限（秒） |
| `SELFTEST_SPEED` | 30 | 行驶动作速度 %（`/api/control` 的 `speed`） |
| `SELFTEST_SNAPSHOT_MIN_BYTES` | 10240 | 快照最小字节数（判「有画面」） |
| `SELFTEST_SNAPSHOT_DIR` | `selftest_snapshots` | 截图目录（与 exe 同目录） |
| `SELFTEST_DEMO_TIMEOUT` | 90 | 抓球轮询上限（秒） |
| `SELFTEST_DEMO_PARAMS` | `{target_size:300,speed:25,turn_speed:25}` | 抓球默认参数 |

## 4. 影响面与兼容

### 4.1 不变的部分

- 不改网页端 `/self-test`、不改固件；
- 不改现有配网/OTA/IP 校正流程；
- 抓球沿用车端网页自测的同一调用（`/api/demo/init`）与默认参数，不改写车上保存的 demo 卡片配置。

### 4.2 老固件降级

现网 0.6 起下列接口即存在：`/api/control`、`/api/camera/{open,close,status,snapshot}`、`/api/demo/{init,status,stop}`、
`/api/arm/angles[/preview]`、`/api/wifi/scan`、`/api/system/info`。若某台车版本更老、返回 404：
对应项记 `fail / 固件不支持该接口（需升级）`，其余项照常执行（例如摄像头不可用不影响舵机往返）。

## 5. 测试与验收

### 5.1 单测（`tests/`，沿用 `unittest discover`）

- `test_selftest_core.py`：两档项目清单与顺序、`classify_control`（2xx+completed / 2xx 无 completed / 4xx / 5xx）、
  快照字节阈值、`plan_arm_sweep`（两种驱动的步幅/限位/夹爪）、角度比对（键序无关）、`normalize_demo_params` 收敛、汇总。
- `test_selftest_service.py`：**假客户端**注入（记录调用序列）——
  - 安全档全通过 → `summary.ok`；
  - 动作第 3 条失败 → 出现 `stop`、后续 motion 行与 `demo_grab` 为 `skip`、摄像头/舵机/WiFi 仍被调用；
  - 预检失败（motor 不在线）→ 无任何动作调用、`error` 为预检文案、`items=[]`；
  - 探测失败（不可达）→ `error="不可达"`、无任何接口调用；
  - 取消 → 收尾三件套（stop/camera close/demo stop）被调用；
  - 舵机恢复失败 → 终态仍写回原始角度、标 `未恢复`。
- 回归：`python -m unittest discover -s tests -v`（现有 176 项全绿）。

### 5.2 假 GUI 冒烟

扩展 `C:/Users/Dell/aka-tmp/gui_smoke.py`：假 Page 构造 → 打开批量测试选项面板 → 模拟开始 →
断言卡片徽标与详情区块存在、汇总弹窗回调不抛异常。

### 5.3 真机

| 场景 | 车 | 期望 |
|------|----|------|
| 安全档单台 | 172.16.203.25 | 4 项全 pass；截图落盘；角度恢复一致 |
| 安全档两台并发 | .25 + .38 | 两台都完成、互不干扰 |
| 完整档单台 | .25 | 8 项动作 + 抓球按判定；动作失败时立即 stop |
| 中途取消 | .25 | 车停下、摄像头关、demo stop，结果 `error=已取消` |
| 不可达车 | 关机的记录 IP | 3s 内 `error=不可达`，不发任何动作 |
| 老固件（如有） | 任一 0.6 车 | 缺失接口项 fail 且文案清晰 |

### 5.4 发布

`python build_exe.py` 重建 `dist/CarConnect.exe`；真机冒烟通过后替换发布。

## 6. 风险

| 风险 | 缓解 |
|------|------|
| 判定与网页端漂移 | 判定规则集中在 `selftest_core` 常量与函数，单测锁定；与 `core.ts` 逐条对齐（§2.1 为规格） |
| 多台并发争抢 AP 空口（尤其摄像头） | 默认并发 3；摄像头项只取**单帧快照**不拉流；选项面板可降到 1 |
| 完整档开车撞到东西 | 默认安全档；完整档需显式勾选 + 红字提示；动作失败立即 `stop`；单台总时限兜底 |
| 老固件接口缺失 | 预检版本 + 404 明确文案；不阻断其他项 |
| 舵机恢复失败留下歪角 | `finally` 必写回；失败在详情标红提示人工检查 |

## 7. 范围外

- 不改网页端、不改固件；
- 不做车端历史/云端上报；
- 不做定时巡检、不做自动选择空闲车排程；
- 不做「测试失败自动重测」「测试通过自动标绿忽略」等策略。
