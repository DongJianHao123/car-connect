# car-connect：忽略设备 + IP/MAC 记录 + 已在线跳过 —— 设计文档

日期：2026-11-19
范围：`教学工具/car-connect-小车批量联网工具`（纯 Windows 工具，不改固件）
状态：已与用户确认（方案 A、卡片右侧切换按钮、已在线计为成功）

## 1. 背景与目标

老师在教室批量配网时有三类需求：

1. 有些车不参与今天的配网（备用/已坏/不在这间教室），需要在小车列表里手动忽略。
2. 配网完成后要能对账：每台车的新内网 IP 和设备 MAC。
3. 有些车本来就已经连着目标 WiFi，不必再下发一次配置（连接过程会让小车 WiFi 闪断），只取 IP/MAC 即可。

## 2. 已确认的决策

| 决策点 | 结论 |
|--------|------|
| MAC 口径 | 两个都记：`mac` = AP 网卡（wlan0，`/api/system/info` 现取）；`lan_mac` = 教室网络里的 wlan1 MAC（批末 ARP 反查，尽力而为） |
| 忽略交互 | 设备卡片右侧「忽略/恢复」小按钮；点卡片仍是看详情；运行中禁用 |
| 已在线跳过 | 跳过扫描与下发；结果**计为成功**，chip 标「已在线」，汇总写「成功 N 台（其中已在线 M 台）」 |
| 忽略持久化 | 写入 `device_record.json`，重新扫描后保留 |

## 3. 数据模型

`device_record.json` 每条记录新增：

| 字段 | 类型 | 默认 | 含义 |
|------|------|------|------|
| `ignored` | bool | `false` | 手动忽略，不参与批量与重试 |
| `mac` | str | `""` | 小车 AP 网卡（wlan0）MAC |
| `lan_mac` | str | `""` | 目标网络（wlan1）MAC，ARP 反查，可能为空 |
| `was_online` | bool | `false` | 配网前已在目标 WiFi（跳过配网） |

兼容：老记录缺字段，读取一律 `.get(key, 默认值)`；保存时自然补齐。
CSV 导出列扩展为：`ap_name,status,lan_ip,mac,lan_mac,ignored,fail_count,last_log`。

`data_manager.create_default_device` 增加四个字段；
`update_device_status` 增加可选关键字参数 `mac`、`lan_mac`、`was_online`（传空/None 不覆盖已有值）。

## 4. 接口层

新增常量（`config.py`）：

- `ROBOT_STATUS_ENDPOINT = "/api/wifi/status"`
- `ROBOT_SYSTEM_INFO_ENDPOINT = "/api/system/info"`

新增函数（`car_api.py`）：

- `get_wifi_status(robot_ip=None)` → `dict`：`{"ssid": str, "ip": str}`；SSID 走 `decode_ssid`（幂等）；请求失败/非 JSON 返回 `{}`，不抛异常。
- `get_system_mac(robot_ip=None)` → `str`：读 `data["mac"]`；失败返回 `""`。

固件依据（现网已部署版本即有，控制台设置页/自检页在用）：

```text
GET /api/wifi/status  → {"ssid": "...", "ip": "172.16.x.x"}   # 未连接时 ip = 192.168.4.1
GET /api/system/info  → {"ip": "...", "mac": "14:0a:02:xx:xx:xx"}  # mac 为 wlan0
```

## 5. 单台流程（`batch_service._process_device`）

在第 3 步（探测 HTTP）与第 4 步（扫描）之间插入预检：

```text
1  断开本机 WiFi
2  连小车 AP（SSID 复核 + 失败重试，不变）
3  探测小车 HTTP（不变）
4  预检：
      mac = car_api.get_system_mac()          # 拿到即写 device["mac"]，失败留空继续
      status = car_api.get_wifi_status()
      if status.ssid == target_ssid and ip 有效(status.ip):
          日志「已在目标 WiFi，跳过配网」
          return {"ip": status.ip, "was_online": True}
5  扫描 / 目标可见性校验 / 下发配置 / 轮询 IP（全部不变）
6  return {"ip": lan_ip, "was_online": False}
```

`ip 有效` 的定义：非空、非 `192.168.4.1`、非 `获取中...`。
只连上目标但 DHCP 没成（IP 仍是 `192.168.4.1`）→ **不算在线**，继续正常配网。

预检接口失败时（超时/404/非 JSON）：日志「在线状态检查不可用，按正常配网处理」/
「MAC 读取失败（固件可能较旧）」，继续正常流程，不中断、不计失败。

## 6. 批处理（`batch_service.run_batch`）

- 处理范围：`status != "success"` 且 `not ignored`；有忽略项时日志「忽略 Z 台」
- `_process_device` 返回值改为 dict：`{"ip", "was_online"}`；`run_batch` 据此：
  - `update_device_status(..., status="success", lan_ip=ip, mac=..., was_online=was_online)`
  - 汇总日志：「批量配网完成: 成功 N 台（已在线 M 台）, 失败 F 台, 总耗时 …s」
- 自动重试、单台 `PER_DEVICE_TIMEOUT=120s` 总时限：**不变**；跳过不消耗重试次数
- 全部结束后：
  1. 本机连回目标 WiFi（不变）
  2. **ARP 补全**（新增，尽力而为）：对本次运行中 `success`、`lan_ip` 有效（非 `192.168.4.1`）
     且 `lan_mac` 为空的车逐台 `ping -n 1 -w 500 <ip>`（触发 ARP）→ `arp -a <ip>` → 解析 MAC →
     写 `lan_mac` → 保存
     - ping/arp 一律走 `wifi_manager._run_cmd`（GBK 解码 + `CREATE_NO_WINDOW`，不闪黑框）
     - 每台最多约 2 秒；拿不到只记日志「未取到内网 MAC（网络可能隔离）」，**不改变成功计数**
     - 本机连回目标 WiFi 失败时跳过整轮 ARP，仅日志提示
- `on_complete(success, fail)` 签名不变；GUI 从设备列表自行统计已在线台数

ARP 解析（`wifi_manager._parse_arp_mac`，纯函数）：

- 匹配 `([0-9a-fA-F]{2}[-:]){5}[0-9a-fA-F]{2}`，统一转小写、冒号分隔
- 中文输出样例：`  172.16.203.242        14-0a-02-d9-3d-bc     动态`
- 无记录 → `""`

## 7. 界面（`gui_flet.py`）

**设备卡片**
- 右侧新增小按钮「忽略」↔「恢复」（`on_click` 切换 `device["ignored"]` 并保存 + 刷新）；配网运行中禁用
- 已忽略：卡底灰、chip 灰色「已忽略」、副标题「不参与配网」
- 已在线：chip 绿色「已在线」（`was_online` 且 `success`）
- 成功卡片副标题：`IP` + `MAC`（两行小字，MAC 为空不显示）

**详情弹窗**：增加「设备 MAC」「内网 MAC」「忽略状态」三行。

**状态栏**：`设备: N 成功: X 失败: Y 忽略: Z`。

**批量/重试范围**
- 「一键批量连接」：`not ignored and status != success`
- 「重试失败设备」：`status == failed and not ignored`

**重新扫描合并**（修复现状：每次扫描都重建记录）
- 新增纯函数 `merge_scan_result(existing, ap_list)`（放 `data_manager.py`）：
  已存在的 `ap_name` 保留 `status/lan_ip/fail_count/mac/lan_mac/ignored/was_online/last_log`，
  只对新热点 `create_default_device`；顺序按本次扫描结果

**完成弹窗**
- 汇总行：「成功 N 台（其中已在线 M 台）、失败 F 台」
- 失败卡片列表：忽略的车不出现

## 8. 错误处理汇总

| 场景 | 行为 |
|------|------|
| status/system/info 不可用（老固件/超时） | 记日志后走正常配网；`mac` 留空 |
| 已连目标但 IP=192.168.4.1 | 按未在线处理，正常配网 |
| 中文 SSID | `decode_ssid` 幂等解码后比较 |
| ARP 无记录 / 网络隔离 | `lan_mac` 留空，日志提示，不影响成功 |
| 忽略状态在批量运行中 | 运行开始快照，按钮禁用 |
| 老 JSON 缺字段 | `.get` 默认值，不迁移不报错 |

## 9. 测试

**单元测试（`tests/test_car_connect.py`，纯函数）**

1. 在线判定：目标匹配 + 有效 IP → True；`192.168.4.1` / `获取中...` / 空 → False
2. `_parse_arp_mac`：中文/英文样例、无记录、格式归一化
3. `merge_scan_result`：已有记录保留 ignored/status/mac；新热点默认记录；顺序
4. 过滤逻辑：ignored 不进批量范围

**假小车端到端（`C:\Users\Dell\aka-tmp\fake_car_e2e.py` 扩展）**

- 新增「已在线」设备：`/api/wifi/status` 返回目标 SSID + `172.16.203.242`，断言 **未调用** `/api/wifi/connect`
- `/api/system/info` 返回 MAC，断言写入 `device["mac"]`
- ignored 设备：断言未被处理（无步骤日志、状态不变）
- 汇总日志「已在线 1 台」断言

**真机**

- 遵守用户要求：不主动切换 WiFi。下次实际批量时验证三条路径
  （正常配网 / 已在线跳过 / 忽略不处理），重点看本轮新增日志与 IP/MAC 记录
- 可在取得用户同意后单独跑一台做验收

## 10. 文档与打包

- `README.md`：新增「忽略设备」「IP/MAC 记录」「已在线跳过」说明；常见问题补 ARP 拿不到 MAC
- 源码测试全过后重新打包 `dist/CarConnect.exe`；注意先关闭运行中的工具再替换
  （替换流程同上次：构建为临时名 → 关程序 → 改名覆盖）

## 11. 不做的事（YAGNI）

- 不改固件、不新增 wlan1 MAC 的 HTTP 接口
- 不做"批量忽略"/全选勾选
- 不做忽略原因备注
- 不改现有超时/重试常量与配网协议
