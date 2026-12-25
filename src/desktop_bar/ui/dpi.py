# -*- coding: utf-8 -*-
"""Windows 高 DPI 适配（必须在 tk.Tk() 之前调用）。"""

import sys


def _enable_dpi_awareness():
    # 必须在 tk.Tk() 之前：PER_MONITOR_AWARE_V2 让 Tk 按真实 DPI 渲染，避免高分屏/副屏被系统位图拉伸模糊
    if not sys.platform.startswith('win'):
        return
    import ctypes
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
