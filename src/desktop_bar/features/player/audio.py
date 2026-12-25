# -*- coding: utf-8 -*-
"""系统音频状态（WASAPI，零第三方依赖）。

两件事，都只读、失败就返回 None 让调用方降级：

1. `AudioProbe`：默认输出设备的峰值，判断「整机有没有在出声」；
2. `AudioSessions`：枚举音频会话，判断「**哪个客户端**在出声」。
   窗口标题和峰值的组合不够用：设备峰值是全体混音，别的程序一响，
   暂停中的播放器也会被当成在放——歌词就会自己往前跑；多开时也会选错客户端。
   `IAudioSessionControl::GetState` 直接给出 Active / Inactive / Expired。
"""

import ctypes
import time
from ctypes import (HRESULT, POINTER, Structure, byref, c_float, c_int,
                    c_ubyte, c_ulong, c_ushort, c_void_p)

from .proc import process_name

CLSID_MMDeviceEnumerator = '{BCDE0395-E52F-467C-8E3D-C4579291692E}'
IID_IMMDeviceEnumerator = '{A95664D2-9614-4F35-A746-DE8DB63617E6}'
IID_IAudioMeterInformation = '{C02216F6-8C67-4B5B-9D00-D008E73E0064}'
IID_IAudioSessionManager2 = '{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}'
IID_IAudioSessionControl2 = '{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}'

AUDIO_SESSION_STATE_ACTIVE = 1

CLSCTX_ALL = 23
E_RENDER = 0        # dataFlow: 输出设备
E_CONSOLE = 0       # role: 默认播放设备（eConsole）
E_MULTIMEDIA = 1    # role: 多媒体设备，音乐通常走这个


class _GUID(Structure):
    _fields_ = [
        ('Data1', c_ulong),
        ('Data2', c_ushort),
        ('Data3', c_ushort),
        ('Data4', c_ubyte * 8),
    ]


def _guid(text):
    value = _GUID()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), byref(value))
    return value


def _default_endpoint():
    """默认播放设备（eRender + eMultimedia）；拿不到抛 OSError。"""
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx(None, 0)      # COINIT_MULTITHREADED，重复调用无副作用

    enumerator = c_void_p()
    clsid = _guid(CLSID_MMDeviceEnumerator)
    iid = _guid(IID_IMMDeviceEnumerator)
    hr = ole32.CoCreateInstance(byref(clsid), None, 1, byref(iid), byref(enumerator))
    if hr != 0 or not enumerator:
        raise OSError(f'CoCreateInstance 0x{hr & 0xffffffff:08x}')

    # IMMDeviceEnumerator: IUnknown(0-2) → GetDefaultAudioEndpoint(4)
    table = ctypes.cast(enumerator, POINTER(POINTER(c_void_p))).contents
    get_default = ctypes.WINFUNCTYPE(
        HRESULT, c_void_p, c_int, c_int, POINTER(c_void_p))(table[4])
    device = c_void_p()
    hr = get_default(enumerator, E_RENDER, E_MULTIMEDIA, byref(device))
    if hr != 0 or not device:
        raise OSError(f'GetDefaultAudioEndpoint 0x{hr & 0xffffffff:08x}')
    return device


def _activate(device, interface_id):
    """IMMDevice::Activate(3) 拿指定接口。"""
    device_table = ctypes.cast(device, POINTER(POINTER(c_void_p))).contents
    activate = ctypes.WINFUNCTYPE(
        HRESULT, c_void_p, POINTER(_GUID), c_ulong, c_void_p, POINTER(c_void_p))(device_table[3])
    target = c_void_p()
    iid = _guid(interface_id)
    hr = activate(device, byref(iid), CLSCTX_ALL, None, byref(target))
    if hr != 0 or not target:
        raise OSError(f'Activate 0x{hr & 0xffffffff:08x}')
    return target


class AudioProbe:
    """默认输出设备的实时峰值；拿不到就返回 None。

    实例化失败不抛异常——歌词是锦上添花，绝不能拖累摸鱼条启动。
    """

    def __init__(self):
        self._meter = None
        self._get_peak = None
        self._error = ''
        try:
            self._init_com()
        except Exception as err:      # 无设备 / 非 Windows / COM 被占用
            self._error = f'{type(err).__name__}: {err}'

    def _init_com(self):
        meter = _activate(_default_endpoint(), IID_IAudioMeterInformation)
        # IAudioMeterInformation: IUnknown(0-2) → GetPeakValue(3)
        meter_table = ctypes.cast(meter, POINTER(POINTER(c_void_p))).contents
        self._get_peak = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_float))(meter_table[3])
        self._meter = meter

    @property
    def available(self):
        return self._get_peak is not None

    def peak(self):
        """0.0 ~ 1.0 的峰值；接口不可用返回 None。"""
        if self._get_peak is None:
            return None
        value = c_float()
        try:
            hr = self._get_peak(self._meter, byref(value))
        except Exception:
            return None
        if hr != 0:
            return None
        return float(value.value)

    def is_playing(self, threshold=0.0015):
        """峰值超过阈值就算在出声；探测不可用时返回 None（调用方按「在放」处理）。"""
        value = self.peak()
        if value is None:
            return None
        return value > threshold


class AudioSessions:
    """按进程统计「到底哪个客户端在出声」。

    只看 `IAudioSessionControl::GetState` 不够：汽水暂停时会话仍是 Active，
    只是峰值为 0（实测 state=1 / peak=0.0000），照它判断歌词就会在暂停后继续走。
    对每个会话 QI 出 `IAudioMeterInformation` 读峰值才是准的——
    暂停的会话峰值严格为 0，而正在放的在 0.0x ~ 1.0 之间。

    实例化失败（无设备 / 非 Windows）时 `available` 为 False，`levels()` 返回 None。
    """

    CACHE_TTL = 0.4      # 同一秒内 snapshot 和歌词时间轴都会问，缓存一下避免重复枚举
    ACTIVE_PEAK = 1e-4   # 大于这个值才算在出声；暂停的会话峰值是 0.0000

    def __init__(self):
        self._manager = None
        self._error = ''
        self._cache_at = 0.0
        self._cache = None
        try:
            self._manager = _activate(_default_endpoint(), IID_IAudioSessionManager2)
        except Exception as err:
            self._error = f'{type(err).__name__}: {err}'

    @property
    def available(self):
        return self._manager is not None

    def levels(self):
        """{exe: 峰值}（同一客户端的多个会话取最大值）；接口不可用返回 None。"""
        if self._manager is None:
            return None
        now = time.monotonic()
        if self._cache is not None and now - self._cache_at < self.CACHE_TTL:
            return self._cache
        try:
            value = self._collect()
        except Exception:
            value = None
        self._cache_at, self._cache = now, value
        return value

    def active_exes(self):
        """正在出声的 exe 名集合；接口不可用返回 None。"""
        levels = self.levels()
        if levels is None:
            return None
        return {exe for exe, peak in levels.items() if peak > self.ACTIVE_PEAK}

    def peak(self, exe):
        """指定客户端的峰值；接口不可用返回 None。"""
        levels = self.levels()
        if levels is None:
            return None
        return levels.get((exe or '').lower(), 0.0)

    def _collect(self):
        manager_table = ctypes.cast(self._manager, POINTER(POINTER(c_void_p))).contents
        # IAudioSessionManager2: IUnknown(0-2), GetAudioSessionControl(3), GetSimpleAudioVolume(4),
        #                         GetSessionEnumerator(5)
        get_enumerator = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_void_p))(manager_table[5])
        sessions = c_void_p()
        if get_enumerator(self._manager, byref(sessions)) != 0 or not sessions:
            return None

        enum_table = ctypes.cast(sessions, POINTER(POINTER(c_void_p))).contents
        # IAudioSessionEnumerator: IUnknown(0-2) → GetCount(3), GetSession(4)
        get_count = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_int))(enum_table[3])
        get_session = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_int, POINTER(c_void_p))(enum_table[4])
        control_iid = _guid(IID_IAudioSessionControl2)
        meter_iid = _guid(IID_IAudioMeterInformation)

        count = c_int()
        get_count(sessions, byref(count))
        levels = {}
        for index in range(max(0, count.value)):
            control = c_void_p()
            if get_session(sessions, index, byref(control)) != 0 or not control:
                continue
            control_table = ctypes.cast(control, POINTER(POINTER(c_void_p))).contents
            query = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(_GUID), POINTER(c_void_p))(control_table[0])

            control2 = c_void_p()
            if query(control, byref(control_iid), byref(control2)) != 0 or not control2:
                continue
            control2_table = ctypes.cast(control2, POINTER(POINTER(c_void_p))).contents
            # IAudioSessionControl2: ... → GetProcessId(14)
            get_pid = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_int))(control2_table[14])
            pid = c_int()
            if get_pid(control2, byref(pid)) != 0:
                continue
            name = process_name(pid.value)
            if not name:
                continue

            # 会话本身也能 QI 出峰值表：暂停时严格为 0
            meter = c_void_p()
            peak = 0.0
            if query(control, byref(meter_iid), byref(meter)) == 0 and meter:
                meter_table = ctypes.cast(meter, POINTER(POINTER(c_void_p))).contents
                get_peak = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_float))(meter_table[3])
                value = c_float()
                if get_peak(meter, byref(value)) == 0:
                    peak = float(value.value)
            if peak > levels.get(name, 0.0):
                levels[name] = peak
        return levels


_SESSIONS = None


def sessions():
    """全局会话探测器（惰性创建，COM 初始化不带进模块导入）。"""
    global _SESSIONS
    if _SESSIONS is None:
        _SESSIONS = AudioSessions()
    return _SESSIONS
