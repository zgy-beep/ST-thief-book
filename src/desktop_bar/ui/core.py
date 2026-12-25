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
from ..paths import (
    PID_NAME, PENDING_NAME, config_path, ensure_data_dir, config_freshness,
    migrate_runtime_files, mark_pending_completed, pending_is_completed,
)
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
        self._bound_client_id = None
        self._bound_chat_id = None
        self._bound_client_protocol = 0
        self._pending_reply = None
        self._pending_reply_job = None
        self._boss_seq = 0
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
            'strictWhitelist': True,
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
        self._restore_pending_reply()
        x, y = self._initial_window_position()
        self._update_geometry_and_wrap(override_x=x, override_y=y)
        self._bind_events()

        self.server = SimpleWebSocketServer(
            WS_HOST, WS_PORT, self._on_ws_message, token=self.bridge_token,
            allowed_origins=self.config.get('allowedOrigins', []),
            on_auth_callback=self._on_ws_authed,
            on_client_event=self._on_ws_client_event,
        )
        self.server.start()
        if self.server.allowed_origins:
            print(f"[WebSocket Server] 额外放行来源: {', '.join(sorted(self.server.allowed_origins))}", flush=True)
        self._restart_auto_read()
        self._start_idle_watch()
        self.root.after(600, self._eval_dock)

    @staticmethod
    def _fallback_config_path():
        home = os.environ.get("HOME") or os.path.expanduser("~")
        return home.rstrip("\\/") + "/.st_thief_bar_config.json"

    def _resolve_config_path_for_load(self):
        """在主配置与 HOME 备用配置之间选择有效且最新的一份。

        来源统一：选定权威根目录后，把另一目录缺失的密钥/待确认事务/位置/PID/热键日志
        复制过来（保留原文件、不覆盖已有文件），后续全部从该根派生。
        """
        path = self.config_file
        fallback = ConfigMixin._fallback_config_path()
        try:
            same = os.path.abspath(path) == os.path.abspath(fallback)
        except Exception:
            same = False
        if same:
            return
        primary_f = config_freshness(path)
        fallback_f = config_freshness(fallback)
        primary_dir = os.path.dirname(os.path.abspath(path))
        fallback_dir = os.path.dirname(os.path.abspath(fallback))
        if fallback_f is not None and (primary_f is None or fallback_f > primary_f):
            self.config_file = fallback
            source_dir, target_dir = primary_dir, fallback_dir
        else:
            self.config_file = path
            source_dir, target_dir = fallback_dir, primary_dir
        if source_dir != target_dir:
            migrate_runtime_files(source_dir, target_dir)

    def _load_config(self):
        ConfigMixin._resolve_config_path_for_load(self)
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
                        if isinstance(saved.get('strictWhitelist'), bool):
                            self.config['strictWhitelist'] = saved['strictWhitelist']
                        if isinstance(saved.get('chinesePunctuation'), bool):
                            self.config['chinesePunctuation'] = saved['chinesePunctuation']
                        self._merge_sync_config({k: saved.get(k) for k in ('tagWhitelist', 'tagBlacklist')})
                        clamp_fs = getattr(self, '_clamp_font_size', None)
                        fs = clamp_fs(saved.get('fontSize')) if callable(clamp_fs) else saved.get('fontSize')
                        if fs is not None:
                            self.config['fontSize'] = fs
                        sec = saved.get('autoReadSec')
                        if isinstance(sec, int) and not isinstance(sec, bool) and 0 <= sec <= 60:
                            self.config['autoReadSec'] = sec
                        clamp_idle = getattr(self, '_clamp_auto_boss', None)
                        idle_sec = clamp_idle(saved.get('autoBossSec')) if callable(clamp_idle) else saved.get('autoBossSec')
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
            'savedAt': time.time(),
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
            'strictWhitelist': self.config.get('strictWhitelist', True),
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
            self._last_save_error = None
            return True
        except Exception as err:
            # 保存失败时绝不静默改用 HOME 备用文件或切换权威位置：
            # 否则配置会去了另一边，而密钥/事务仍留在原目录，造成数据分裂。
            self._last_save_error = err
            print(f"[Save Config Error]: {err}", flush=True)
            return False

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

    def _on_ws_client_event(self, info):
        # WS 客户端线程回调：认证/断开/切换都是异步的，交回 GUI 线程再改绑定状态
        try:
            self.root.after(0, self._apply_client_event, dict(info or {}))
        except Exception:
            pass

    def _apply_client_event(self, info):
        try:
            event = info.get('event')
            cid = info.get('clientId')
            if event in ('client_auth', 'active_changed') and info.get('active'):
                proto = info.get('protocol', 0)
                self._bound_client_protocol = proto if isinstance(proto, int) and not isinstance(proto, bool) and proto > 0 else 0
                if cid != self._bound_client_id:
                    self._bound_client_id = cid
                    self._bound_chat_id = None
                    pending = getattr(self, '_pending_reply', None)
                    if isinstance(pending, dict) and pending.get('target') and pending.get('target') != cid:
                        # 目标标签页变了：草稿仍留在输入框里，但不再沿用旧事务
                        self._cancel_pending_reply_job()
                        self._remove_pending_reply_file(pending, 'cancelled')
                        self._pending_reply = None
                        self.flash_hint("酒馆标签页已切换，草稿已保留，请确认后重新发送")
                self._send_boss_state()
            elif event == 'client_disconnect' and info.get('was_active') and cid == self._bound_client_id:
                self._bound_client_id = None
                self._bound_chat_id = None
                self._bound_client_protocol = 0
                # 待确认草稿保留；未写入前不自动重发，重连后可继续核对
        except Exception as e:
            print(f"[Client Event Error]: {e}", flush=True)
        finally:
            refresh = getattr(self, '_refresh_reply_control', None)
            if callable(refresh):
                refresh()

    def _send_boss_state(self):
        try:
            self.server.broadcast({
                'action': 'boss_state', 'state': bool(self.is_boss_key),
                'seq': getattr(self, '_boss_seq', 0),
            })
        except Exception:
            pass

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

    _BOOL_CONFIG_KEYS = {'minimalMode', 'showUserMessages', 'enableWhitelist', 'filterActions', 'privacyMode', 'pagedReading', 'autoHide', 'strictWhitelist'}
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

    # ---------------- 回复事务（草稿持久化 / 回执确认） ----------------
    def _restore_pending_reply(self):
        """启动时把上次已落盘的未确认事务读回来：草稿回到输入框，状态降级为 unknown。

        重启后原回执已经失联，因此不自动重发，而是保留原 requestId/target 等待用户显式重试；
        同文重发会复用同一个 requestId 与目标，不会产生新请求导致酒馆重复写入。
        """
        pending = None
        try:
            fp = self._pending_reply_file()
            if os.path.isfile(fp):
                with open(fp, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                loaded_rid = loaded.get('requestId') if isinstance(loaded, dict) else None
                if isinstance(loaded_rid, str) and loaded_rid and pending_is_completed(os.path.dirname(fp), loaded_rid):
                    # 已确认/关闭的历史事务：旧备份根残留的 pending 文件不得复活。
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
                    loaded = None
                if (isinstance(loaded, dict) and isinstance(loaded.get('requestId'), str) and loaded['requestId']
                        and isinstance(loaded.get('text'), str) and loaded['text'].strip()
                        and loaded.get('status') in ('sent', 'accepted', 'unknown')):
                    pending = {
                        'requestId': loaded['requestId'],
                        'text': loaded['text'],
                        'target': loaded.get('target') if isinstance(loaded.get('target'), str) else None,
                        'chatId': loaded.get('chatId') if isinstance(loaded.get('chatId'), str) else None,
                        'status': 'unknown',
                        'createdAt': loaded.get('createdAt'),
                    }
        except Exception:
            pending = None
        if pending is None:
            return
        try:
            entry = getattr(self, 'entry_reply', None)
            if entry is not None and not entry.get().strip():
                entry.insert(0, pending['text'])
        except Exception:
            pass
        self._pending_reply = pending
        self._persist_pending_reply(pending)
        self._arm_pending_reply_timeout(pending['requestId'])
        try:
            self.flash_hint("已恢复上次未确认的草稿，重试会复用同一次请求")
        except Exception:
            pass

    def _pending_reply_file(self):
        return os.path.join(os.path.dirname(self.config_file), PENDING_NAME)

    def _persist_pending_reply(self, pending):
        try:
            self._atomic_write_json(self._pending_reply_file(), pending)
            return True
        except Exception:
            return False

    def _remove_pending_reply_file(self, pending=None, outcome='done'):
        fp = self._pending_reply_file()
        p = pending if isinstance(pending, dict) else getattr(self, '_pending_reply', None)
        # 先写完成标记再删除 pending：即使重启/迁移再次扫描到备份根的旧文件，
        # 也不会把已经确认或关闭的草稿重新恢复出来。
        marked = True
        if isinstance(p, dict) and p.get('requestId'):
            try:
                marked = bool(mark_pending_completed(os.path.dirname(fp), p, outcome))
            except Exception:
                marked = False
        if not marked and os.path.isfile(fp):
            # 完成标记落盘失败时，不让 pending 保持"未确认"状态：
            # 改写成终态文件（保留现场），重启时不会再恢复/阻塞新消息。
            try:
                terminal = dict(p) if isinstance(p, dict) else {}
                terminal['status'] = 'terminal'
                terminal['outcome'] = str(outcome or 'done')
                self._atomic_write_json(fp, terminal)
                return
            except Exception:
                pass
        try:
            os.remove(fp)
        except OSError:
            pass

    def _cancel_pending_reply_job(self):
        job = getattr(self, '_pending_reply_job', None)
        root = getattr(self, 'root', None)
        if job is not None and root is not None:
            try:
                root.after_cancel(job)
            except Exception:
                pass
        self._pending_reply_job = None

    def _arm_pending_reply_timeout(self, request_id, delay=8000):
        self._cancel_pending_reply_job()
        root = getattr(self, 'root', None)
        if root is None:
            return
        try:
            self._pending_reply_job = root.after(delay, self._pending_reply_timeout, request_id)
        except Exception:
            self._pending_reply_job = None

    def _pending_reply_timeout(self, request_id):
        self._pending_reply_job = None
        p = getattr(self, '_pending_reply', None)
        if isinstance(p, dict) and p.get('requestId') == request_id and p.get('status') in ('sent', 'accepted'):
            p['status'] = 'unknown'
            self._persist_pending_reply(p)
            self.flash_hint("未收到酒馆确认，草稿已保留；再次发送会复用同一次请求")

    def _handle_reply_result(self, data, info=None):
        rid = data.get('requestId')
        status = data.get('status')
        p = getattr(self, '_pending_reply', None)
        if not isinstance(p, dict) or p.get('requestId') != rid:
            return
        if info is not None and info.get('role') != 'browser':
            return
        if info is not None and p.get('target') and info.get('clientId') and info['clientId'] != p['target']:
            return
        if status == 'accepted':
            if p.get('status') in ('sent', 'unknown'):
                p['status'] = 'accepted'
                self._persist_pending_reply(p)
                self.flash_hint("酒馆已受理，等待写入…")
            return
        if status == 'committed':
            self._cancel_pending_reply_job()
            # 伪装中的占位不等于草稿；只清除与已提交事务完全一致的隐藏草稿。
            if getattr(self, 'is_boss_key', False) and getattr(self, '_boss_reply_draft', '').strip() == p.get('text'):
                self._boss_reply_draft = ''
            try:
                current = self.entry_reply.get().strip()
            except Exception:
                current = None
            if current is None or current == p.get('text'):
                try:
                    self.entry_reply.delete(0, tk.END)
                except Exception:
                    pass
                self._boss_reply_user = False
            self._pending_reply = None
            self._remove_pending_reply_file(p, 'committed')
            self.flash_hint("已写入酒馆并提交生成")
            return
        if status == 'unknown':
            # 酒馆端结果不确定（含事务日志落盘失败）：保留原 requestId 与草稿，
            # 重启后只提示核对，绝不自动重发或产生新请求。
            self._cancel_pending_reply_job()
            p['status'] = 'unknown'
            self._persist_pending_reply(p)
            reason = data.get('reason', '')
            if reason == 'persist_failed':
                self.flash_hint("酒馆端未能保存事务记录，结果未知；草稿已保留，请先核对酒馆记录后再处理")
            else:
                self.flash_hint("酒馆端结果未确认，草稿已保留；请先核对酒馆记录，再次发送会复用同一次请求")
            return
        if status == 'rejected':
            self._cancel_pending_reply_job()
            reason = data.get('reason', '')
            messages = {
                'busy': "酒馆正在生成，草稿已保留，请稍后重试",
                'chat_changed': "酒馆当前聊天已变化，草稿已保留，请确认后重试",
                'write_failed': "写入酒馆失败，草稿已保留，可重试",
                'target_mismatch': "酒馆标签页已变化，草稿已保留，请确认后重试",
                'persist_failed': "酒馆端未能保存事务记录，已拒绝发送；草稿已保留，请检查存储后重试",
            }
            self._pending_reply = None
            self._remove_pending_reply_file(p, 'rejected')
            self.flash_hint(messages.get(reason, "酒馆未接收，草稿已保留，可重试"))

    def _on_ws_message(self, text, info=None):
        # 导航、同步与翻屏都在 GUI 线程更新同一份阅读状态。
        self.root.after(0, self._apply_ws_message, text, info)

    def _apply_ws_message(self, text, info=None):
        try:
            data = json.loads(text)
            action = data.get('action')
            if action == 'reply_result':
                self._handle_reply_result(data, info)
                return
            if action == 'set_boss':
                desired = data.get('state')
                if info is not None and info.get('role') != 'browser':
                    return
                self.toggle_boss(desired if isinstance(desired, bool) else None)
                if data.get('requestId') is not None:
                    self.server.broadcast({
                        'action': 'boss_ack', 'requestId': data.get('requestId'),
                        'state': bool(self.is_boss_key),
                    })
                return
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
                if info is not None and info.get('role') == 'browser':
                    cid = info.get('clientId')
                    if cid and self._bound_client_id and cid != self._bound_client_id:
                        # 旧标签页/观察者的迟到快照，不能改动当前阅读状态
                        return
                    pending = getattr(self, '_pending_reply', None)
                    if (isinstance(pending, dict) and pending.get('status') in ('sent', 'accepted')
                            and pending.get('chatId') and chat_id != pending.get('chatId')):
                        # 回复事务未确认期间，拒绝其他聊天的快照把状态切走
                        return
                    if isinstance(chat_id, str) and chat_id:
                        self._bound_chat_id = chat_id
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
                # 伪装状态只由桌面本地或显式用户操作（set_boss / toggle_boss）改变；
                # 普通 sync 里的 isBossKey 是网页快照，不能解除伪装。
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
