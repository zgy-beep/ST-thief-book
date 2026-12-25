# -*- coding: utf-8 -*-
"""配置读写、阅读位置、WebSocket 同步与进程生命周期。"""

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
from ..paths import PID_NAME, config_path, ensure_data_dir
from ..themes import BOSS_STYLES, BOSS_PLACEHOLDERS, DEFAULT_BOSS_STYLE
from ..features import FEATURES
from .dpi import _enable_dpi_awareness
from ..ws_server import WS_HOST, WS_PORT, SimpleWebSocketServer


class ConfigMixin:

    def __init__(self):
        _enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title("VS Code Status Bar")

        self.root.overrideredirect(True)
        self.root.wm_attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.root.quit)
        self.alpha = 0.95
        self.root.wm_attributes("-alpha", self.alpha)

        self.theme_name = 'vscode-dark'
        self.theme = self.THEMES[self.theme_name]
        self.char_name = "AI"
        self.user_name = "User"
        self.current_sentence = "等待酒馆助手连接... (请在酒馆中启用 ST-Thief-Book 脚本)"
        self.cur_idx = 1
        self.total_sentences = 1
        self.floor = 0
        self._chat_id = None
        self.is_boss_key = False
        self.is_generating = False
        self._generation_status = ('idle', None, 'idle')
        self._generation_hint = ''
        self._generation_hint_job = None
        self._can_retry_generation = False
        self.reply_choices = ()
        self._choices_window = None
        self._ime_composing = False
        self._ime_confirm_until = 0
        self.stream_text = ''
        self._has_full_text = False
        self._reading_offset = 0
        self._pages = []
        self._page_idx = 0
        self._floor_request_id = 0
        self._pending_floor_step = None
        self._pending_floor_job = None
        self._queued_navigation = None
        self._hovering = False
        self._auto_read_job = None
        self._idle_job = None
        self._last_activity = time.monotonic()
        self._pos_save_job = None
        self._resume_floor = None
        self._resume_offset = None
        self._resume_chat_id = None
        self._legacy_width = None
        self._synced_once = False
        self._dock_edge = None
        self._dock_pos = None
        self._hidden = False
        self._slide_job = None
        self._hide_job = None
        self.config = {
            'charNameMode': 'compact',
            'wrapMode': 'wrap',
            'minimalMode': False,
            'layoutMode': 'double',
            'enableWhitelist': True,
            'tagWhitelist': [
                'content', 'output', 'response', 'dialogue', 'story', 'reply', 'text', 'narration', 'message', '正文'
            ],
            'tagBlacklist': [
                'think', 'thought', 'cot', 'scratchpad', 'reasoning', 'analysis', 'plan',
                'internal_monologue', 'system_note', 'thought_process', 'thinking',
                'status', 'bbi_image', 'fox_hugou', 'fox_selc', 'fox_tip', 'so_seq', 'details'
            ],
            'showUserMessages': False,
            'filterActions': False,
            'filterMode': 'pure',
            'pagedReading': True,
            'fontSize': 9,
            'chinesePunctuation': False,
            'autoReadSec': 0,
            'autoHide': False,
            'autoBossSec': 0,
            'bossStyle': DEFAULT_BOSS_STYLE,
        }
        # 各 live 皮自己带默认配置（时钟城市 / 监控项 …），ui 层不硬编码
        for feature_cls in FEATURES.values():
            self.config.update(feature_cls.defaults())

        self.width = 860
        self.height = 68
        self.bridge_token = ''
        # 数据统一落在 <repo>/data（可用 ST_THIEF_DATA_DIR 覆盖）；首次启动会迁移旧文件。
        ensure_data_dir()
        self.config_file = str(config_path())
        self._load_config()
        self._load_or_create_bridge_token()
        self._resume_pos = self._load_position()
        self._saved_window_position = self._load_window_position()

        self.font_main = tkfont.Font(family="Microsoft YaHei UI", size=self.config.get('fontSize', 9))
        self.font_bold = tkfont.Font(family="Microsoft YaHei UI", size=9, weight="bold")
        self.font_mono = tkfont.Font(family="Consolas", size=9)

        self._drag_start_x = 0
        self._drag_start_y = 0
        self._drag_offset_x = 0
        self._drag_offset_y = 0
        self._has_dragged = False
        self._is_resizing = False
        self._resize_mode = None
        self._resize_start_x = 0
        self._resize_start_w = self.width
        self._resize_start_win_x = 0

        self._setup_ui()
        x, y = self._initial_window_position()
        self._update_geometry_and_wrap(override_x=x, override_y=y)
        self._bind_events()

        self.server = SimpleWebSocketServer(
            WS_HOST, WS_PORT, self._on_ws_message, token=self.bridge_token,
            allowed_origins=self.config.get('allowedOrigins', []),
            on_auth_callback=self._on_ws_authed
        )
        self.server.start()
        if self.server.allowed_origins:
            print(f"[WebSocket Server] 额外放行来源: {', '.join(sorted(self.server.allowed_origins))}", flush=True)
        self._restart_auto_read()
        self._start_idle_watch()
        self.root.after(600, self._eval_dock)

    def _load_config(self):
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                    if isinstance(saved, dict):
                        if 'barWidth' in saved and isinstance(saved['barWidth'], (int, float)):
                            self.width = max(360, min(3840, int(saved['barWidth'])))
                        if 'alpha' in saved and isinstance(saved['alpha'], (int, float)):
                            self.alpha = max(0.15, min(1.0, float(saved['alpha'])))
                            self.root.wm_attributes("-alpha", self.alpha)
                        if 'theme' in saved and saved['theme'] in self.THEMES:
                            self.theme_name = saved['theme']
                            self.theme = self.THEMES[self.theme_name]
                        for k in ['minimalMode', 'layoutMode', 'charNameMode', 'wrapMode',
                                  'showUserMessages', 'enableWhitelist',
                                  'filterActions', 'filterMode', 'allowedOrigins', 'pagedReading', 'autoHide']:
                            if k in saved:
                                self.config[k] = saved[k]
                        if isinstance(saved.get('chinesePunctuation'), bool):
                            self.config['chinesePunctuation'] = saved['chinesePunctuation']
                        self._merge_sync_config({k: saved.get(k) for k in ('tagWhitelist', 'tagBlacklist')})
                        fs = self._clamp_font_size(saved.get('fontSize'))
                        if fs is not None:
                            self.config['fontSize'] = fs
                        sec = saved.get('autoReadSec')
                        if isinstance(sec, int) and not isinstance(sec, bool) and 0 <= sec <= 60:
                            self.config['autoReadSec'] = sec
                        idle_sec = self._clamp_auto_boss(saved.get('autoBossSec'))
                        if idle_sec is not None:
                            self.config['autoBossSec'] = idle_sec
                        if saved.get('bossStyle') in BOSS_STYLES:
                            self.config['bossStyle'] = saved['bossStyle']
                        for feature_cls in FEATURES.values():
                            self.config.update(feature_cls.validate(saved))
        except Exception as e:
            print(f"[Load Config Error]: {e}", flush=True)

    def _load_or_create_bridge_token(self):
        # 密钥独立于 config 存放：config 会进 git，密钥不能跟着泄露
        self.token_file = os.path.join(os.path.dirname(self.config_file), 'thief_bar_bridge.token')
        try:
            if os.path.exists(self.token_file):
                with open(self.token_file, 'r', encoding='utf-8') as f:
                    self.bridge_token = f.read().strip()
        except Exception:
            pass
        if not self.bridge_token:
            self.bridge_token = secrets.token_hex(16)
            try:
                self._atomic_write_text(self.token_file, self.bridge_token)
            except Exception as err:
                print(f"[Bridge Token] 写入密钥文件失败（本次会话仍可使用）: {err}", flush=True)

    @staticmethod
    def _atomic_write_text(path, text):
        tmp = path + '.tmp'
        # newline='\n'：Windows 上也不要把 LF 变成 CRLF，否则每次保存都整文件 diff
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    @classmethod
    def _atomic_write_json(cls, path, data):
        cls._atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))

    def _save_config(self):
        data = {
            'barWidth': self.width,
            'alpha': self.alpha,
            'theme': self.theme_name,
            'minimalMode': self.config.get('minimalMode', False),
            'layoutMode': self.config.get('layoutMode', 'double'),
            'charNameMode': self.config.get('charNameMode', 'compact'),
            'wrapMode': self.config.get('wrapMode', 'wrap'),
            'showUserMessages': self.config.get('showUserMessages', False),
            'enableWhitelist': self.config.get('enableWhitelist', True),
            'tagWhitelist': self.config.get('tagWhitelist', []),
            'tagBlacklist': self.config.get('tagBlacklist', []),
            'filterActions': self.config.get('filterActions', False),
            'filterMode': self.config.get('filterMode', 'pure'),
            'allowedOrigins': self.config.get('allowedOrigins', []),
            'pagedReading': self.config.get('pagedReading', True),
            'fontSize': self.config.get('fontSize', 9),
            'chinesePunctuation': self.config.get('chinesePunctuation', False),
            'autoReadSec': self.config.get('autoReadSec', 0),
            'autoHide': self.config.get('autoHide', False),
            'autoBossSec': self.config.get('autoBossSec', 0),
            'bossStyle': self.config.get('bossStyle', DEFAULT_BOSS_STYLE)
        }
        # 各 live 皮的配置（时钟城市 / 监控项 …）自动落盘；新增 feature 不用改这里
        for feature_cls in FEATURES.values():
            for key in feature_cls.defaults():
                if key in self.config:
                    data[key] = self.config[key]
        try:
            self._atomic_write_json(self.config_file, data)
        except Exception:
            try:
                home_cfg = os.path.join(os.path.expanduser("~"), ".st_thief_bar_config.json")
                self._atomic_write_json(home_cfg, data)
                self.config_file = home_cfg
            except Exception as err:
                print(f"[Save Config Error]: {err}", flush=True)

    # ---------------- 阅读位置记忆 ----------------
    @staticmethod
    def _validate_position(data):
        if not isinstance(data, dict):
            return None
        f, c, o = data.get('floor'), data.get('curIdx'), data.get('pageOffset')
        for v, lo, hi in ((f, 0, 100000), (c, 1, 100000), (o, 0, 10000000)):
            if isinstance(v, bool) or not isinstance(v, int) or not (lo <= v <= hi):
                return None
        pos = {'floor': f, 'curIdx': c, 'pageOffset': o}
        chat_id = data.get('chatId')
        if isinstance(chat_id, str) and 0 < len(chat_id) <= 512:
            pos['chatId'] = chat_id
        return pos

    def _position_file(self):
        return os.path.join(os.path.dirname(self.config_file), 'thief_bar_position.json')

    def _load_position(self):
        try:
            with open(self._position_file(), 'r', encoding='utf-8') as f:
                return self._validate_position(json.load(f))
        except Exception:
            return None

    def _window_position_file(self):
        return os.path.join(os.path.dirname(self.config_file), 'thief_bar_window_position.json')

    def _load_window_position(self):
        try:
            with open(self._window_position_file(), 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        if isinstance(data, dict):
            x, y = data.get('x'), data.get('y')
            if all(type(n) is int and abs(n) <= 1_000_000 for n in (x, y)):
                return x, y
        return None

    def _initial_window_position(self):
        if self._saved_window_position is None:
            return (max(0, (self.root.winfo_screenwidth() - self.width) // 2),
                    max(0, self.root.winfo_screenheight() - self.height - 45))
        x, y = self._saved_window_position
        left, top, right, bottom = self._monitor_rect((x, y, x + self.width, y + self.height))
        if min(x + self.width, right) - max(x, left) < min(self.width, 80):
            x = max(left, min(x, right - self.width))
        if min(y + self.height, bottom) - max(y, top) < min(self.height, 12):
            y = max(top, min(y, bottom - self.height))
        return x, y

    def _save_window_position(self):
        if not self.root.winfo_ismapped():
            return
        if self._dock_pos is not None and (self._hidden or self._slide_job is not None):
            position = self._dock_pos
        else:
            position = (self.root.winfo_x(), self.root.winfo_y())
        if position == self._saved_window_position:
            return
        x, y = position
        try:
            self._atomic_write_json(self._window_position_file(), {'x': x, 'y': y})
        except OSError as err:
            print(f"[Save Window Position] {err}")
            return
        self._saved_window_position = position

    def _schedule_position_save(self):
        if self._pos_save_job is None:
            self._pos_save_job = self.root.after(350, self._save_position_now)

    def _save_position_now(self):
        self._pos_save_job = None
        # 握手中的临时首屏不能覆盖磁盘上已保存的位置。
        if not self._synced_once or self._resume_offset is not None:
            return
        pos = self._current_position()
        if pos is None or pos == self._resume_pos:
            return
        try:
            self._atomic_write_json(self._position_file(), pos)
        except OSError as err:
            print(f"[Save Reading Position] {err}")
            return
        self._resume_pos = pos

    def _current_position(self):
        offset = self._reading_offset if self.config.get('pagedReading', True) else 0
        return self._validate_position({
            'floor': self.floor, 'curIdx': self.cur_idx, 'pageOffset': offset, 'chatId': self._chat_id
        })

    def _on_ws_authed(self):
        # WS 客户端线程回调：只做向 GUI 线程的 marshaling
        self.root.after(0, self._request_resume)

    def _request_resume(self):
        self.server.broadcast({'action': 'set_window_width', 'barWidth': self.width})
        if self._synced_once and self._resume_offset is None:
            if self._pos_save_job is not None:
                self.root.after_cancel(self._pos_save_job)
            self._save_position_now()
        pos = self._resume_pos if self._resume_offset is not None or not self._synced_once else self._current_position()
        if not pos:
            return
        resume = {'action': 'resume', 'floor': pos['floor'], 'curIdx': pos['curIdx']}
        if 'chatId' in pos:
            resume['chatId'] = pos['chatId']
        if self.server.broadcast(resume):
            self._resume_floor = pos['floor']
            self._resume_offset = pos['pageOffset']
            self._resume_chat_id = pos.get('chatId')

    def _clear_pending_resume(self):
        self._resume_floor = None
        self._resume_offset = None
        self._resume_chat_id = None

    _BOOL_CONFIG_KEYS = {'minimalMode', 'showUserMessages', 'enableWhitelist', 'filterActions', 'privacyMode', 'pagedReading', 'autoHide'}
    _ENUM_CONFIG_KEYS = {
        'layoutMode': {'single', 'double'},
        'charNameMode': {'compact', 'hidden', 'full'},
        'wrapMode': {'wrap', 'single'},
        'filterMode': {'pure', 'regex'}
    }

    @staticmethod
    def _clean_tag_list(tags):
        cleaned = []
        for tag in tags[:100]:
            if not isinstance(tag, str) or len(tag) > 1024:
                continue
            while (decoded := unescape(tag)) != tag:
                tag = decoded
            tag = re.sub(r'^[<\[]+\s*/?|/?\s*[>\]]+$', '', tag.strip()).strip().lower()
            if 0 < len(tag) <= 64 and tag not in cleaned:
                cleaned.append(tag)
        return cleaned

    def _merge_sync_config(self, incoming):
        for k, v in incoming.items():
            if k in self._BOOL_CONFIG_KEYS and isinstance(v, bool):
                self.config[k] = v
            elif k in self._ENUM_CONFIG_KEYS and isinstance(v, str) and v in self._ENUM_CONFIG_KEYS[k]:
                self.config[k] = v
            elif k in ('tagWhitelist', 'tagBlacklist') and isinstance(v, list):
                self.config[k] = self._clean_tag_list(v)

    def _on_ws_message(self, text):
        # 导航、同步与翻屏都在 GUI 线程更新同一份阅读状态。
        self.root.after(0, self._apply_ws_message, text)

    def _apply_ws_message(self, text):
        try:
            data = json.loads(text)
            action = data.get('action')
            if action == 'toggle_minimal_mode':
                if 'minimalMode' in data:
                    self.config['minimalMode'] = bool(data['minimalMode'])
                else:
                    self.config['minimalMode'] = not self.config.get('minimalMode', False)
                self._save_config()
                self._apply_layout_and_mode()
                self._update_display()
                return
            elif action == 'toggle_privacy_mode':
                if 'privacyMode' in data:
                    self.config['privacyMode'] = bool(data['privacyMode'])
                else:
                    self.config['privacyMode'] = not self.config.get('privacyMode', False)
                self._save_config()
                if not self.config['privacyMode']:
                    self.root.after(0, lambda: self.root.wm_attributes("-alpha", self.alpha))
                else:
                    self.root.after(50, self._check_privacy_mouse_leave)
                return
            elif action == 'toggle_layout_mode':
                if 'layoutMode' in data:
                    self.config['layoutMode'] = data['layoutMode']
                else:
                    cur = self.config.get('layoutMode', 'double')
                    self.config['layoutMode'] = 'single' if cur == 'double' else 'double'
                self._save_config()
                self._apply_layout_and_mode()
                self._update_display()
                return
            elif action == 'set_window_width':
                width = data.get('barWidth')
                if not self._is_resizing and type(width) is int and 360 <= width <= 3840:
                    self.set_window_width(width)
                return
            elif action == 'toggle_boss':
                # 托盘助手的全局老板键走这条：不带 bossKey 就翻转，带了就按指定状态（幂等）
                forced = data.get('bossKey')
                self.toggle_boss(forced if isinstance(forced, bool) else None)
                return
            elif action == 'set_auto_boss':
                self.set_auto_boss(data.get('sec'), announce=False)
                self.server.broadcast({'action': 'auto_boss_state', **self._auto_boss_state()})
                return
            elif action == 'query_auto_boss':
                self.server.broadcast({'action': 'auto_boss_state', **self._auto_boss_state()})
                return
            elif action == 'set_boss_style':
                self.set_boss_style(data.get('style'), announce=False)
                self.server.broadcast({'action': 'boss_style', 'style': self._boss_style_id()})
                return
            elif action == 'query_boss_style':
                self.server.broadcast({'action': 'boss_style', 'style': self._boss_style_id()})
                return

            if data.get('type') == 'sync':
                new_sentence = data.get('currentSentence', '')
                new_floor = data.get('floor', 0)
                new_cur = data.get('curIdx', 1)
                chat_id = data.get('chatId', self._chat_id)
                chat_changed = chat_id != self._chat_id
                self._chat_id = chat_id
                if chat_changed:
                    self._clear_floor_step()
                floor_changed = new_floor != self.floor
                nav_changed = chat_changed or floor_changed or new_cur != self.cur_idx
                page_edge = data.get('pageEdge')
                queued_navigation = None
                if self._pending_floor_step is not None:
                    request_id, direction = self._pending_floor_step
                    reply_id = data.get('floorRequest')
                    # 旧版桥接没有请求标识，按楼层变动方向识别这次响应。
                    legacy_reply = ('floorRequest' not in data and floor_changed
                                    and (new_floor - self.floor) * direction > 0)
                    if reply_id == request_id or legacy_reply:
                        if legacy_reply and page_edge is None:
                            page_edge = 'last' if direction < 0 else 'first'
                        queued_navigation = self._queued_navigation
                        self._clear_floor_step()
                full_text = data.get('fullText')
                self._has_full_text = isinstance(full_text, str)
                if self._has_full_text:
                    self._stream_parts = None
                    self.stream_text = full_text
                    if floor_changed and page_edge == 'last':
                        self._reading_offset = max(0, len(full_text) - 1)
                    elif page_edge == 'first':
                        self._reading_offset = 0
                    elif nav_changed:
                        offset = data.get('sentenceOffset')
                        self._reading_offset = offset if type(offset) is int and offset >= 0 else 0
                else:
                    # 旧版桥接只同步单句，继续累计已收到的句子。
                    parts = getattr(self, '_stream_parts', None) or []
                    cur_i = new_cur if isinstance(new_cur, int) else 1
                    prev_floor = self.floor if not chat_changed else None
                    parts, offset = self._accumulate_stream(parts, prev_floor, new_floor, cur_i, new_sentence)
                    self._stream_parts = parts
                    self.stream_text = ''.join(seg for _, seg in parts)
                    if nav_changed:
                        self._reading_offset = offset
                resume_floor = data.get('resumeFloor', new_floor)
                if self._resume_offset is not None:
                    same_chat = self._resume_chat_id is None or self._resume_chat_id == chat_id
                    if (same_chat and new_floor == self._resume_floor and page_edge != 'last'
                            and (resume_floor == self._resume_floor or nav_changed or page_edge == 'first')):
                        self._reading_offset = self._resume_offset
                    if resume_floor == self._resume_floor:
                        self._clear_pending_resume()
                self.char_name = data.get('charName', 'AI')
                self.user_name = data.get('userName', 'User')
                self.floor = new_floor
                self.cur_idx = new_cur
                self.total_sentences = data.get('totalSentences', 1)
                self.current_sentence = new_sentence
                self.is_boss_key = data.get('isBossKey', False)
                self._apply_generation_status(data)
                choices = data.get('replyChoices')
                choices = tuple(s for s in choices[:12] if isinstance(s, str) and 0 < len(s) <= 2000) if isinstance(choices, list) else ()
                if chat_changed or floor_changed or choices != self.reply_choices:
                    self._close_reply_choices()
                    self.reply_choices = choices
                config = data.get('config')
                if isinstance(config, dict):
                    old_min = self.config.get('minimalMode')
                    old_layout = self.config.get('layoutMode')
                    self._merge_sync_config(config)
                    if (old_min != self.config.get('minimalMode') or
                        old_layout != self.config.get('layoutMode')):
                        self._apply_layout_and_mode()
                # 旧版用快照同步宽度。记录上次收到的值，普通阅读同步不覆盖本地调整。
                width = config.get('barWidth', data.get('barWidth')) if isinstance(config, dict) else data.get('barWidth')
                if type(width) in (int, float) and 360 <= width <= 3840:
                    previous_width = self._legacy_width
                    self._legacy_width = int(width)
                    if not self._is_resizing and previous_width not in (None, self._legacy_width):
                        self.width = self._legacy_width
                        self._save_config()
                self._synced_once = True
                self._update_display()
                if queued_navigation is not None:
                    command, delta = queued_navigation
                    command(delta)
        except Exception as e:
            print(f"[UI Sync Error]: {e}")

    def _pid_file_path(self):
        return os.path.join(os.path.dirname(self.config_file), PID_NAME)

    def run(self):
        pid_path = self._pid_file_path()
        try:
            with open(pid_path, 'w', encoding='utf-8') as f:
                f.write(str(os.getpid()))
        except Exception:
            pass
        try:
            self.root.mainloop()
        finally:
            if getattr(self, '_idle_job', None):
                try:
                    self.root.after_cancel(self._idle_job)
                except Exception:
                    pass
                self._idle_job = None
            self._save_window_position()
            self._save_position_now()
            for feature_cls in FEATURES.values():
                try:
                    feature_cls(self).close()
                except Exception:
                    pass
            try:
                with open(pid_path, 'r', encoding='utf-8') as f:
                    owner_pid = f.read().strip()
                if owner_pid == str(os.getpid()):
                    os.remove(pid_path)
            except Exception:
                pass
