# -*- coding: utf-8 -*-
"""歌词服务：来源调度 + 内存/磁盘双层缓存 + 后台线程。

来源优先级（第一个拿到歌词的胜出）：
1. 网易云本地歌单里的精确歌曲 ID → 官方 LRC（带时间轴）
2. QQ 音乐关键词搜索 → songmid → LRC

失败不抛给调用方：拿不到词就返回 []，由界面回落成静态占位文案。
"""

import json
import threading
import time

from ....paths import ensure_data_dir
from . import netease
from .qq import fetch_lyric, search_song
from .text import parse_lrc, synth_timeline

CACHE_NAME = 'lyrics_cache.json'
CACHE_VERSION = 2          # 加了网易云来源后旧缓存作废，重取一次
SUCCESS_TTL = 30 * 24 * 3600      # 歌词基本不变，缓存久一点
FAILURE_TTL = 6 * 3600            # 搜不到的先记 6 小时，避免反复打接口
FAIL_RETRY_SEC = 120              # 网络异常只退避 2 分钟


def resolve_lyrics(title, artist, index=None, app=''):
    """先按本地歌单的歌曲 ID 取官方歌词，失败再退回关键词搜索。

    app 是播放这首歌的客户端：只有网易云在放时，它的本地歌单才有参考价值；
    QQ 音乐 / 汽水音乐放同一首歌时套用网易云的 ID 反而可能拿到别的版本。

    返回 (lines, source)；source 只用于写缓存时留个来路。
    """
    if index is not None and app in ('', '网易云音乐'):
        track = index.find(title, artist)
        if track:
            try:
                raw = netease.fetch_lyric(track['id'])
            except Exception:
                raw = ''
            if raw:
                duration = (track.get('duration') or 0) / 1000.0
                lines = parse_lrc(raw, title=title) or synth_timeline(raw, duration)
                if lines:
                    return lines, 'netease'

    song = search_song(title, artist)
    if song:
        raw = fetch_lyric(song['mid'])
        lines = parse_lrc(raw, title=title)
        if not lines:
            lines = synth_timeline(raw, song.get('interval'))
        if lines:
            return lines, 'qq'
    return [], ''


class LyricsService:
    """按「歌名 + 歌手」取歌词；内存 + 磁盘双层缓存，后台线程请求。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._memory = {}     # key -> [(秒, 文本)]；[] 表示确认没有歌词
        self._failed = {}     # key -> 上次失败时间戳，短时间内不重复请求
        self._pending = set()
        self._disk = None
        self._netease = netease.PlaylistIndex()

    # ---------------- 磁盘缓存 ----------------
    def _cache_file(self):
        return ensure_data_dir() / CACHE_NAME

    def _load_disk(self):
        with self._lock:
            if self._disk is not None:
                return self._disk
            data = {}
            try:
                with open(self._cache_file(), encoding='utf-8') as handle:
                    raw = json.load(handle)
                if isinstance(raw, dict) and isinstance(raw.get('songs'), dict):
                    data = raw['songs']
            except Exception:
                data = {}
            self._disk = data
            return data

    def _store_disk(self, key, lines, source=''):
        data = self._load_disk()
        data[key] = {
            'ver': CACHE_VERSION,
            'at': int(time.time()),
            'src': source or '',
            'lines': [[round(sec, 3), body] for sec, body in lines] if lines else None,
        }
        try:
            with open(self._cache_file(), 'w', encoding='utf-8', newline='\n') as handle:
                json.dump({'version': CACHE_VERSION, 'songs': data}, handle, ensure_ascii=False)
        except OSError:
            pass

    # ---------------- 取歌词 ----------------
    def get(self, title, artist, app=''):
        """返回 [(秒, 文本)]；[] = 确认没有歌词；None = 还在后台取。"""
        title = (title or '').strip()
        artist = (artist or '').strip()
        if not title:
            return []

        key = f'{title}|{artist}'
        with self._lock:
            if key in self._memory:
                return self._memory[key]
            failed_at = self._failed.get(key)
            if failed_at and time.time() - failed_at < FAIL_RETRY_SEC:
                return []

        cached = self._load_disk().get(key)
        if isinstance(cached, dict) and cached.get('ver') == CACHE_VERSION:
            lines = cached.get('lines')
            ttl = SUCCESS_TTL if lines else FAILURE_TTL
            if time.time() - float(cached.get('at') or 0) < ttl:
                parsed = [(float(sec), str(body)) for sec, body in (lines or [])]
                with self._lock:
                    self._memory[key] = parsed
                return parsed

        if not self._start_fetch(key, title, artist, app):
            return None
        with self._lock:
            return self._memory.get(key)

    def _start_fetch(self, key, title, artist, app=''):
        with self._lock:
            if key in self._pending:
                return False
            self._pending.add(key)

        def worker():
            lines = []
            source = ''
            ok = True
            try:
                lines, source = resolve_lyrics(title, artist, self._netease, app)
                self._store_disk(key, lines, source)
            except Exception:
                ok = False
            finally:
                with self._lock:
                    if ok:
                        self._memory[key] = lines
                    else:
                        # 网络抖动不该让「没有歌词」被记住 6 小时，只退避一会儿
                        self._failed[key] = time.time()
                    self._pending.discard(key)

        thread = threading.Thread(target=worker, name='st-thief-lyrics', daemon=True)
        thread.start()
        return True

    def clear(self):
        with self._lock:
            self._memory.clear()
            self._disk = None
