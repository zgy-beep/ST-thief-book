# -*- coding: utf-8 -*-
"""live 伪装皮的功能接口。

每套需要真实数据的皮（监控 / 时钟 / 以后的行情等）实现一个 LiveFeature 子类，
把「数据获取 + 渲染 + 自定义菜单 + 配置校验」收在同一个模块里，
ui 层只认接口，不认识具体皮。
"""

import tkinter as tk

MENU_BG = '#1e1e1e'
MENU_FG = '#cccccc'
MENU_ACTIVE_BG = '#094771'
MENU_ACTIVE_FG = '#ffffff'


def make_menu(bar):
    """统一右键菜单样式。"""
    return tk.Menu(
        bar.root,
        tearoff=0,
        bg=MENU_BG,
        fg=MENU_FG,
        activebackground=MENU_ACTIVE_BG,
        activeforeground=MENU_ACTIVE_FG,
        font=bar.font_main,
        bd=1,
        relief=tk.SOLID,
    )


def popup_menu(bar, menu, event=None):
    try:
        x = event.x_root if event else bar.root.winfo_pointerx()
        y = event.y_root if event else bar.root.winfo_pointery()
        menu.tk_popup(x, y)
    finally:
        menu.grab_release()


class LiveFeature:
    """一套 live 伪装皮的全部运行时行为。

    子类约定：
    - key:              与 themes 里 STYLE['live'] 对应
    - default_config:   需要持久化的默认配置
    - validate(saved):  从磁盘配置里挑出合法字段，返回 dict
    - render():         返回 {'branch','text','right'}；None 表示回退静态文案
    - menu():           右翼点击菜单（tk.Menu）；None 表示该皮不可自定义
    - settings_row():   设置面板里的一行控件（可选）
    - warmup():         切到这套皮时提前拉一次数据
    """

    key = ''
    default_config = {}

    def __init__(self, bar):
        self.bar = bar

    @classmethod
    def defaults(cls):
        return dict(cls.default_config)

    @classmethod
    def validate(cls, saved):
        return {}

    def render(self):
        return None

    def menu(self):
        return None

    def settings_row(self, parent):
        return None

    def warmup(self):
        pass

    def close(self):
        """程序退出时释放资源（音频设备等）。"""
        pass
