# -*- coding: utf-8 -*-
"""歌词文本层：LRC 解析、制作信息过滤、当前行定位。

跟来源无关——QQ 音乐、网易云、以后的汽水音乐都产出 LRC 文本，统一在这里处理。
"""

import re

_META_RE = re.compile(r'^\[(ti|ar|al|by|offset|re|ve|length|kana):', re.I)
_STAMP_RE = re.compile(r'\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]')
# LRC 里混着大量制作信息（"吉他编写：xxx"、"音乐总监：xxx"），有时间轴但不是歌词
_CREDIT_KEYS = ('作词', '作曲', '编曲', '制作', '监制', '总监', '混音', '母带', '吉他',
                '贝斯', '鼓', '打击乐', '键盘', '弦乐', '合声', '合音', '和声', '钢琴',
                '录音', '统筹', '策划', '出品', '发行', '演唱', '原唱', '设计', '编写',
                '配唱', '后期', '助理', '团队', '经纪', '宣传', '妆发', '造型', '摄影',
                '导演', '制片', '视觉', '平面', '词', '曲', 'OP', 'SP')
# 纯英文前缀基本也是制作信息（Program / Guitar / Mixed by）
_CREDIT_EN_RE = re.compile(r'^[A-Za-z][A-Za-z .&/]{0,12}$')


def normalize(text):
    return re.sub(r'[\s()（）\[\]【】《》\-—·.。,，/]', '', str(text or '')).lower()


def is_credit(text):
    for sep in ('：', ':'):
        if sep in text:
            prefix = text.split(sep, 1)[0].strip()
            if not 0 < len(prefix) <= 10:
                continue
            if any(key in prefix for key in _CREDIT_KEYS):
                return True
            if _CREDIT_EN_RE.match(prefix):
                return True
    return False


def _is_title_line(text, title):
    """首句常是「歌名 - 歌手」，不是歌词。有些源不写空格（「泪海(…) -柯以汀」）。"""
    if not title or '-' not in text:
        return False
    core = normalize(re.sub(r'[（(].*?[)）]', '', title))
    if not core:
        return False
    head = text.split(' - ')[0] if ' - ' in text else text
    return normalize(head).startswith(core) and len(text) <= len(title) + 40


def parse_lrc(text, offset_ms=None, title=None):
    """LRC → [(秒, 文本)]，已过滤制作信息、歌名行与同时间点重复行。"""
    text = str(text or '')
    if offset_ms is None:
        match = re.search(r'\[offset:\s*(-?\d+)\s*\]', text, re.I)
        offset_ms = int(match.group(1)) if match else 0
    lines = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or _META_RE.match(stripped):
            continue
        stamps = _STAMP_RE.findall(stripped)
        if not stamps:
            continue
        body = _STAMP_RE.sub('', stripped).strip()
        if not body or is_credit(body) or _is_title_line(body, title):
            continue
        for minute, second, frac in stamps:
            seconds = int(minute) * 60 + int(second)
            if frac:
                seconds += int(frac) / (1000.0 if len(frac) == 3 else 100.0)
            lines.append((round(seconds - offset_ms / 1000.0, 3), body))
    lines.sort(key=lambda item: item[0])

    dedup = []
    for seconds, body in lines:
        # 只去掉「同一时间点重复标注」的行；副歌重复出现在别的时间点是正常的
        if dedup and dedup[-1][1] == body and abs(dedup[-1][0] - seconds) < 0.3:
            continue
        dedup.append((seconds, body))
    return dedup


def current_line(lines, seconds):
    """二分：进度落在哪一句；还没到第一句时返回空串。"""
    if not lines:
        return ''
    low, high, found = 0, len(lines) - 1, ''
    while low <= high:
        mid = (low + high) // 2
        if lines[mid][0] <= seconds:
            found = lines[mid][1]
            low = mid + 1
        else:
            high = mid - 1
    return found


def synth_timeline(text, duration):
    """没有时间轴的纯文本歌词：按行数均分到整首，够用来滚动显示。"""
    bodies = []
    for raw in str(text or '').splitlines():
        body = raw.strip()
        if not body or body.startswith('《') or is_credit(body):
            continue
        if body.startswith('[') and ']' in body:      # 残留的 [ti:] / [ar:]
            continue
        bodies.append(body)
    if not bodies:
        return []
    total = float(duration) if isinstance(duration, (int, float)) and duration > 20 else 240.0
    step = total / (len(bodies) + 1)
    return [(round(step * (index + 1), 3), body) for index, body in enumerate(bodies)]
