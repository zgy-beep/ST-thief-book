# -*- coding: utf-8 -*-
"""本地音乐播放：Windows 自带 MCI（winmm），零第三方依赖。

只保底 mp3 / wav；flac / m4a 视系统解码器而定，打不开时由调用方提示。
"""

import ctypes
import os


class MciPlayer:
    """MCI 播放器封装：打开 / 播放 / 暂停 / 进度。"""

    ALIAS = 'stthief_player'

    def __init__(self):
        self.opened = False

    @staticmethod
    def _cmd(command):
        buffer = ctypes.create_unicode_buffer(256)
        rc = ctypes.windll.winmm.mciSendStringW(command, buffer, 256, 0)
        return rc, buffer.value

    def open(self, path):
        self.close()
        ext = os.path.splitext(path)[1].lower()
        device = 'type mpegvideo' if ext == '.mp3' else 'type waveaudio' if ext == '.wav' else ''
        parts = ['open', f'"{path}"']
        if device:
            parts.append(device)
        parts += ['alias', self.ALIAS]
        rc, _ = self._cmd(' '.join(parts))
        self.opened = rc == 0
        return self.opened

    def play(self):
        return self.opened and self._cmd(f'play {self.ALIAS}')[0] == 0

    def pause(self):
        return self.opened and self._cmd(f'pause {self.ALIAS}')[0] == 0

    def resume(self):
        return self.opened and self._cmd(f'resume {self.ALIAS}')[0] == 0

    def close(self):
        if self.opened:
            self._cmd(f'close {self.ALIAS}')
        self.opened = False

    def _status_int(self, field):
        if not self.opened:
            return None
        rc, value = self._cmd(f'status {self.ALIAS} {field}')
        if rc != 0:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    def length(self):
        return self._status_int('length')

    def position(self):
        return self._status_int('position')

    def mode(self):
        if not self.opened:
            return 'stopped'
        rc, value = self._cmd(f'status {self.ALIAS} mode')
        return value if rc == 0 else 'stopped'
