# -*- coding: utf-8 -*-
"""整段分屏、翻页、楼层跳转与阅读进度。"""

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



class ReadingMixin:

    # ---------------- 分页（整句优先，超宽按条宽硬切） ----------------
    STRONG_BREAKS = set("。！？!?…；\n")
    TRAILING_PUNCT = set("。！？!?…；\n，,、；;：:\"'”』」）)")

    def _stream(self):
        return getattr(self, 'stream_text', '') or self.current_sentence

    @staticmethod
    def _accumulate_stream(parts, prev_floor, new_floor, cur_i, sentence):
        """旧版单句载荷拼段：换楼层/回到首句重新开始；同句刷新文本，新句按序插入。
        返回 (parts, 当前句在整段中的字符偏移)。"""
        if new_floor != prev_floor or cur_i <= 1 or not parts:
            parts = [(cur_i, sentence)]
        elif any(k == cur_i for k, _ in parts):
            parts = [(k, sentence if k == cur_i else seg) for k, seg in parts]
        else:
            parts = sorted(parts + [(cur_i, sentence)], key=lambda kv: kv[0])
        offset = sum(len(seg) for k, seg in parts if k < cur_i)
        return parts, offset

    def _compute_pages(self, text, width):
        """把整条消息切成若干屏：先尽量填满宽度；本屏内若有句末标点就自然断在那儿
        （所以自然分段的一屏可以不填满）；没有标点就按宽度硬切，断点始终跟着条宽走。"""
        pages = []
        n = len(text)
        if n == 0:
            return [(0, 0)]
        i = 0
        while i < n:
            end = max(i + 1, self._fitting_end(text, i, width))
            if end < n:
                # ① 本屏内有句末标点 -> 断在句末（自然分段，不必填满）
                cut = -1
                for pos in range(end, i, -1):
                    if text[pos - 1] in self.STRONG_BREAKS:
                        cut = pos
                        break
                if cut > 0:
                    end = cut
                elif (end > i + 1 and text[end] in self.TRAILING_PUNCT
                      and self.font_main.measure(text[end - 1:end + 1]) <= width):
                    # 标点放不下时，把前一个字也移到下一屏。
                    end -= 1
                elif not text[end - 1].isspace() and not text[end].isspace():
                    # 附近有词间空格时，把本来会从中间切开的词移到下一屏。
                    lookback = max(i + 1, end - max(4, (end - i) // 4))
                    for pos in range(end - 1, lookback - 1, -1):
                        if text[pos - 1].isspace() and not text[pos].isspace():
                            end = pos
                            break
            pages.append((i, end))
            i = end
        return pages

    def _page_start_offset(self):
        if not getattr(self, '_pages', None):
            return 0
        idx = max(0, min(self._page_idx, len(self._pages) - 1))
        return self._pages[idx][0]

    def _page_index_for_offset(self, offset):
        pages = getattr(self, '_pages', None) or [(0, 0)]
        for i, (a, b) in enumerate(pages):
            if a <= offset < max(b, a + 1):
                return i
        return len(pages) - 1

    def _render_page(self):
        text = self._stream()
        pages = getattr(self, '_pages', None) or [(0, len(text))]
        a, b = pages[max(0, min(self._page_idx, len(pages) - 1))]
        self.lbl_text.configure(text=text[a:b], wraplength=0, justify=tk.LEFT)

    def _has_more_pages(self):
        return bool(getattr(self, '_pages', None)) and self._page_idx < len(self._pages) - 1

    def _has_prev_pages(self):
        return bool(getattr(self, '_pages', None)) and self._page_idx > 0

    def _progress_text(self):
        base = f"{self.cur_idx}/{self.total_sentences}"
        pages = getattr(self, '_pages', None) or []
        if self.config.get('pagedReading', True) and len(pages) > 1:
            idx = max(0, min(self._page_idx, len(pages) - 1))
            digits = len(str(len(pages)))
            return f"{base} 屏{idx + 1:>{digits}}/{len(pages)}"
        return base

    def toggle_paged_reading(self):
        self.config['pagedReading'] = not self.config.get('pagedReading', True)
        self._save_config()
        self._update_display()
        self.flash_hint("已切换为整段分屏" if self.config['pagedReading'] else "已切换为逐句截断")

    def _truncate_to_width(self, text, max_px):
        """关闭分屏时的单行截断：预留省略号宽度，超出部分以'…'结尾。"""
        if not text:
            return ""
        if self.font_main.measure(text) <= max_px:
            return text
        ellipsis = '…'
        if self.font_main.measure(ellipsis) > max_px:
            return ""
        end = self._fitting_end(text, 0, max_px, suffix=ellipsis)
        return text[:end].rstrip() + ellipsis

    def _fitting_end(self, text, start, width, suffix=''):
        low, high = start, min(len(text), start + 32)
        while self.font_main.measure(text[start:high] + suffix) <= width:
            if high == len(text):
                return high
            low, high = high, min(len(text), start + 2 * (high - start))
        while low <= high:
            mid = (low + high) // 2
            if self.font_main.measure(text[start:mid] + suffix) <= width:
                low = mid + 1
            else:
                high = mid - 1
        return high

    def _update_reading_view(self):
        width = self.lbl_text.winfo_width()
        if width <= 1:
            return  # 初次布局由正文视口的 Configure 事件触发。
        if self.config.get('pagedReading', True):
            stream = self._stream()
            key = (stream, width, self.config.get('fontSize', 9))
            if key != getattr(self, '_pfx_key', None):
                self._pages = self._compute_pages(stream, width)
                self._pfx_key = key
            self._page_idx = self._page_index_for_offset(self._reading_offset)
            self._render_page()
        else:
            text = self._truncate_to_width(self.current_sentence.strip(), width)
            self.lbl_text.configure(text=text, wraplength=0, justify=tk.LEFT)
        self.lbl_right_info.configure(text=self._progress_text())

    def action_next(self):
        self._turn_page(1)

    def action_prev(self):
        self._turn_page(-1)

    def _turn_page(self, delta, automatic=False):
        if self.is_boss_key:
            return
        if self._pending_floor_step is not None:
            if not automatic:
                self._queued_navigation = (self._turn_page, delta)
            return
        if self.config.get('pagedReading', True):
            has_page = self._has_more_pages() if delta > 0 else self._has_prev_pages()
            if has_page:
                self._clear_pending_resume()
                self._page_idx += delta
                self._reading_offset = self._page_start_offset()
                self._update_reading_view()
                self._schedule_position_save()
                return
            if self._has_full_text:
                self._step_floor(delta, automatic=automatic)
                return
        if self.server.broadcast({'action': 'next' if delta > 0 else 'prev'}):
            self._clear_pending_resume()

    def action_floor_prev(self):
        self._step_floor(-1)

    def action_floor_next(self):
        self._step_floor(1)

    def _step_floor(self, delta, automatic=False):
        if self.is_boss_key:
            return
        if self._pending_floor_step is not None:
            if not automatic:
                self._queued_navigation = (self._step_floor, delta)
            return
        self._floor_request_id += 1
        request_id = self._floor_request_id
        request = {'action': 'change_floor', 'delta': delta,
                   'floorRequest': request_id, 'quiet': automatic}
        if self._synced_once:
            request['fromFloor'] = self.floor
        queued = self.server.broadcast(request)
        if queued:
            self._clear_pending_resume()
            self._pending_floor_step = (request_id, delta)
            self._pending_floor_job = self.root.after(1800, self._clear_floor_step)
        elif not automatic:
            self.flash_hint("酒馆桥接未连接")

    def _clear_floor_step(self):
        if self._pending_floor_job is not None:
            self.root.after_cancel(self._pending_floor_job)
        self._pending_floor_job = None
        self._pending_floor_step = None
        self._queued_navigation = None

    def action_follow_latest(self):
        """回到最新楼层：请酒馆端重新跟随末尾，最新楼层没正文时自然回溯到上一个可读楼层。"""
        if self.is_boss_key:
            return
        self._clear_floor_step()
        if self.server.broadcast({'action': 'follow_latest'}):
            self._clear_pending_resume()
        else:
            self.flash_hint("酒馆桥接未连接")

    def action_floor_jump(self, floor):
        if self.is_boss_key:
            return
        try:
            val = int(floor)
            self._clear_floor_step()
            if self.server.broadcast({'action': 'jump_floor', 'floor': val}):
                self._clear_pending_resume()
            else:
                self.flash_hint("酒馆桥接未连接")
        except ValueError:
            pass

    def cycle_char_name_mode(self):
        if self.is_boss_key:
            return
        cur = self.config.get('charNameMode', 'compact')
        if cur == 'compact':
            nxt = 'hidden'
        elif cur == 'hidden':
            nxt = 'full'
        else:
            nxt = 'compact'
        self.config['charNameMode'] = nxt
        self._save_config()
        self.server.broadcast({'action': 'toggle_char_mode'})
        self._update_display()

    def toggle_show_user_messages(self):
        if self.is_boss_key:
            return
        cur = self.config.get('showUserMessages', False)
        self.config['showUserMessages'] = not cur
        self._save_config()
        self.server.broadcast({
            'action': 'update_config',
            'config': {
                'showUserMessages': self.config['showUserMessages']
            }
        })
        hint = "已开启显示用户消息" if self.config['showUserMessages'] else "已隐藏用户消息 (仅阅读AI与小说)"
        self.flash_hint(hint)

    def action_swipe(self):
        if self.is_generating:
            return
        if getattr(self, '_bound_client_protocol', 0) != BRIDGE_PROTOCOL_VERSION:
            self.flash_hint("桌面端与酒馆脚本协议版本不一致，已停用生成/重试；请同时升级双端")
            return
        action = 'retry_generation' if self._can_retry_generation else 'swipe'
        if not self.server.broadcast({'action': action}):
            self.flash_hint("酒馆桥接未连接")

    def action_stop(self):
        if getattr(self, '_bound_client_protocol', 0) != BRIDGE_PROTOCOL_VERSION:
            self.flash_hint("桌面端与酒馆脚本协议版本不一致，已停用生成控制；请同时升级双端")
            return
        self.server.broadcast({'action': 'stop'})
