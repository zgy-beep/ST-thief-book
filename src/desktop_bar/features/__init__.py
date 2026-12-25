# -*- coding: utf-8 -*-
"""live 伪装皮功能注册表。

新增一套需要真实数据的皮：
1. themes 对应分组下加外观（STYLE 里写 live: '<key>'）；
2. 在本目录下新建 <key>.py，实现 LiveFeature 子类；
3. 在这里登记。
"""

from .clock import ClockFeature
from .player import PlayerFeature
from .sysmon import SysmonFeature

FEATURES = {cls.key: cls for cls in (ClockFeature, SysmonFeature, PlayerFeature)}

__all__ = ["FEATURES", "get_feature"]


def get_feature(key, bar):
    """按 STYLE['live'] 取功能实例；None 表示这套皮没有实时数据。"""
    cls = FEATURES.get(key)
    return cls(bar) if cls else None
