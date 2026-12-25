# -*- coding: utf-8 -*-
"""读取系统正在播放的媒体（网易云 / QQ音乐 / Spotify / 酷狗 / 酷我）。

零依赖实现：枚举窗口 + 进程名，从窗口标题里解析「歌名 - 歌手」。
控制：发送 Windows 媒体键（播放/暂停、上一首、下一首）。

局限：窗口标题没有进度和精确播放状态；需要进度时可以以后接 winsdk(SMTC) 作为增强后端。
"""

import ctypes
import re
import time
from ctypes import wintypes

from . import audio, soda
from .proc import process_name

user32 = ctypes.WinDLL('user32', use_last_error=True)

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_KEYUP = 0x0002

# 进程名 → 显示名（窗口标题不一定带应用名，用进程兜底）
EXE_APPS = {
    'cloudmusic.exe': '网易云音乐',
    'qqmusic.exe': 'QQ音乐',
    'sodamusic.exe': '汽水音乐',
    'spotify.exe': 'Spotify',
    'kugou.exe': '酷狗音乐',
    'kwmusic.exe': '酷我音乐',
}

# 网页版播放器 / 标题里带应用名的场景
TITLE_HINTS = (
    ('网易云音乐', '网易云音乐'),
    ('QQ音乐', 'QQ音乐'),
    ('汽水音乐', '汽水音乐'),
    ('Soda Music', '汽水音乐'),
    ('Spotify', 'Spotify'),
    ('酷狗音乐', '酷狗音乐'),
    ('酷我音乐', '酷我音乐'),
)

_APP_NAMES = set(EXE_APPS.values()) | {name for _hint, name in TITLE_HINTS}
# 这些是播放器的辅助窗口，不是歌名
_IGNORE_NAMES = _APP_NAMES | {'桌面歌词', '歌词', '迷你播放器', '迷你模式', '正在播放'}
# 系统/框架窗口标题里常见的噪声，避免把 SMTC / GDI+ / IME 窗口当成歌名
_BAD_TITLE_HINTS = ('smtc', 'mediaplayer', 'gdi+', '.exe)', 'msctfime', 'default ime')
# 播放器自己的辅助窗口（歌词窗、右键菜单窗、隐藏的 COM 窗），标题不是歌名
_AUX_TITLE_RE = re.compile(
    r'(dynamiclyric|txmenuwindow|dummy window|com_wnd|moleplugin|desktoplyric'
    r'|^qq音乐$|^qqmusic$|^播放队列$|^汽水音乐$|^soda ?music$|^桌面歌词$)', re.I)

# 浏览器标签页的标题同样是「歌名 - 网站」，但它只是网页标题：
# 实测会把「QQ音乐-千万正版音乐… - Google Chrome」当成一首歌写进歌词缓存。
BROWSER_EXES = {
    'chrome.exe', 'msedge.exe', 'firefox.exe', 'brave.exe', 'opera.exe', 'vivaldi.exe',
    '360se.exe', '360chrome.exe', 'qqbrowser.exe', 'sogouexplorer.exe', 'wechat.exe',
}
_BROWSER_SUFFIX = ('google chrome', 'microsoft edge', 'mozilla firefox', 'brave', 'opera',
                   '360安全浏览器', '360极速浏览器', 'qq浏览器', '搜狗高速浏览器', '微信')
# 播放器界面自己的页面名（汽水的窗口标题可能只写当前页面）
_UI_WORDS = {'搜索', '我的', '发现', '首页', '设置', '登录', '歌单', '排行榜', '本地音乐',
             '下载', '最近播放', '随便听听', '每日推荐', '私人漫游'}


def looks_like_song(name, artist, exe=''):
    """窗口标题「歌名 - 歌手」是否像一首歌；网页标题、辅助窗口一律不算。"""
    if (exe or '').lower() in BROWSER_EXES:
        return False
    if not name or name in _IGNORE_NAMES:
        return False
    if len(name) > 40:                                   # 网页标题通常很长
        return False
    if name.strip() in _UI_WORDS:                        # 只是客户端里的页面名
        return False
    if (artist or '').strip().lower() in _BROWSER_SUFFIX:
        return False
    return True

user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.EnumWindows.restype = wintypes.BOOL
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]

def window_titles():
    """返回 [(窗口标题, 进程 exe 名)]；包含最小化/托盘窗口。"""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.strip()
        if not title:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found.append((title, process_name(pid.value)))
        return True

    user32.EnumWindows(callback, 0)
    return found


def parse_title(title, app):
    """'七里香 - 周杰伦 - 网易云音乐' → ('七里香', '周杰伦')。"""
    text = title.strip()
    short = app.replace('音乐', '')
    for suffix in (f' - {app}', f' - {short}'):
        if suffix != ' - ' and text.endswith(suffix):
            text = text[:-len(suffix)].strip()
            break
    parts = [part.strip() for part in text.split(' - ') if part.strip()]
    if not parts:
        return '', ''
    if len(parts) >= 2:
        return parts[0], parts[1]
    return parts[0], ''


_MODIFIERS = {'ctrl': 0x11, 'control': 0x11, 'alt': 0x12, 'shift': 0x10, 'win': 0x5B}
_KEYS = {
    'space': 0x20, 'left': 0x25, 'up': 0x26, 'right': 0x27, 'down': 0x28,
    'enter': 0x0D, 'tab': 0x09, 'esc': 0x1B, 'escape': 0x1B,
    'media_next': 0xB0, 'media_prev': 0xB1, 'media_play': 0xB3,
}
for _ch in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
    _KEYS[_ch.lower()] = ord(_ch)
for _i in range(1, 13):
    _KEYS['f%d' % _i] = 0x6F + _i


def parse_combo(text):
    """'ctrl+alt+p' → ([VK_CONTROL, VK_MENU], VK_P)；无法识别返回 None。"""
    parts = [part.strip().lower() for part in str(text or '').split('+') if part.strip()]
    if not parts:
        return None
    key = _KEYS.get(parts[-1])
    if key is None:
        return None
    mods = []
    for part in parts[:-1]:
        vk = _MODIFIERS.get(part)
        if vk is None:
            return None
        mods.append(vk)
    return mods, key


def send_combo(text):
    """发送一组组合键（用于 QQ 音乐 / 汽水自己的全局快捷键）。"""
    parsed = parse_combo(text)
    if not parsed:
        return False
    mods, key = parsed
    for vk in mods:
        user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(key, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(key, 0, KEYEVENTF_KEYUP, 0)
    for vk in reversed(mods):
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    return True


def send_media(vk):
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    return True


def running_players():
    """当前开着的已知播放器 exe 集合。标题读不到歌名时（比如汽水），用它给出提示。"""
    return {exe for _title, exe in window_titles() if (exe or '').lower() in EXE_APPS}


class SystemMedia:
    """当前系统播放器快照 + 媒体键控制。"""

    def __init__(self):
        # 每个客户端「这首歌是什么时候开始放的」：用来在多个播放器同时开着时
        # 选真正在放的那个（暂停的客户端标题不会变，光看标题会选错）。
        self._seen = {}

    def _started_at(self, key, title, artist, now=None):
        now = now if now is not None else time.monotonic()
        record = self._seen.get(key)
        if record is None or record[0] != title or record[1] != artist:
            self._seen[key] = (title, artist, now)
        return self._seen[key][2]

    def snapshot(self):
        """返回 {'title','artist','app','exe','playing'}；没有正在播放的播放器返回 None。"""
        states = []
        for title, exe in window_titles():
            exe = (exe or '').lower()
            if exe in BROWSER_EXES:
                continue
            stripped = title.strip()
            if _AUX_TITLE_RE.search(stripped):
                continue
            lower = stripped.lower()
            if any(hint in lower for hint in _BAD_TITLE_HINTS):
                continue
            app = EXE_APPS.get(exe)
            if not app:
                # 网页版播放器只能靠标题里的应用名识别，且必须带「 - 」分隔
                for hint, name in TITLE_HINTS:
                    if hint in stripped:
                        app = name
                        break
                if not app or ' - ' not in stripped:
                    continue
            name, artist = parse_title(stripped, app)
            if not looks_like_song(name, artist, exe):
                continue
            states.append({'title': name, 'artist': artist, 'app': app,
                           'exe': exe, 'playing': True})

        soda_state = soda.state()
        if soda_state:
            states.append(soda_state)
        if not states:
            return None

        # 1) 只留真的在出声的客户端：设备峰值是全体混音，别的程序一响就会选错，
        #    暂停中的播放器也会被当成「还在放」。
        active = audio.sessions().active_exes()
        if active:
            speaking = [item for item in states if item.get('exe') in active]
            if speaking:
                states = speaking

        # 2) 还有多个就比「这首歌谁开始得更晚」；并列时优先带歌手的
        now = time.monotonic()
        states.sort(
            key=lambda item: (self._started_at(item.get('exe') or item['app'],
                                              item['title'], item['artist'], now),
                              bool(item['artist'])),
            reverse=True,
        )
        return states[0]

    def toggle(self):
        return send_media(VK_MEDIA_PLAY_PAUSE)

    def next(self):
        return send_media(VK_MEDIA_NEXT_TRACK)

    def prev(self):
        return send_media(VK_MEDIA_PREV_TRACK)
