# -*- coding: utf-8 -*-
"""Windows 原生性能采样与 DPI 适配（纯 ctypes，无第三方依赖）。"""

import ctypes
import sys
import time
import tkinter as tk

from .base import LiveFeature, make_menu

try:
    from ctypes import wintypes as _wintypes
except Exception:      # 非 Windows 上只影响性能采样，其余功能照常
    _wintypes = None

# 可勾选的监控项：菜单顺序 = 左翼/正文/右翼的排列顺序
SYSMON_ITEMS = (
    ("cpu", "CPU 使用率"),
    ("mem", "内存"),
    ("gpu", "GPU"),
    ("disk", "磁盘"),
    ("proc", "进程数"),
    ("net", "网速"),
)
DEFAULT_SYSMON_ITEMS = ("cpu", "mem", "gpu", "proc", "net")


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [('CStatus', _wintypes.DWORD), ('doubleValue', ctypes.c_double)]


class _PDH_FMT_ITEM_W(ctypes.Structure):
    _fields_ = [('szName', _wintypes.LPWSTR), ('FmtValue', _PDH_FMT_COUNTERVALUE)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [('dwLength', _wintypes.DWORD), ('dwMemoryLoad', _wintypes.DWORD),
                ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]


def _fmt_rate(bps):
    """字节/秒 → 1.2M 这种短写法。"""
    try:
        bps = float(bps)
    except (TypeError, ValueError):
        return '0B'
    if bps >= 1048576:
        return f"{bps / 1048576:.1f}M"
    if bps >= 1024:
        return f"{bps / 1024:.1f}K"
    return f"{bps:.0f}B"


class SysSampler:
    """性能监控主题的真实数据源：纯 ctypes，不引入 psutil / nvidia-smi。

    - CPU：GetSystemTimes 前后差值（含 idle，busy = total - idle）
    - 内存：GlobalMemoryStatusEx 的 dwMemoryLoad
    - GPU / 磁盘 / 网络 / 进程数：系统 PDH 计数器
        \\GPU Engine(*)\\Utilization Percentage      （只累加 engtype_3D 实例）
        \\PhysicalDisk(_Total)\\% Disk Time
        \\Network Interface(*)\\Bytes Received/sec / Bytes Sent/sec
        \\System\\Processes

    任何一项拿不到就返回 None，由调用方降级显示，绝不让伪装条崩掉。
    """

    PDH_FMT_DOUBLE = 0x00000200
    PDH_MORE_DATA = 0x800007D2   # 第一次问 size 时的正常返回码，不是错误
    NET_SKIP = ('loopback', 'pseudo-interface', 'isatap', 'teredo')

    def __init__(self):
        self._pdh = None
        self._query = None
        self._counters = {}
        self._cpu_prev = None
        self._arr_buf = None      # 复用数组缓冲：GPU Engine 实例上千个，每秒新建 160KB 太浪费
        self._last = {'gpu': None, 'disk': None, 'proc': None, 'net_down': 0.0, 'net_up': 0.0}

    # ---------------- PDH ----------------
    def _pdh_init(self):
        if _wintypes is None:
            return False
        try:
            pdh = ctypes.WinDLL('pdh')
            pdh.PdhOpenQueryW.argtypes = [_wintypes.LPCWSTR, ctypes.c_size_t,
                                          ctypes.POINTER(_wintypes.HANDLE)]
            pdh.PdhOpenQueryW.restype = _wintypes.DWORD
            pdh.PdhAddCounterW.argtypes = [_wintypes.HANDLE, _wintypes.LPCWSTR,
                                           ctypes.c_size_t, ctypes.POINTER(_wintypes.HANDLE)]
            pdh.PdhAddCounterW.restype = _wintypes.DWORD
            pdh.PdhCollectQueryData.argtypes = [_wintypes.HANDLE]
            pdh.PdhCollectQueryData.restype = _wintypes.DWORD
            pdh.PdhGetFormattedCounterValue.argtypes = [
                _wintypes.HANDLE, _wintypes.DWORD, ctypes.c_void_p,
                ctypes.POINTER(_PDH_FMT_COUNTERVALUE)]
            pdh.PdhGetFormattedCounterValue.restype = _wintypes.DWORD
            pdh.PdhGetFormattedCounterArrayW.argtypes = [
                _wintypes.HANDLE, _wintypes.DWORD, ctypes.POINTER(_wintypes.DWORD),
                ctypes.POINTER(_wintypes.DWORD), ctypes.c_void_p]
            pdh.PdhGetFormattedCounterArrayW.restype = _wintypes.DWORD

            query = _wintypes.HANDLE()
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
                return False
            self._pdh, self._query = pdh, query
            for key, path in (
                ('gpu', r'\GPU Engine(*)\Utilization Percentage'),
                ('disk', r'\PhysicalDisk(_Total)\% Disk Time'),
                ('net_in', r'\Network Interface(*)\Bytes Received/sec'),
                ('net_out', r'\Network Interface(*)\Bytes Sent/sec'),
                ('proc', r'\System\Processes'),
            ):
                handle = _wintypes.HANDLE()
                if pdh.PdhAddCounterW(self._query, path, 0, ctypes.byref(handle)) == 0:
                    self._counters[key] = handle
            return bool(self._counters)
        except Exception as err:
            print(f"[SysSampler] PDH 初始化失败: {err}", flush=True)
            self._pdh = None
            return False

    def _pdh_single(self, key):
        handle = self._counters.get(key)
        if handle is None:
            return None
        value = _PDH_FMT_COUNTERVALUE()
        if self._pdh.PdhGetFormattedCounterValue(
                handle, self.PDH_FMT_DOUBLE, None, ctypes.byref(value)) != 0:
            return None
        return float(value.doubleValue) if value.CStatus == 0 else None

    def _pdh_items(self, key):
        handle = self._counters.get(key)
        if handle is None:
            return None
        size, count = _wintypes.DWORD(0), _wintypes.DWORD(0)
        rc = self._pdh.PdhGetFormattedCounterArrayW(
            handle, self.PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if rc not in (0, self.PDH_MORE_DATA) or not size.value:
            return None
        if self._arr_buf is None or len(self._arr_buf) < size.value:
            self._arr_buf = ctypes.create_string_buffer(size.value)
        buf = self._arr_buf
        rc = self._pdh.PdhGetFormattedCounterArrayW(
            handle, self.PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count),
            ctypes.cast(buf, ctypes.c_void_p))
        if rc != 0:
            return None
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_ITEM_W))
        out = []
        for i in range(count.value):
            if items[i].FmtValue.CStatus != 0:
                continue
            out.append((items[i].szName or '', float(items[i].FmtValue.doubleValue)))
        return out

    def _pdh_sum(self, key, only_3d=False):
        items = self._pdh_items(key)
        if items is None:
            return None
        total, seen = 0.0, False
        for name, value in items:
            low = name.lower()
            if only_3d and 'engtype_3d' not in low:
                continue
            if any(skip in low for skip in self.NET_SKIP):
                continue
            total += value
            seen = True
        return total if seen else None

    # ---------------- 单项采样 ----------------
    def _cpu(self):
        try:
            idle, kernel, user = _wintypes.FILETIME(), _wintypes.FILETIME(), _wintypes.FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(
                    ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None

            def ticks(ft):
                return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

            current = (ticks(idle), ticks(kernel) + ticks(user))
            previous, self._cpu_prev = self._cpu_prev, current
            if previous is None:
                return None
            d_idle = current[0] - previous[0]
            d_total = current[1] - previous[1]
            if d_total <= 0:
                return None
            return max(0.0, min(100.0, 100.0 * (1.0 - d_idle / d_total)))
        except Exception:
            return None

    @staticmethod
    def _mem():
        try:
            status = _MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return float(status.dwMemoryLoad)
        except Exception:
            return None

    def read(self):
        """返回一次完整采样；取不到的字段是 None，调用方降级显示。"""
        result = {'cpu': self._cpu(), 'mem': self._mem(),
                  'gpu': None, 'disk': None, 'proc': None,
                  'net_down': 0.0, 'net_up': 0.0}
        if self._pdh is None and not self._pdh_init():
            return result
        try:
            if self._pdh.PdhCollectQueryData(self._query) != 0:
                return result
        except Exception:
            return result

        gpu = self._pdh_sum('gpu', only_3d=True)
        if gpu is not None:
            self._last['gpu'] = max(0.0, min(100.0, gpu))
        disk = self._pdh_single('disk')
        if disk is not None:
            self._last['disk'] = max(0.0, min(100.0, disk))
        proc = self._pdh_single('proc')
        if proc is not None:
            self._last['proc'] = int(round(proc))
        down = self._pdh_sum('net_in')
        if down is not None:
            self._last['net_down'] = max(0.0, down)
        up = self._pdh_sum('net_out')
        if up is not None:
            self._last['net_up'] = max(0.0, up)

        result.update(self._last)
        return result


def normalize_items(raw):
    """配置里的指标列表 → 合法、有序的列表；无效值回默认。"""
    if not isinstance(raw, list):
        return list(DEFAULT_SYSMON_ITEMS)
    picked = [key for key, _label in SYSMON_ITEMS if key in raw]
    return picked or list(DEFAULT_SYSMON_ITEMS)


def format_metric(key, data):
    if key == 'cpu':
        return 'CPU --' if data.get('cpu') is None else f"CPU {data['cpu']:.0f}%"
    if key == 'mem':
        return '内存 --' if data.get('mem') is None else f"内存 {data['mem']:.0f}%"
    if key == 'gpu':
        return 'GPU --' if data.get('gpu') is None else f"GPU {data['gpu']:.0f}%"
    if key == 'disk':
        return '磁盘 --' if data.get('disk') is None else f"磁盘 {data['disk']:.0f}%"
    if key == 'proc':
        return '进程 --' if not data.get('proc') else f"进程 {data['proc']}"
    if key == 'net':
        return f"↓ {_fmt_rate(data.get('net_down', 0))} ↑ {_fmt_rate(data.get('net_up', 0))}"
    return ''


class SysmonFeature(LiveFeature):
    """监控皮：系统采样 + 指标勾选 + 右翼自定义菜单。"""

    key = 'sysmon'
    default_config = {'sysmonItems': list(DEFAULT_SYSMON_ITEMS)}

    _sampler = None

    @classmethod
    def defaults(cls):
        return {'sysmonItems': list(DEFAULT_SYSMON_ITEMS)}

    @classmethod
    def validate(cls, saved):
        raw = saved.get('sysmonItems')
        if isinstance(raw, list):
            return {'sysmonItems': normalize_items(raw)}
        return {}

    @classmethod
    def sampler(cls):
        """惰性创建：不用监控皮时不产生任何系统调用。"""
        if cls._sampler is None:
            cls._sampler = SysSampler()
        return cls._sampler

    def items(self):
        return normalize_items(self.bar.config.get('sysmonItems'))

    def toggle_item(self, key):
        if key not in dict(SYSMON_ITEMS):
            return
        items = self.items()
        if key in items:
            if len(items) == 1:
                self.bar.flash_hint('📊 至少保留一个监控项')
                return
            items.remove(key)
        else:
            items.append(key)
        self.bar.config['sysmonItems'] = [k for k, _label in SYSMON_ITEMS if k in items]
        self.bar._save_config()
        if self.bar.is_boss_key and self.bar._boss_style().get('live') == 'sysmon':
            self.bar._update_display()
        self.bar.flash_hint(f"📊 监控项: {len(self.bar.config['sysmonItems'])} 项")

    def reset_items(self):
        self.bar.config['sysmonItems'] = list(DEFAULT_SYSMON_ITEMS)
        self.bar._save_config()
        if self.bar.is_boss_key and self.bar._boss_style().get('live') == 'sysmon':
            self.bar._update_display()
        self.bar.flash_hint('📊 监控项已恢复默认')

    def warmup(self):
        self.sampler().read()

    def render(self):
        data = self.sampler().read()
        items = self.items()
        values = []
        for key in items:
            if key == 'net':
                continue
            # 没勾磁盘时，GPU 无数据回落磁盘，保持默认观感
            if (key == 'gpu' and data.get('gpu') is None
                    and 'disk' not in items and data.get('disk') is not None):
                values.append(f"磁盘 {data['disk']:.0f}%")
                continue
            values.append(format_metric(key, data))
        return {
            'branch': values[0] if values else '监控',
            'text': '  '.join(values[1:]),   # 两空格省宽度：454px 窄条也放得下
            'right': format_metric('net', data) if 'net' in items else '',
        }

    def menu(self):
        menu = make_menu(self.bar)
        current = self.items()
        for key, label in SYSMON_ITEMS:
            mark = '✓ ' if key in current else '   '
            menu.add_command(
                label=f"{mark}{label}",
                command=self.bar._cmd(lambda k=key: self.toggle_item(k)),
            )
        menu.add_separator()
        menu.add_command(label='恢复默认监控项', command=self.bar._cmd(self.reset_items))
        return menu
