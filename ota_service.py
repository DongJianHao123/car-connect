"""批量 OTA 编排：PC 升级源服务、引导脚本、单台状态机、批处理调度。"""
import os
import queue
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import config
import car_api
import data_manager
import batch_service
import ota_package


def _fmt_mb(num_bytes):
    return f"{num_bytes / 1048576:.1f}MB"


_BOOT_FAIL_MARKERS = ("download failed", "size mismatch", "sha256 mismatch")


def boot_log_failure(text):
    """车侧 boot 日志里最后一条下载/校验失败行；没有则返回空串。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        if any(marker in line for marker in _BOOT_FAIL_MARKERS):
            return line
    return ""


def select_ota_targets(devices):
    """批量 OTA 范围：记录里有有效内网 IP 且未被忽略的设备。"""
    result = []
    for device in devices or []:
        if device.get("ignored"):
            continue
        ip = (device.get("lan_ip") or "").strip()
        if batch_service.is_valid_lan_ip(ip):
            result.append(device)
    return result


def device_for_client(devices, client_ip):
    """按内网 IP 精确匹配正在拉包的设备；陌生客户端返回 None。"""
    if not client_ip:
        return None
    for device in devices or []:
        if (device.get("lan_ip") or "").strip() == client_ip:
            return device
    return None


def build_bootstrap_script(pc_ip, port, url_path, package_size, sha256):
    """
    生成推给车的引导脚本（约 1KB）。所有值由本机生成，不含用户自由输入。

    - 不 exec 安装器：等它返回后由 trap 清锁，init.sh 才会重启 capp
    - 任何失败路径都清锁，并把原因写 static/__ota_boot.log
    """
    return (
        "#!/bin/sh\n"
        "set -u\n"
        'DIR="${AKA_HOME:-/root/AKA-00}"\n'
        'OTA="$DIR/.ota"\n'
        'LOCK="$OTA/aka-ota-lock"\n'
        'TMP="$OTA/ota-dl.tmp"\n'
        'BOOT_LOG="$DIR/static/__ota_boot.log"\n'
        'UPD_LOG="$OTA/ota-update.log"\n'
        "trap 'rm -f \"$LOCK\"' EXIT\n"
        'echo "start $(date)" > "$BOOT_LOG" 2>/dev/null\n'
        'rm -f "$TMP"\n'
        f'curl -fsS --connect-timeout 10 -o "$TMP" "http://{pc_ip}:{int(port)}{url_path}"'
        ' >> "$BOOT_LOG" 2>&1 \\\n'
        '  || { echo "download failed rc=$?" >> "$BOOT_LOG"; exit 1; }\n'
        f'[ "$(wc -c < "$TMP")" = "{int(package_size)}" ]'
        ' || { echo "size mismatch" >> "$BOOT_LOG"; exit 1; }\n'
        f'[ "$(sha256sum "$TMP" | cut -d\' \' -f1)" = "{sha256}" ]'
        ' || { echo "sha256 mismatch" >> "$BOOT_LOG"; exit 1; }\n'
        'chmod 755 "$TMP"\n'
        # --update 的输出留在板上（原来被 install.sh 丢到 /dev/null，失败时无从排查）
        '"$TMP" --update > "$UPD_LOG" 2>&1 && echo "install ok" >> "$BOOT_LOG"\n'
        'rc=$?\n'
        # 兜底：--update 失败时 stop_service 已经把 init.sh（守护）和 aka-capp 都杀了，
        # 没人会把 capp 拉回来 —— 现场表现是「升级后半死：服务全无、只剩热点，必须断电」。
        # 这里若发现 capp 没在跑就重新拉起守护脚本。（成功时 --update 会 exec init.sh，
        # 这一行会一直阻塞到 init.sh 退出，所以兜底只在失败路径才真正执行。）
        'if ! ps w 2>/dev/null | grep -q "[a]ka-capp"; then\n'
        '  echo "update rc=$rc capp 未运行，重新拉起服务" >> "$BOOT_LOG"\n'
        '  ( "$DIR/init.sh" >/dev/null 2>&1 & )\n'
        'fi\n'
        'rm -f "$TMP"\n'
        'exit $rc\n'
    )


def _upgrade_device(device, target_version, force, server_ip, server_port, url_path,
                    package_size, sha256, log, on_phase=None, cancel_check=None,
                    wait_timeout=None, poll_interval=None, version_confirm_delay=None,
                    poll_log_interval=None):
    """
    单台车状态机：preflight → skip? → push → reboot_wait → success/failed。

    Returns:
        (status, note, version)
        status ∈ success / failed / skipped_latest / skipped_newer / interrupted
    """
    wait_timeout = config.OTA_WAIT_TIMEOUT if wait_timeout is None else wait_timeout
    poll_interval = config.OTA_POLL_INTERVAL if poll_interval is None else poll_interval
    if version_confirm_delay is None:
        version_confirm_delay = config.OTA_VERSION_CONFIRM_DELAY
    if poll_log_interval is None:
        poll_log_interval = config.OTA_POLL_LOG_INTERVAL
    ip = (device.get("lan_ip") or "").strip()
    name = device.get("ap_name", ip)

    def phase(value):
        if on_phase:
            on_phase(device, value)

    def cancelled():
        return bool(cancel_check and cancel_check())

    # 1. 预检版本
    phase("preflight")
    info = car_api.get_ota_version(ip)
    if not info:
        if car_api.get_system_info(ip, timeout=config.OTA_PREFLIGHT_TIMEOUT):
            log(f"  预检失败: {name} 固件不支持 OTA 接口")
            return "failed", "固件不支持 OTA 接口", ""
        log(f"  预检失败: {name} 无法连接（未开机或不在同一网络）")
        return "failed", "无法连接（未开机或不在同一网络）", ""
    car_ver = ota_package.normalize_version(info.get("version") or "")
    if car_ver:
        data_manager.update_car_version(device, car_ver)
    if car_ver and target_version and not force:
        cmp = ota_package.compare_versions(car_ver, target_version)
        if cmp == 0:
            return "skipped_latest", f"已是目标版本 {target_version}", target_version
        if cmp == 1:
            return "skipped_newer", f"当前版本 {car_ver} 高于目标 {target_version}", car_ver
    log(f"  预检: {name} 当前版本 {car_ver or '未知'} → 目标 {target_version}")

    if cancelled():
        return "interrupted", "已中断", ""

    # 2. 推送引导脚本（连接失败自动重试 1 次）
    phase("push")
    script = build_bootstrap_script(
        server_ip, server_port, url_path, package_size, sha256).encode("utf-8")
    push_start = time.time()
    ok, err = car_api.post_ota_bootstrap(ip, script)
    if not ok:
        log(f"  推送失败，2 秒后重试: {err}")
        time.sleep(2)
        ok, err = car_api.post_ota_bootstrap(ip, script)
    if not ok:
        return "failed", f"推送失败: {err}", ""
    log(f"  引导脚本已下发（{time.time() - push_start:.1f}s），等待车重启并回连...")

    # 3. 等待重启（先下线、再以目标版本上线）
    phase("reboot_wait")

    def boot_tail():
        boot = car_api.get_ota_boot_log(ip)
        lines = [ln.strip() for ln in (boot or "").splitlines() if ln.strip()]
        return f"（车侧日志: {lines[-1][:80]}）" if lines else ""

    log(f"  等待重启: {name}（最多 {wait_timeout:g}s，每 {poll_interval:g}s 查询）")
    deadline = time.time() + wait_timeout
    wait_start = time.time()
    seen_offline = False
    attempts = 0
    last_state = None
    last_log_at = 0.0

    def poll_log(state, detail=""):
        """状态变化立即打；状态不变时按 poll_log_interval 打心跳。"""
        nonlocal last_state, last_log_at
        now = time.time() - wait_start
        if state != last_state or now - last_log_at >= poll_log_interval:
            extra = f"，{detail}" if detail else ""
            log(f"  {name} 轮询 {now:.0f}s：{state}{extra}")
            last_state, last_log_at = state, now

    while time.time() < deadline:
        if cancelled():
            return "interrupted", "已中断", ""
        attempts += 1
        info = car_api.get_ota_version(ip)
        if not info:
            if not seen_offline:
                seen_offline = True
                log(f"  {name} 已下线（开始重启/安装）")
            poll_log("离线", f"已查询 {attempts} 次")
            time.sleep(poll_interval)
            continue
        ver_raw = (info.get("version") or "").strip()
        if (not seen_offline
                and time.time() - push_start >= config.OTA_BOOT_CHECK_AFTER):
            failure = boot_log_failure(car_api.get_ota_boot_log(ip))
            if failure:
                log(f"  {name} 车侧下载/校验失败：{failure}")
                return "failed", (
                    f"车侧下载/校验失败：{failure}；请确认 Windows 防火墙已放行 "
                    f"TCP {config.OTA_PORT}，且电脑与小车在同一网络"), ""
        if ota_package.compare_versions(ver_raw, target_version) == 0:
            elapsed = time.time() - wait_start
            log(f"  {name} 已上报目标版本 {target_version}（{elapsed:.0f}s），"
                f"{version_confirm_delay:g}s 后复核")
            phase("confirm")
            time.sleep(version_confirm_delay)
            again = (car_api.get_ota_version(ip).get("version") or "").strip()
            if ota_package.compare_versions(again, target_version) == 0:
                data_manager.update_car_version(device, target_version)
                return "success", f"已升级到 {target_version}", target_version
        elif seen_offline:
            ver = ota_package.normalize_version(ver_raw) or ver_raw or "未知"
            log(f"  {name} 重启后版本仍为 {ver}")
            return "failed", f"重启后版本仍为 {ver}{boot_tail()}", ""
        else:
            poll_log(f"在线，版本 {ver_raw or '未知'}（尚未重启）",
                     f"已查询 {attempts} 次")
        time.sleep(poll_interval)

    tail = boot_tail()
    if seen_offline:
        return "failed", f"超时：可能卡在下载/安装，或 IP 已变化{tail}", ""
    return "failed", f"超时：车未重启，可能下载/安装未开始{tail}", ""


class PackageServer:
    """只响应 GET /t/<token>/pkg 的临时 HTTP 服务（每次升级随机令牌）。"""

    def __init__(self, package_path, token=None, port=None, bind_ip="0.0.0.0",
                 on_event=None):
        self.package_path = package_path
        self.token = token or secrets.token_hex(8)
        self.port = config.OTA_PORT if port is None else port
        self.bind_ip = bind_ip
        self.served_count = 0
        self.served_bytes = 0
        # 传输进度回调（在 HTTP 工作线程里触发）：on_event(kind, info)
        # kind ∈ start / progress / done / abort
        self.on_event = on_event
        self._server = None
        self._thread = None

    def _emit(self, kind, **info):
        cb = self.on_event
        if cb is None:
            return
        try:
            cb(kind, info)
        except Exception:
            pass

    @property
    def path(self):
        """车侧拉包路径（引导脚本里的 URL 后半段）。"""
        return f"/t/{self.token}/pkg"

    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if urlsplit(self.path).path != outer.path:
                    self.send_error(404)
                    return
                try:
                    f = open(outer.package_path, "rb")
                except OSError:
                    self.send_error(404)
                    return
                with f:
                    size = os.fstat(f.fileno()).st_size
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    # 计数放在发头之后、写体之前：客户端一读到完整响应即可断言，无竞态
                    outer.served_count += 1
                    outer.served_bytes += size
                    client = self.client_address[0]
                    started = time.time()
                    sent = 0
                    event_step = max(1, int(config.OTA_TRANSFER_EVENT_STEP))
                    next_event = event_step
                    outer._emit("start", client=client, size=size)
                    try:
                        while True:
                            chunk = f.read(64 * 1024)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            sent += len(chunk)
                            if sent < size and size:
                                pct = int(sent * 100 / size)
                                if pct >= next_event:
                                    outer._emit("progress", client=client, size=size,
                                                sent=sent, pct=pct)
                                    while next_event <= pct:
                                        next_event += event_step
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        outer._emit("abort", client=client, size=size, sent=sent,
                                    elapsed=time.time() - started)
                        return
                    outer._emit("done", client=client, size=size, sent=sent,
                                elapsed=time.time() - started)

            def log_message(self, fmt, *args):
                pass

        self._server = ThreadingHTTPServer((self.bind_ip, self.port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None


def run_batch_ota(devices, package_path, target_version, force=False, local_ip=None,
                  max_workers=None, on_device_start=None, on_device_done=None,
                  on_phase=None, on_transfer=None, on_log=None, on_progress=None,
                  on_complete=None, cancel_check=None, wait_timeout=None,
                  poll_interval=None, version_confirm_delay=None):
    """
    批量 OTA 编排：启动 PC 源服务，按并发数逐台升级。

    所有回调都在本函数（编排线程）中串行触发；工作线程只往 queue 里放事件。

    Args:
        devices: list[dict] 设备列表（原地写 ota_* 字段）
        package_path: 升级包路径（本机文件）
        target_version: 目标版本（空则直接放弃）
        on_device_start(device) / on_device_done(device)
        on_phase(device, phase)  phase ∈ preflight / push / reboot_wait /
                                 download / install / confirm / download_failed
        on_transfer(device, pct, sent, size)  车拉包进度（0-100）
        on_log(message) / on_progress(completed, total)
        on_complete(success, failed, skipped_latest, skipped_newer, interrupted)
        cancel_check(): True 表示用户中断
    """
    def log(msg):
        data_manager.write_log(msg)
        if on_log:
            on_log(msg)

    def finish(success=0, failed=0, latest=0, newer=0, interrupted=0):
        if on_complete:
            on_complete(success, failed, latest, newer, interrupted)

    targets = select_ota_targets(devices)
    if not targets:
        log("没有可升级的设备（需要有内网 IP 且未被忽略）")
        finish()
        return
    if not target_version:
        log("未指定目标版本，已取消批量 OTA")
        finish()
        return
    if not os.path.isfile(package_path):
        log(f"升级包不存在: {package_path}")
        finish()
        return

    try:
        package_size = os.path.getsize(package_path)
        sha256 = ota_package.sha256_file(package_path)
    except OSError as e:
        log(f"读取升级包失败: {e}")
        finish()
        return

    if local_ip is None:
        import wifi_manager
        local_ip = wifi_manager.get_interface_ip()
    if not local_ip:
        log("电脑未连接 WiFi，无法提供升级包")
        finish()
        return

    max_workers = config.OTA_MAX_WORKERS if max_workers is None else max_workers
    max_workers = max(1, min(10, int(max_workers)))
    if wait_timeout is None:
        wait_timeout = config.OTA_WAIT_TIMEOUT
    if poll_interval is None:
        poll_interval = config.OTA_POLL_INTERVAL
    if version_confirm_delay is None:
        version_confirm_delay = config.OTA_VERSION_CONFIRM_DELAY

    log(f"开始批量 OTA：目标版本 {target_version}，共 {len(targets)} 台，"
        f"并发 {max_workers}，包 {_fmt_mb(package_size)}"
        + ("（强制重装）" if force else ""))

    events = queue.Queue()

    log_steps = {}  # client -> 下一个要打印日志的百分比档位

    def handle_pkg_event(kind, info):
        """车从 PC 拉包的过程（PackageServer 线程发来，这里在编排线程串行处理）。"""
        client = info.get("client") or "?"
        size = info.get("size") or 0
        device = device_for_client(targets, client)
        if kind == "start":
            log(f"  {client} 开始下载升级包（{_fmt_mb(size)}）")
            log_steps[client] = max(1, int(config.OTA_TRANSFER_LOG_STEP))
            if device:
                if on_phase:
                    on_phase(device, "download")
                if on_transfer:
                    on_transfer(device, 0, 0, size)
        elif kind == "progress":
            sent = info.get("sent") or 0
            pct = info.get("pct", 0)
            if device and on_transfer:
                on_transfer(device, pct, sent, size)
            step = log_steps.get(client, max(1, int(config.OTA_TRANSFER_LOG_STEP)))
            if pct >= step:
                log(f"  {client} 下载 {pct}%"
                    f"（{_fmt_mb(sent)}/{_fmt_mb(size)}）")
                while step <= pct:
                    step += max(1, int(config.OTA_TRANSFER_LOG_STEP))
                log_steps[client] = step
        elif kind == "done":
            elapsed = info.get("elapsed") or 0
            speed = size / elapsed / 1048576 if elapsed > 0 else 0
            log(f"  {client} 下载完成 {_fmt_mb(size)}，用时 {elapsed:.1f}s"
                f"（{speed:.1f}MB/s）")
            if device:
                if on_transfer:
                    on_transfer(device, 100, size, size)
                if on_phase:
                    on_phase(device, "install")
        elif kind == "abort":
            sent = info.get("sent") or 0
            pct = int(sent * 100 / size) if size else 0
            log(f"  {client} 下载中断：已发 {_fmt_mb(sent)}（{pct}%），"
                f"用时 {(info.get('elapsed') or 0):.1f}s")
            if device and on_phase:
                on_phase(device, "download_failed")

    server = PackageServer(
        package_path, on_event=lambda kind, info: events.put(("pkg", kind, info)))
    server.start()
    log(f"升级包源已启动: http://{local_ip}:{server.port}{server.path}"
        "（首次使用请放行防火墙）")

    total = len(targets)
    counts = {"success": 0, "failed": 0, "skipped_latest": 0,
              "skipped_newer": 0, "interrupted": 0}
    cursor = {"next": 0}
    cursor_lock = threading.Lock()

    def take_device():
        with cursor_lock:
            idx = cursor["next"]
            if idx >= total:
                return None
            cursor["next"] = idx + 1
            return targets[idx]

    def worker_loop():
        while True:
            device = take_device()
            if device is None:
                return
            events.put(("start", device))
            if cancel_check and cancel_check():
                events.put(("done", device, "interrupted", "已中断", ""))
                continue
            try:
                status, note, version = _upgrade_device(
                    device, target_version, force, local_ip, server.port, server.path,
                    package_size, sha256,
                    lambda msg: events.put(("log", msg)),
                    lambda dev, value: events.put(("phase", dev, value)),
                    cancel_check,
                    wait_timeout=wait_timeout, poll_interval=poll_interval,
                    version_confirm_delay=version_confirm_delay,
                )
            except Exception as e:
                status, note, version = "failed", f"内部错误: {e}", ""
            events.put(("done", device, status, note, version))

    workers = [threading.Thread(target=worker_loop, daemon=True)
               for _ in range(min(max_workers, total))]
    start_time = time.time()
    try:
        for t in workers:
            t.start()
        remaining = total
        completed = 0
        while remaining:
            try:
                event = events.get(timeout=0.5)
            except queue.Empty:
                if all(not t.is_alive() for t in workers) and events.empty():
                    break
                continue
            kind = event[0]
            if kind == "log":
                log(event[1])
                continue
            if kind == "pkg":
                handle_pkg_event(event[1], event[2])
                continue
            if kind == "phase":
                if on_phase:
                    on_phase(event[1], event[2])
                continue
            if kind == "start":
                device = event[1]
                log(f"开始升级: {device['ap_name']}（{device.get('lan_ip') or 'IP 未知'}）")
                if on_device_start:
                    on_device_start(device)
                continue
            _, device, status, note, version = event
            remaining -= 1
            completed += 1
            counts[status] = counts.get(status, 0) + 1
            data_manager.update_ota_result(device, status, version=version, note=note)
            label = {"success": "✓ 升级成功", "failed": "✗ 升级失败",
                     "skipped_latest": "- 已是最新", "skipped_newer": "- 版本更高，跳过",
                     "interrupted": "… 已中断"}.get(status, status)
            log(f"  {label} [{device['ap_name']}] {note}")
            if on_device_done:
                on_device_done(device)
            if on_progress:
                on_progress(completed, total)
    finally:
        for t in workers:
            t.join(timeout=1)
        server.stop()
        log("升级包源服务已关闭")

    # 收尾：把还在队列里的传输事件打完（最后一条 done 可能晚于最后一台设备的 done）
    while True:
        try:
            event = events.get_nowait()
        except queue.Empty:
            break
        if event[0] == "pkg":
            handle_pkg_event(event[1], event[2])
        elif event[0] == "log":
            log(event[1])

    elapsed = time.time() - start_time
    summary = (f"批量 OTA 完成: 成功 {counts['success']} 台, "
               f"已最新 {counts['skipped_latest']} 台, "
               f"版本更高跳过 {counts['skipped_newer']} 台, "
               f"失败 {counts['failed']} 台, 中断 {counts['interrupted']} 台, "
               f"总耗时 {elapsed:.1f}s")
    log(summary)
    finish(counts["success"], counts["failed"], counts["skipped_latest"],
           counts["skipped_newer"], counts["interrupted"])
