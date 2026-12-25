# -*- coding: utf-8 -*-
"""桌面 · 时钟天气 伪装皮。"""

# 天气接口失败 / 断网时的兜底文案（真实天气见 desktop_bar.features.clock）
FALLBACK_WEATHER = '多云 18°C   湿度 62%   AQI 42'

STYLE = {
    'id': 'clock',
    'group': 'system',
    'live': 'clock',
    'label': '桌面 · 时钟天气',
    'branch': '14:59',
    'text': '周三 11/26   多云 18°C   湿度 62%   AQI 42',
    'right': '北京',
    'prefix': ' ',
    'reply': '今天 18°C / 9°C  ·  明日有小雨 记得带伞',
}
