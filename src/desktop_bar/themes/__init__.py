# -*- coding: utf-8 -*-
"""伪装皮包：对外仍导出 BOSS_STYLES / BOSS_GROUPS / BAR_THEMES 等旧名字。

目录按菜单分组：
    themes/dev       开发工具（7）
    themes/office    办公软件（2）
    themes/media     影音播放（2）
    themes/system    系统工具（5）
"""

from .palette import BAR_THEMES
from .registry import (
    BOSS_GROUPS,
    BOSS_PLACEHOLDERS,
    BOSS_REPLY_TEXT,
    BOSS_STYLES,
    CLOCK_WEATHER,
    DEFAULT_BOSS_STYLE,
)

__all__ = [
    'BAR_THEMES',
    'BOSS_GROUPS',
    'BOSS_PLACEHOLDERS',
    'BOSS_REPLY_TEXT',
    'BOSS_STYLES',
    'CLOCK_WEATHER',
    'DEFAULT_BOSS_STYLE',
]
