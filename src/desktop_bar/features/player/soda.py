# -*- coding: utf-8 -*-
"""汽水音乐（内部代号 Luna）的本地播放队列。

汽水的窗口标题恒为「汽水音乐」，任务栏小组件又是 Chromium 自绘、读不到文本，
但客户端会把播放队列落盘成 `LunaStorage/QueueCache`：`LUNA` 魔数 + gzip 压缩的 JSON，
其中 `lastPlayedKey` 跟着当前曲目走（实测切歌几秒内更新），能取到歌名 / 歌手 / 时长。

这条路径和「任务栏显示歌词」开关无关——用户关掉小组件也照样能读到，
只有在播放的是队列外的单曲、或缓存还没落盘时才会拿不到。
"""

import gzip
import json
import os

MAGIC = b'LUNA'
CACHE_NAME = os.path.join('LunaStorage', 'QueueCache')

CANDIDATE_ROOTS = (
    os.path.join(os.environ.get('APPDATA', ''), 'SodaMusic'),
    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'SodaMusic'),
)


def cache_path():
    """QueueCache 的绝对路径；没装汽水返回 None。测试用 ST_THIEF_SODA_DIR 覆盖。"""
    override = os.environ.get('ST_THIEF_SODA_DIR')
    roots = (override,) if override else CANDIDATE_ROOTS
    for root in roots:
        if not root:
            continue
        path = os.path.join(root, CACHE_NAME)
        if os.path.isfile(path):
            return path
    return None


def _pick(data):
    """从缓存 JSON 里挑出 lastPlayedKey 对应的曲目。"""
    if not isinstance(data, dict):
        return None
    for feed in data.values():
        if not isinstance(feed, dict) or 'playables' not in feed:
            continue
        key = feed.get('lastPlayedKey')
        if not key:
            continue
        for item in feed.get('playables') or []:
            track = item.get('track') or {}
            track_id = track.get('id')
            if item.get('key') != key and (not track_id or 'track-%s' % track_id != key):
                continue
            name = track.get('name')
            if not name:
                continue
            artists = [entry.get('name') for entry in (track.get('artists') or []) if entry.get('name')]
            return {
                'title': name,
                'artist': '/'.join(artists),
                'duration': track.get('duration'),
                'id': track_id,
            }
    return None


class SodaQueue:
    """按 mtime 缓存的队列读取器；每秒调用也只会 stat 一次。"""

    def __init__(self):
        self._stamp = None
        self._track = None

    def _load(self):
        path = cache_path()
        if not path:
            self._stamp, self._track = None, None
            return None
        try:
            stat = os.stat(path)
            stamp = (path, stat.st_mtime, stat.st_size)
        except OSError:
            stamp = None
        if stamp is not None and stamp == self._stamp:
            return self._track

        track = None
        try:
            with open(path, 'rb') as handle:
                raw = handle.read()
            body = raw[len(MAGIC):] if raw.startswith(MAGIC) else raw
            track = _pick(json.loads(gzip.decompress(body).decode('utf-8', 'ignore')))
        except Exception:
            track = None
        self._stamp, self._track = stamp, track
        return track

    def current(self):
        """{'title','artist','duration','id'} 或 None。"""
        return self._load()

    def state(self):
        """给 SystemMedia 用的播放态；没有缓存返回 None。"""
        track = self._load()
        if not track:
            return None
        return {'title': track['title'], 'artist': track['artist'],
                'app': '汽水音乐', 'exe': 'sodamusic.exe', 'playing': True}


_QUEUE = SodaQueue()


def current_track():
    return _QUEUE.current()


def state():
    return _QUEUE.state()
