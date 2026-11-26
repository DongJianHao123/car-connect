# car-connect：小车 IP 复制 + IP 校正 + 连接后自动取信息 —— 设计文档

日期：2026-11-24
范围：`教学工具/car-connect-小车批量联网工具`（纯 Windows 工具，不改固件）
状态：已与用户确认（连接确认 + 批末自动校正 + 手动按钮；复制 IP；连接后自动取 MAC/版本/在线状态）

## 1. 背景与现象

老师在教室批量配网时实测：`POST /api/wifi/connect` 响应里返回的 IP **不是最终 IP**，过几秒再看会变，
设备卡片上记录的地址随即失效（按 IP 验证/找车/OTA 都会打空）。

这次要做两件事：

1. 给出可复现的根因分析（为什么接口返回的 IP 会变）。
2. 在不改固件的前提下，把"拿对 IP"补齐：
   - 配网时确认 IP 稳定后再落库；
   - 批量结束、电脑连回教室 WiFi 后自动校正一轮（按 MAC 匹配）；
   - 工具栏提供手动「校正 IP」按钮；
   - 设备卡片/详情提供一键复制 IP/MAC；
   - 连接成功后顺带记录 MAC、固件版本与在线状态，不必再点「验证连接」。

## 2. 根因分析（固件侧）

固件源码（`小车代码/AKA-00`）：

| 位置 | 行为 |
|------|------|
| `cpp/capp/src/routes/wifi.cpp` `/api/wifi/connect` | 轮询 `wpa_cli status`，见 `wpa_state=COMPLETED`（**只代表关联成功**）后最多等 6s 取 `iface_ip("wlan1")`；拿不到就兜底 `system("udhcpc ...")`；最后 `iface_keep_latest_ip("wlan1")` 把 IP 收敛成一个 |
| `cpp/csrc/src/system_utils.cpp` `iface_ip()` | 优先级 `dynamic` > 最后一个 > 第一个；**会把残留的旧 static/secondary 地址当结果返回** |
| `iface_keep_latest_ip()` | 保留 `ip addr` 输出里的**最后一个**地址，其余 `ip addr del <ip>/24`（**网段硬编码 /24**） |
| `iface_dynamic_ip()` / `detect_local_ip()` | 只认带 `dynamic` 标志的 DHCP 地址；只有一个疑似过期 static 时**返回空**（"宁可多等也不要错的 IP"） |
| `cpp/capp/src/routes/wifi.cpp` `/api/wifi/ip`、`/api/wifi/status` | 仍用 `iface_ip()`，**没有**换成 `detect_local_ip()` —— 半截修复 |

由此产生 4 条可直接解释"IP 会变"的路径：

1. **关联 ≠ 拿到地址**。`COMPLETED` 后 DHCP 可能还在跑；这 6 秒里 `iface_ip` 若看到上一次连接留下的
   static/secondary 地址（典型：出厂或手工配过 `172.16.x.y/24`），就会把这个**旧地址**当成本次结果返回。
2. **两个 DHCP 客户端打架**。板上 `dhcpcd` 常驻管 `wlan1`；connect 在 6 秒内没看到地址时会再起
   `udhcpc` 抢先拿一个。两个地址并存一段时间（板上实测 dhcpcd 的 .64 + udhcpc 的 .2），随后
   `iface_keep_latest_ip` 按输出顺序保留一个 —— 保留的未必是 dhcpcd 后续续租的那个。
3. **教室里 DHCP 池拥挤/冲突检测**。dhcpcd 拿到租约后还会做 ARP 冲突检测，或路由器在重新关联时
   换租约；接口响应已经发出去之后，真实地址才落定 → 客户端记录的是过期值。
4. **查询接口也会返回过期地址**。`/api/wifi/ip`、`/api/wifi/status` 用 `iface_ip`（不是
   `detect_local_ip`），所以"配网完成后每 3 秒轮询 /api/wifi/ip 校准"同样会拿到旧值。

**结论**：`/api/wifi/connect` 与 `/api/wifi/ip` 的返回值只能当"线索"，不能当"事实"。
客户端拿到后必须再确认一次；批量结束进入教室局域网后，再用**能证明身份的信号**（MAC）复核。

## 3. 可用的事实通道

| 通道 | 说明 |
|------|------|
| 小车热点里的 `GET http://192.168.4.1/api/system/info` | 返回 `{"ip": detect_local_ip(), "mac": wlan0 MAC}`。`detect_local_ip` 对"只有一个旧 static"返回空，所以**非空即为可用的 DHCP 地址**；轮询两次一致即可确认 |
| 教室局域网内 `GET http://<ip>/api/system/info` | 同上；`mac` 是 **wlan0（AP 网卡）** MAC，可用来确认"这个 IP 确实是这台车" |
| 局域网 TCP:80 并发探测 | 找出同网段存活主机，再逐个取 `/api/system/info` 比对 MAC |

### 3.1 MAC 口径（重要）

AIC8800 的 `wlan0`（AP）与 `wlan1`（STA）MAC **相差 1**（实测：`/api/system/info` 返回
`38:7a:cc:9b:0a:de`，ARP 里是 `38:7a:cc:9b:0a:df`；另一台 `…:26:0c` vs `…:26:0d`）。

- 工具里 `mac` 字段 = `/api/system/info` 的 wlan0 MAC（配网时通过热点取，稳定）。
- `lan_mac` = ARP 反查到的 wlan1 MAC（教室网络里，尽力而为）。
- **校正必须以 wlan0 MAC 比对**（对每台候选主机请求 `/api/system/info`），不能拿 ARP MAC 去比。

## 4. 设计

### 4.1 配网时：确认 IP（`car_api.wait_stable_ip`）

在 `_process_device` 里，`send_wifi_config` 返回后（小车仍连着小车热点时）调用：

- 轮询 `http://192.168.4.1/api/system/info`，间隔 1s，最长 `IP_CONFIRM_TIMEOUT`（默认 12s）；
- 忽略空值、`192.168.4.1`、`169.254.*`；
- **连续 `IP_CONFIRM_STABLE_COUNT`（2）次读到同一个 IP** 才返回该 IP；超时返回空串。

批处理逻辑：确认成功 → 用确认值覆盖接口返回值，并在日志写明"接口当时返回 X，已稳定为 Y"；
确认失败 → 保留接口返回值，`ip_fix_note` 记"未确认"。

### 4.2 连接后自动取 MAC / 版本 / 在线状态

同一时刻（仍在小车热点里，接口最稳），`_process_device` 里补：

| 信息 | 来源 | 落库 |
|------|------|------|
| MAC | `car_api.get_system_mac()`（已有） | `device["mac"]` |
| 固件版本 | `car_api.get_ota_version()`（已有，`/api/ota/version`） | `data_manager.update_car_version()` |
| 在线状态 | 能经热点完成上述探测即说明车机 HTTP 在线 | `data_manager.update_reachability(True, note="配网时经小车热点确认", checked_at=now)` |

批末校正会再按局域网实际可达性刷新一次 `reachable`（见 4.3），所以最终状态以局域网复核为准。

### 4.3 批末自动校正 + 手动「校正 IP」（`ip_fix_service.fix_devices`）

触发点：

- `batch_service.run_batch` 在 `connect_to_wifi(target)` + `_resolve_lan_macs()` 之后自动跑一轮（静默、尽力而为）；
- 工具栏「校正 IP」按钮手动跑（复用验证连接的线程/停止/进度结构）。

四阶段（每台车）：

1. **前置筛选**：`status=success`、未忽略、`lan_ip` 有效、`mac` 非空。缺 MAC 的跳过并记录"缺少设备 MAC"。
2. **直探**：`GET http://<记录的 lan_ip>/api/system/info`，MAC 匹配 → `已确认`（顺带把 `reachable` 置在线）。
3. **扫描**：对记录 IP 所在 `/24` 做并发 TCP:80 探测（默认 48 并发、0.6s 超时），对存活主机取
   `/api/system/info`，按 wlan0 MAC 匹配 → `已校正 <旧>→<新>`（更新 `lan_ip`，重新 ARP 反查 `lan_mac`）。
4. **未找到**：不动 `lan_ip`，记"扫描未找到（可能离线）"，不把 `reachable` 置 False（交给验证连接判定）。

等待：电脑刚连回教室 WiFi 时 DHCP/DNS 还没就绪，扫描前先等 `IP_FIX_SETTLE_SECONDS`（默认 4s，可取消）。

回调约定（与 `verify_service` 一致）：`on_device_done(device)`、`on_log(msg)`、`on_progress(cur,total)`、
`on_complete(confirmed, corrected, not_found, skipped)`、`cancel_check()`。

### 4.4 复制 IP / MAC

- 设备卡片：状态栏旁一个复制按钮（只在 `lan_ip` 有效时可用），复制内网 IP。
- 详情弹窗：`复制 IP`、`复制 MAC` 两个按钮（MAC 复制 wlan0 MAC）。
- 实现：`page.run_task(page.clipboard.set, text)`（Flet 0.86 `Clipboard.set` 是协程，
  `run_task` 内部走 `run_coroutine_threadsafe`，任意线程可调）；完成后 SnackBar 提示"已复制"。
- 冒烟/无 session 环境下 `run_task` 会失败，捕获异常并只记日志，不影响其他功能。

### 4.5 数据模型

`device_record.json` 每条记录新增：

| 字段 | 类型 | 默认 | 含义 |
|------|------|------|------|
| `ip_fix_at` | str | `""` | 最近一次 IP 校正时间 |
| `ip_fix_note` | str | `""` | 校正结果：`已确认` / `已校正 172.16.203.12→172.16.203.34` / `未确认` / `扫描未找到（可能离线）` / `缺少设备 MAC` |

`data_manager.update_ip_fix(device, note, at="")` 写这两个字段；CSV 导出列追加两列。
老记录缺字段一律 `.get(key, "")`，保存时自然补齐。

### 4.6 新增常量（`config.py`）

| 常量 | 默认 | 用途 |
|------|------|------|
| `IP_CONFIRM_TIMEOUT` | 12 | 配网后等 IP 稳定的上限（秒） |
| `IP_CONFIRM_INTERVAL` | 1.0 | 轮询 `/api/system/info` 的间隔（秒） |
| `IP_CONFIRM_STABLE_COUNT` | 2 | 连续几次一致才算稳定 |
| `IP_FIX_SETTLE_SECONDS` | 4 | 电脑连回教室 WiFi 后、扫描前的等待（秒） |
| `IP_FIX_SCAN_WORKERS` | 48 | `/24` 扫描并发数 |
| `IP_FIX_TCP_TIMEOUT` | 0.6 | 单主机 TCP:80 探测超时（秒） |
| `IP_FIX_INFO_TIMEOUT` | 2 | 取 `/api/system/info` 的超时（秒） |

## 5. 影响面

| 文件 | 动作 |
|------|------|
| `config.py` | 新增 7 个常量 |
| `car_api.py` | 新增 `wait_stable_ip()` |
| `ip_fix_service.py` | 新建（归一/前缀/探测/扫描/`fix_devices`） |
| `batch_service.py` | `_process_device` 确认 IP + 版本 + 在线；`run_batch` 批末自动校正 |
| `data_manager.py` | 两个字段 + `update_ip_fix` + CSV 列 |
| `gui_flet.py` | 卡片复制按钮、详情复制/校正行、「校正 IP」按钮、帮助文案 |
| `tests/test_ip_fix.py` | 新建 |

不改固件；后续固件侧可把 `/api/wifi/ip|status` 改用 `detect_local_ip()`、去掉 connect 的 udhcpc 兜底
（需 riscv64 工具链，不在本工具范围内）。

## 6. 验收

1. 单测：MAC 归一、前缀解析、`fix_devices` 四阶段（确认/校正/未找到/跳过）、`wait_stable_ip` 过滤。
2. 假车端到端：mock `/api/system/info` 先返回旧 IP 再返回新 IP → 记录最终为新 IP。
3. GUI 冒烟：无窗口构造页面，卡片有复制按钮，工具栏有「校正 IP」，详情弹窗可打开。
4. 真机（车可用时）：批量配网一次，日志出现"IP 已稳定为 …"；批末出现"IP 校正完成: 确认 N…"；
   卡片复制按钮把 IP 写进剪贴板。
