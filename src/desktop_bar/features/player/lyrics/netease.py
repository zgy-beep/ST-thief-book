# -*- coding: utf-8 -*-
"""读取网易云本地的播放列表，把「歌名 + 歌手」对上歌曲 ID。

客户端本身不提供任何 IPC：桌面歌词窗口是 DirectUI 自绘的（MSAA 子项为 0），
`webdata` 里也没有歌词缓存或播放进度。但 `webdata/file/playingList` 是明文 JSON，
里面存着当前播放列表每一首的 `id` / `duration` / `artists`。

拿到 id 就能查官方歌词接口，得到的 LRC 与客户端里看到的完全一致（带时间轴），
比按关键词搜索靠谱得多——搜索经常先命中翻唱，而按 id 是精确的。

只做读，不写客户端任何文件；文件不存在（没装网易云）时安静返回 None。
"""

import json
import os
import re
import urllib.parse

from ...net import json_slice, open_url

LYRIC_URL = ('https://music.163.com/api/song/lyric'
             '?id={song_id}&lv=1&kv=1&tv=-1&rv=1')
HEADERS = {'Referer': 'https://music.163.com/'}

_CANDIDATE_DIRS = (
    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Netease', 'CloudMusic'),
    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'CloudMusic'),
    os.path.join(os.environ.get('APPDATA', ''), 'Netease', 'CloudMusic'),
    os.path.join(os.environ.get('APPDATA', ''), 'CloudMusic'),
)
_PLAYLIST_NAME = os.path.join('webdata', 'file', 'playingList')


def _norm(text):
    return re.sub(r'[\s()（）\[\]【】《》\-—·.。,，/]', '', str(text or '')).lower()


def playlist_path():
    """找到 playingList 的绝对路径；找不到返回 None。测试可用 ST_THIEF_NETEASE_DIR 覆盖。"""
    override = os.environ.get('ST_THIEF_NETEASE_DIR')
    roots = (override,) if override else _CANDIDATE_DIRS
    for root in roots:
        if not root:
            continue
        path = os.path.join(root, _PLAYLIST_NAME)
        if os.path.isfile(path):
            return path
    return None


class PlaylistIndex:
    """playingList 的轻量索引，按 mtime 判断是否需要重读（这个文件会随歌单变化）。"""

    def __init__(self):
        self._stamp = None
        self._tracks = []

    def _load(self):
        path = playlist_path()
        if not path:
            self._stamp = None
            self._tracks = []
            return self._tracks
        try:
            stat = os.stat(path)
            stamp = (path, stat.st_mtime, stat.st_size)
        except OSError:
            stamp = None
        if stamp and stamp == self._stamp:
            return self._tracks
        tracks = []
        try:
            with open(path, encoding='utf-8', errors='ignore') as handle:
                data = json.load(handle)
            for item in data.get('list') or []:
                track = item.get('track') or {}
                song_id = track.get('id')
                name = track.get('name')
                if not song_id or not name:
                    continue
                artists = [entry.get('name') for entry in (track.get('artists') or []) if entry.get('name')]
                tracks.append({
                    'id': str(song_id),
                    'name': name,
                    'artists': artists,
                    'duration': track.get('duration'),
                })
        except (OSError, ValueError):
            tracks = []
        self._stamp, self._tracks = stamp, tracks
        return tracks

    def find(self, title, artist):
        """按歌名精确 + 歌手匹配；找不到返回 None。"""
        want = _norm(title)
        if not want:
            return None
        wanted = [_norm(part) for part in re.split(r'[/、,&]', str(artist or '')) if part.strip()]
        best, best_score = None, 0
        for track in self._load():
            name = _norm(track['name'])
            if name != want:
                continue
            score = 10
            if wanted:
                names = [_norm(item) for item in track['artists']]
                if any(a == b or a in b or b in a for a in names for b in wanted):
                    score += 6
                else:
                    score += 1        # 同名不同歌手（翻唱）也能用，但排在后面
            if score > best_score:
                best, best_score = track, score
        return best


def fetch_lyric(song_id):
    """按歌曲 ID 取官方 LRC 原文。"""
    url = LYRIC_URL.format(song_id=urllib.parse.quote(str(song_id)))
    # 网易云接口在国内，直连最快；走代理反而容易卡在握手
    raw = open_url(url, timeout=6, headers=HEADERS, prefer_direct=True).decode('utf-8', 'ignore')
    try:
        payload = json_slice(raw)
    except ValueError:
        return ''
    return (payload.get('lrc') or {}).get('lyric') or ''
