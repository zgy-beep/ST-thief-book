# -*- coding: utf-8 -*-
"""歌词子系统：文本处理 / 来源 / 缓存调度。

对一个歌名，按「本地歌单 ID → 关键词搜索」的优先级拿到 LRC，
再按播放进度算出当前这一行。
"""

from .netease import PlaylistIndex, fetch_lyric as fetch_netease_lyric
from .qq import fetch_lyric, score_song, search_mid, search_song
from .service import CACHE_VERSION, LyricsService, resolve_lyrics
from .text import current_line, normalize, parse_lrc, synth_timeline

__all__ = [
    'LyricsService',
    'PlaylistIndex',
    'CACHE_VERSION',
    'current_line',
    'fetch_lyric',
    'fetch_netease_lyric',
    'normalize',
    'parse_lrc',
    'resolve_lyrics',
    'score_song',
    'search_mid',
    'search_song',
    'synth_timeline',
]
