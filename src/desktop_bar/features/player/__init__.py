# -*- coding: utf-8 -*-
"""播放器皮：系统播放器联动 / 本地播放 / 歌词 / 榜单。

对外只暴露 PlayerFeature 和少量工具函数，内部按职责分层：
- feature.py    渲染、菜单、配置、歌词时间轴
- nowplaying.py 读系统播放器（窗口标题 / 进程名）+ 媒体键
- lyrics/       歌词子系统（文本解析 / 来源 / 缓存）
- charts.py     网易云榜单
- audio.py      WASAPI 峰值（判断是否真在出声）
- mci.py        本地 mp3/wav 后台播放
"""

from .audio import AudioProbe
from .charts import CHARTS, ChartService, parse_chart
from .feature import PlayerFeature, fmt_time, parse_name, scan_tracks
from .lyrics import LyricsService, current_line, parse_lrc
from .mci import MciPlayer
from .nowplaying import SystemMedia, looks_like_song

__all__ = [
    'AudioProbe',
    'CHARTS',
    'ChartService',
    'LyricsService',
    'MciPlayer',
    'PlayerFeature',
    'SystemMedia',
    'current_line',
    'fmt_time',
    'looks_like_song',
    'parse_chart',
    'parse_lrc',
    'parse_name',
    'scan_tracks',
]
