# -*- coding: utf-8 -*-
"""窗口构建、布局切换、拖拽缩放、贴边隐藏与外观刷新。"""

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
import threading
import time
import tkinter as tk
from html import unescape
from tkinter import font as tkfont
from tkinter import simpledialog
from urllib.parse import urlparse
from ..themes import BAR_THEMES, BOSS_PLACEHOLDERS


class LayoutMixin:
    # 条的基础配色只有这一套（原来的"经典蓝"主题已并入伪装风格，见 BOSS_STYLES）
    THEMES = BAR_THEMES

    def _setup_ui(self):
        self.container = tk.Frame(self.root, bg=self.theme['bg'])
        self.container.pack(fill=tk.BOTH, expand=True)

        # ----------------- 第一行：正文阅读行 -----------------
        self.row1 = tk.Frame(self.container, bg=self.theme['bg'])
        self.row1.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # 1.1 左侧 Git 分支与楼层导航器
        self.left_frame = tk.Frame(self.row1, bg=self.theme['bg'])
        self.left_frame.pack(side=tk.LEFT, padx=(8, 4))

        self.lbl_branch = tk.Label(
            self.left_frame, text="⎇ main*", font=self.font_mono,
            bg=self.theme['bg'], fg='#858585'
        )
        self.lbl_branch.pack(side=tk.LEFT)

        # 楼层导航交互胶囊: [▲] [#0 ▾] [▼]
        self.floor_frame = tk.Frame(self.left_frame, bg="#252526", bd=1, relief=tk.SOLID)
        self.floor_frame.pack(side=tk.LEFT, padx=(6, 2))

        self.btn_floor_prev = tk.Button(
            self.floor_frame, text="▲", font=self.font_mono,
            bg="#252526", fg=self.theme['fg'], activebackground=self.theme['bg'],
            activeforeground=self.theme['fg'], cursor="hand2", padx=3, pady=0,
            relief=tk.FLAT, bd=0, highlightthickness=0, command=self.action_floor_prev
        )
        self.btn_floor_prev.pack(side=tk.LEFT)

        self.lbl_floor = tk.Label(
            self.floor_frame, text="#0 ▾", font=self.font_mono,
            bg="#252526", fg="#9cdcfe", cursor="hand2", padx=4
        )
        self.lbl_floor.pack(side=tk.LEFT)
        self.lbl_floor.bind("<Button-1>", lambda e: self.open_floor_jump_dialog())

        self.btn_floor_next = tk.Button(
            self.floor_frame, text="▼", font=self.font_mono,
            bg="#252526", fg=self.theme['fg'], activebackground=self.theme['bg'],
            activeforeground=self.theme['fg'], cursor="hand2", padx=3, pady=0,
            relief=tk.FLAT, bd=0, highlightthickness=0, command=self.action_floor_next
        )
        self.btn_floor_next.pack(side=tk.LEFT)

        # 1.2 右侧状态 & 按钮 (精简为紧凑阅读进度徽章 + 菜单按钮 ⋮，全部按钮收纳至右键菜单，留出最大正文阅读视口)
        self.right_frame = tk.Frame(self.row1, bg=self.theme['bg'])
        self.right_frame.pack(side=tk.RIGHT, padx=(4, 8))

        self.lbl_right_info = tk.Label(
            self.right_frame, text="1/1", font=self.font_mono,
            bg="#252526", fg="#9cdcfe", padx=5, pady=1, cursor="hand2"
        )
        self.lbl_right_info.pack(side=tk.LEFT, padx=(0, 4))
        self.lbl_right_info.bind("<Button-1>", self._on_right_info_click)

        self.btn_menu = tk.Label(
            self.right_frame, text="⋮", font=self.font_bold,
            bg=self.theme['bg'], fg="#cccccc", cursor="hand2", padx=4
        )
        self.btn_menu.pack(side=tk.LEFT)
        self.btn_menu.bind("<Button-1>", self._popup_menu_from_btn)

        # 1.3 中间正文阅读：窗口分配正文视口，文字长度不参与布局
        self.center_frame = tk.Frame(self.row1, bg=self.theme['bg'])
        self.center_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8)
        self.center_frame.pack_propagate(False)

        self.lbl_char = tk.Label(
            self.center_frame, text="[ST]:", font=self.font_bold,
            bg="#1e2e28", fg=self.theme['char'], cursor="hand2", padx=5, pady=0
        )
        self.lbl_char.pack(side=tk.LEFT, padx=(0, 6))
        self.lbl_char.bind("<Button-1>", lambda e: self.cycle_char_name_mode())

        self.lbl_text = tk.Label(
            self.center_frame, text=self.current_sentence, font=self.font_main,
            bg=self.theme['bg'], fg=self.theme['fg'], anchor="w", cursor="hand2",
            justify=tk.LEFT, padx=0, bd=0, highlightthickness=0
        )
        self.lbl_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.lbl_text.bind("<ButtonPress-1>", self._start_drag)
        self.lbl_text.bind("<B1-Motion>", self._on_drag)
        self.lbl_text.bind("<ButtonRelease-1>", self._on_text_click_release)
        self.lbl_text.bind("<Configure>", self._on_text_configure)

        self.btn_generation = tk.Label(self.row1, font=self.font_main, bg=self.theme['bg'], padx=4)
        self.btn_generation.bind("<Button-1>", self._on_generation_click)
        self.btn_choices = tk.Button(
            self.row1, text="选项", font=self.font_main, padx=4, pady=0, bd=0,
            bg=self.theme['bg'], fg=self.theme['accent'], cursor="hand2",
            highlightthickness=0, command=self.open_reply_choices
        )

        # ----------------- 第二行：单行快捷回复行 -----------------
        self.row2 = tk.Frame(self.container, bg=self.theme['row2_bg'], height=31)
        self.row2.pack(side=tk.BOTTOM, fill=tk.X, padx=0, pady=0)

        self.lbl_prefix = tk.Label(
            self.row2, text=" >", font=self.font_mono,
            bg=self.theme['row2_bg'], fg='#9cdcfe', padx=6
        )
        self.lbl_prefix.pack(side=tk.LEFT)

        self.entry_reply = tk.Entry(
            self.row2, font=self.font_main,
            bg=self.theme['input_bg'], fg=self.theme['input_fg'],
            insertbackground=self.theme['fg'], relief=tk.FLAT, bd=2
        )
        self.entry_reply.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), pady=4)
        self.entry_reply.bind("<Return>", self._on_reply_return)
        self.entry_reply.bind("<KP_Enter>", self._on_reply_return)
        self._chinese_punctuation = tk.BooleanVar(value=self.config.get('chinesePunctuation', False))
        self.entry_reply.bind("<KeyPress>", self._on_reply_key)
        self.entry_reply.bind("<Button-3>", self._popup_reply_menu)
        self._watch_reply_ime()

        self.btn_send = tk.Label(
            self.row2, text="发送", font=self.font_main,
            bg='#0e639c', fg='#ffffff', cursor="hand2", padx=8, pady=1, width=8
        )
        self.btn_send.pack(side=tk.RIGHT, before=self.entry_reply, padx=(0, 8))
        self.btn_send.bind("<Button-1>", lambda e: self._submit_reply())

        # 初始化布局与极简模式
        self._apply_layout_and_mode()
        self._refresh_reply_control()

    def _set_boss_chrome_extra(self, disguised):
        """楼层导航（▲ #12 ▾）和 ⋮ 菜单按钮都是阅读态的东西，伪装时必须藏掉——
        假的状态栏里冒出翻页箭头，一眼就看穿了。右键菜单不受影响（全窗口都绑了 Button-3）。"""
        floor = getattr(self, 'floor_frame', None)
        menu_btn = getattr(self, 'btn_menu', None)
        if disguised:
            if floor is not None and floor.winfo_manager():
                floor.pack_forget()
            if menu_btn is not None and menu_btn.winfo_manager():
                menu_btn.pack_forget()
        else:
            if floor is not None and not floor.winfo_manager():
                floor.pack(side=tk.LEFT, padx=(6, 2))
            if menu_btn is not None and not menu_btn.winfo_manager():
                menu_btn.pack(side=tk.LEFT)

    def _ensure_boss_chrome(self):
        """伪装时强制显示状态栏零件。
        极简模式平时把左右两翼和前缀都藏了（纯正文最不显眼），但假的"系统状态条/歌词条"
        恰恰靠左右两翼才像真的，所以只在这时候临时放出来，退出伪装再还原。"""
        if not (self.left_frame.winfo_manager() and self.right_frame.winfo_manager()):
            self.center_frame.pack_forget()
            self.left_frame.pack(side=tk.LEFT, padx=(8, 4))
            self.right_frame.pack(side=tk.RIGHT, padx=(4, 8))
            self.center_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8)
            self._boss_chrome_forced = True
        self._set_boss_chrome_extra(True)
        if (self.row2.winfo_manager() and self.entry_reply.winfo_manager()
                and not self.lbl_prefix.winfo_manager()):
            self.lbl_prefix.pack(side=tk.LEFT, before=self.entry_reply)
            self._boss_chrome_forced = True

    def _apply_layout_and_mode(self):
        is_min = self.config.get('minimalMode', False)
        is_single = self.config.get('layoutMode', 'double') == 'single'

        if is_min:
            # 极简模式：纯粹只显示背景与正文，无分支、无胶囊、无角色名、无多余按钮
            self.left_frame.pack_forget()
            self.right_frame.pack_forget()
            self.lbl_char.pack_forget()

            self.center_frame.pack_forget()
            self.center_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 12))

            if is_single:
                self.row2.pack_forget()
                self.height = 30
            else:
                self.row2.pack(side=tk.BOTTOM, fill=tk.X)
                self.lbl_prefix.pack_forget()
                self.btn_send.pack_forget()
                self.entry_reply.pack_forget()
                self.entry_reply.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 10), pady=(0, 4))
                self.height = 56
        else:
            # 标准 VS Code 模式
            self.center_frame.pack_forget()
            self.left_frame.pack(side=tk.LEFT, padx=(8, 4))
            self.right_frame.pack(side=tk.RIGHT, padx=(4, 8))
            self.center_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8)

            if is_single:
                self.row2.pack_forget()
                self.height = 36
            else:
                self.row2.pack(side=tk.BOTTOM, fill=tk.X)
                self.lbl_prefix.pack_forget()
                self.lbl_prefix.pack(side=tk.LEFT)
                self.entry_reply.pack_forget()
                self.entry_reply.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), pady=4)
                self.btn_send.pack_forget()
                self.btn_send.pack(side=tk.RIGHT, before=self.entry_reply, padx=(0, 8))
                self.height = 68

        self._update_geometry_and_wrap()

    def _apply_narrow_chrome(self):
        """标准模式条很窄时，把分支名和角色名收起来，宽度让给正文；拉宽后自动还原。"""
        if self.config.get('minimalMode', False):
            return
        narrow = self.width < 560
        if narrow:
            self.lbl_branch.pack_forget()
        elif not self.lbl_branch.winfo_manager():
            self.lbl_branch.pack(side=tk.LEFT, before=self.floor_frame)

        show_char = (not narrow and self.config.get('charNameMode', 'compact') != 'hidden'
                     and self.lbl_char.winfo_reqwidth() <= self.width // 2)
        if not show_char:
            self.lbl_char.pack_forget()
        elif not self.lbl_char.winfo_manager():
            self.lbl_char.pack(side=tk.LEFT, padx=(0, 6), before=self.lbl_text)

    def _update_geometry_and_wrap(self, override_x=None, override_y=None):
        if not hasattr(self, 'lbl_text') or not self.lbl_text.winfo_exists():
            return

        is_min = self.config.get('minimalMode', False)
        is_single = self.config.get('layoutMode', 'double') == 'single'

        # 高度恒定：永远单个文字行
        if is_min:
            self.height = 30 if is_single else 56
        else:
            self.height = 36 if is_single else 68

        # 保持当前绝对坐标（支持多显示器、副屏负坐标与超宽坐标，绝不发生跨屏漂移）
        # 窗口尚未映射时 winfo_x/y 恒为 0，此时改写几何会把 __init__ 的初始定位冲掉
        if override_x is None and override_y is None and not self.root.winfo_ismapped():
            return
        cur_x = override_x if override_x is not None else self.root.winfo_x()
        cur_y = override_y if override_y is not None else self.root.winfo_y()

        geo = f"{self.width}x{self.height}+{cur_x}+{cur_y}"
        if getattr(self, '_last_geometry', None) != geo:
            self._last_geometry = geo
            self.root.geometry(geo)

    def _on_text_configure(self, event):
        if event.width == getattr(self, '_label_w_last', 0):
            return
        self._label_w_last = event.width
        if getattr(self, '_resize_job', None) is None:
            self._resize_job = self.root.after_idle(self._on_viewport_changed)

    def _on_viewport_changed(self):
        self._resize_job = None
        if not self.is_boss_key:
            self._update_reading_view()

    def _on_window_enter(self, event=None):
        self._hovering = True
        self._cancel_slide()
        self._auto_hide_reveal()
        if self.config.get('privacyMode', False) and not self.is_boss_key:
            self.root.wm_attributes("-alpha", self.alpha)

    def _on_window_leave(self, event=None):
        self._hovering = False
        self._schedule_auto_hide()
        if self.config.get('privacyMode', False) and not self.is_boss_key:
            self.root.after(80, self._check_privacy_mouse_leave)

    def _check_privacy_mouse_leave(self):
        if not self.config.get('privacyMode', False) or self.is_boss_key:
            return
        try:
            x = self.root.winfo_pointerx()
            y = self.root.winfo_pointery()
            wx = self.root.winfo_rootx()
            wy = self.root.winfo_rooty()
            w = self.root.winfo_width()
            h = self.root.winfo_height()
            if not (wx <= x <= wx + w and wy <= y <= wy + h):
                self.root.wm_attributes("-alpha", 0.01)
            else:
                self.root.wm_attributes("-alpha", self.alpha)
        except Exception:
            self.root.wm_attributes("-alpha", 0.01)

    def _bind_mouse_drag_and_motion(self, widget):
        excluded_from_drag = {
            getattr(self, 'entry_reply', None),
            getattr(self, 'btn_floor_prev', None),
            getattr(self, 'lbl_floor', None),
            getattr(self, 'btn_floor_next', None),
            getattr(self, 'lbl_right_info', None),
            getattr(self, 'btn_menu', None),
            getattr(self, 'lbl_char', None),
            getattr(self, 'btn_send', None),
            self.btn_generation,
            self.btn_choices
        }
        if widget != getattr(self, 'entry_reply', None):
            widget.bind("<Motion>", self._on_mouse_motion)
            widget.bind("<Leave>", self._on_mouse_leave)

        if widget not in excluded_from_drag:
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)
            if widget == getattr(self, 'lbl_text', None):
                widget.bind("<ButtonRelease-1>", self._on_text_click_release)
            else:
                widget.bind("<ButtonRelease-1>", self._on_drag_release)

        for child in widget.winfo_children():
            self._bind_mouse_drag_and_motion(child)

    def _on_mouse_motion(self, event):
        if self.config.get('privacyMode', False) and not self.is_boss_key:
            self.root.wm_attributes("-alpha", self.alpha)

        rel_x = event.x_root - self.root.winfo_x()
        if rel_x <= 12 or rel_x >= self.width - 12:
            self.root.configure(cursor="size_we")
            if event.widget != getattr(self, 'entry_reply', None):
                try:
                    event.widget.configure(cursor="size_we")
                except Exception:
                    pass
        else:
            self.root.configure(cursor="")
            if event.widget != getattr(self, 'entry_reply', None):
                try:
                    if event.widget in (
                        getattr(self, 'lbl_text', None), getattr(self, 'lbl_char', None),
                        getattr(self, 'btn_floor_prev', None), getattr(self, 'btn_floor_next', None),
                        getattr(self, 'lbl_floor', None), getattr(self, 'lbl_right_info', None),
                        getattr(self, 'btn_menu', None), getattr(self, 'btn_send', None)
                    ):
                        event.widget.configure(cursor="hand2")
                    else:
                        event.widget.configure(cursor="")
                except Exception:
                    pass

    def _on_mouse_leave(self, event):
        if not getattr(self, '_is_resizing', False):
            self.root.configure(cursor="")
        if self.config.get('privacyMode', False) and not self.is_boss_key:
            self.root.after(60, self._check_privacy_mouse_leave)

    def _start_drag(self, event):
        if event.widget == getattr(self, 'entry_reply', None):
            return
        win_x = self.root.winfo_x()
        rel_x = event.x_root - win_x
        if rel_x <= 12:
            self._is_resizing = True
            self._resize_mode = 'left'
            self._resize_start_x = event.x_root
            self._resize_start_w = self.width
            self._resize_start_win_x = win_x
        elif rel_x >= self.width - 12:
            self._is_resizing = True
            self._resize_mode = 'right'
            self._resize_start_x = event.x_root
            self._resize_start_w = self.width
        else:
            self._is_resizing = False
            self._resize_mode = None
            self._drag_start_x = event.x_root
            self._drag_start_y = event.y_root
            self._drag_offset_x = event.x_root - win_x
            self._drag_offset_y = event.y_root - self.root.winfo_y()
            self._has_dragged = False

    def _on_drag(self, event):
        if event.widget == getattr(self, 'entry_reply', None):
            return
        if getattr(self, '_is_resizing', False):
            if self._resize_mode == 'right':
                delta = event.x_root - self._resize_start_x
                new_w = max(360, min(3840, self._resize_start_w + delta))
                if new_w != self.width:
                    self.width = new_w
                    self._update_display()
            elif self._resize_mode == 'left':
                delta = event.x_root - self._resize_start_x
                new_w = max(360, min(3840, self._resize_start_w - delta))
                new_x = self._resize_start_win_x + (self._resize_start_w - new_w)
                if new_w != self.width or new_x != self.root.winfo_x():
                    self.width = new_w
                    self._update_geometry_and_wrap(override_x=new_x)
                    self._update_display()
            return

        dx = abs(event.x_root - getattr(self, '_drag_start_x', event.x_root))
        dy = abs(event.y_root - getattr(self, '_drag_start_y', event.y_root))
        if dx > 3 or dy > 3:
            self._has_dragged = True
            self._cancel_slide()
            new_x = event.x_root - self._drag_offset_x
            new_y = event.y_root - self._drag_offset_y
            # 边界钳制：窗口无边框且不进任务栏/Alt+Tab，被拖出屏幕就再也找不回来
            try:
                import ctypes as _ct
                _g = _ct.windll.user32.GetSystemMetrics
                _vx, _vy, _vw, _vh = _g(76), _g(77), _g(78), _g(79)
                _keep = 80
                new_x = min(max(new_x, _vx - self.width + _keep), _vx + _vw - _keep)
                new_y = min(max(new_y, _vy - self.height + 12), _vy + _vh - 12)
            except Exception:
                pass
            self.root.geometry(f"+{new_x}+{new_y}")

    def _on_drag_release(self, event):
        moved = self._is_resizing or self._has_dragged
        if getattr(self, '_is_resizing', False):
            self._is_resizing = False
            self._resize_mode = None
            self._save_window_width()
        if moved:
            self.root.after_idle(self._save_window_position)
        self._has_dragged = False
        self._eval_dock()

    def _on_text_click_release(self, event):
        if self._is_resizing or self._has_dragged:
            self._on_drag_release(event)
            return
        if not self.is_boss_key:
            self.lbl_text.focus_set()
            self.action_next()

    def set_window_width(self, w):
        width = max(360, min(3840, int(w)))
        if width == self.width:
            return
        self.width = width
        self._update_display()
        self._save_window_width()

    def _save_window_width(self):
        self._save_config()
        self.server.broadcast({
            'action': 'set_window_width',
            'barWidth': self.width
        })

    def change_window_width(self, delta):
        self.set_window_width(self.width + delta)

    def auto_fit_text_length(self):
        if self.is_boss_key or self._hidden:
            return
        text = self.current_sentence.strip()
        if self.config.get('pagedReading', True):
            stream = self._stream()
            start = self._page_start_offset()
            breaks = self.STRONG_BREAKS | {'.', ';'}
            end = next((i + 1 for i in range(start, len(stream)) if stream[i] in breaks), len(stream))
            text = stream[start:end].strip() or text
        if not text:
            return
        text_width = self.font_main.measure(text)
        self.root.update_idletasks()
        left, _, right, _ = self._monitor_rect()
        max_width = min(3840, right - left)
        if max_width < 360:
            return
        old_width, x = self.width, self.root.winfo_x()
        # 跨过窄条阈值时，分支、角色名和进度会重新占位。
        for _ in range(3):
            occupied = self.root.winfo_width() - self.lbl_text.winfo_width()
            target = min(max_width, max(360, text_width + occupied + 8))
            self.width = target
            self._apply_narrow_chrome()
            self._update_geometry_and_wrap(override_x=max(left, min(x, right - target)))
            self.root.update_idletasks()
            if self.lbl_text.winfo_width() >= text_width or target == max_width:
                break
        if self.width != old_width:
            self._save_window_width()
        self._eval_dock()

    def toggle_minimal_mode(self):
        if self.is_boss_key:
            return
        self.config['minimalMode'] = not self.config.get('minimalMode', False)
        self._apply_layout_and_mode()
        self._update_display()
        self._save_config()
        self.server.broadcast({
            'action': 'toggle_minimal_mode',
            'minimalMode': self.config['minimalMode']
        })

    def toggle_privacy_mode(self):
        if self.is_boss_key:
            return
        self.config['privacyMode'] = not self.config.get('privacyMode', False)
        self._save_config()
        if not self.config['privacyMode']:
            self.root.wm_attributes("-alpha", self.alpha)
        else:
            self.root.after(50, self._check_privacy_mouse_leave)
        self.server.broadcast({
            'action': 'update_config',
            'config': {'privacyMode': self.config['privacyMode']}
        })
        hint = "👻 隐私模式: 已开启 (移开隐藏)" if self.config['privacyMode'] else "👁️ 隐私模式: 已关闭 (常驻显示)"
        self.flash_hint(hint)

    def toggle_layout_mode(self):
        if self.is_boss_key:
            return
        cur = self.config.get('layoutMode', 'double')
        self.config['layoutMode'] = 'single' if cur == 'double' else 'double'
        self._apply_layout_and_mode()
        self._update_display()
        self._save_config()
        self.server.broadcast({
            'action': 'toggle_layout_mode',
            'layoutMode': self.config['layoutMode']
        })

    def _on_mousewheel(self, event):
        if self.is_boss_key or not event.delta or event.widget is self.entry_reply:
            return
        if self.root.winfo_containing(event.x_root, event.y_root) is self.entry_reply:
            return
        if event.state & 0x0004:  # Ctrl+滚轮：缩放正文字号
            self._zoom_font(1 if event.delta > 0 else -1)
            return
        if event.delta < 0:
            self.action_next()
        else:
            self.action_prev()

    @staticmethod
    def _clamp_font_size(value):
        # 上限 12pt：恒定高度（最小 30px）在高 DPI 下也放得下
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return max(8, min(12, int(value)))

    def _zoom_font(self, step):
        cur = self.config.get('fontSize', 9)
        new = self._clamp_font_size(cur + step)
        if new == cur:
            return
        self.config['fontSize'] = new
        self.font_main.configure(size=new)
        self._pfx_key = None  # 字号变了，像素测量全部失效，强制重新分屏
        self._save_config()
        self._update_display()
        self.flash_hint(f"🔠 正文字号: {new}pt（Ctrl+滚轮调节，8~12）")

    def set_auto_read(self, sec):
        self.config['autoReadSec'] = sec
        self._save_config()
        self._restart_auto_read()
        self.flash_hint(f"▶ 自动阅读: 每{sec}秒翻屏（悬停/伪装/生成中暂停）" if sec > 0 else "⏸ 自动阅读: 已关闭")

    def _restart_auto_read(self):
        job = getattr(self, '_auto_read_job', None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._auto_read_job = None
        sec = self.config.get('autoReadSec', 0)
        if sec > 0:
            self._auto_read_job = self.root.after(sec * 1000, self._auto_read_tick)

    def _auto_read_paused(self, focused):
        return bool(self.is_boss_key or self.is_generating or self._hovering
                    or focused is self.entry_reply)

    def _auto_read_tick(self):
        self._auto_read_job = None
        sec = self.config.get('autoReadSec', 0)
        if sec <= 0:
            return
        try:
            focused = self.root.focus_get()
        except Exception:
            focused = None
        if not self._auto_read_paused(focused):
            self._turn_page(1, automatic=True)
        self._auto_read_job = self.root.after(sec * 1000, self._auto_read_tick)

    # ---------------- 贴边自动隐藏 ----------------
    DOCK_THRESHOLD = 12
    DOCK_STRIP = 3

    @staticmethod
    def _pick_dock_edge(x, y, w, h, rect, threshold=12):
        """距显示器工作区哪条边最近且 <=threshold 即贴边；否则 None。"""
        ml, mt, mr, mb = rect
        dists = {'left': x - ml, 'right': mr - (x + w), 'top': y - mt, 'bottom': mb - (y + h)}
        edge = min(dists, key=dists.get)
        return edge if dists[edge] <= threshold else None

    @staticmethod
    def _hide_target(edge, x, y, w, h, rect, strip=3):
        """收起后的窗口坐标：沿贴边方向滑出屏外，只留 strip 像素触发条。"""
        ml, mt, mr, mb = rect
        if edge == 'bottom':
            return (x, mb - strip)
        if edge == 'top':
            return (x, mt - h + strip)
        if edge == 'left':
            return (ml - w + strip, y)
        return (mr - strip, y)

    def _monitor_rect(self, window_rect=None):
        """窗口所在显示器的工作区矩形（不含任务栏）；失败回退主屏。"""
        try:
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.windll.user32

            class MONITORINFO(ctypes.Structure):
                _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                            ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]
            if window_rect is None:
                u32.GetParent.argtypes = [wintypes.HWND]
                u32.GetParent.restype = wintypes.HWND
                u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                u32.MonitorFromWindow.restype = wintypes.HANDLE
                child = self.root.winfo_id()
                hmon = u32.MonitorFromWindow(u32.GetParent(child) or child, 2)
            else:
                u32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
                u32.MonitorFromRect.restype = wintypes.HANDLE
                hmon = u32.MonitorFromRect(ctypes.byref(wintypes.RECT(*window_rect)), 2)  # MONITOR_DEFAULTTONEAREST
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
            u32.GetMonitorInfoW.restype = wintypes.BOOL
            if hmon and u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork
                return (r.left, r.top, r.right, r.bottom)
        except Exception:
            pass
        return (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())

    def _eval_dock(self):
        if getattr(self, '_hidden', False) or not self.root.winfo_ismapped():
            return
        self._dock_edge = self._pick_dock_edge(
            self.root.winfo_x(), self.root.winfo_y(), self.width, self.height, self._monitor_rect())
        if self.config.get('autoHide', False) and self._dock_edge and not self._hovering:
            self._schedule_auto_hide()

    def _cancel_slide(self):
        for attr in ('_slide_job', '_hide_job'):
            job = getattr(self, attr, None)
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
            setattr(self, attr, None)

    def _schedule_auto_hide(self):
        if not self.config.get('autoHide', False) or not self._dock_edge:
            return
        job = getattr(self, '_hide_job', None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._hide_job = self.root.after(500, self._auto_hide_now)

    def _auto_hide_now(self):
        self._hide_job = None
        if (not self.config.get('autoHide', False) or self.is_boss_key or self._hovering
                or getattr(self, '_is_resizing', False) or self.config.get('privacyMode', False)
                or getattr(self, '_hidden', False) or not self._dock_edge):
            return
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self._dock_pos = (x, y)
        tx, ty = self._hide_target(self._dock_edge, x, y, self.width, self.height, self._monitor_rect())
        self._hidden = True
        dismiss = getattr(self, '_dismiss_hint', None)
        if callable(dismiss):
            dismiss()
        self._slide_to(tx, ty)

    def _auto_hide_reveal(self):
        if not getattr(self, '_hidden', False):
            return
        self._hidden = False
        pos = getattr(self, '_dock_pos', None)
        if pos:
            self._slide_to(*pos)

    def _slide_to(self, tx, ty):
        self._cancel_slide()

        def step():
            x, y = self.root.winfo_x(), self.root.winfo_y()
            dx, dy = tx - x, ty - y
            if abs(dx) <= 1 and abs(dy) <= 1:
                self._slide_job = None
                self.root.geometry(f"+{tx}+{ty}")
                self._last_geometry = f"{self.width}x{self.height}+{tx}+{ty}"
                return
            nx = x + (dx // 3 if abs(dx) > 2 else (1 if dx > 0 else -1))
            ny = y + (dy // 3 if abs(dy) > 2 else (1 if dy > 0 else -1))
            self.root.geometry(f"+{nx}+{ny}")
            self._last_geometry = f"{self.width}x{self.height}+{nx}+{ny}"
            self._slide_job = self.root.after(12, step)
        self._slide_job = self.root.after(12, step)

    def toggle_auto_hide(self):
        self.config['autoHide'] = not self.config.get('autoHide', False)
        self._save_config()
        if self.config['autoHide']:
            self._eval_dock()
            self.flash_hint("🧲 贴边自动隐藏: 已开启（鼠标移开收起，碰边缘滑出）")
        else:
            self._cancel_slide()
            self._auto_hide_reveal()
            self.flash_hint("🧲 贴边自动隐藏: 已关闭")

    def _apply_theme(self):
        self.container.configure(bg=self.theme['bg'])
        self.row1.configure(bg=self.theme['bg'])
        self.row2.configure(bg=self.theme['row2_bg'])
        self.left_frame.configure(bg=self.theme['bg'])
        self.right_frame.configure(bg=self.theme['bg'])
        self.center_frame.configure(bg=self.theme['bg'])
        self.lbl_branch.configure(bg=self.theme['bg'], fg=self.theme['fg'])
        self.btn_generation.configure(bg=self.theme['bg'])
        self.btn_choices.configure(bg=self.theme['bg'], fg=self.theme['accent'])
        if hasattr(self, 'lbl_right_info'):
            self.lbl_right_info.configure(bg="#252526", fg='#9cdcfe')
        if hasattr(self, 'btn_menu'):
            self.btn_menu.configure(bg=self.theme['bg'], fg=self.theme['fg'])
        if hasattr(self, 'floor_frame'):
            f_bg = "#252526"
            self.floor_frame.configure(bg=f_bg)
            self.lbl_floor.configure(bg=f_bg, fg='#9cdcfe')
            for button in (self.btn_floor_prev, self.btn_floor_next):
                button.configure(bg=f_bg, fg=self.theme['fg'], activebackground=self.theme['bg'],
                                 activeforeground=self.theme['fg'])
        self.lbl_char.configure(fg=self.theme['char'])
        self.lbl_text.configure(bg=self.theme['bg'], fg=self.theme['fg'])
        self.lbl_prefix.configure(bg=self.theme['row2_bg'])
        self.entry_reply.configure(
            bg=self.theme['input_bg'], fg=self.theme['input_fg'],
            insertbackground=self.theme['fg']
        )

    def _set_boss_reply_text(self, text, force=False):
        """伪装态输入框里的假文案（静态占位或歌词）。

        用户一旦开始输入就把控制权交还给他（`_boss_reply_user`），
        否则每秒刷新会把正在打的字冲掉。
        """
        if not force and getattr(self, '_boss_reply_user', False):
            return
        entry = self.entry_reply
        current = entry.get()
        ghost = getattr(self, '_boss_reply_ghost', '')
        if not force and current and current not in BOSS_PLACEHOLDERS and current != ghost:
            return                       # 用户自己的草稿，绝不覆盖
        fitted = self._fit_reply_text(text or '')
        if fitted != current:
            entry.delete(0, tk.END)
            entry.insert(0, fitted)
            entry.xview_moveto(0)        # 光标默认在末尾，会把长句滚掉开头
        self._boss_reply_ghost = fitted

    def _fit_reply_text(self, text):
        """按输入框实际宽度截断加省略号——歌词一行往往比框长。"""
        if not text:
            return text
        width = self.entry_reply.winfo_width()
        if width <= 60:
            return text
        font = getattr(self, '_reply_measure_font', None)
        if font is None:
            try:
                font = tkfont.Font(root=self.root, font=self.font_main)
                self._reply_measure_font = font
            except Exception:
                return text
        limit = width - 14
        if font.measure(text) <= limit:
            return text
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if font.measure(text[:mid] + '…') <= limit:
                low = mid
            else:
                high = mid - 1
        return (text[:low] + '…') if low > 0 else '…'

    def _update_display(self):
        # 老板键进出在此统一收口（本地切换与 WS 同步都会走到）：进入存草稿，退出恢复
        was_boss = getattr(self, '_displayed_boss_key', False)
        refresh = getattr(self, '_refresh_reply_control', None)
        if callable(refresh):
            refresh()
        if self.is_boss_key != was_boss:
            if self.is_boss_key:
                dismiss = getattr(self, '_dismiss_hint', None)
                if callable(dismiss):
                    dismiss()
                current = self.entry_reply.get()
                ghost = getattr(self, '_boss_reply_ghost', '')
                # 输入框里只剩占位/歌词时不算草稿，否则退出伪装会把这行假文案当成用户输入
                self._boss_reply_draft = '' if (current in BOSS_PLACEHOLDERS or (ghost and current == ghost)) else current
            else:
                # 占位文案被改动过就保留用户新输入的内容，只有还是占位原文才恢复草稿
                ghost = getattr(self, '_boss_reply_ghost', '')
                current = self.entry_reply.get()
                if current in BOSS_PLACEHOLDERS or (ghost and current == ghost):
                    self.entry_reply.delete(0, tk.END)
                    draft = getattr(self, '_boss_reply_draft', '')
                    if draft:
                        self.entry_reply.insert(0, draft)
                self._boss_reply_draft = ''
                self._boss_reply_ghost = ''
                self._boss_reply_user = False
            self._displayed_boss_key = self.is_boss_key
        if self.is_boss_key:
            self._close_reply_choices()
            self._update_reply_indicators()
            disguise = self._boss_style()
            self._ensure_boss_chrome()
            live = self._live_disguise_parts(disguise.get('live'))
            branch = (live or {}).get('branch') or disguise['branch']
            text = (live or {}).get('text') or disguise['text']
            right = live['right'] if (live and 'right' in live) else disguise['right']
            # 伪装时这一格是指标（CPU%/页面/时间），不是阅读态的弱提示，必须和正文同亮度
            self.lbl_branch.configure(text=branch, fg=self.theme['fg'])
            if hasattr(self, 'lbl_floor'):
                self.lbl_floor.configure(text="")
            self.lbl_char.configure(text="", bg=self.theme['bg'])
            self.lbl_text.configure(text=text, wraplength=0)
            self.lbl_right_info.configure(text=right)
            self.lbl_prefix.configure(text=disguise['prefix'])
            # 输入框里的假文案：live 皮可以自带（播放器皮显示歌词），否则用主题的静态占位。
            # 只在进入伪装时、空框时、或仍是占位/上一句歌词时才重写，避免冲掉用户草稿。
            reply = (live or {}).get('reply') or disguise['reply']
            if not was_boss:
                self._boss_reply_user = False
                self._boss_reply_ghost = ''
            self._set_boss_reply_text(reply, force=not was_boss)
            self._update_geometry_and_wrap()
            return

        # 退出伪装：把被强制放出来的左右两翼/前缀交还给极简模式自己决定，
        # 楼层导航和 ⋮ 按钮也要还回去
        if getattr(self, '_boss_chrome_forced', False):
            self._boss_chrome_forced = False
            self._apply_layout_and_mode()
        self._set_boss_chrome_extra(False)

        self.lbl_branch.configure(text="⎇ main*", fg='#858585')
        floor_str = f"#{self.floor} ▾" if self.floor >= 0 else "#-- ▾"
        if hasattr(self, 'lbl_floor'):
            self.lbl_floor.configure(text=floor_str)

        self._update_reply_indicators()

        if not self.config.get('minimalMode', False):
            mode = self.config.get('charNameMode', 'compact')
            name = self.char_name
            if mode == 'compact' and len(name) > 6:
                name = name[:5] + "…"
            self.lbl_char.configure(
                text=f"[{name}]:",
                fg=self.theme['char'],
                bg="#1e2e28"
            )

        self._apply_narrow_chrome()
        self.lbl_prefix.configure(text=" >")
        self._update_geometry_and_wrap()
        self._update_reading_view()
        self._schedule_position_save()
