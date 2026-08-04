"""
GUI 界面模块 — tkinter 左右分栏布局
4个区域: 参数配置 | 操作按钮 | 设备表格 | 实时日志
"""
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import datetime
import config
import wifi_manager
import data_manager
import batch_service


class CarConnectApp:
    """主应用类，管理所有 GUI 组件和交互逻辑"""

    def __init__(self, root):
        self.root = root
        self.root.title(config.WINDOW_TITLE)
        self.root.geometry(f"{config.WINDOW_WIDTH}x{config.WINDOW_HEIGHT}")
        self.root.minsize(config.WINDOW_MIN_WIDTH, config.WINDOW_MIN_HEIGHT)

        # 数据状态
        self.devices = []          # 设备列表
        self.is_running = False    # 是否正在执行操作
        self.is_cancelled = False  # 是否请求中断

        # 构建界面
        self._build_left_panel()
        self._build_right_panel()
        self._build_status_bar()

        # 刷新表格
        self._refresh_table()

        # 窗口关闭处理
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ==================== 左栏 ====================

    def _build_left_panel(self):
        """构建左侧区域（参数配置 + 设备表格）"""
        left_frame = ttk.Frame(self.root, padding=(10, 10, 5, 10))
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # --- 区域1: 局域网参数配置 ---
        config_frame = ttk.LabelFrame(left_frame, text="局域网参数配置", padding=10)
        config_frame.pack(fill=tk.X, pady=(0, 10))

        # WiFi名称（下拉选择 + 扫描按钮）
        ttk.Label(config_frame, text="目标 WiFi 名称：").grid(row=0, column=0, sticky=tk.W, pady=4)
        self.ssid_var = tk.StringVar()
        self.ssid_combo = ttk.Combobox(config_frame, textvariable=self.ssid_var, width=28)
        self.ssid_combo.grid(row=0, column=1, sticky=tk.EW, pady=4, padx=(5, 0))
        self.ssid_scan_btn = ttk.Button(
            config_frame, text="扫描", width=6,
            command=self._on_scan_target_wifi
        )
        self.ssid_scan_btn.grid(row=0, column=2, padx=(5, 0))

        # WiFi密码
        ttk.Label(config_frame, text="WiFi 密码：").grid(row=1, column=0, sticky=tk.W, pady=4)
        self.password_var = tk.StringVar()
        self.password_entry = ttk.Entry(config_frame, textvariable=self.password_var, width=30, show="*")
        self.password_entry.grid(row=1, column=1, sticky=tk.EW, pady=4, padx=(5, 0))

        # 显示密码复选框
        self.show_pwd_var = tk.BooleanVar()
        ttk.Checkbutton(
            config_frame, text="显示", variable=self.show_pwd_var,
            command=self._toggle_password_visibility
        ).grid(row=1, column=2, padx=5)

        config_frame.columnconfigure(1, weight=1)

        # --- 区域2: 设备列表 ---
        table_frame = ttk.LabelFrame(left_frame, text="设备列表", padding=5)
        table_frame.pack(fill=tk.BOTH, expand=True)

        # 进度条
        self.progress_var = tk.IntVar()
        self.progress_bar = ttk.Progressbar(
            table_frame, variable=self.progress_var, mode="determinate"
        )
        self.progress_bar.pack(fill=tk.X, pady=(0, 5))

        # 表格 + 滚动条
        tree_container = ttk.Frame(table_frame)
        tree_container.pack(fill=tk.BOTH, expand=True)

        columns = ("ap_name", "status", "lan_ip")
        self.tree = ttk.Treeview(tree_container, columns=columns, show="headings", height=10)

        self.tree.heading("ap_name", text="热点名称")
        self.tree.heading("status", text="配网状态")
        self.tree.heading("lan_ip", text="内网IP")

        self.tree.column("ap_name", width=config.TABLE_COL_AP_NAME, minwidth=150)
        self.tree.column("status", width=config.TABLE_COL_STATUS, minwidth=60, anchor=tk.CENTER)
        self.tree.column("lan_ip", width=config.TABLE_COL_LAN_IP, minwidth=100, anchor=tk.CENTER)

        # 滚动条
        tree_scroll = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # 高亮标签
        self.tree.tag_configure("active", background=config.HIGHLIGHT_COLOR)
        self.tree.tag_configure("success", foreground="green")
        self.tree.tag_configure("failed", foreground="red")

        # 双击查看详情
        self.tree.bind("<Double-1>", self._on_row_double_click)
        # 鼠标悬浮提示
        self.tree.bind("<Motion>", self._on_row_hover)
        self.tooltip_window = None

    # ==================== 右栏 ====================

    def _build_right_panel(self):
        """构建右侧区域（操作按钮 + 实时日志）"""
        right_frame = ttk.Frame(self.root, padding=(5, 10, 10, 10))
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=False)
        right_frame.config(width=350)

        # --- 区域3: 操作按钮 ---
        btn_frame = ttk.LabelFrame(right_frame, text="操作控制", padding=10)
        btn_frame.pack(fill=tk.X, pady=(0, 10))

        # 按钮样式
        self._setup_button_styles()

        self.scan_btn = ttk.Button(
            btn_frame, text="扫描小车热点", command=self._on_scan,
            style="Primary.TButton"
        )
        self.scan_btn.pack(fill=tk.X, pady=2)

        self.load_btn = ttk.Button(
            btn_frame, text="加载本地历史设备", command=self._on_load_history
        )
        self.load_btn.pack(fill=tk.X, pady=2)

        ttk.Separator(btn_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        self.batch_btn = ttk.Button(
            btn_frame, text="▶ 一键批量连接", command=self._on_batch_connect,
            style="Accent.TButton"
        )
        self.batch_btn.pack(fill=tk.X, pady=2)

        self.retry_btn = ttk.Button(
            btn_frame, text="⟳ 重试失败设备", command=self._on_retry_failed,
            style="Warn.TButton"
        )
        self.retry_btn.pack(fill=tk.X, pady=2)

        ttk.Separator(btn_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        self.export_btn = ttk.Button(
            btn_frame, text="导出设备清单", command=self._on_export
        )
        self.export_btn.pack(fill=tk.X, pady=2)

        ttk.Separator(btn_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        self.stop_btn = ttk.Button(
            btn_frame, text="■ 中断操作", command=self._on_stop,
            style="Danger.TButton"
        )
        self.stop_btn.pack(fill=tk.X, pady=2)
        self.stop_btn.configure(state=tk.DISABLED)

        self.clear_btn = ttk.Button(
            btn_frame, text="清空本地历史", command=self._on_clear_history,
            style="Danger.TButton"
        )
        self.clear_btn.pack(fill=tk.X, pady=2)

        # --- 区域4: 实时日志 ---
        log_frame = ttk.LabelFrame(right_frame, text="实时日志", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = tk.Text(
            log_frame, wrap=tk.WORD, state=tk.DISABLED,
            font=("Consolas", 9), bg="#1e1e1e", fg="#d4d4d4",
            relief=tk.FLAT, borderwidth=0
        )
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    # ==================== 底部状态栏 ====================

    def _build_status_bar(self):
        """底部状态栏"""
        status_frame = ttk.Frame(self.root, relief=tk.SUNKEN, padding=(10, 3))
        status_frame.pack(side=tk.BOTTOM, fill=tk.X)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(status_frame, textvariable=self.status_var).pack(side=tk.LEFT)

        self.device_count_var = tk.StringVar(value="设备: 0")
        ttk.Label(status_frame, textvariable=self.device_count_var).pack(side=tk.RIGHT, padx=(15, 0))

        self.fail_count_var = tk.StringVar(value="失败: 0")
        ttk.Label(status_frame, textvariable=self.fail_count_var).pack(side=tk.RIGHT, padx=(15, 0))

        self.success_count_var = tk.StringVar(value="成功: 0")
        ttk.Label(status_frame, textvariable=self.success_count_var).pack(side=tk.RIGHT, padx=(15, 0))

    def _setup_button_styles(self):
        """配置自定义按钮样式"""
        style = ttk.Style()
        style.configure("Primary.TButton", font=("", 9))
        style.configure("Accent.TButton", font=("", 10, "bold"))
        style.configure("Warn.TButton", font=("", 9))
        style.configure("Danger.TButton", font=("", 9))

    # ==================== 表格刷新 ====================

    def _refresh_table(self, highlight_device=None):
        """刷新表格数据和状态栏"""
        # 清空表格
        for item in self.tree.get_children():
            self.tree.delete(item)

        # 填充数据
        for device in self.devices:
            status = device.get("status", "pending")
            status_display = {
                "pending": "未处理",
                "success": "配网成功",
                "failed": "配网失败",
            }.get(status, status)

            tags = []
            if status == "success":
                tags.append("success")
            elif status == "failed":
                tags.append("failed")

            item_id = self.tree.insert(
                "", tk.END,
                values=(device["ap_name"], status_display, device.get("lan_ip", "")),
                tags=tuple(tags),
            )

            # 高亮当前处理设备
            if highlight_device and device["ap_name"] == highlight_device["ap_name"]:
                self.tree.item(item_id, tags=tuple(tags) + ("active",))

        # 更新状态栏
        total = len(self.devices)
        success = sum(1 for d in self.devices if d.get("status") == "success")
        failed = sum(1 for d in self.devices if d.get("status") == "failed")

        self.device_count_var.set(f"设备: {total}")
        self.success_count_var.set(f"成功: {success}")
        self.fail_count_var.set(f"失败: {failed}")

    def _find_device_by_ap_name(self, ap_name):
        """根据热点名称查找设备在列表中的索引"""
        for i, d in enumerate(self.devices):
            if d["ap_name"] == ap_name:
                return i, d
        return -1, None

    # ==================== 日志 ====================

    def _log(self, message):
        """添加日志到界面和文件"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}\n"

        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, line)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    # ==================== 按钮状态管理 ====================

    def _set_buttons_state(self, enabled):
        """统一管理按钮启用/禁用"""
        state = tk.NORMAL if enabled else tk.DISABLED
        self.scan_btn.configure(state=state)
        self.load_btn.configure(state=state)
        self.batch_btn.configure(state=state)
        self.retry_btn.configure(state=state)
        self.export_btn.configure(state=state)
        self.clear_btn.configure(state=state)
        self.ssid_combo.configure(state=state)
        self.password_entry.configure(state=state)
        self.ssid_scan_btn.configure(state=state)

    # ==================== 事件处理 ====================

    def _toggle_password_visibility(self):
        """切换密码显示/隐藏"""
        if self.show_pwd_var.get():
            self.password_entry.configure(show="")
        else:
            self.password_entry.configure(show="*")

    def _on_row_double_click(self, event):
        """双击表格行查看详情"""
        selection = self.tree.selection()
        if not selection:
            return
        item = selection[0]
        values = self.tree.item(item, "values")
        ap_name = values[0]
        _, device = self._find_device_by_ap_name(ap_name)
        if device:
            detail = (
                f"热点名称: {device['ap_name']}\n"
                f"配网状态: {device.get('status', '')}\n"
                f"内网IP: {device.get('lan_ip', '未获取')}\n"
                f"失败次数: {device.get('fail_count', 0)}\n"
                f"最近日志: {device.get('last_log', '')}"
            )
            messagebox.showinfo("设备详情", detail)

    def _on_row_hover(self, event):
        """鼠标悬浮显示 tooltip（失败次数和日志）"""
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            self._hide_tooltip()
            return

        values = self.tree.item(row_id, "values")
        ap_name = values[0]
        _, device = self._find_device_by_ap_name(ap_name)
        if device:
            tooltip_text = f"失败次数: {device.get('fail_count', 0)} | {device.get('last_log', '')}"
            self._show_tooltip(event.x_root + 15, event.y_root + 10, tooltip_text)
        else:
            self._hide_tooltip()

    def _show_tooltip(self, x, y, text):
        """显示浮动提示"""
        self._hide_tooltip()
        self.tooltip_window = tw = tk.Toplevel(self.root)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            tw, text=text, justify=tk.LEFT,
            background="#ffffe0", relief=tk.SOLID, borderwidth=1,
            font=("", 8), wraplength=400,
        )
        label.pack()

    def _hide_tooltip(self):
        """隐藏浮动提示"""
        if self.tooltip_window:
            self.tooltip_window.destroy()
            self.tooltip_window = None

    def _on_scan(self):
        """扫描小车热点"""
        self._set_buttons_state(False)
        self.status_var.set("正在扫描 WiFi...")
        self._log("开始扫描周边 WiFi 热点...")

        def scan_worker():
            try:
                ap_list = wifi_manager.scan_networks()
                self.root.after(0, lambda: self._on_scan_result(ap_list))
            except Exception as e:
                err_msg = str(e)
                self.root.after(0, lambda: self._on_scan_error(err_msg))

        threading.Thread(target=scan_worker, daemon=True).start()

    def _on_scan_result(self, ap_list):
        """扫描完成回调"""
        self._log(f"扫描完成，发现 {len(ap_list)} 台小车设备")

        if not ap_list:
            messagebox.showinfo("扫描结果", f"未扫描到小车设备热点\n匹配前缀: {config.AP_PREFIX}")
            self._set_buttons_state(True)
            self.status_var.set("就绪")
            return

        # 每次扫描替换整个设备列表
        self.devices = [data_manager.create_default_device(ap_name) for ap_name in ap_list]

        self._refresh_table()
        self._set_buttons_state(True)
        self.status_var.set("就绪")
        self._log(f"已更新设备列表，共 {len(self.devices)} 台设备")

    def _on_scan_error(self, error_msg):
        """扫描失败回调"""
        self._log(f"扫描失败: {error_msg}")
        messagebox.showerror("扫描失败", f"WiFi 扫描出错:\n{error_msg}")
        self._set_buttons_state(True)
        self.status_var.set("扫描失败")

    def _on_scan_target_wifi(self):
        """扫描本机周边 WiFi，填充到目标 WiFi 下拉列表"""
        self.ssid_scan_btn.configure(state=tk.DISABLED)
        self._log("扫描本机周边 WiFi...")

        def worker():
            try:
                networks = wifi_manager.scan_all_networks()
                self.root.after(0, lambda: self._on_target_wifi_result(networks))
            except Exception as e:
                self.root.after(0, lambda: self._on_scan_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_target_wifi_result(self, networks):
        """目标 WiFi 扫描完成，填充下拉列表"""
        if networks:
            self.ssid_combo["values"] = networks
            self._log(f"扫描到 {len(networks)} 个 WiFi 网络")
        else:
            self._log("未扫描到 WiFi 网络")
        self.ssid_scan_btn.configure(state=tk.NORMAL)

    def _on_load_history(self):
        """加载本地历史设备"""
        loaded = data_manager.load_devices()
        if loaded:
            self.devices = loaded
            self._log(f"已加载 {len(self.devices)} 条历史设备记录")
        else:
            self._log("无历史设备记录")
        self._refresh_table()

    def _on_batch_connect(self):
        """一键批量连接"""
        # 校验参数
        target_ssid = self.ssid_var.get().strip()
        if not target_ssid:
            messagebox.showwarning("参数校验", "请输入目标 WiFi 名称")
            return

        target_password = self.password_var.get()

        # 筛选待处理设备
        pending = [d for d in self.devices if d.get("status") != "success"]
        if not pending:
            messagebox.showinfo("提示", "没有需要配网的设备（所有设备均已配网成功）")
            return

        self._start_batch(pending, target_ssid, target_password)

    def _on_retry_failed(self):
        """重试失败设备"""
        # 校验参数
        target_ssid = self.ssid_var.get().strip()
        if not target_ssid:
            messagebox.showwarning("参数校验", "请输入目标 WiFi 名称")
            return

        target_password = self.password_var.get()

        failed = [d for d in self.devices if d.get("status") == "failed"]
        if not failed:
            messagebox.showinfo("提示", "没有配网失败的设备")
            return

        self._start_batch(failed, target_ssid, target_password)

    def _start_batch(self, devices_to_process, target_ssid, target_password):
        """启动批量配网线程"""
        self._set_buttons_state(False)
        self.stop_btn.configure(state=tk.NORMAL)
        self.is_running = True
        self.is_cancelled = False
        self.status_var.set("正在批量配网...")
        self.progress_var.set(0)
        self.progress_bar.configure(maximum=len(devices_to_process))

        self._log(f"开始批量配网，目标 WiFi: {target_ssid}，设备数: {len(devices_to_process)}")

        def batch_worker():
            batch_service.run_batch(
                self.devices,
                target_ssid,
                target_password,
                on_device_start=lambda d: self.root.after(0, lambda: self._on_device_start(d)),
                on_device_done=lambda d: self.root.after(0, lambda: self._on_device_done(d)),
                on_log=lambda msg: self.root.after(0, lambda m=msg: self._log(m)),
                on_progress=lambda cur, total: self.root.after(0, lambda: self._on_progress(cur, total)),
                on_complete=lambda s, f: self.root.after(0, lambda: self._on_batch_complete(s, f)),
                cancel_check=lambda: self.is_cancelled,
            )

        threading.Thread(target=batch_worker, daemon=True).start()

    def _on_device_start(self, device):
        """开始处理某台设备 — 高亮行"""
        self.status_var.set(f"正在处理: {device['ap_name']}")
        self._refresh_table(highlight_device=device)

    def _on_device_done(self, device):
        """处理完一台设备 — 刷新表格并保存"""
        data_manager.save_devices(self.devices)

    def _on_progress(self, current, total):
        """更新进度条"""
        self.progress_var.set(current)

    def _on_stop(self):
        """中断当前操作"""
        self.is_cancelled = True
        self.stop_btn.configure(state=tk.DISABLED)
        self.status_var.set("正在中断...")
        self._log("用户请求中断操作...")

    def _on_batch_complete(self, success_count, fail_count):
        """批量配网完成"""
        self._set_buttons_state(True)
        self.stop_btn.configure(state=tk.DISABLED)
        self.is_running = False
        self.is_cancelled = False
        self.progress_var.set(0)
        self._refresh_table()
        self.status_var.set("就绪")
        data_manager.save_devices(self.devices)

        msg = f"批量配网完成\n成功: {success_count} 台\n失败: {fail_count} 台"
        messagebox.showinfo("操作完成", msg)

    def _on_export(self):
        """导出设备清单到 CSV"""
        if not self.devices:
            messagebox.showinfo("提示", "无设备数据可导出")
            return

        default_name = f"device_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        filepath = filedialog.asksaveasfilename(
            title="导出设备清单",
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv")],
            initialfile=default_name,
        )
        if filepath:
            try:
                data_manager.export_csv(self.devices, filepath)
                self._log(f"已导出设备清单: {filepath}")
                messagebox.showinfo("导出成功", f"设备清单已导出到:\n{filepath}")
            except Exception as e:
                self._log(f"导出失败: {e}")
                messagebox.showerror("导出失败", f"导出 CSV 出错:\n{e}")

    def _on_clear_history(self):
        """清空本地历史记录"""
        if not self.devices:
            return
        confirm = messagebox.askyesno("确认清空", f"确定要清空全部设备记录吗？\n当前共 {len(self.devices)} 条记录")
        if confirm:
            data_manager.clear_records()
            self.devices = []
            self._refresh_table()
            self._log("已清空本地历史记录")

    def _on_close(self):
        """窗口关闭时保存数据"""
        if self.devices:
            data_manager.save_devices(self.devices)
        self._log("程序退出")
        self.root.destroy()
