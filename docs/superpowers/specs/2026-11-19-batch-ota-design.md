# car-connect：批量 OTA —— 设计文档

日期：2026-11-19
范围：`教学工具/car-connect-小车批量联网工具`（纯 Windows 工具，**不改固件**）
状态：已与用户确认（PC 当升级源 / 方案 A 引导脚本 / 默认跳过同版本 + 强制开关 /
范围 = 有 IP 且未忽略 / 并发可配置 1-5 默认 1）

## 1. 背景与目标

教室几十台小车需要统一升级固件。现状是逐台打开车机网页手动上传或依赖云端 OTA，费时且
受教室外网条件影响。目标：

1. 老师在 PC 上选一个升级包（本地文件，或填 URL 由 PC 先下载一次），点一次按钮即可
   批量推送到所有在线小车
2. 已是目标版本的车默认跳过；可勾选「强制重装」
3. 每台车的升级结果（成功 / 失败 / 已最新 / 中断）写入设备记录并汇总展示
4. 全程只读小车的 OTA 接口；不依赖云端、不要求教室有外网

## 2. 固件事实与约束（已对照源码/实测包确认）

| 事实 | 出处 |
|------|------|
| `POST /api/ota/update`（multipart，第一个 part 即文件）把上传内容存到 `$AKA_HOME/.ota/upload_<id>.tmp`，再交给 `write_restart_script`：`mv` 成 `.ota/aka-ota-update`（0755），起安装脚本 `touch .ota/aka-ota-lock; sleep 3; killall capp; kill -9; exec aka-ota-update --update` | `capp/src/routes/ota.cpp:114-158, 389-451` |
| 请求体上限 `kMaxRequestBody = 32MB`；完整包约 52MB → **不能直接上传包**，只能上传约 1KB 的引导脚本 | `capp/include/capp/http_server.hpp:29` |
| `POST /api/ota/upgrade` 无参数，只按 `config.toml [ota] check_url` 取 `{data:{imageUrl,versionNumber,updatedAt}}` 再下载；无远程改 check_url 的接口 → 不作为本功能的通道 | `ota.cpp:88-111, 263-387` |
| 车侧下载器 `csrc::http_download` **支持明文 http://**（socket 实现，带进度回调），单任务超时 600s | `csrc/include/csrc/http_client.hpp`、`csrc/src/http_client.cpp:243+` |
| `GET /api/ota/version` → `{version, updated, package_version, service}`；`GET /api/ota/status` → 当前任务状态（内存 + `/root/aka-ota-status.json`） | `ota.cpp:166-224` |
| `.ota/aka-ota-lock` 存在期间 `init.sh` 不重启 capp；上传的引导脚本**必须在所有退出路径清锁**，否则车 HTTP 全灭 | 历史故障记录 |
| 升级包结构：sh 头 + gzip tar。头部含 `PAYLOAD_OFFSET=NNNNNNN`（**1-based**，gzip 从 `offset-1` 开始），payload 内 `./VERSION` 形如 `0.7.5@1794985457` | 实测 v0.7.5 包：offset 10572 → `./VERSION = 0.7.5@1794985457` |
| 安装约 9 秒后 capp 恢复；`/api/ota/version` 可回读新版本 | 历史实测 |

## 3. 已确认的决策

| 决策点 | 结论 |
|--------|------|
| 升级源 | PC 当源：可选本地包，或填 URL 由 PC 下载到 `packages/` 后再分发（只下载一次） |
| 传输通道 | 方案 A：PC 内置 HTTP 服务 + 小车拉包。**不改小车配置、只推 1KB 脚本** |
| 版本过滤 | 与目标版本相同默认跳过；勾选「强制重装」则重刷。车版本**高于**目标版本默认跳过（防误降级），强制才降级 |
| 范围 | 记录里有有效内网 IP 且未被忽略的设备（与配网/验证口径一致） |
| 并发 | 界面可配 1-5，默认 1（串行） |
| 进度粒度 | 每台显示阶段 + 耗时；总量 = 完成台数 / 总数（capp 在安装期退出，拿不到下载百分比） |
| 与配网/验证关系 | 共用 `is_running` 互斥、共用中断按钮与进度条 |

## 4. 模块与常量

新增：

| 文件 | 职责 |
|------|------|
| `ota_service.py` | 编排：候选筛选、包源 HTTP 服务、引导脚本生成、并发调度、阶段轮询、结果回写 |
| `ota_package.py` | 包元信息：`sha256_file`、`parse_package_version`（`PAYLOAD_OFFSET` → tar 流式找 `./VERSION`）、文件名兜底、URL 下载到 `packages/` |
| `tests/test_ota.py` | 单元测试 |

修改：

| 文件 | 改动 |
|------|------|
| `config.py` | `OTA_PORT=18080`、`OTA_POLL_INTERVAL=3`、`OTA_WAIT_TIMEOUT=900`、`OTA_UPLOAD_TIMEOUT=30`、`OTA_PREFLIGHT_TIMEOUT=3`、`OTA_VERSION_CONFIRM_DELAY=5`、`OTA_MAX_WORKERS=1`、`PACKAGES_DIR = BASE_DIR/packages` |
| `car_api.py` | `get_ota_version(robot_ip)`、`post_ota_bootstrap(robot_ip, script_bytes, filename)`（multipart）、`get_ota_boot_log(robot_ip)` |
| `data_manager.py` | 设备记录新增 4 字段；`update_ota_result(device, status, version="", note="", at="")`；CSV 加列 |
| `gui_flet.py` | 「批量 OTA」按钮、升级包弹窗、卡片 OTA 小标、详情行、结果弹窗 |
| `README.md` | 用法、防火墙、FAQ |

## 5. 升级包处理（`ota_package.py`）

- `sha256_file(path)` → 小写 hex
- `parse_package_version(path)` → `"0.7.5"`：
  1. 读前 12KB，正则 `PAYLOAD_OFFSET=(\d+)`
  2. `seek(offset - 1)` 后 `tarfile.open(fileobj, "r:gz")`，**流式遍历成员**找 `./VERSION`（不能随机 `extractfile(name)`，gzip 不支持回退 seek），取 `@` 之前部分
  3. 失败 → 用文件名正则 `v?(\d+\.\d+(?:\.\d+)?)` 兜底；仍失败 → `None`
- 选中包后立即计算一次 `sha256` 与目标版本并显示；开始升级时再校验一次（防文件被替换）
- URL 下载：`requests.get(stream=True)` 写入 `PACKAGES_DIR/<文件名>`（无文件名用时间戳），
  进度回调用于 GUI；完成后按上面的方法校验是合法包，非法则提示并删除
- 目标版本允许在界面手工修正（用于文件名不规范但确实要以此版本为比对基准的场景）

> 已知偏差：包内 `VERSION` 与云端继承机制无关；云端 `versionNumber` 不同步时以包内值为准，
> 回读校验用前缀比较（`car_ver.split("@")[0] == target`）。

版本比较规则（`compare_versions(a, b)` 纯函数）：两边都 strip `v` 前缀、取 `@` 前部分；
都能解析成 `(major, minor, patch)` 数字元组时按元组比较，否则退化为字符串相等判断
（只有"相等"能下结论，方向不明时**不跳过**、按正常升级处理）。

## 6. PC 源服务（`ota_service.PackageServer`）

- `ThreadingHTTPServer` 绑定 `0.0.0.0:OTA_PORT`，每次开始升级生成随机令牌（`secrets.token_hex(8)`）
- 只响应 `GET /t/<token>/pkg`：返回包文件（`Content-Length` 必填，供车侧进度与 `wc -c` 校验），
  其他任何路径/错误令牌/`..` → 404，不列目录
- 记录被拉取次数与字节数，结束升级 `shutdown()`；端口被占用 → 开始前弹窗报错
- 绑定失败（权限/端口占用）不启动升级

## 7. 引导脚本（模板由 PC 生成，值全部引号包裹）

```sh
#!/bin/sh
set -u
DIR="${AKA_HOME:-/root/AKA-00}"
OTA="$DIR/.ota"
LOCK="$OTA/aka-ota-lock"
TMP="$OTA/ota-dl.tmp"
BOOT_LOG="$DIR/static/__ota_boot.log"
trap 'rm -f "$LOCK"' EXIT
echo "start $(date)" > "$BOOT_LOG" 2>/dev/null
rm -f "$TMP"
curl -fsS --connect-timeout 10 -o "$TMP" "http://<PC_IP>:<PORT>/t/<TOKEN>/pkg" >> "$BOOT_LOG" 2>&1 \
  || { echo "download failed rc=$?" >> "$BOOT_LOG"; exit 1; }
[ "$(wc -c < "$TMP")" = "<SIZE>" ] || { echo "size mismatch" >> "$BOOT_LOG"; exit 1; }
[ "$(sha256sum "$TMP" | cut -d' ' -f1)" = "<SHA256>" ] || { echo "sha256 mismatch" >> "$BOOT_LOG"; exit 1; }
chmod 755 "$TMP"
"$TMP" --update && echo "install ok" >> "$BOOT_LOG"
rc=$?
rm -f "$TMP"
exit $rc
```

要点：

- **不 `exec`** 安装器：等它返回后由 `trap` 清锁，`init.sh` 才会重启 capp（`exec` 时 trap 不执行）
- 任何失败路径都清锁，并把原因写到 `static/__ota_boot.log`（车侧静态目录，PC 可用
  `GET http://<ip>/__ota_boot.log` 取回，**这是失败诊断的主要依据**）
- `<PC_IP>` 取 `wifi_manager.get_interface_ip()`；`<PORT>` 为整数常量；`<TOKEN>` 随机 hex；
  `<SIZE>`/`<SHA256>` 来自选中的包，均不来自用户自由输入

## 8. 单台状态机

```text
pending → preflight → (skip_latest | skip_newer) ─┐
                    └→ push → downloading/installing → reboot_wait → success | failed
                                             ↓ 中断
                                         interrupted
```

1. **preflight**：`GET /api/ota/version`（3s）。取 `version`（strip `v`、取 `@` 前）
   - 等于目标且未强制 → `skipped_latest`
   - 高于目标且未强制 → `skipped_newer`（原因写实际版本）
   - 不可解析 → 继续升级
2. **push**：`POST /api/ota/update`（multipart，脚本 <2KB，超时 30s）；连接失败自动重试 1 次
3. **reboot_wait**：每 `OTA_POLL_INTERVAL`(3s) 轮询 `GET /api/ota/version`
   - 连接失败 → 置「已下线」标志 = 下载/安装中（继续等）
   - 返回目标版本 → 再等 `OTA_VERSION_CONFIRM_DELAY`(5s) 复核一次 → 成功
   - **已下线后**重新可达但版本仍旧 → 失败：「重启后版本仍为 X」
     （安装脚本先 `sleep 3` 再杀进程，推送后一瞬间仍可能读到旧版本，所以
     没观察到过下线时不能判失败）
   - 从未下线且超过 `OTA_WAIT_TIMEOUT`(900s) → 失败：「超时：车未重启，可能下载/安装
     未开始」；已下线但超时 → 失败：「超时：可能卡在下载/安装，或 IP 已变化」。
     两种情况都尝试取回 `__ota_boot.log`，把最后一行作为原因附在 `ota_note`
4. 中断：轮询循环看到取消标志即退出，记 `interrupted`

## 9. 批处理（`ota_service.run_batch_ota`）

- 候选：`batch_service.is_valid_lan_ip(lan_ip)` 且 `not ignored`
- 工作线程数 = 界面并发数（1-5，clamp）；每台一个独立状态机线程
- 所有 GUI 回调经**单一 `queue.Queue` + 一个消费线程**回到主线程（沿用现有「回调只在
  编排线程执行」的规则，避免多线程直接操作控件）
- 汇总：`on_complete(success, failed, skipped_latest, skipped_newer, interrupted)`；
  日志总结「批量 OTA 完成: 成功 N 台, 已最新 M 台, 失败 K 台, 中断 I 台, 总耗时 …」
- 成功后写记录：`ota_status="success"`、`ota_version=目标版本`、`ota_at=完成时间`；
  失败/跳过/中断同理写各自的 `ota_status` 与中文 `ota_note`
- 「重试失败」：只对 `ota_status=="failed"` 的车用**当前已加载的包**重跑，不重新选包

## 10. 数据模型

`device_record.json` 每条新增：

| 字段 | 类型 | 默认 | 含义 |
|------|------|------|------|
| `ota_status` | str | `""` | `success` / `failed` / `skipped_latest` / `skipped_newer` / `interrupted` |
| `ota_version` | str | `""` | 目标/已达成版本 |
| `ota_note` | str | `""` | 中文说明或失败原因 |
| `ota_at` | str | `""` | 完成时间 `YYYY-MM-DD HH:MM:SS` |

兼容：老记录用 `.get` 默认值；CSV 字段追加 `ota_status,ota_version,ota_note,ota_at`。
重新扫描合并（`merge_scan_result`）保留这些字段。

## 11. 界面（`gui_flet.py`）

- 右栏按钮：一键批量连接 / 重试失败设备 / 验证连接 / **批量 OTA** / 中断操作
- 升级包弹窗：
  - 本地路径输入 + 「浏览…」（tkinter 对话框，沿用导出方案）
  - URL 输入 + 「下载到本地」（进度条 + 完成后自动填充本地路径）
  - 包信息卡：文件名、大小、目标版本（可改）、sha256 前 16
  - 并发数（1-5）、「强制重装」勾选
  - 提示「本机 <ip>:<port>；首次使用请允许 Windows 防火墙放行」
  - 开始按钮：未连教室 WiFi / 无候选车 / 包非法时禁用
- 运行中：进度条 = 完成/总数；状态栏「正在升级: xxx（第 3/12 台）」；日志分阶段输出
- 卡片：名称旁新增 OTA 小标（进行中橙、成功绿、失败红、已最新灰），hover 显示时间/原因；
  详情弹窗加「OTA 状态 / 目标版本 / OTA 时间 / OTA 说明」
- 结果弹窗：已最新 / 成功 / 失败 / 中断 计数 + 失败原因列表（≤6 条）+ 「重试失败」

## 12. 错误处理汇总

| 场景 | 行为 |
|------|------|
| 包不存在 / sha 变化 / 非合法包 | 开始前拦截，弹窗说明，不启服务 |
| 端口占用 / 绑定失败 | 弹窗「端口 18080 被占用，请修改或关闭占用程序」 |
| 未连教室 WiFi / 连着小车热点 | 与验证连接相同的预检提示 |
| 推送连接失败 | 重试 1 次；仍失败记「无法连接」 |
| 车下载失败/校验失败 | 引导脚本清锁 + 写 `__ota_boot.log`；车恢复可管理；PC 记失败并回读 boot log 原因 |
| 安装后版本未变 | 失败：「重启后版本仍为 X」 |
| 等待超时 | 失败：「超时…」，提示用「验证连接」复查 IP |
| 老固件无 OTA 接口（404） | 「固件不支持 OTA 接口」，不误判网络故障 |
| 中断 | 停止派发；等待中的车提前退出，记 `interrupted`，不计失败 |
| 已忽略的设备 | 不进入候选 |

## 13. 防火墙（环境型风险）

程序不静默修改防火墙。弹窗与 README 写明：首次使用需允许 `CarConnect.exe` 入站 TCP
`OTA_PORT`；未放行时第一台车会快速失败，提示「疑似防火墙拦截」，并给出管理员命令：

```text
netsh advfirewall firewall add rule name="CarConnect OTA" dir=in action=allow protocol=TCP localport=18080
```

## 14. 测试

**单元（`tests/test_ota.py`，先失败后实现）**

1. `parse_package_version`：现场拼「头部 + tgz（含 `./VERSION`）」假包 → 0.7.5；文件名兜底；非法 → None
2. `sha256_file`
3. 版本比较：相同 / 更旧 / 更高 / 不可解析
4. `select_ota_targets`：排除空 IP、`192.168.4.1`、「获取中...」、已忽略
5. 引导脚本生成：URL 含令牌、SIZE、SHA256 都在；含 `trap 'rm -f "$LOCK"' EXIT`；不 exec
6. `PackageServer`：令牌路径字节与 sha 一致；错误令牌/`..` → 404
7. URL 下载器：本地假源 → 落盘、文件名、进度 100%
8. `run_batch_ota` 编排（monkeypatch 车接口）：成功 / 版本未变 / 超时 / 已最新 / 强制 / 中断

**假车端到端（`aka-tmp/batch_ota_e2e.py`）**

假车提供 `/api/ota/version`、`/api/ota/update`（接收 multipart）：收到脚本后模拟「停机 2 秒 →
新版本上线」。断言成功/已最新/失败计数、记录字段、PC 服务已关闭。

**GUI 冒烟**：按钮互斥与禁用、包信息卡、四种 OTA 小标、详情行、结果弹窗。

**真机（需用户同意，单独进行）**：选 1 台有 IP 的车完整升级（约 1 分钟不可用），确认版本号
变化、实验/配置保留。

## 15. 文档与打包

- README：批量 OTA 用法、包来源两种方式、并发说明、防火墙 FAQ、失败诊断（boot log）
- 全部测试通过后重打 `dist/CarConnect_new.exe` → 关闭运行中的工具 → 改名覆盖

## 16. 不做的事（YAGNI）

- 不改固件、不新增接口、不改 `check_url`（方案 B 已否决）
- 不做云端 OTA 触发（方案 C）
- 不做分块上传/断点续传
- 不做包签名以外的额外完整性机制（sha256 已由车侧校验）
- 不做定时/自动升级
