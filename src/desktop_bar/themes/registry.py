# -*- coding: utf-8 -*-
"""汇总各分组下的伪装皮，并做字段自检。

新增一套皮：
1. 在 dev/office/media/system 对应目录下新建一个文件，导出 STYLE；
2. 在下面的 _MODULES 里登记（顺序决定菜单与 Alt+T 的循环顺序）。
"""

from .dev import ci, docker, git, maven, npm, pytest, vscode_ts
from .media import lyric, player
from .office import excel, word
from .system import clock, cloud, download, sysmon, ticker

BOSS_GROUPS = [
    ('dev', '开发工具'),
    ('office', '办公软件'),
    ('media', '影音播放'),
    ('system', '系统工具'),
]

# 顺序决定主题菜单与 Alt+T 的循环顺序
_MODULES = (
    vscode_ts, git, maven, npm, docker, pytest, ci,
    word, excel,
    lyric, player,
    sysmon, download, cloud, ticker, clock,
)

_REQUIRED = ('group', 'label', 'branch', 'text', 'right', 'prefix', 'reply')

for _module in _MODULES:
    _style = getattr(_module, 'STYLE', None)
    if not isinstance(_style, dict) or not _style.get('id'):
        raise ValueError(f"伪装皮 {_module.__name__} 缺少 STYLE 或 id")
    _missing = [key for key in _REQUIRED if key not in _style]
    if _missing:
        raise ValueError(f"伪装皮 {_style['id']} 缺少字段: {_missing}")

BOSS_STYLES = {module.STYLE['id']: module.STYLE for module in _MODULES}
if len(BOSS_STYLES) != len(_MODULES):
    raise ValueError("伪装皮 id 重复")

CLOCK_WEATHER = clock.FALLBACK_WEATHER
DEFAULT_BOSS_STYLE = 'vscode-ts'
BOSS_PLACEHOLDERS = frozenset(style['reply'] for style in BOSS_STYLES.values())
BOSS_REPLY_TEXT = BOSS_STYLES[DEFAULT_BOSS_STYLE]['reply']   # 兼容旧名：默认风格的占位文案
