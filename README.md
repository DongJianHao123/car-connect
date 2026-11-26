# 辰龙AI教育机器人 WiFi 批量配网工具

Windows 桌面工具（Python + Flet）。老师只需选中教室 WiFi、点一次按钮，工具就会
**逐台**连接小车的 AP 热点（`chenlong-robot-` 前缀），把教室 WiFi 的名称和密码下发给
小车，并记录每台小车拿到的新 IP。适用于几十台小车同时开箱的教室场景。

## 老师怎么用（三步）

> 页面右上角的「?」按钮可以随时打开完整的**使用说明**弹窗。

1. **选目标 WiFi**：在左侧「目标 WiFi」下拉框里选教室的 WiFi（点右侧刷新按钮可重新扫描），
   填入密码；开放网络密码留空。
2. **扫描小车**：点「扫描小车热点」，工具会列出周边所有 `chenlong-robot-` 开头的热点，
   每台小车一个。请先给小车通电。扫描直接读 Windows WLAN 缓存（毫秒级），只在 API
   不可用时才回退 `netsh`。结果**边扫边上屏**：缓存里已有的设备立刻出现，扫描中新发现的
   设备随后补进来，状态栏实时显示已发现台数。
3. **一键批量配网**：点「一键批量配网」，然后不用管它。工具会逐台处理，最后弹出结果：
   成功几台（其中几台本来就已在线）、失败几台、失败原因都写在弹窗里；失败的可以点
   「重试失败」再来一次。
   - 如果某台小车暂时不配网，点设备卡片右侧的「眼睛」按钮即可**忽略**它：卡片变灰、
     不再参与批量/重试，记录里保留「已忽略」状态；再点一次恢复。
   - 如果小车**配网前已经连着教室 WiFi**，工具会跳过扫描/下发，只记录它的 IP 和 MAC，
     结果里标注「已在线」。
   - 配网成功即自动记录设备 MAC、固件版本与在线状态；配网后会对 IP 做稳定确认，批量
     结束再按 MAC 自动校正一轮。设备卡片右侧的复制按钮可一键复制内网 IP，详情里可复制
     IP / MAC；工具栏「校正 IP」可随时手动复核（电脑需连着教室 WiFi）。
   - 成功配网后设备会记住**已配 WiFi**（`configured_ssid`）。之后换到另一个 WiFi，
     直接选新 WiFi 再点批量配网即可：目标 WiFi 与记录不同（或老记录没有该字段）的车
     会自动重新配网，不需要清空记录。

配网结束后，**这台电脑会自动连回教室 WiFi**，并用 ARP 反查每台车在教室网络里的 MAC。
每台小车的状态、IP、AP MAC（wlan0）、内网 MAC（wlan1）和已配 WiFi
（`configured_ssid`）会保存在 `device_record.json`（exe 同目录），可点
「导出设备清单」导出 CSV。

4. **验证连接（可选）**：电脑连着教室 WiFi 时，点「验证连接」，工具会并发向记录里
   每台小车的内网 IP 发只读请求（`GET /api/system/info`，3 秒超时），验证它们是否还
   在线。卡片上会出现绿色「在线」/红色「离线」小标（带验证时间），结束后弹窗汇总
   在线/离线台数和离线原因。在线小车的当前固件版本（`GET /api/ota/version`）会顺带
   记下，卡片显示 `v0.7.5` 这样的版本小标，详情里可看版本和查询时间（老固件没有该
   接口时留空，下次批量 OTA 预检也会刷新）。验证只做只读探测，**不会改动小车的 WiFi
   配置**；顺带用 ARP 补全内网 MAC。没有内网 IP 的记录（还没配过网）会自动跳过。

> 注意：配网过程中本机会在教室 WiFi 和小车热点之间来回切换，期间无法上网，属正常现象。

5. **批量 OTA（可选）**：电脑连着教室 WiFi 时，点「批量 OTA」，选升级包（点「获取云端
   最新包」自动查询并下载云端 featured 版本；也可选本地文件，或填 URL 由本机下载一次到
   `packages/`），确认目标版本后点「开始升级」。工具把引导脚本逐台推给小车，小车自己从
   本机拉包、校验 sha256 后安装，约 1 分钟内完成一台；已是目标版本的车默认跳过，勾选
   「强制重装」可同版本重刷（版本更高的车也只在强制时才会降级）。并发数可调 1-10，默认 10
   （教室 WiFi 拥挤、进度明显变慢时可调低）。
   升级期间设备卡片实时显示阶段（预检 / 推送脚本 / 等待重启 / 下载 42%（22.0/52.4 MB）/
   安装中 / 复核版本），下载中断会立即标红。每台车的 OTA 结果（成功/失败/已最新/中断）
   会写入设备记录，卡片上显示 OTA 小标，详情里可看失败原因。

6. **找车（可选）**：电脑连着教室 WiFi 时，点设备卡片右侧的铃铛按钮（或详情弹窗里的
   「找车（夹爪开合两次）」），这台小车的夹爪会**张开→闭合→张开→闭合**（约 2.5 秒），
   用于在一堆小车里找到它。只动夹爪那一个舵机（`POST /api/arm/angles/preview`，用车上
   保存的校准角度），**不会**执行完整抓取序列（不俯身、不抬臂）。设备没有内网 IP、
   正在配网/验证/OTA 时按钮不可用。

   小车收到命令后立刻就开始开合，所以按钮**不会被禁用等到动画结束**：点下后按钮保持可点，
   只把铃铛变橙色（悬停提示「正在让夹爪开合…」）。动画期间再点同一台会提示
   「这台车正在开合夹爪，请稍候」，不会重复下发。

   - **首次使用需放行防火墙**：允许 `CarConnect.exe` 入站 TCP 18080，管理员命令：
     `netsh advfirewall firewall add rule name="CarConnect OTA" dir=in action=allow protocol=TCP localport=18080`
   - **失败诊断**：升级失败时工具会尝试从车侧取回 `GET /__ota_boot.log` 的最后一行
     （下载失败/校验失败/安装失败），放在结果弹窗和详情里。推送后约 10 秒若车仍在线且
     日志出现 `download failed` / `size mismatch` / `sha256 mismatch`，会立即判定失败并
     提示检查防火墙 18080 与网络，不再空等 900 秒。
   - 未放行防火墙时第一台会很快失败（版本未变），车侧日志通常是 `download failed`。

7. **批量自动测试（可选）**：电脑连着教室 WiFi 时，点「批量测试」，默认「基础档」
   （最小移动验证：前进/后退 10cm、左转/右转 90°，加上摄像头取帧/关闭、舵机摆动后
   恢复并在末尾真实抓取一次，共 5 项），勾选「完整档」会额外跑 2s 定时动作与 30/60/180° 转向、抓取放下和
   自动抓网球（请把网球放在小车正前方 30–60cm、移开障碍物）。
   **两档都会让小车动**，请放在空旷处、前方留出至少 30cm。不测 WiFi：能下发测试
   说明网络本来就通。
   并发默认 10 台（可调 1-10；教室 WiFi 拥挤时可调低）。全程 API 判定、无人值守：动作失败会立即停止并跳过其余
   动作与抓球，摄像头/舵机继续。摄像头项会先打开摄像头，再每秒抓一帧、最多等 8 秒
   （避免预热期误判）；打开接口偶发失败时仍会继续抓快照（快照接口内部会自行拉起
   摄像头），不会把好摄像头误判成故障。每台车完成后结果写入 `device_record.json`，
   卡片显示 `✅ 5/5` / `❌ 2/12` / `⛔ 不可测` 小标；点卡片「🧪 测试详情」只看自动测试
   结果（设备信息看卡片本身）；测试详情里有逐项状态与「导出本车 JSON」；
   批次结束弹窗汇总并可导出批次 JSON/CSV。失败项会附「疑似原因」：固定距离/角度动作失败
   提示疑似 ESP32 固件未更新、摄像头取帧失败提示疑似摄像头故障。测试截图保存在
   exe 同目录 `selftest_snapshots/`。

## 使用环境

- Windows 10/11，带无线网卡的笔记本
- 小车固件 0.6 及以上（`/api/wifi/*` 接口）
- 目标 WiFi 必须是 **2.4G 频段**，且小车所在位置能扫到它

## 从源码运行

```bash
pip install flet requests
python main.py
```

## 打包为独立 exe

```bash
pip install flet pyinstaller pillow
python build_exe.py     # 或双击 build_exe.cmd
```

产物是 `dist/CarConnect.exe`（单文件、带图标、带产品名）。**升级时直接替换 exe 即可，
不要把 exe 同目录的 `device_record.json` 和 `log.txt` 删除**，它们保存了历史设备记录
和运行日志。程序通过 `config.py` 的 `_app_dir()` 定位这两个文件，exe 跑在哪个目录就写哪里。

> 个别杀毒软件会把 PyInstaller 打包的 exe 误报为风险程序。可把 exe 加入信任列表，
> 或直接从源码运行。

## 配网流程（每台车）

工具对每台小车执行以下步骤，任何一步失败都会记录中文原因并自动重试一次：

1. 断开本机当前 WiFi，连接小车的 AP 热点（开放网络，自动临时建配置）；
   连接后会复核当前 SSID 确实是这台小车（防止 Windows 自动重连抢回教室 WiFi）
2. 强制刷新本机 DHCP 租约（`ipconfig /release` + `/renew`），等拿到 `192.168.4.x`
   小车网段地址（旧租约会被丢弃），再探测小车 HTTP 服务（TCP 80）
3. 读取设备信息：`/api/system/info` 的 AP 网卡 MAC（wlan0）与固件版本
   （`/api/ota/version`）——配网成功一台就顺带记下 MAC、版本和在线状态，不必再点
   「验证连接」
4. **预检是否已在线**：`/api/wifi/status` 若显示小车已连着目标 WiFi 且拿到真实内网 IP，
   直接记录 IP、标记「已在线」，跳过第 5-7 步
5. 请求小车扫描周边 WiFi（扫描两遍，以第二遍为准），确认目标 WiFi 在小车可见范围内
6. `POST /api/wifi/connect` 下发教室 WiFi 的 SSID 和密码
7. **确认稳定 IP**：`/api/wifi/connect` 只要关联成功就会返回，带回的 IP 可能还是旧地址
   （见下文「IP 复制与校正」）。工具仍经小车热点轮询 `/api/system/info`，**连续两次读到
   同一个合法内网 IP** 才记账（默认最多等 `IP_CONFIRM_TIMEOUT` 12 秒）；拿不到稳定值就
   先记接口返回值，并标注「未确认」
8. 断开小车热点，进入下一台；全部结束后本机连回教室 WiFi，再逐台 `ping + arp` 反查
   目标网络里的 MAC（wlan1），存为「内网 MAC」（尽力而为，取不到不影响结果）
9. **自动校正 IP**：连回教室网络后，按设备 wlan0 MAC 再核一轮（先直探记录的 IP，找不到
   再扫同 /24），确认/改正各车 IP 并刷新在线状态；结果写进卡片与详情（尽力而为）

   > `/api/wifi/connect` 返回 408 时，车可能仍在关联目标 WiFi：工具先轮询
   > `/api/wifi/ip` 最多 `ROBOT_CONNECT_WAIT_TIMEOUT`（默认 20 秒），拿到真实 IP 即
   > 视为成功；确实拿不到才重新下发一次配置。

单台车总时限 `PER_DEVICE_TIMEOUT`（默认 120 秒），超时跳过，不阻塞整批。
被「忽略」的设备不会进入上述任何步骤。

### IP 复制与校正

- 批量配网接口返回的 IP 可能滞后（车机在“仅关联成功”时就回包，之后 DHCP 还会变），
  工具会在配网后轮询车机 `/api/system/info` 确认稳定 IP，批量结束再按设备 MAC 自动校正一轮。
- 设备卡片右侧复制按钮可一键复制内网 IP；设备详情里可复制 IP / MAC。
- 工具栏「校正 IP」可随时手动复核（电脑需连着教室 WiFi）。
- 配网成功即自动记录设备 MAC、固件版本与在线状态。

## 小车接口对接（固件 capp `/api/wifi/*`）

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/wifi/scan` | GET | 小车扫描周边 WiFi，返回 `{connected, list:[{ssid, signal, secured, ...}]}` |
| `/api/wifi/connect` | POST | 下发配置 `{ssid, password}`；成功 200 `{ip}`（可能为「获取中...」），失败 408 `{error}` |
| `/api/wifi/ip` | GET | 查询小车当前内网 IP；未连上教室 WiFi 时返回 AP 自身地址 `192.168.4.1` |
| `/api/wifi/status` | GET | 查询当前连接的 WiFi 与 IP `{ssid, ip}`，用于「配网前已在线」判断 |
| `/api/system/info` | GET | 系统信息 `{ip, mac}`，`mac` 为 AP 网卡（wlan0）的 MAC |

小车热点固定为开放网络，本机连上后小车地址是 `192.168.4.1`（可改 `ROBOT_DEFAULT_IP`）。
SSID 中的中文：旧固件返回 `\xHH` 转义，`car_api.decode_ssid` 会还原成 UTF-8，
扫描列表和下发请求都用真实中文。老固件没有 `/api/wifi/status`、`/api/system/info`
时，工具自动降级：不做「已在线」预检、不记录 AP MAC，其余流程不变。

## 常量修改（config.py）

| 常量 | 说明 | 默认值 |
|------|------|--------|
| `AP_PREFIX` | 小车热点前缀 | `chenlong-robot` |
| `ROBOT_DEFAULT_IP` | 小车 AP 默认 IP | `192.168.4.1` |
| `ROBOT_PORT` | 小车 HTTP 端口 | `80` |
| `ROBOT_SCAN_ENDPOINT` / `ROBOT_CONNECT_ENDPOINT` / `ROBOT_IP_ENDPOINT` | 小车接口路径 | `/api/wifi/scan` / `/api/wifi/connect` / `/api/wifi/ip` |
| `ROBOT_STATUS_ENDPOINT` / `ROBOT_SYSTEM_INFO_ENDPOINT` | 已在线预检 / 设备 MAC 接口路径 | `/api/wifi/status` / `/api/system/info` |
| `ROBOT_ARM_ANGLES_ENDPOINT` / `ROBOT_ARM_PREVIEW_ENDPOINT` | 「找车」读夹爪角度 / 只转一个舵机 | `/api/arm/angles` / `/api/arm/angles/preview` |
| `WIFI_SCAN_TIMEOUT` | WiFi 扫描超时（秒）：完全没发现匹配时才等满 | `5` |
| `WIFI_SCAN_SETTLE` | 发现首批匹配后继续补全的时间（秒） | `1.5` |
| `WIFI_SCAN_POLL_INTERVAL` / `WIFI_SCAN_RETRIGGER_INTERVAL` | 扫描结果轮询间隔 / 重新触发扫描间隔（秒） | `0.25` / `4` |
| `WIFI_IP_WAIT_TIMEOUT` | 连小车热点后等 DHCP 的最长时间（秒） | `10` |
| `CAR_HTTP_PROBE_TIMEOUT` / `CAR_HTTP_PROBE_RETRY` | 探测小车 HTTP 的单次超时（秒）/ 次数 | `2` / `5` |
| `WIFI_CONNECT_RETRY` / `WIFI_CONNECT_INTERVAL` | 连热点重试次数 / 间隔（秒） | `3` / `2` |
| `CAR_API_TIMEOUT` | 小车接口请求超时（秒），小车连教室 WiFi 需要时间 | `45` |
| `PER_DEVICE_TIMEOUT` | 单台车配网总超时（秒） | `120` |
| `ROBOT_IP_WAIT_TIMEOUT` | 轮询 `/api/wifi/ip` 等真实 IP 的超时（秒） | `15` |
| `ROBOT_VERIFY_TIMEOUT` / `ROBOT_VERIFY_WORKERS` | 「验证连接」单台探测超时（秒）/ 并发台数 | `3` / `8` |
| `OTA_PORT` | 批量 OTA 本机源服务端口（需防火墙放行） | `18080` |
| `OTA_WAIT_TIMEOUT` / `OTA_POLL_INTERVAL` | 单台等升级完成上限 / 版本轮询间隔（秒） | `900` / `3` |
| `OTA_PREFLIGHT_TIMEOUT` / `OTA_UPLOAD_TIMEOUT` | 预检读版本超时 / 推送脚本超时（秒） | `3` / `30` |
| `OTA_VERSION_CONFIRM_DELAY` / `OTA_MAX_WORKERS` | 版本确认复核等待（秒）/ 默认并发 | `5` / `10` |
| `ROBOT_CONNECT_WAIT_TIMEOUT` | `/api/wifi/connect` 返回 408 后等待真实 IP 的时长（秒） | `20` |
| `IP_CONFIRM_TIMEOUT` / `IP_CONFIRM_INTERVAL` | 配网后确认稳定 IP 的最长等待（秒）/ 轮询间隔（秒） | `12` / `1.0` |
| `IP_CONFIRM_STABLE_COUNT` | 连续读到多少次同一 IP 才算稳定 | `2` |
| `IP_FIX_SETTLE_SECONDS` | 电脑连回教室 WiFi 后、开始校 IP 前等待 DHCP 就绪（秒） | `4` |
| `IP_FIX_SCAN_WORKERS` / `IP_FIX_TCP_TIMEOUT` | 扫 /24 的并发数 / 单 IP TCP 探测超时（秒） | `48` / `0.6` |
| `IP_FIX_INFO_TIMEOUT` | 读 `/api/system/info` 单台超时（秒） | `2` |
| `OTA_TRANSFER_EVENT_STEP` / `OTA_TRANSFER_LOG_STEP` | 卡片进度事件步长 / 拉包日志步长（%） | `2` / `10` |
| `OTA_BOOT_CHECK_AFTER` | 推送后开始读车侧 boot 日志的秒数（失败快速判定） | `10` |
| `CLOUD_OTA_CHECK_URL` / `CLOUD_OTA_TIMEOUT` | 云端 featured 版本接口 / 查询超时（秒） | featured / `15` |
| `FIND_CAR_TIMEOUT` | 「找车」单次 HTTP 请求超时（秒） | `3` |
| `FIND_CAR_STEP_DELAY` / `FIND_CAR_TOGGLES` | 夹爪相邻动作间隔（秒）/ 开合次数（1 次 = 开→合） | `0.6` / `2` |
| `SELFTEST_CONCURRENCY` / `SELFTEST_SPEED` | 批量测试默认并发 / 行驶动作速度（%） | `10` / `30` |
| `SELFTEST_PROBE_TIMEOUT` / `SELFTEST_CAR_DEADLINE_SAFE` / `SELFTEST_CAR_DEADLINE_FULL` | 探测超时 / 基础档、完整档单台总时限（秒） | `3` / `240` / `900` |
| `SELFTEST_SNAPSHOT_MIN_BYTES` / `SELFTEST_SNAPSHOT_DIR` | 快照判有画面的最小字节 / 截图目录 | `10240` / `selftest_snapshots` |
| `SELFTEST_DEMO_TIMEOUT` / `SELFTEST_DEMO_PARAMS` | 抓球轮询上限（秒）/ 默认参数 | `90` / `300,25,25` |

## 常见问题

- **扫描排错**：每次扫描都会在日志台/`log.txt` 里写下诊断信息（毫秒级时间戳）：
  扫描参数（超时/补全窗口/轮询间隔）、每次触发 WLAN 扫描及成功与否、首次读取耗时、
  可见/匹配数量、结果每次变化（新增/消失的具体 SSID）、结束原因与总耗时。
  例如：`结果更新 @ 1.02s: 23 个，新增 5: ChenLong、...`。
- **扫描不到小车**：确认小车已通电；工具会主动触发 Windows 扫描并轮询结果，
  缓存里已有的热点立即上屏，新发现的热点随扫描补进来；发现首批匹配后最多再等
  `WIFI_SCAN_SETTLE`（默认 1.5 秒）补全，完全没发现则等 `WIFI_SCAN_TIMEOUT`
  （默认 5 秒），期间会自动重新触发扫描。扫描期间只有写操作按钮被禁用，
  导出/查看/输入目标 WiFi 不受影响。
- **扫描有时要等半分钟**：现在读取可见 WiFi 直接走 Windows WLAN API（读内存缓存，
  每次约 1 毫秒），只有 API 不可用时才回退 `netsh`；不再受 `netsh` 偶发卡住影响。
  顺带修复了中文 SSID 显示乱码（API 返回原始字节按 UTF-8 解码）。
- **换了 WiFi 想重新配网**：直接选新 WiFi 再点「批量配网」。每台车会记住上次配的
  WiFi（详情里的「已配 WiFi」），与本次目标不同就自动重新配网，无需清空记录。
- **提示「小车看不到目标 WiFi」**：小车位置离路由器太远，或目标 WiFi 是 5G 频段
  （小车只支持 2.4G），或名称选错了。
- **提示「连上小车热点后无法访问 192.168.4.1」**：工具已自动 `ipconfig /release` +
  `/renew` 并只接受 `192.168.4.x` 的地址，常见原因是本机 DHCP 太慢或小车死机；
  重试即可，反复失败请重启小车。
- **本机切到小车热点后又自己跳回教室 WiFi**：工具会复核 SSID 并自动重试连接；
  若仍频繁发生，可在「设置 → 网络和 Internet → WLAN → 管理已知网络」里把教室 WiFi
  的「自动连接」暂时关掉，配完再打开。
- **提示密码不符合要求**：WiFi 密码需 8-63 位，不能包含英文双引号和控制字符
  （固件限制）；开放网络请把密码留空。
- **结果里有些车「已在线」**：说明它们配网前就连着教室 WiFi，工具只记录了 IP/MAC，
  没有重新下发配置，属于正常且更快的路径。
- **「内网 MAC」显示未获取**：MAC 是通过 `ping + arp` 反查的，需要这台电脑与小车在
  同一教室网络、且小车刚好完成 DHCP；不影响配网本身，重新扫描/重试后通常会补上。
- **配网成功但记录的 IP 和实际不一致 / 过几秒又变了**：车机在“仅关联成功”时就回包，
  之后 DHCP 续租、地址冲突检测还会改地址。工具已改用 `/api/system/info` 连续两次确认
  稳定 IP，批量结束还会按 MAC 自动校正一轮；仍不确定时可点工具栏「校正 IP」手动复核
  （需连着教室 WiFi）。
- **点「校正 IP」提示电脑不在教室 WiFi**：先把电脑连回教室网络；工具只扫记录 IP 所在
  的 /24 网段，跨网段的小车会显示「未找到」。
- **复制按钮是灰的**：该设备还没有有效内网 IP（未配网或配对失败），先完成一次配网。
- **点「验证连接」提示没有可验证设备**：记录里还没有有效内网 IP，需要先完成一次配网。
- **验证结果全是离线**：先确认电脑连着的是**教室 WiFi**（不是小车热点）；小车没开机、
  换了 IP（DHCP 重新分配）或不在同一网络都会判为离线，重新配网一次即可刷新 IP。
- **中途想停**：点「停止」，当前这台车跑完/超时后停止后续设备。
- **批量 OTA 第一台就失败，详情里有 `download failed`**：Windows 防火墙默认拦截入站
  18080；工具会在推送后约 10 秒内读车侧日志并给出提示，按上面命令放行后重试。
- **提示「端口 18080 被占用」**：关掉占用该端口的程序，或改 `config.py` 的 `OTA_PORT`。
- **提示「固件不支持 OTA 接口」**：小车固件过老（低于 0.6），需先手动升级一次。
- **升级后车没回来**：用「验证连接」复查 IP 是否变化；失败详情里的 boot log 说明
  卡在下载（网络/防火墙）还是安装。
- **批量测试提示「没有可测试的设备」**：需要有内网 IP 且未被忽略，先完成一次配网。
- **某台车显示「⛔ 不可测」**：3 秒探测不通或底盘未连接（`motor.connected=false`），
  悬停/详情可看原因；先确认电机驱动板连接与供电。
- **某台车「❌」但不确定哪项失败**：点卡片上的「🧪 测试详情」，列出逐项状态和错误。
- **完整档抓球项被跳过（"未找到 tennis 模型"）**：车上 `demo/models/` 没有网球模型，
  先用网页 Demo 页上传/配置；其余项照常执行。
- **测试失败项旁有「疑似…」**：这是按失败类型给出的排查方向——固定距离/角度动作失败
  多是电机驱动板（ESP32）固件未更新；摄像头打开后 8 秒取不到画面多是摄像头故障。
  先按该方向排查，再复测。

## 文件说明

| 文件 | 说明 |
|------|------|
| `config.py` | 常量配置、exe/源码运行目录判定 |
| `wifi_manager.py` | Windows WiFi 操作（WlanScan 触发 + WLAN API 读列表，netsh 回退） |
| `car_api.py` | 小车 HTTP 接口（扫描/下发/查 IP、SSID 解码） |
| `batch_service.py` | 批量编排：本地校验、单台流程、超时与自动重试 |
| `verify_service.py` | 连接验证：并发只读探测记录里的内网 IP，更新在线状态 |
| `ip_fix_service.py` | IP 校正：直探记录 IP，失败再扫同 /24，按 wlan0 MAC 匹配出真实地址 |
| `locate_service.py` | 找车：让指定小车的夹爪舵机开合两次（只走 preview 接口） |
| `ota_service.py` | 批量 OTA 编排：候选筛选、PC 升级源、引导脚本、单台状态机 |
| `ota_package.py` | 升级包：sha256、包内版本解析、URL 下载 |
| `cloud_ota.py` | 云端最新包：featured 查询、下载、按包内版本落盘/复用 |
| `selftest_core.py` | 批量测试纯逻辑：两档项目定义、动作判定、快照校验、舵机摆动计划、汇总 |
| `selftest_service.py` | 批量测试编排：线程池并发、每车串行流程、超时/取消/收尾、结果落库 |
| `gui_flet.py` | Flet 界面（设备列表、日志、结果汇总弹窗） |
| `main.py` | 程序入口 |
| `build_exe.py` / `build_exe.cmd` | 打包单文件 exe |
| `tests/` | 纯逻辑单元测试（SSID 解码、输入校验、ipconfig/ARP 解析、已在线判断、设备合并、扫描轮询、WLAN API 读取回退、目标 WiFi 变更筛选、连接验证、IP 稳定确认/校正、找车夹爪序列、批量自动测试计划/判定/编排（假客户端）） |
| `logo.png` / `logo.ico` | 程序图标 |

## 测试

```bash
python -m unittest discover -s tests -v
```
