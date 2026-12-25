# -*- coding: utf-8 -*-
"""python -m desktop_bar 入口：单实例检查 → 启动摸鱼条。"""

import ctypes
import sys

from . import __version__
from .bar import ThiefDesktopBar
from .paths import ensure_data_dir, pid_path


def _existing_instance_alive():
    """已有活着的摸鱼条就返回 True，避免起两个条（双 bind 会把消息投给其中一个）。"""
    try:
        pid = int(pid_path().read_text(encoding="utf-8").strip())
    except Exception:
        return False
    if pid <= 0:
        return False
    if not sys.platform.startswith("win"):
        return False
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259          # STILL_ACTIVE
    except Exception:
        return False


def main():
    if sys.platform.startswith("win"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ensure_data_dir()

    if _existing_instance_alive():
        print("[Thief Bar] 已有实例在运行，本实例直接退出（避免出现两条状态栏）", flush=True)
        return 0

    print(f"""
===================================================
 正在启动 ST-Thief-Book 桌面原生摸鱼状态栏 (v{__version__})
 请在酒馆助手（Tavern Helper）中导入并启用 st-thief-book.json
 快捷操作说明:
   - 鼠标右键点击任意处 : 呼出极简模式/切换楼层/微调透明度等全功能菜单
   - 鼠标左键点击正文   : 整段分屏翻到下一屏（读完整条进入下一楼）
   - 鼠标左键按住拖动   : 随意拖拽移动摸鱼条位置
   - 方向键 ← / →       : 上一屏 / 下一屏 (或 J / K / 滚轮)
   - Ctrl + 滚轮        : 缩放正文字号 (8 ~ 12pt)
   - PageUp / PageDown  : 上一楼 / 下一楼
   - Enter (双行模式)   : 就地输入回复并回车发送
   - Esc                : 一键老板键（秒切纯代码伪装）
   - Alt + T / Y        : 循环切换主题（= 伪装风格，开发 7 / 办公 2 / 影音 2 / 系统 5）
   - 无操作自动伪装     : 设置/右键菜单拖时间滑块，空闲到点自动切伪装
   - Alt + 1 ~ 9        : 快速切换透明度 (15% ~ 100%)
===================================================
""", flush=True)
    ThiefDesktopBar().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
