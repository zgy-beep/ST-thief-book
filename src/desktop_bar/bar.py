# -*- coding: utf-8 -*-
"""桌面摸鱼条：把各功能 mixin 组合成完整窗口。"""

from .ui.boss import BossMixin
from .ui.core import ConfigMixin
from .ui.input import InputMixin
from .ui.layout import LayoutMixin
from .ui.menus import MenuMixin
from .ui.reading import ReadingMixin


class ThiefDesktopBar(ConfigMixin, LayoutMixin, ReadingMixin, MenuMixin, BossMixin, InputMixin):
    """置顶透明状态栏：阅读、回复、伪装、位置记忆。

    方法按职责分散在 ui/ 下的 mixin 中；运行时通过 self 互相调用，MRO 顺序即上面的继承顺序。
    """
