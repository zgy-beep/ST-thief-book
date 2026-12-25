# -*- coding: utf-8 -*-
"""右键菜单、设置面板与各类小对话框。"""

import base64
import ctypes
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import re
import secrets
import select
import socket
import struct
import sys
import time
import tkinter as tk
from html import unescape
from tkinter import font as tkfont
from urllib.parse import urlparse
from ..themes import BOSS_GROUPS, BOSS_STYLES, DEFAULT_BOSS_STYLE
from ..features import FEATURES, get_feature


class MenuMixin:

    def _cmd(self, func, *args, **kwargs):
        def _handler():
            if getattr(self, 'context_menu', None):
                try:
                    self.context_menu.unpost()
                except Exception:
                    pass
            func(*args, **kwargs)
        return _handler

    def _build_style_menu(self, parent, with_cycle=True):
        """主题 = 伪装风格：按「开发 / 办公 / 影音 / 系统」分组列出 16 套皮肤。"""
        menu = tk.Menu(
            parent,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )
        cur_style_id = self._boss_style_id()
        for group_id, group_label in BOSS_GROUPS:
            members = [(sid, cfg) for sid, cfg in BOSS_STYLES.items() if cfg.get('group') == group_id]
            if not members:
                continue
            group_menu = tk.Menu(
                menu,
                tearoff=0,
                bg="#1e1e1e",
                fg="#cccccc",
                activebackground="#094771",
                activeforeground="#ffffff",
                font=self.font_main,
                bd=1,
                relief=tk.SOLID
            )
            for style_id, style_cfg in members:
                mark = "✓ " if style_id == cur_style_id else "   "
                group_menu.add_command(
                    label=f"{mark}{style_cfg['label']}",
                    command=self._cmd(lambda s=style_id: self.set_boss_style(s))
                )
            in_group = any(sid == cur_style_id for sid, _ in members)
            menu.add_cascade(
                label=f"{'✓ ' if in_group else '   '}{group_label} ({len(members)})",
                menu=group_menu
            )
        if with_cycle:
            menu.add_separator()
            menu.add_command(label="下一个主题", accelerator="Alt+T",
                             command=self._cmd(self.cycle_theme))
        return menu

    def _popup_menu(self, menu, event=None):
        try:
            x = event.x_root if event else self.root.winfo_pointerx()
            y = event.y_root if event else self.root.winfo_pointery()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _on_right_info_click(self, event=None):
        """阅读态点进度徽章 → 楼层跳转；伪装态点右翼 → 当前 feature 的自定义菜单。"""
        if self.is_boss_key:
            feature = get_feature(self._boss_style().get('live'), self)
            if feature:
                menu = feature.menu()
                if menu:
                    self._popup_menu(menu, event)
            return 'break'
        self.open_floor_jump_dialog()

    def _setup_context_menu(self):
        self.context_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )

        is_min = self.config.get('minimalMode', False)
        is_single = self.config.get('layoutMode', 'double') == 'single'
        is_privacy = self.config.get('privacyMode', False)
        show_user = self.config.get('showUserMessages', False)

        # 1. 核心模式切换 (简洁勾选标记，杜绝花俏图标)
        mark_min = "✓ " if is_min else "   "
        self.context_menu.add_command(
            label=f"{mark_min}极简模式",
            accelerator="已开启" if is_min else "",
            command=self._cmd(self.toggle_minimal_mode)
        )

        mark_privacy = "✓ " if is_privacy else "   "
        self.context_menu.add_command(
            label=f"{mark_privacy}隐私模式 (悬停显示)",
            accelerator="已开启" if is_privacy else "",
            command=self._cmd(self.toggle_privacy_mode)
        )

        mark_layout = "   " if is_single else "✓ "
        self.context_menu.add_command(
            label=f"{mark_layout}双行布局 (含回复框)",
            accelerator="单行" if is_single else "双行",
            command=self._cmd(self.toggle_layout_mode)
        )

        self.context_menu.add_separator()

        # 2. 阅读与生成控制 (文字清爽简明，快捷键右对齐)
        add_status = getattr(self, '_add_reply_status_menu', None)
        if callable(add_status):
            add_status(self.context_menu)
        self.context_menu.add_command(label="上一句", accelerator="←", command=self._cmd(self.action_prev))
        self.context_menu.add_command(label="下一句", accelerator="→", command=self._cmd(self.action_next))
        label = "重试生成" if self._can_retry_generation else "重新生成"
        self.context_menu.add_command(label=label, accelerator="Alt+S", command=self._cmd(self.action_swipe))
        if self.is_generating:
            self.context_menu.add_command(label="中止生成", accelerator="Alt+X", command=self._cmd(self.action_stop))
        if self.reply_choices and not self.is_boss_key:
            self.context_menu.add_command(label="查看回复选项", command=self._cmd(self.open_reply_choices))

        self.context_menu.add_separator()

        # 3. 楼层导航
        self.context_menu.add_command(label="上一楼", accelerator="PageUp", command=self._cmd(self.action_floor_prev))
        self.context_menu.add_command(label="下一楼", accelerator="PageDown", command=self._cmd(self.action_floor_next))
        self.context_menu.add_command(
            label="跳转楼层...",
            accelerator=f"#{self.floor}",
            command=self._cmd(self.open_floor_jump_dialog)
        )
        self.context_menu.add_command(
            label="回到最新楼层",
            accelerator=f"#{self.floor}→最新" if self.floor >= 0 else "",
            command=self._cmd(self.action_follow_latest)
        )

        self.context_menu.add_separator()

        # 4. 显示与外观设置
        mark_paged = "✓ " if self.config.get('pagedReading', True) else "   "
        self.context_menu.add_command(
            label=f"{mark_paged}整段分屏阅读",
            command=self._cmd(self.toggle_paged_reading)
        )

        # 窗口长度调整子菜单
        width_menu = tk.Menu(
            self.context_menu,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )
        width_menu.add_command(label="自适应文本长度", accelerator="Ctrl+↑", command=self._cmd(self.auto_fit_text_length))
        width_menu.add_command(label="增加宽度 (+100px)", accelerator="Ctrl+→", command=self._cmd(lambda: self.change_window_width(100)))
        width_menu.add_command(label="减小宽度 (-100px)", accelerator="Ctrl+←", command=self._cmd(lambda: self.change_window_width(-100)))
        width_menu.add_separator()
        width_presets = [
            ("480px (紧凑)", 480),
            ("680px (标准)", 680),
            ("860px (舒适)", 860),
            ("1080px (宽屏)", 1080),
            ("1360px (超宽)", 1360)
        ]
        for name, val in width_presets:
            mark = "✓ " if abs(self.width - val) <= 15 else "   "
            width_menu.add_command(label=f"{mark}{name}", command=self._cmd(lambda v=val: self.set_window_width(v)))
        width_menu.add_separator()
        width_menu.add_command(label="自定义长度...", command=self._cmd(self.open_custom_width_dialog))
        self.context_menu.add_cascade(label=f"窗口长度 ({self.width}px)", menu=width_menu)

        # 窗口透明度子菜单
        opacity_menu = tk.Menu(
            self.context_menu,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )
        cur_pct = int(round(self.alpha * 100))
        presets = [
            ("100% (不透明)", 1.0, "Alt+9"),
            ("90%", 0.9, ""),
            ("80%", 0.8, "Alt+8"),
            ("70%", 0.7, "Alt+7"),
            ("50% (半透明)", 0.5, "Alt+5"),
            ("30%", 0.3, "Alt+3"),
            ("15% (极淡)", 0.15, "Alt+1")
        ]
        for name, val, sc in presets:
            mark = "✓ " if abs(cur_pct - int(round(val * 100))) <= 3 else "   "
            opacity_menu.add_command(
                label=f"{mark}{name}",
                accelerator=sc,
                command=self._cmd(lambda v=val: self.set_opacity(v))
            )
        opacity_menu.add_separator()
        opacity_menu.add_command(label="自定义透明度...", command=self._cmd(self.open_custom_opacity_dialog))
        self.context_menu.add_cascade(label=f"窗口透明度 ({cur_pct}%)", menu=opacity_menu)

        mark_user = "✓ " if show_user else "   "
        self.context_menu.add_command(
            label=f"{mark_user}显示用户消息",
            command=self._cmd(self.toggle_show_user_messages)
        )

        self.context_menu.add_cascade(
            label=f"主题 · {BOSS_STYLES[self._boss_style_id()]['label']}",
            menu=self._build_style_menu(self.context_menu)
        )

        if not is_min:
            char_mode = self.config.get('charNameMode', 'compact')
            char_desc = "精简" if char_mode == 'compact' else ("隐藏" if char_mode == 'hidden' else "完整")
            self.context_menu.add_command(
                label="角色名模式",
                accelerator=char_desc,
                command=self._cmd(self.cycle_char_name_mode)
            )

        self.context_menu.add_separator()

        # 5. 系统控制与设置
        cur_style_id = self._boss_style_id()
        boss_menu = tk.Menu(
            self.context_menu,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )
        boss_menu.add_command(
            label="退出伪装" if self.is_boss_key else "进入伪装",
            accelerator="Esc",
            command=self._cmd(self.toggle_boss)
        )
        # 主题（= 伪装风格）已并入上一级「主题」菜单，这里不再重复一份
        top_label = "老板键 · 退出伪装" if self.is_boss_key else "老板键 · 进入伪装"
        self.context_menu.add_cascade(label=top_label, menu=boss_menu)
        boss_sec = self._auto_boss_seconds()
        idle_menu = tk.Menu(
            self.context_menu,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )
        self._auto_boss_var = tk.IntVar(value=boss_sec)
        for sec, label in [(0, "关闭"), (30, "30 秒无操作"), (60, "1 分钟无操作"),
                           (180, "3 分钟无操作"), (300, "5 分钟无操作")]:
            idle_menu.add_radiobutton(
                label=label,
                variable=self._auto_boss_var,
                value=sec,
                command=self._cmd(lambda s=sec: self.set_auto_boss(s))
            )
        idle_menu.add_separator()
        idle_menu.add_command(label="时间滑块...", command=self._cmd(self.open_auto_boss_dialog))
        idle_menu.add_command(label="自动伪装诊断...", command=self._cmd(self.open_idle_diag_dialog))
        if boss_sec:
            boss_state = self._auto_boss_state()
            tail = {
                'due': "待触发",
                'suspended': "已挂起(设置窗开着)",
                'hovering': "鼠标在条上",
                'disguised': "伪装中",
            }.get(boss_state['phase'], f"还剩 {int(round(boss_state['remaining']))}s")
            idle_label = f"无操作自动伪装 ({self._fmt_sec(boss_sec)} · {tail})"
        else:
            idle_label = "无操作自动伪装 (关)"
        self.context_menu.add_cascade(label=idle_label, menu=idle_menu)
        mark_hide = "✓ " if self.config.get('autoHide', False) else "   "
        self.context_menu.add_command(
            label=f"{mark_hide}贴边自动隐藏",
            command=self._cmd(self.toggle_auto_hide)
        )
        auto_menu = tk.Menu(
            self.context_menu,
            tearoff=0,
            bg="#1e1e1e",
            fg="#cccccc",
            activebackground="#094771",
            activeforeground="#ffffff",
            font=self.font_main,
            bd=1,
            relief=tk.SOLID
        )
        self._auto_read_var = tk.IntVar(value=self.config.get('autoReadSec', 0))
        for sec, label in [(0, "关闭"), (3, "每 3 秒翻屏"), (5, "每 5 秒翻屏"), (8, "每 8 秒翻屏")]:
            auto_menu.add_radiobutton(
                label=label,
                variable=self._auto_read_var,
                value=sec,
                command=self._cmd(lambda s=sec: self.set_auto_read(s))
            )
        auto_label = f"自动阅读 ({self.config.get('autoReadSec', 0)}s)" if self.config.get('autoReadSec', 0) > 0 else "自动阅读 (关)"
        self.context_menu.add_cascade(label=auto_label, menu=auto_menu)
        self.context_menu.add_command(
            label="设置...",
            command=self._cmd(self.open_settings_dialog)
        )
        self.context_menu.add_command(
            label="复制桥接密钥 (填入网页端设置)",
            command=self._cmd(self.copy_bridge_token)
        )
        origins = self.config.get('allowedOrigins', [])
        self.context_menu.add_command(
            label=(f"远程酒馆来源白名单… ({len(origins)} 条)" if origins else "远程酒馆来源白名单… (仅本地)"),
            command=self._cmd(self.edit_allowed_origins)
        )
        self.context_menu.add_separator()
        self.context_menu.add_command(
            label="退出",
            command=self._cmd(self.root.quit)
        )

    def _show_context_menu(self, x, y):
        if getattr(self, 'context_menu', None):
            try:
                self.context_menu.unpost()
            except Exception:
                pass
        self._setup_context_menu()
        try:
            self.context_menu.tk_popup(x, y)
        finally:
            try:
                self.context_menu.grab_release()
            except Exception:
                pass

    def _popup_menu_from_btn(self, event):
        x = self.btn_menu.winfo_rootx() - 150
        y = self.btn_menu.winfo_rooty() + self.btn_menu.winfo_height() + 2
        self._show_context_menu(x, y)
        return "break"

    def _popup_context_menu(self, event):
        if event.widget == self.entry_reply:
            return "break"
        self._show_context_menu(event.x_root, event.y_root)
        return "break"

    def _bind_context_menu_recursive(self, widget):
        if widget != self.entry_reply:
            widget.bind("<Button-3>", self._popup_context_menu)
        for child in widget.winfo_children():
            self._bind_context_menu_recursive(child)

    def _bind_events(self):
        self._setup_context_menu()
        self._bind_context_menu_recursive(self.root)
        self._bind_mouse_drag_and_motion(self.root)

        self.root.bind("<MouseWheel>", self._on_mousewheel)

        reading_keys = {
            "<Right>": self.action_next,
            "<Left>": self.action_prev,
            "<k>": self.action_next,
            "<K>": self.action_next,
            "<j>": self.action_prev,
            "<J>": self.action_prev,
            "<Prior>": self.action_floor_prev,
            "<Next>": self.action_floor_next,
            "<Control-Right>": lambda: self.change_window_width(100),
            "<Control-Left>": lambda: self.change_window_width(-100),
            "<Control-Up>": self.auto_fit_text_length,
        }
        for sequence, action in reading_keys.items():
            self.root.bind(sequence, lambda event, command=action: self._reading_shortcut(event, command))
        self.root.bind("<Escape>", self._on_boss_shortcut)

        self.root.bind("<Alt-s>", lambda e: self.action_swipe())
        self.root.bind("<Alt-S>", lambda e: self.action_swipe())
        self.root.bind("<Alt-x>", lambda e: self.action_stop())
        self.root.bind("<Alt-X>", lambda e: self.action_stop())
        self.root.bind("<Alt-t>", lambda e: self.cycle_theme())
        self.root.bind("<Alt-T>", lambda e: self.cycle_theme())
        self.root.bind("<Alt-y>", lambda e: self.cycle_boss_style())
        self.root.bind("<Alt-Y>", lambda e: self.cycle_boss_style())

        for n in range(1, 10):
            self.root.bind(f"<Alt-Key-{n}>", lambda e, val=n: self.set_opacity(val / 10.0))

        self.root.bind("<Enter>", self._on_window_enter)
        self.root.bind("<Leave>", self._on_window_leave)

    def _reading_shortcut(self, event, command):
        if event.widget is not self.entry_reply:
            command()
            return "break"
        return None

    def open_custom_width_dialog(self):
        if self.is_boss_key:
            return
        win = tk.Toplevel(self.root)
        win.title("调整状态栏长度")
        win.geometry("340x140")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        try:
            wx = self.root.winfo_x() + 80
            wy = max(20, self.root.winfo_y() - 150)
            win.geometry(f"+{wx}+{wy}")
        except Exception:
            pass

        lbl_title = tk.Label(
            win, text=f"📏 调整摸鱼条长度 (当前: {self.width}px)",
            font=self.font_bold, bg="#1e1e1e", fg="#4ec9b0"
        )
        lbl_title.pack(anchor="w", padx=14, pady=(12, 6))

        scale = tk.Scale(
            win, from_=360, to=3840, orient=tk.HORIZONTAL,
            bg="#1e1e1e", fg="#cccccc", activebackground="#0e639c",
            highlightthickness=0, troughcolor="#2b2b2b", bd=0,
            command=lambda val: [
                lbl_title.configure(text=f"📏 调整摸鱼条长度 (当前: {val}px)"),
                self.set_window_width(int(val))
            ]
        )
        scale.set(self.width)
        scale.pack(fill=tk.X, padx=14, pady=4)

        btn_frame = tk.Frame(win, bg="#1e1e1e")
        btn_frame.pack(fill=tk.X, padx=14, pady=(6, 8))
        tk.Button(
            btn_frame, text="✨ 自动适应当前文字", command=lambda: [self.auto_fit_text_length(), scale.set(self.width)],
            bg="#252526", fg="#9cdcfe", bd=0, padx=8, pady=3, cursor="hand2"
        ).pack(side=tk.LEFT)
        tk.Button(
            btn_frame, text="确定", command=win.destroy,
            bg="#0e639c", fg="#ffffff", bd=0, padx=14, pady=3, cursor="hand2"
        ).pack(side=tk.RIGHT)

    def open_custom_opacity_dialog(self):
        if self.is_boss_key:
            return
        win = tk.Toplevel(self.root)
        win.title("设置透明度")
        win.geometry("320x140")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        try:
            wx = self.root.winfo_x() + 100
            wy = max(20, self.root.winfo_y() - 150)
            win.geometry(f"+{wx}+{wy}")
        except Exception:
            pass

        tk.Label(
            win, text=f"🌓 调整状态栏透明度 (当前: {int(round(self.alpha * 100))}%)",
            font=self.font_bold, bg="#1e1e1e", fg="#4ec9b0"
        ).pack(anchor="w", padx=14, pady=(12, 6))

        scale = tk.Scale(
            win, from_=10, to=100, orient=tk.HORIZONTAL,
            bg="#1e1e1e", fg="#cccccc", activebackground="#0e639c",
            highlightthickness=0, troughcolor="#2b2b2b", bd=0,
            command=lambda val: self.set_opacity(int(val) / 100.0)
        )
        scale.set(int(round(self.alpha * 100)))
        scale.pack(fill=tk.X, padx=14, pady=4)

        btn_box = tk.Frame(win, bg="#1e1e1e")
        btn_box.pack(fill=tk.X, padx=14, pady=(6, 10))

        tk.Button(
            btn_box, text="完成", bg="#0e639c", fg="#ffffff",
            bd=0, padx=14, pady=2, cursor="hand2", command=win.destroy
        ).pack(side=tk.RIGHT)

    def open_floor_jump_dialog(self):
        if self.is_boss_key:
            return
        if hasattr(self, '_floor_win') and self._floor_win and self._floor_win.winfo_exists():
            self._floor_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("快速楼层跳转")
        win.geometry("340x160")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        self._floor_win = win

        try:
            wx = self.root.winfo_x() + 40
            wy = max(20, self.root.winfo_y() - 170)
            win.geometry(f"+{wx}+{wy}")
        except Exception:
            pass

        tk.Label(
            win, text=f"📖 楼层快速跳转 (当前: #{self.floor})",
            font=self.font_bold, bg="#1e1e1e", fg="#4ec9b0"
        ).pack(anchor="w", padx=14, pady=(12, 8))

        quick_frame = tk.Frame(win, bg="#1e1e1e")
        quick_frame.pack(fill=tk.X, padx=14, pady=(0, 10))

        def jump_and_close(target_f):
            self.action_floor_jump(target_f)
            win.destroy()

        def step_and_close(delta):
            self._step_floor(delta)
            win.destroy()

        tk.Button(
            quick_frame, text="⏮ 首楼 (#0)", font=self.font_main,
            bg="#252526", fg="#cccccc", bd=0, padx=6, pady=3, cursor="hand2",
            command=lambda: jump_and_close(0)
        ).pack(side=tk.LEFT, padx=(0, 4))

        tk.Button(
            quick_frame, text="◀ 上一楼", font=self.font_main,
            bg="#252526", fg="#cccccc", bd=0, padx=6, pady=3, cursor="hand2",
            command=lambda: step_and_close(-1)
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            quick_frame, text="下一楼 ▶", font=self.font_main,
            bg="#252526", fg="#cccccc", bd=0, padx=6, pady=3, cursor="hand2",
            command=lambda: step_and_close(1)
        ).pack(side=tk.LEFT, padx=4)

        jump_frame = tk.Frame(win, bg="#1e1e1e")
        jump_frame.pack(fill=tk.X, padx=14, pady=(0, 10))

        tk.Label(jump_frame, text="指定楼层:", font=self.font_main, bg="#1e1e1e", fg="#cccccc").pack(side=tk.LEFT, padx=(0, 6))

        ent_floor = tk.Entry(jump_frame, font=self.font_mono, width=8, bg="#141414", fg="#9cdcfe", insertbackground="#ffffff", bd=1, relief=tk.SOLID)
        ent_floor.pack(side=tk.LEFT, padx=(0, 8))
        ent_floor.insert(0, str(self.floor))
        ent_floor.focus()
        ent_floor.select_range(0, tk.END)

        def do_jump(event=None):
            val = ent_floor.get().strip()
            if val.isdigit() or (val.startswith('-') and val[1:].isdigit()):
                jump_and_close(int(val))

        ent_floor.bind("<Return>", do_jump)
        win.bind("<Escape>", lambda e: win.destroy())

        tk.Button(
            jump_frame, text="跳转 ↵", font=self.font_main,
            bg="#0e639c", fg="#ffffff", bd=0, padx=12, pady=2, cursor="hand2",
            command=do_jump
        ).pack(side=tk.LEFT)

    def open_idle_diag_dialog(self):
        """把"到底为什么没伪装"直接摊在屏幕上：两条时钟、剩余秒数、当前阶段。"""
        if getattr(self, '_idle_diag_win', None) and self._idle_diag_win.winfo_exists():
            self._idle_diag_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("自动伪装诊断")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        win.resizable(False, False)
        self._idle_diag_win = win

        tk.Label(win, text="自动伪装诊断", font=self.font_bold,
                 bg="#1e1e1e", fg="#9cdcfe").pack(anchor="w", padx=14, pady=(12, 4))

        grid = tk.Frame(win, bg="#1e1e1e")
        grid.pack(fill=tk.X, padx=14)
        rows = {}
        for key, label in (('sec', '设置时长'), ('local', '条内空闲'), ('system', '系统空闲'),
                           ('idle', '判定空闲'), ('remain', '距离触发'), ('phase', '当前状态')):
            tk.Label(grid, text=f"{label}:", font=self.font_main, bg="#1e1e1e",
                     fg="#888888", anchor="w", width=10).grid(row=len(rows), column=0, sticky="w")
            val = tk.Label(grid, text="-", font=self.font_bold, bg="#1e1e1e", fg="#4ec9b0", anchor="w")
            val.grid(row=len(rows), column=1, sticky="w")
            rows[key] = val

        tk.Label(
            win,
            text="判定：条内空闲 / 系统空闲 任一达到设置时长即触发（鼠标压在条上不触发）\n"
                 "系统空闲 = Windows 最后一次键鼠输入，别的程序注入输入也会把它清零",
            font=self.font_main, bg="#1e1e1e", fg="#7a7a7a", justify="left"
        ).pack(anchor="w", padx=14, pady=(8, 2))

        phase_text = {
            'off': "关闭（0 秒）",
            'counting': "正常倒计时",
            'due': "已到时长，本 tick 即触发",
            'suspended': "已挂起：设置 / 滑块窗口开着",
            'hovering': "暂停：鼠标正压在条上",
            'disguised': "已在伪装状态（Esc 退出）",
        }

        def refresh():
            try:
                if not win.winfo_exists():
                    return
                st = self._auto_boss_state()
                rows['sec'].configure(text=self._fmt_sec(st['autoBossSec']))
                rows['local'].configure(text=f"{st['localIdle']}s")
                rows['system'].configure(text="不可用" if st['systemIdle'] is None else f"{st['systemIdle']}s")
                rows['idle'].configure(text=f"{st['idle']}s")
                rows['remain'].configure(text="-" if not st['autoBossSec'] else f"{st['remaining']}s")
                rows['phase'].configure(text=phase_text.get(st['phase'], st['phase']))
                self._idle_diag_job = win.after(500, refresh)
            except tk.TclError:
                self._idle_diag_job = None

        refresh()
        tk.Button(win, text="关闭", bg="#333333", fg="#cccccc", bd=0, padx=14, pady=3,
                  cursor="hand2", command=win.destroy).pack(anchor="e", padx=14, pady=(6, 12))
        win.bind("<Escape>", lambda e: win.destroy())

    def open_auto_boss_dialog(self):
        if hasattr(self, '_auto_boss_win') and self._auto_boss_win and self._auto_boss_win.winfo_exists():
            self._auto_boss_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("无操作自动伪装")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        win.resizable(False, False)
        self._auto_boss_win = win

        tk.Label(win, text="无操作自动伪装（老板键）", font=self.font_bold,
                 bg="#1e1e1e", fg="#9cdcfe").pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(win, text="多久没有键盘/鼠标操作，就自动切到纯代码伪装", font=self.font_main,
                 bg="#1e1e1e", fg="#888888").pack(anchor="w", padx=14)

        var = tk.IntVar(value=self._auto_boss_seconds())
        head = tk.Frame(win, bg="#1e1e1e")
        head.pack(fill=tk.X, padx=14, pady=(10, 0))
        lbl_val = tk.Label(head, text="", font=self.font_bold, bg="#1e1e1e", fg="#4ec9b0", width=8, anchor="e")
        lbl_val.pack(side=tk.RIGHT, padx=(8, 0))

        scale = tk.Scale(
            head, from_=0, to=600, resolution=5, orient=tk.HORIZONTAL,
            variable=var, showvalue=False, bg="#1e1e1e", fg="#cccccc",
            troughcolor="#141414", highlightthickness=0, bd=0, length=380,
            activebackground="#0e639c"
        )
        scale.pack(side=tk.LEFT, fill=tk.X, expand=True)

        def refresh_label(*_):
            lbl_val.configure(text=self._fmt_sec(int(var.get())))

        scale.configure(command=refresh_label)
        refresh_label()

        ticks = tk.Frame(win, bg="#1e1e1e")
        ticks.pack(fill=tk.X, padx=16)
        for text in ("0 (关闭)", "5 分", "10 分"):
            tk.Label(ticks, text=text, font=self.font_main, bg="#1e1e1e", fg="#666666").pack(side=tk.LEFT, expand=True)

        btns = tk.Frame(win, bg="#1e1e1e")
        btns.pack(fill=tk.X, padx=14, pady=(8, 12))
        tk.Button(btns, text="取消", bg="#333333", fg="#cccccc", bd=0, padx=12, pady=3,
                  cursor="hand2", command=win.destroy).pack(side=tk.RIGHT)

        def apply_and_close():
            self.set_auto_boss(int(var.get()))
            win.destroy()

        tk.Button(btns, text="应用", bg="#0e639c", fg="#ffffff", bd=0, padx=16, pady=3,
                  cursor="hand2", command=apply_and_close).pack(side=tk.RIGHT, padx=6)

        win.bind("<Escape>", lambda e: win.destroy())

    def open_settings_dialog(self):
        if hasattr(self, '_settings_win') and self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("ST-Thief-Book 摸鱼白名单与黑名单设置")
        win.geometry("560x800")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        self._settings_win = win

        # 头部标题
        hdr = tk.Label(win, text="ST-Thief-Book 设置与规则过滤", font=self.font_bold, bg="#1e1e1e", fg="#cccccc")
        hdr.pack(anchor="w", padx=14, pady=(12, 6))

        # ------------------ 0. 极简模式与布局风格 ------------------
        mode_group = tk.Frame(win, bg="#1c1e22", bd=1, relief=tk.SOLID)
        mode_group.pack(fill=tk.X, padx=14, pady=(2, 6))

        tk.Label(
            mode_group, text="界面风格与布局:",
            font=self.font_bold, bg="#1c1e22", fg="#9cdcfe"
        ).pack(anchor="w", padx=8, pady=(6, 2))

        var_min_mode = tk.BooleanVar(value=bool(self.config.get('minimalMode', False)))
        chk_min = tk.Checkbutton(
            mode_group, text="极简模式 (纯文字无边框，隐藏多余按钮)",
            variable=var_min_mode, font=self.font_main,
            bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        )
        chk_min.pack(anchor="w", padx=8, pady=(2, 4))

        var_layout_mode = tk.StringVar(value=self.config.get('layoutMode', 'double'))
        layout_radio_frame = tk.Frame(mode_group, bg="#1c1e22")
        layout_radio_frame.pack(anchor="w", padx=8, pady=(2, 6))

        tk.Radiobutton(
            layout_radio_frame, text="双行模式 (上行看小说，下行就地快捷回复)",
            variable=var_layout_mode, value="double",
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Radiobutton(
            layout_radio_frame, text="单行极窄模式 (仅显示小说正文)",
            variable=var_layout_mode, value="single",
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT)

        # 伪装风格（老板键按下去时条上显示什么）
        style_row = tk.Frame(mode_group, bg="#1c1e22")
        style_row.pack(anchor="w", padx=8, pady=(0, 6))
        tk.Label(style_row, text="主题（伪装风格）:", font=self.font_main,
                 bg="#1c1e22", fg="#cccccc").pack(side=tk.LEFT, padx=(0, 6))
        style_labels = [cfg['label'] for cfg in BOSS_STYLES.values()]
        style_label_to_id = {cfg['label']: sid for sid, cfg in BOSS_STYLES.items()}
        var_boss_style = tk.StringVar(value=BOSS_STYLES[self._boss_style_id()]['label'])
        opt_style = tk.OptionMenu(style_row, var_boss_style, *style_labels)
        opt_style.configure(bg="#252526", fg="#4ec9b0", bd=0, highlightthickness=0,
                            activebackground="#094771", activeforeground="#ffffff",
                            font=self.font_main)
        opt_style["menu"].configure(bg="#1e1e1e", fg="#cccccc", font=self.font_main,
                                    activebackground="#094771", activeforeground="#ffffff")
        opt_style.pack(side=tk.LEFT)

        # 各 live 皮自己的配置行（时钟城市等），ui 层不硬编码具体皮
        for feature_cls in FEATURES.values():
            row = feature_cls(self).settings_row(mode_group)
            if row is not None:
                row.pack(anchor="w", padx=8, pady=(0, 6))

        # ------------------ 0.1 角色名显示设置 ------------------
        char_group = tk.Frame(win, bg="#1c1e22", bd=1, relief=tk.SOLID)
        char_group.pack(fill=tk.X, padx=14, pady=(2, 6))

        tk.Label(
            char_group, text="角色名称显示模式:",
            font=self.font_bold, bg="#1c1e22", fg="#9cdcfe"
        ).pack(anchor="w", padx=8, pady=(6, 2))

        var_char_mode = tk.StringVar(value=self.config.get('charNameMode', 'compact'))
        radio_frame = tk.Frame(char_group, bg="#1c1e22")
        radio_frame.pack(anchor="w", padx=8, pady=(2, 6))

        tk.Radiobutton(
            radio_frame, text="精简胶囊 (限制宽度并省略)",
            variable=var_char_mode, value="compact",
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Radiobutton(
            radio_frame, text="完全隐藏 (正文独占100%空间)",
            variable=var_char_mode, value="hidden",
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Radiobutton(
            radio_frame, text="完整展示",
            variable=var_char_mode, value="full",
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT)

        # ------------------ 0.5 阅读模式 ------------------
        wrap_group = tk.Frame(win, bg="#1c1e22", bd=1, relief=tk.SOLID)
        wrap_group.pack(fill=tk.X, padx=14, pady=(2, 6))

        tk.Label(
            wrap_group, text="阅读模式",
            font=self.font_bold, bg="#1c1e22", fg="#9cdcfe"
        ).pack(anchor="w", padx=8, pady=(6, 2))

        var_paged_reading = tk.BooleanVar(value=self.config.get('pagedReading', True))
        wrap_radio_frame = tk.Frame(wrap_group, bg="#1c1e22")
        wrap_radio_frame.pack(anchor="w", padx=8, pady=(2, 6))

        tk.Radiobutton(
            wrap_radio_frame, text="整段分屏",
            variable=var_paged_reading, value=True,
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Radiobutton(
            wrap_radio_frame, text="逐句截断（超宽显示省略号）",
            variable=var_paged_reading, value=False,
            font=self.font_main, bg="#1c1e22", fg="#cccccc", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#ffffff"
        ).pack(side=tk.LEFT)

        # ------------------ 0.6 无操作自动伪装（时间滑块） ------------------
        idle_group = tk.Frame(win, bg="#1c1e22", bd=1, relief=tk.SOLID)
        idle_group.pack(fill=tk.X, padx=14, pady=(2, 6))

        tk.Label(
            idle_group, text="无操作自动伪装（老板键）:",
            font=self.font_bold, bg="#1c1e22", fg="#9cdcfe"
        ).pack(anchor="w", padx=8, pady=(6, 0))

        var_auto_boss = tk.IntVar(value=self._auto_boss_seconds())
        idle_head = tk.Frame(idle_group, bg="#1c1e22")
        idle_head.pack(fill=tk.X, padx=8, pady=0)
        lbl_auto_boss = tk.Label(idle_head, text="", font=self.font_bold,
                                 bg="#1c1e22", fg="#4ec9b0", width=8, anchor="e")
        lbl_auto_boss.pack(side=tk.RIGHT, padx=(6, 0))

        scale_auto_boss = tk.Scale(
            idle_head, from_=0, to=600, resolution=5, orient=tk.HORIZONTAL,
            variable=var_auto_boss, showvalue=False, bg="#1c1e22", fg="#cccccc",
            troughcolor="#141414", highlightthickness=0, bd=0, length=400,
            activebackground="#0e639c"
        )
        scale_auto_boss.pack(side=tk.LEFT, fill=tk.X, expand=True)

        def refresh_auto_boss_label(*_):
            lbl_auto_boss.configure(text=self._fmt_sec(int(var_auto_boss.get())))

        scale_auto_boss.configure(command=refresh_auto_boss_label)
        refresh_auto_boss_label()

        tk.Label(
            idle_group, text="0 = 关闭；无键盘/鼠标操作达到该时长后自动切纯代码伪装（Esc 退出）",
            font=self.font_main, bg="#1c1e22", fg="#7a7a7a"
        ).pack(anchor="w", padx=8, pady=(0, 6))

        # ------------------ 1. 白名单区域 ------------------
        wl_group = tk.Frame(win, bg="#1c1e22", bd=1, relief=tk.SOLID)
        wl_group.pack(fill=tk.X, padx=14, pady=(2, 6))

        var_enable_wl = tk.BooleanVar(value=bool(self.config.get('enableWhitelist', True)))
        chk_wl = tk.Checkbutton(
            wl_group, text="启用正文白名单提取 (优先提取正文)",
            variable=var_enable_wl, font=self.font_bold,
            bg="#1c1e22", fg="#4ec9b0", selectcolor="#141414",
            activebackground="#1c1e22", activeforeground="#73e6cf"
        )
        chk_wl.pack(anchor="w", padx=8, pady=(6, 2))

        txt_wl_frame = tk.Frame(wl_group, bg="#1c1e22")
        txt_wl_frame.pack(fill=tk.X, padx=8, pady=2)

        txt_whitelist = tk.Text(txt_wl_frame, height=3, font=self.font_mono, bg="#141414", fg="#cccccc", insertbackground="#cccccc", bd=1, relief=tk.SOLID)
        txt_whitelist.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        txt_whitelist.insert("1.0", ", ".join(self.config.get('tagWhitelist', [])))

        wl_chips_frame = tk.Frame(wl_group, bg="#1c1e22")
        wl_chips_frame.pack(anchor="w", padx=8, pady=(2, 6))
        tk.Label(wl_chips_frame, text="白名单快选:", font=self.font_main, bg="#1c1e22", fg="#888888").pack(side=tk.LEFT, padx=(0, 4))

        def read_tags(widget):
            return self._clean_tag_list(re.split(r'[,，\n]', widget.get("1.0", tk.END)))

        def add_tag(widget, tag):
            tags = read_tags(widget)
            if tag not in tags and len(tags) < 100:
                tags.append(tag)
                widget.delete("1.0", tk.END)
                widget.insert("1.0", ", ".join(tags))

        for chip_tag in ['content', 'output', 'response', 'dialogue', 'story', 'reply', 'text', '正文']:
            lbl = tk.Label(wl_chips_frame, text=f"+{chip_tag}", font=self.font_main, bg="#252526", fg="#4ec9b0", padx=4, pady=1, cursor="hand2")
            lbl.pack(side=tk.LEFT, padx=2)
            lbl.bind("<Button-1>", lambda e, t=chip_tag: add_tag(txt_whitelist, t))

        # ------------------ 2. 黑名单区域 ------------------
        bl_group = tk.Frame(win, bg="#1c1c1c", bd=1, relief=tk.SOLID)
        bl_group.pack(fill=tk.X, padx=14, pady=4)

        tk.Label(
            bl_group, text="思考与元数据黑名单 (彻底清除标签及其内部内容):",
            font=self.font_bold, bg="#1c1c1c", fg="#f48771"
        ).pack(anchor="w", padx=8, pady=(6, 2))

        txt_bl_frame = tk.Frame(bl_group, bg="#1c1c1c")
        txt_bl_frame.pack(fill=tk.X, padx=8, pady=2)

        txt_blacklist = tk.Text(txt_bl_frame, height=3, font=self.font_mono, bg="#141414", fg="#cccccc", insertbackground="#cccccc", bd=1, relief=tk.SOLID)
        txt_blacklist.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        txt_blacklist.insert("1.0", ", ".join(self.config.get('tagBlacklist', [])))

        bl_chips_frame = tk.Frame(bl_group, bg="#1c1c1c")
        bl_chips_frame.pack(anchor="w", padx=8, pady=(2, 6))
        tk.Label(bl_chips_frame, text="黑名单快选:", font=self.font_main, bg="#1c1c1c", fg="#888888").pack(side=tk.LEFT, padx=(0, 4))

        for chip_tag in ['think', 'thought', 'cot', 'status', 'bbi_image', 'fox_hugou', 'fox_selc', 'fox_tip', 'details']:
            lbl = tk.Label(bl_chips_frame, text=f"+{chip_tag}", font=self.font_main, bg="#252526", fg="#f48771", padx=4, pady=1, cursor="hand2")
            lbl.pack(side=tk.LEFT, padx=2)
            lbl.bind("<Button-1>", lambda e, t=chip_tag: add_tag(txt_blacklist, t))

        # ------------------ 3. 其他选项 ------------------
        opt_frame = tk.Frame(win, bg="#1e1e1e")
        opt_frame.pack(fill=tk.X, padx=14, pady=4)

        var_act = tk.BooleanVar(value=bool(self.config.get('filterActions', False)))
        chk_act = tk.Checkbutton(opt_frame, text="过滤动作描写 (*xxx*)", variable=var_act, bg="#1e1e1e", fg="#cccccc", selectcolor="#252526", activebackground="#1e1e1e", activeforeground="#ffffff")
        chk_act.pack(side=tk.LEFT, padx=4)

        var_user = tk.BooleanVar(value=bool(self.config.get('showUserMessages', False)))
        chk_user = tk.Checkbutton(opt_frame, text="显示用户消息 (默认关闭，仅阅读AI/小说回复)", variable=var_user, bg="#1e1e1e", fg="#cccccc", selectcolor="#252526", activebackground="#1e1e1e", activeforeground="#ffffff")
        chk_user.pack(side=tk.LEFT, padx=12)

        var_privacy = tk.BooleanVar(value=bool(self.config.get('privacyMode', False)))
        chk_privacy = tk.Checkbutton(opt_frame, text="隐私模式 (悬停显示/移开隐藏)", variable=var_privacy, bg="#1e1e1e", fg="#cccccc", selectcolor="#252526", activebackground="#1e1e1e", activeforeground="#ffffff")
        chk_privacy.pack(side=tk.LEFT, padx=8)

        # 底部操作按钮
        btn_frame = tk.Frame(win, bg="#1e1e1e")
        btn_frame.pack(fill=tk.X, padx=14, pady=(10, 14))

        def reset_defaults():
            var_min_mode.set(False)
            var_layout_mode.set("double")
            var_char_mode.set("compact")
            var_paged_reading.set(True)
            var_enable_wl.set(True)
            txt_whitelist.delete("1.0", tk.END)
            txt_whitelist.insert("1.0", ", ".join([
                'content', 'output', 'response', 'dialogue', 'story', 'reply', 'text', 'narration', 'message', '正文'
            ]))
            txt_blacklist.delete("1.0", tk.END)
            txt_blacklist.insert("1.0", ", ".join([
                'think', 'thought', 'cot', 'scratchpad', 'reasoning', 'analysis', 'plan',
                'internal_monologue', 'system_note', 'thought_process', 'thinking',
                'status', 'bbi_image', 'fox_hugou', 'fox_selc', 'fox_tip', 'so_seq', 'details'
            ]))
            var_act.set(False)
            var_user.set(False)
            var_privacy.set(False)
            var_auto_boss.set(0)
            refresh_auto_boss_label()
            var_boss_style.set(BOSS_STYLES[DEFAULT_BOSS_STYLE]['label'])

        btn_reset = tk.Button(btn_frame, text="恢复默认预设", command=reset_defaults, bg="#333333", fg="#cccccc", bd=0, padx=8, pady=4, cursor="hand2")
        btn_reset.pack(side=tk.LEFT)

        def save_settings():
            self.config['minimalMode'] = var_min_mode.get()
            self.config['layoutMode'] = var_layout_mode.get()
            self.config['charNameMode'] = var_char_mode.get()
            self.config['pagedReading'] = var_paged_reading.get()
            self.config['enableWhitelist'] = var_enable_wl.get()
            self.config['tagWhitelist'] = read_tags(txt_whitelist)
            self.config['tagBlacklist'] = read_tags(txt_blacklist)
            self.config['filterActions'] = var_act.get()
            self.config['showUserMessages'] = var_user.get()
            self.config['privacyMode'] = var_privacy.get()
            self.config['autoBossSec'] = self._clamp_auto_boss(int(var_auto_boss.get())) or 0
            picked_style = style_label_to_id.get(var_boss_style.get())
            if picked_style in BOSS_STYLES:
                self.config['bossStyle'] = picked_style
            self._note_activity()   # 滑块刚调完，从此刻重新计空闲
            if not self.config['privacyMode']:
                self.root.wm_attributes("-alpha", self.alpha)
            else:
                self.root.after(50, self._check_privacy_mouse_leave)

            self._apply_layout_and_mode()
            self._update_display()
            self._save_config()

            # 同步更新酒馆助手端配置
            self.server.broadcast({
                'action': 'update_config',
                'config': self.config
            })
            win.destroy()

        btn_save = tk.Button(btn_frame, text="💾 保存并同步生效", command=save_settings, bg="#0e639c", fg="#ffffff", bd=0, padx=14, pady=4, cursor="hand2")
        btn_save.pack(side=tk.RIGHT)

    def edit_allowed_origins(self):
        """远程（公网）酒馆页面的来源白名单，保存后立即对运行中的 WS 服务端生效。"""
        cur = list(self.config.get('allowedOrigins', []))
        win = tk.Toplevel(self.root)
        win.title("远程酒馆来源白名单")
        win.configure(bg="#1e1e1e")
        win.wm_attributes("-topmost", True)
        win.transient(self.root)
        win.geometry("520x260")

        tk.Label(
            win,
            text="每行一个来源（也可用逗号分隔），例如：\n"
                 "    https://st.sobysong.cn:8443\n"
                 "支持通配：*.sobysong.cn    留空 = 只允许本地 / 局域网",
            fg="#cccccc", bg="#1e1e1e", font=self.font_main, justify="left", anchor="w"
        ).pack(fill="x", padx=12, pady=(10, 6))

        txt = tk.Text(win, height=6, bg="#252526", fg="#cccccc", insertbackground="#cccccc",
                      font=self.font_mono, relief="flat", highlightthickness=1,
                      highlightbackground="#3c3c3c")
        txt.pack(fill="both", expand=True, padx=12)
        txt.insert("1.0", "\n".join(cur))

        row = tk.Frame(win, bg="#1e1e1e")
        row.pack(fill="x", padx=12, pady=8)

        def _apply():
            raw = txt.get("1.0", "end").strip()
            entries = [e.rstrip('/') for e in re.split(r'[,;，；\s]+', raw) if e]
            self.config['allowedOrigins'] = entries
            self._save_config()
            applied = set()
            if getattr(self, 'server', None):
                applied = self.server.set_allowed_origins(entries)
            print(f"[WebSocket Server] 来源白名单: {', '.join(sorted(applied)) or '（仅本地/私网）'}", flush=True)
            win.destroy()
            self.flash_hint(f"🌐 白名单已生效: {len(entries)} 条" if entries else "🌐 白名单已清空（仅本地/私网）")

        tk.Button(row, text="保存并生效", command=_apply, bg="#007acc", fg="#ffffff",
                  relief="flat", padx=12, pady=3).pack(side="right")
        tk.Button(row, text="取消", command=win.destroy, bg="#333333", fg="#cccccc",
                  relief="flat", padx=12, pady=3).pack(side="right", padx=(0, 8))

        win.update_idletasks()
        x = self.root.winfo_x() + max(0, (self.width - win.winfo_reqwidth()) // 2)
        y = max(80, self.root.winfo_y() - win.winfo_reqheight() - 12)
        win.geometry(f"+{x}+{y}")
        win.attributes("-topmost", True)
        win.lift()
        try:
            win.focus_force()
        except Exception:
            pass

    def copy_bridge_token(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.bridge_token)
        except Exception:
            pass
        top = tk.Toplevel(self.root)
        top.overrideredirect(True)
        top.wm_attributes("-topmost", True)
        top.configure(bg="#252526")
        tk.Label(
            top, text=f"桥接密钥已复制: {self.bridge_token}",
            fg="#cccccc", bg="#252526", font=self.font_main, padx=12, pady=8
        ).pack()
        top.update_idletasks()
        x = self.root.winfo_x() + max(0, (self.width - top.winfo_reqwidth()) // 2)
        y = max(0, self.root.winfo_y() - top.winfo_reqheight() - 8)
        top.geometry(f"+{x}+{y}")
        top.after(2500, top.destroy)

    def _dismiss_hint(self):
        previous = getattr(self, '_hint_window', None)
        self._hint_window = None
        if previous is not None:
            try:
                previous.destroy()
            except Exception:
                pass

    def flash_hint(self, text, ms=2400):
        """单个非抢焦点提示；伪装和贴边收起时不泄露阅读状态。"""
        refresh = getattr(self, '_refresh_reply_control', None)
        if callable(refresh):
            refresh()
        self._dismiss_hint()
        if getattr(self, 'is_boss_key', False) or getattr(self, '_hidden', False):
            return None
        try:
            top = tk.Toplevel(self.root)
            self._hint_window = top
            top.overrideredirect(True)
            top.wm_attributes("-topmost", True)
            top.configure(bg="#252526")
            tk.Label(top, text=text, fg="#cccccc", bg="#252526",
                     font=self.font_main, padx=12, pady=6,
                     wraplength=420, justify='left').pack()
            top.update_idletasks()
            x = self.root.winfo_x() + max(0, (self.width - top.winfo_reqwidth()) // 2)
            y = max(0, self.root.winfo_y() - top.winfo_reqheight() - 8)
            top.geometry(f"+{x}+{y}")
            def expire():
                if getattr(self, '_hint_window', None) is top:
                    self._dismiss_hint()
            top.after(ms, expire)
            return top
        except Exception:
            return None

    def set_opacity(self, alpha):
        self.alpha = max(0.15, min(1.0, alpha))
        self.root.wm_attributes("-alpha", self.alpha)
        self._save_config()
