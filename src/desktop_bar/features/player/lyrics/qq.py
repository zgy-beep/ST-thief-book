# -*- coding: utf-8 -*-
"""QQ 音乐歌词来源：关键词搜索 + 按 songmid 取 LRC。

用在「本地缓存里找不到精确 ID」的时候。评分会把同名翻唱压到后面，
但搜索终究不如按 ID 直接取可靠，所以只作兜底。
"""

import html
import urllib.parse

from ...net import json_slice, open_url
from .text import normalize

SEARCH_URL = ('https://c.y.qq.com/soso/fcgi-bin/client_search_cp'
              '?w={keyword}&format=json&n=10&cr=1&new_json=1')
LYRIC_URL = ('https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg'
             '?songmid={mid}&format=json&nobase64=1&g_tk=5381&loginUin=0&hostUin=0'
             '&inCharset=utf8&outCharset=utf-8&notice=0&platform=yqq.json&needNewCode=0')
HEADERS = {'Referer': 'https://y.qq.com/'}


def score_song(song, title, artist):
    """给搜索结果打分：歌名越像、歌手越对，分越高。"""
    name = normalize(song.get('name'))
    want = normalize(title)
    score = 0
    if name and want:
        if name == want:
            score += 10
        elif want in name or name in want:
            score += 5
        else:
            score -= 5
    singers = [normalize(item.get('name')) for item in (song.get('singer') or [])]
    singers = [item for item in singers if item]
    if artist:
        wanted = [normalize(part) for part in str(artist).replace('、', '/').replace(',', '/').split('/')
                  if part.strip()]
        hits = 0
        for singer in singers:
            if any(singer == part or singer in part or part in singer for part in wanted):
                hits += 1
        score += 6 if hits else -3
    return score


def search_song(title, artist):
    """返回 {'mid','interval','name'}；没有足够匹配的结果返回 None。"""
    keyword = f'{title} {artist}'.strip()
    url = SEARCH_URL.format(keyword=urllib.parse.quote(keyword))
    payload = json_slice(open_url(url, timeout=6, headers=HEADERS, prefer_direct=True).decode('utf-8', 'ignore'))
    songs = ((payload.get('data') or {}).get('song') or {}).get('list') or []
    best, best_score = None, None
    for song in songs:
        value = score_song(song, title, artist)
        if best_score is None or value > best_score:
            best, best_score = song, value
    # 分数太低宁可没有歌词，也别显示一首完全不相干的歌
    if not best or (best_score or 0) < 6:
        return None
    return {'mid': best.get('mid'), 'name': best.get('name'), 'interval': best.get('interval')}


def search_mid(title, artist):
    song = search_song(title, artist)
    return song['mid'] if song else None


def fetch_lyric(mid):
    url = LYRIC_URL.format(mid=mid)
    payload = json_slice(open_url(url, timeout=6, headers=HEADERS, prefer_direct=True).decode('utf-8', 'ignore'))
    return html.unescape(payload.get('lyric') or '')
