# -*- coding: utf-8 -*-
"""回复输入框、中文标点、选项面板与生成状态提示。"""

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
from ..ws_server import BRIDGE_PROTOCOL_VERSION
from ..themes import BOSS_PLACEHOLDERS


class InputMixin:

    def _watch_reply_ime(self):
        if sys.platform != 'win32':
            return
        import ctypes
        from ctypes import wintypes

        # 观察候选字合成，实际字符仍交给 Tk 和 Windows 输入法处理。
        subclass = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t)
        controls = ctypes.windll.comctl32
        install = controls.SetWindowSubclass
        install.argtypes = [wintypes.HWND, subclass, ctypes.c_size_t, ctypes.c_size_t]
        install.restype = wintypes.BOOL
        remove = controls.RemoveWindowSubclass
        remove.argtypes = [wintypes.HWND, subclass, ctypes.c_size_t]
        remove.restype = wintypes.BOOL
        forward = controls.DefSubclassProc
        forward.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        forward.restype = ctypes.c_ssize_t

        @subclass
        def observe(hwnd, message, wparam, lparam, identifier, _data):
            if message == 0x010D:  # WM_IME_STARTCOMPOSITION
                self._ime_composing = True
            elif message == 0x010E and self._ime_composing:  # WM_IME_ENDCOMPOSITION
                self._ime_composing = False
                self._ime_confirm_until = time.monotonic() + 0.12
            elif message == 0x0008:  # WM_KILLFOCUS
                self._ime_composing = False
            elif message == 0x0082:  # WM_NCDESTROY
                remove(hwnd, observe, identifier)
            return forward(hwnd, message, wparam, lparam)

        if install(self.entry_reply.winfo_id(), observe, 1, 0):
            self._reply_ime_callback = observe

    def _reply_ime_active(self):
        return self._ime_composing or time.monotonic() < self._ime_confirm_until

    def _on_reply_return(self, event):
        if self._reply_ime_active():
            return "break"
        return self._submit_reply()

    def _on_boss_shortcut(self, event):
        if event.widget is self.entry_reply and self._reply_ime_active():
            return "break"
        self.toggle_boss()
        return "break"

    def _insert_reply_punctuation(self, mark):
        if self.entry_reply.selection_present():
            self.entry_reply.delete(tk.SEL_FIRST, tk.SEL_LAST)
        self.entry_reply.insert(tk.INSERT, mark)

    def _on_reply_key(self, event):
        self._release_boss_reply_ghost(event)
        marks = {',': '，', '.': '。', '!': '！', '?': '？', ';': '；', ':': '：',
                 '(': '（', ')': '）', '[': '【', ']': '】', '{': '｛', '}': '｝'}
        mark = marks.get(event.char)
        if mark and not event.state & 0x0004 and self._chinese_punctuation.get() and not self._ime_composing:
            self._insert_reply_punctuation(mark)
            return "break"
        return None

    def _release_boss_reply_ghost(self, event=None):
        """伪装态输入框里是占位文案或歌词：用户真开始输入时先清空，别让他打在假文案后面。"""
        if not getattr(self, 'is_boss_key', False):
            return False
        text = self.entry_reply.get()
        ghost = getattr(self, '_boss_reply_ghost', '')
        if not text:
            return False
        if text not in BOSS_PLACEHOLDERS and text != ghost:
            return False
        # 方向键、Ctrl+C 这类组合键不该清掉这行假文案
        keysym = getattr(event, 'keysym', '') if event is not None else ''
        char = getattr(event, 'char', '') if event is not None else ''
        if event is not None and not (char.isprintable() and char) and keysym not in ('BackSpace', 'Delete'):
            return False
        self.entry_reply.delete(0, tk.END)
        self._boss_reply_user = True
        self._boss_reply_ghost = ''
        return True

    def _save_punctuation_mode(self):
        self.config['chinesePunctuation'] = self._chinese_punctuation.get()
        self._save_config()

    def _popup_reply_menu(self, event):
        menu = tk.Menu(self.entry_reply, tearoff=False)
        for label, virtual_event in (("剪切", "<<Cut>>"), ("复制", "<<Copy>>"), ("粘贴", "<<Paste>>")):
            menu.add_command(label=label, command=lambda name=virtual_event: self.entry_reply.event_generate(name))
        symbols = tk.Menu(menu, tearoff=False)
        symbols.add_checkbutton(label="键入时转换常用标点", variable=self._chinese_punctuation,
                                command=self._save_punctuation_mode)
        symbols.add_separator()
        for mark in "，。！？；：、…—“”‘’（）《》【】｛｝":
            symbols.add_command(label=mark, command=lambda char=mark: self._insert_reply_punctuation(char))
        menu.add_cascade(label="中文标点", menu=symbols)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _apply_generation_status(self, data):
        self.is_generating = bool(data.get('isGenerating', False))
        phase = data.get('generationStatus')
        if phase not in ('idle', 'running', 'complete', 'failed', 'stopped'):
            previous = self._generation_status[2]
            phase = 'running' if self.is_generating else 'complete' if previous == 'running' else previous
        self._can_retry_generation = data.get('canRetryGeneration') is True
        key = (self._chat_id, data.get('generationId'), phase)
        if key == self._generation_status:
            return
        self._generation_status = key
        if self._generation_hint_job is not None:
            self.root.after_cancel(self._generation_hint_job)
            self._generation_hint_job = None
        self._generation_hint = phase if phase != 'idle' else ''
        if phase in ('complete', 'failed', 'stopped'):
            self._generation_hint_job = self.root.after(5200 if phase == 'failed' else 2400,
                                                        self._expire_generation_hint)

    def _expire_generation_hint(self):
        self._generation_hint_job = None
        self._generation_hint = ''
        self._update_reply_indicators()

    def _on_generation_click(self, event):
        if self._generation_hint == 'failed' and self._can_retry_generation and not self.is_boss_key:
            self.action_swipe()
        return "break"

    def _update_reply_indicators(self):
        labels = {
            'running': ("生成中…", "#dcdcaa"),
            'complete': ("生成完成", "#4ec9b0"),
            'failed': ("生成失败 · 重试" if self._can_retry_generation else "生成失败", "#f48771"),
            'stopped': ("已停止", self.theme['fg']),
        }
        if self._generation_hint:
            text, color = labels[self._generation_hint]
            retryable = self._generation_hint == 'failed' and self._can_retry_generation
            self.btn_generation.configure(text=text, fg=color, cursor="hand2" if retryable else "")
        for widget, visible in ((self.btn_generation, self._generation_hint), (self.btn_choices, self.reply_choices)):
            if visible and not self.is_boss_key:
                if not widget.winfo_manager():
                    widget.pack(side=tk.RIGHT, before=self.center_frame, padx=(0, 4))
            elif widget.winfo_manager():
                widget.pack_forget()

    def _close_reply_choices(self):
        if self._choices_window is not None:
            self._choices_window.destroy()
            self._choices_window = None

    def open_reply_choices(self):
        if self.is_boss_key or not self.reply_choices:
            return
        if self._choices_window is not None:
            self._choices_window.lift()
            return
        win = self._choices_window = tk.Toplevel(self.root)
        win.title("回复选项")
        win.transient(self.root)
        win.wm_attributes("-topmost", True)
        win.configure(bg=self.theme['bg'])
        win.protocol("WM_DELETE_WINDOW", self._close_reply_choices)
        win.bind("<Escape>", lambda event: self._close_reply_choices())
        left, top, right, bottom = self._monitor_rect()
        width = min(max(300, self.width), 520, right - left)
        height = min(max(125, len(self.reply_choices) * 44 + 36), 340, bottom - top)
        x = max(left, min(self.root.winfo_x(), right - width))
        bar_y = self.root.winfo_y()
        y = bar_y - height - 4 if bar_y - height - 4 >= top else min(bar_y + self.height + 4, bottom - height)
        win.geometry(f"{width}x{height}+{x}+{max(top, y)}")
        help_text = "选择后填入回复框" if self.config.get('layoutMode') != 'single' else "选择后复制到剪贴板"
        tk.Label(win, text=help_text, bg=self.theme['bg'], fg=self.theme['fg']).pack(anchor="w", padx=10, pady=5)

        canvas = tk.Canvas(win, bg=self.theme['bg'], highlightthickness=0)
        scroll = tk.Scrollbar(win, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        items = tk.Frame(canvas, bg=self.theme['bg'])
        canvas.create_window(0, 0, anchor="nw", window=items)
        items.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
        win.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))
        for choice in self.reply_choices:
            tk.Button(items, text=choice, command=lambda value=choice: self._use_reply_choice(value),
                      font=self.font_main, bg=self.theme['row2_bg'], fg=self.theme['fg'],
                      wraplength=width - 54, anchor="w", justify=tk.LEFT, padx=8, pady=5,
                      bd=0, cursor="hand2").pack(fill=tk.X, padx=8, pady=3)
        win.focus_set()

    def _use_reply_choice(self, choice):
        self._close_reply_choices()
        if self.config.get('layoutMode') == 'single':
            self.root.clipboard_clear()
            self.root.clipboard_append(choice)
            self.flash_hint("已复制选项")
            return
        self._release_boss_reply_ghost()
        draft = self.entry_reply.get()
        caret = self.entry_reply.index(tk.INSERT)
        before = " " if caret > 0 and not draft[caret - 1].isspace() else ""
        after = " " if caret < len(draft) and not draft[caret].isspace() else ""
        self.entry_reply.insert(tk.INSERT, before + choice + after)
        self.entry_reply.focus_set()

    def _submit_reply(self, event=None):
        if self.is_generating:
            return "break"
        text = self.entry_reply.get().strip()
        ghost = getattr(self, '_boss_reply_ghost', '')
        if self.is_boss_key and (text in BOSS_PLACEHOLDERS or (ghost and text == ghost.strip())):
            return
        if not text:
            return "break"
        # 生产环境 __init__ 会显式置 0；测试桩未提供该属性时按未绑定处理（只读）。
        proto = getattr(self, '_bound_client_protocol', 0)
        if proto != BRIDGE_PROTOCOL_VERSION:
            # 混版保护：协议不一致时没有可靠的事务/幂等语义，桌面端只读同步，绝不发送写操作。
            self.flash_hint("桌面端或酒馆脚本协议版本不一致，已停用回复发送；草稿已保留，请同时升级双端后重试")
            return "break"
        pending = getattr(self, '_pending_reply', None)
        if isinstance(pending, dict) and pending.get('text') != text:
            # 上一笔事务尚未确认时，不允许更换文本另开请求覆盖落盘记录
            # （否则旧事务会从持久化记录里消失，慢写入重试可能重复）。
            self.flash_hint("上一笔发送尚未确认，草稿已保留；请先核对酒馆记录或恢复原文本重试同一次请求")
            return "break"
        if isinstance(pending, dict) and pending.get('text') == text:
            status = pending.get('status')
            if status in ('sent', 'unknown'):
                if proto != BRIDGE_PROTOCOL_VERSION:
                    # 旧版页面不支持幂等事务：不能自动重发，否则可能重复写入
                    self.flash_hint("旧版酒馆脚本不支持确认回执，草稿已保留；请升级脚本后重试")
                    return "break"
                # 重复点按/回车：复用同一个 requestId 与目标，由网页端幂等去重
                self._resend_pending_reply()
                return "break"
            if status == 'accepted':
                self.flash_hint("已受理，等待酒馆写入完成…")
                return "break"
        previous_pending = pending
        target = getattr(self, '_bound_client_id', None)
        if not target:
            self.flash_hint("酒馆标签页尚未就绪，草稿已保留")
            return "break"
        chat_id = getattr(self, '_bound_chat_id', None)
        request_id = 'r-' + secrets.token_hex(8)
        payload = {'action': 'reply', 'text': text, 'requestId': request_id, 'target': target}
        if chat_id:
            payload['chatId'] = chat_id
        pending = {
            'requestId': request_id, 'text': text, 'target': target, 'chatId': chat_id,
            'status': 'sent', 'createdAt': time.time(),
        }
        self._pending_reply = pending
        persist = getattr(self, '_persist_pending_reply', None)
        if callable(persist) and persist(pending) is not True:
            # 事务日志未能落盘：安全拒绝发送，草稿保留，避免重启后重复写入。
            self._pending_reply = previous_pending
            self.flash_hint("无法保存发送事务，已停止发送；草稿已保留，请检查存储后重试")
            return "break"
        if self.server.broadcast(payload):
            self.flash_hint("已发送，等待酒馆接收确认…")
            arm = getattr(self, '_arm_pending_reply_timeout', None)
            if callable(arm):
                arm(request_id)
        else:
            pending['status'] = 'unknown'
            if callable(persist):
                persist(pending)
            self.flash_hint("酒馆桥接未连接，草稿已保留")
        return "break"

    def _resend_pending_reply(self):
        pending = getattr(self, '_pending_reply', None)
        if not isinstance(pending, dict):
            return
        if getattr(self, '_bound_client_protocol', 0) != BRIDGE_PROTOCOL_VERSION:
            self.flash_hint("桌面端或酒馆脚本协议版本不一致，无法安全重试；草稿已保留，请同时升级双端")
            return
        try:
            current = self.entry_reply.get().strip()
        except Exception:
            return
        if current != pending.get('text'):
            return
        target = getattr(self, '_bound_client_id', None)
        if not target or target != pending.get('target'):
            self.flash_hint("酒馆标签页已变化，草稿已保留，请确认后重新发送")
            return
        payload = {'action': 'reply', 'text': pending['text'], 'requestId': pending['requestId'],
                   'target': pending['target']}
        if pending.get('chatId'):
            payload['chatId'] = pending['chatId']
        if self.server.broadcast(payload):
            pending['status'] = 'sent'
            persist = getattr(self, '_persist_pending_reply', None)
            if callable(persist):
                persist(pending)
            self.flash_hint("已重发，等待酒馆接收确认…")
            arm = getattr(self, '_arm_pending_reply_timeout', None)
            if callable(arm):
                arm(pending['requestId'])
        else:
            self.flash_hint("酒馆桥接未连接，草稿已保留")
