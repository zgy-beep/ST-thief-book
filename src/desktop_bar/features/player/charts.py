# -*- coding: utf-8 -*-
"""网易云音乐榜单：热歌 / 新歌 / 飙升 / 原创。

只读接口，10 分钟缓存，后台线程加载；菜单打开时没缓存就显示"加载中"。
点榜单里的歌会调起网易云客户端（orpheus://song/<id>），未安装时给出提示。
"""

import json
import threading
import time

from .. import net

# (显示名, 网易云榜单 id)
CHARTS = (
    ('热歌榜', 3778678),
    ('新歌榜', 3779629),
    ('飙升榜', 19723756),
    ('原创榜', 2884035),
)

CHART_URL = 'https://music.163.com/api/playlist/detail?id={chart_id}'


def parse_chart(data, limit=15):
    """网易云 playlist/detail 响应 → [{id, name, artist}]。"""
    result = data.get('result') or {}
    tracks = []
    for item in (result.get('tracks') or [])[:limit]:
        name = (item.get('name') or '').strip()
        if not name:
            continue
        artists = '、'.join(
            artist.get('name', '').strip()
            for artist in (item.get('artists') or [])
            if artist.get('name')
        )
        tracks.append({'id': item.get('id'), 'name': name, 'artist': artists})
    return tracks


class ChartService:
    TTL = 600

    def __init__(self):
        self._lock = threading.Lock()
        self._cache = {}
        self._inflight = set()

    def get(self, chart_id):
        """有缓存返回列表；否则启动后台加载并返回 None。"""
        now = time.time()
        with self._lock:
            cached = self._cache.get(chart_id)
            if cached and cached[0] > now:
                return cached[1]
            if chart_id in self._inflight:
                return None
            self._inflight.add(chart_id)
        threading.Thread(target=self._fetch, args=(chart_id,), daemon=True).start()
        return None

    def _fetch(self, chart_id):
        tracks = None
        try:
            raw = net.open_url(
                CHART_URL.format(chart_id=chart_id),
                prefer_direct=True,
                headers={'Referer': 'https://music.163.com/'},
            )
            tracks = parse_chart(json.loads(raw.decode('utf-8')))
        except Exception as err:
            print(f'[Charts] 榜单加载失败 {chart_id}: {err}', flush=True)
        finally:
            with self._lock:
                self._inflight.discard(chart_id)
                if tracks:
                    self._cache[chart_id] = (time.time() + self.TTL, tracks)
