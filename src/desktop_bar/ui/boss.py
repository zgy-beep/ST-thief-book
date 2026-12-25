# -*- coding: utf-8 -*-
"""老板键、伪装主题、无操作自动伪装与实时采样。"""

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
from ..themes import BOSS_STYLES, DEFAULT_BOSS_STYLE
from ..features import get_feature


class BossMixin:

    # ---------------- 无操作自动伪装（老板键） ----------------
    AUTO_BOSS_MIN_SEC = 5
    AUTO_BOSS_MAX_SEC = 3600
    AUTO_BOSS_TICK_MS = 1000

    @classmethod
    def _clamp_auto_boss(cls, value):
        # 0 = 关闭；其余夹到 5s ~ 1h，避免误存 1 秒导致刚离开就伪装
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if value <= 0:
            return 0
        return max(cls.AUTO_BOSS_MIN_SEC, min(cls.AUTO_BOSS_MAX_SEC, int(value)))

    @staticmethod
    def _fmt_sec(sec):
        if sec <= 0:
            return "关闭"
        if sec < 60:
            return f"{sec} 秒"
        if sec % 60 == 0:
            return f"{sec // 60} 分钟"
        return f"{sec // 60} 分 {sec % 60} 秒"

    def _auto_boss_seconds(self):
        sec = self.config.get('autoBossSec', 0)
        if isinstance(sec, bool) or not isinstance(sec, int) or sec <= 0:
            return 0
        return sec

    def _start_idle_watch(self):
        """记录最后一次桌面交互，并按秒轮询是否该自动进入伪装。"""
        for seq in ('<Motion>', '<ButtonPress>', '<ButtonRelease>', '<KeyPress>',
                    '<KeyRelease>', '<MouseWheel>', '<FocusIn>', '<Enter>', '<Leave>'):
            try:
                self.root.bind_all(seq, self._note_activity, add='+')
            except tk.TclError:
                pass
        self._note_activity()
        self._idle_tick()

    def _note_activity(self, event=None):
        self._last_activity = time.monotonic()

    @staticmethod
    def _system_idle_seconds():
        # 全系统最后输入时间：人离开桌面就算空闲，不要求鼠标正好停在摸鱼条上
        if not sys.platform.startswith('win'):
            return None
        try:
            import ctypes
            from ctypes import wintypes

            class _LastInputInfo(ctypes.Structure):
                _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]

            info = _LastInputInfo()
            info.cbSize = ctypes.sizeof(_LastInputInfo)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return None
            elapsed_ms = int(ctypes.windll.kernel32.GetTickCount()) - int(info.dwTime)
            return max(0.0, elapsed_ms / 1000.0)
        except Exception:
            return None

    def _idle_seconds(self):
        local = max(0.0, time.monotonic() - self._last_activity)
        system = self._system_idle_seconds()
        if system is None:
            return local
        # 两条时钟取"更大"的那个：摸鱼条自身没交互 / 全系统没输入，任一成立就算离开。
        # 取 min 会被"鼠标路过、防熄屏工具抖一下"永久清零，等于永不触发。
        return max(local, system)

    def _auto_boss_state(self):
        """给倒计时显示、诊断窗口和 WS 查询共用的一份状态快照。"""
        sec = self._auto_boss_seconds()
        local = max(0.0, time.monotonic() - self._last_activity)
        system = self._system_idle_seconds()
        idle = local if system is None else max(local, system)
        blocked = self._auto_boss_blocked()
        hovering = bool(getattr(self, '_hovering', False))
        if self.is_boss_key:
            phase = 'disguised'
        elif sec <= 0:
            phase = 'off'
        elif blocked:
            phase = 'suspended'
        elif hovering:
            phase = 'hovering'
        elif idle >= sec:
            phase = 'due'
        else:
            phase = 'counting'
        return {
            'autoBossSec': sec,
            'localIdle': round(local, 1),
            'systemIdle': None if system is None else round(system, 1),
            'idle': round(idle, 1),
            'remaining': round(max(0.0, sec - idle), 1) if sec else 0.0,
            'phase': phase,
            'blocked': blocked,
            'hovering': hovering,
        }

    def _idle_tick(self):
        self._idle_job = None
        try:
            self._maybe_auto_disguise()
            if self.is_boss_key:
                self._refresh_live_disguise()
        except Exception as err:
            print(f"[Auto Boss] 空闲检查失败: {err}", flush=True)
        try:
            self._idle_job = self.root.after(self.AUTO_BOSS_TICK_MS, self._idle_tick)
        except tk.TclError:
            self._idle_job = None

    def _auto_boss_blocked(self):
        # 设置面板 / 回复候选窗开着时人还在，别抢着伪装
        for attr in ('_settings_win', '_auto_boss_win', '_choices_window'):
            win = getattr(self, attr, None)
            try:
                if win is not None and win.winfo_exists():
                    return True
            except Exception:
                pass
        return False

    def _maybe_auto_disguise(self):
        state = self._auto_boss_state()
        if state['phase'] != 'due':
            return
        # 静默切换：这一刻屏幕上可能正好有人看，弹提示等于自曝
        print(f"[Auto Boss] 无操作 {state['idle']}s（阈值 {state['autoBossSec']}s），自动进入伪装", flush=True)
        self.toggle_boss(True)

    def set_auto_boss(self, sec, announce=True):
        clamped = self._clamp_auto_boss(sec)
        if clamped is None:
            return
        self.config['autoBossSec'] = clamped
        self._save_config()
        self._note_activity()   # 改完立刻重新计时
        if announce:
            if clamped:
                self.flash_hint(f"🙈 无操作自动伪装: {self._fmt_sec(clamped)}后切代码伪装")
            else:
                self.flash_hint("🙈 无操作自动伪装: 已关闭")

    # ---------------- 伪装风格 ----------------
    def _boss_style_id(self):
        style = self.config.get('bossStyle')
        return style if style in BOSS_STYLES else DEFAULT_BOSS_STYLE

    def _boss_style(self):
        return BOSS_STYLES[self._boss_style_id()]

    def set_boss_style(self, style, announce=True):
        if style not in BOSS_STYLES:
            return
        self.config['bossStyle'] = style
        self._save_config()
        if BOSS_STYLES[style].get('live'):
            # 提前喂一次数据：CPU / 网速要前后差值，天气要建缓存，
            # 免得刚按 Esc 的第一秒显示 "CPU --" 或兜底文案
            try:
                feature = get_feature(BOSS_STYLES[style]['live'], self)
                if feature:
                    feature.warmup()
            except Exception:
                pass
        if self.is_boss_key:
            self._update_display()
        if announce:
            self.flash_hint(f"🎨 主题: {BOSS_STYLES[style]['label']}")

    def cycle_boss_style(self, step=1):
        ids = list(BOSS_STYLES)
        try:
            idx = ids.index(self._boss_style_id())
        except ValueError:
            idx = 0
        self.set_boss_style(ids[(idx + step) % len(ids)])

    def cycle_theme(self):
        """主题即伪装风格：Alt+T 在 16 套之间循环，伪装中按了立刻换皮。"""
        self.cycle_boss_style()

    def _live_disguise_parts(self, kind):
        """live 风格交给 features 里对应实现；取不到就返回 None 走静态兜底。"""
        if not kind:
            return None
        feature = get_feature(kind, self)
        if feature is None:
            return None
        try:
            return feature.render()
        except Exception as err:
            print(f"[Disguise] 采样失败，回退静态文案: {err}", flush=True)
        return None

    def _refresh_live_disguise(self):
        """伪装中每秒调一次：只动三个标签，不重排几何，避免闪烁。"""
        disguise = self._boss_style()
        parts = self._live_disguise_parts(disguise.get('live'))
        if not parts:
            return
        for widget, value in ((self.lbl_branch, parts.get('branch')),
                              (self.lbl_text, parts.get('text')),
                              (self.lbl_right_info, parts.get('right'))):
            if value is not None and widget.cget('text') != value:
                widget.configure(text=value)
        # 播放器皮的歌词写在输入框里；取不到歌词就退回主题的静态占位
        reply = parts.get('reply') or disguise.get('reply')
        if reply:
            self._set_boss_reply_text(reply)

    def toggle_boss(self, forced_state=None):
        self.is_boss_key = not self.is_boss_key if forced_state is None else forced_state
        if not self.is_boss_key:
            # 退出伪装就从现在重新计空闲，否则刚按 Esc 又会被立刻判定成"没人"
            self._note_activity()
        self._boss_seq = getattr(self, '_boss_seq', 0) + 1
        self.server.broadcast({'action': 'boss', 'state': bool(self.is_boss_key), 'seq': self._boss_seq})
        self._update_display()
