# -*- coding: utf-8 -*-
"""进程小工具：按 PID 取 exe 名（窗口识别和音频会话都要用）。"""

import ctypes
import time
from ctypes import wintypes

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# 一秒一次的窗口/会话枚举会反复问同一批 PID（Chrome 一个进程几十个窗口），
# 缓存几秒能把每次快照的 OpenProcess 从几百次降到个位数。
CACHE_TTL = 5.0
_CACHE = {}


def process_name(pid):
    """PID → 小写 exe 名；拿不到返回空串。结果缓存 5 秒。"""
    if not pid:
        return ''
    now = time.monotonic()
    cached = _CACHE.get(pid)
    if cached and now - cached[1] < CACHE_TTL:
        return cached[0]
    name = _query(pid)
    if len(_CACHE) > 512:
        _CACHE.clear()
    _CACHE[pid] = (name, now)
    return name


def _query(pid):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ''
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value.rsplit('\\', 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)
    return ''
