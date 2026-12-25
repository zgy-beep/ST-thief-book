# -*- coding: utf-8 -*-
"""播放器皮：默认读取系统播放器（网易云 / QQ音乐等）显示在伪装条上。

两种来源，右键右翼切换：
- system（默认）：枚举窗口/进程，读取正在播放的歌名与歌手，媒体键控制；
- local：摸鱼条内部用 MCI 后台播放本地音乐（mp3/wav），不打开播放器窗口。
"""

import os
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from ..base import LiveFeature, make_menu
from .audio import AudioProbe, sessions
from .charts import CHARTS, ChartService
from .lyrics import LyricsService, current_line
from .mci import MciPlayer
from .nowplaying import SystemMedia, parse_combo, running_players, send_combo

AUDIO_EXTS = ('.mp3', '.wav')


def fmt_time(ms):
    seconds = max(0, int((ms or 0) // 1000))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def parse_name(filename):
    """'周杰伦 - 七里香.mp3' → ('七里香', '周杰伦')；没有分隔符则整段当歌名。"""
    stem = os.path.splitext(os.path.basename(filename))[0].strip()
    if ' - ' in stem:
        artist, title = stem.split(' - ', 1)
        return title.strip() or stem, artist.strip()
    return stem, ''


def scan_tracks(folder):
    """扫描文件夹里的 mp3/wav，返回有序曲目列表。"""
    if not folder or not os.path.isdir(folder):
        return []
    tracks = []
    try:
        names = sorted(os.listdir(folder), key=lambda item: item.lower())
    except OSError:
        return []
    for name in names:
        if os.path.splitext(name)[1].lower() not in AUDIO_EXTS:
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        title, artist = parse_name(name)
        tracks.append({'path': path, 'name': name, 'title': title, 'artist': artist})
    return tracks


def _validate_hotkeys(raw):
    """playerHotkeys 只接受能解析的组合键，脏数据直接丢掉。"""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for exe, mapping in raw.items():
        if not isinstance(exe, str) or not isinstance(mapping, dict):
            continue
        actions = {}
        for action in ('toggle', 'prev', 'next'):
            combo = mapping.get(action)
            if isinstance(combo, str) and parse_combo(combo):
                actions[action] = combo
        if actions:
            cleaned[exe.lower()] = actions
    return {'playerHotkeys': cleaned} if cleaned else {}


class PlayerFeature(LiveFeature):
    """播放器皮：系统播放器信息 / 本地音乐后台播放。"""

    key = 'player'
    default_config = {
        'playerSource': 'system',
        'playerFolder': '',
        'playerIndex': 0,
        'lyricEnabled': True,
        'lyricOffset': 0.0,
        'playerHotkeys': {},
    }

    _mci = MciPlayer()
    _system = SystemMedia()
    _charts = ChartService()
    _lyrics = LyricsService()
    _audio = None            # 惰性创建：COM 初始化不带进模块导入
    _tracks_cache = None
    _playing = False
    # 歌词时间轴：窗口标题没有进度，只能按「检测到这首歌之后过了多久」估算
    _lyric_key = None
    _lyric_pos = 0.0
    _lyric_at = 0.0
    _lyric_lines = None      # None = 还没取到；[] = 确认没有歌词
    _lyric_anchored = False  # 起点是否可信（我们看着这首歌开始 / 用户手动对过时）
    _manual_track = None     # 读不到歌名时（汽水）用户手动指定的当前歌曲，只在本次运行有效

    @classmethod
    def defaults(cls):
        return dict(cls.default_config)

    @classmethod
    def validate(cls, saved):
        result = {}
        source = saved.get('playerSource')
        if source in ('system', 'local'):
            result['playerSource'] = source
        folder = saved.get('playerFolder')
        if isinstance(folder, str) and folder and os.path.isdir(folder):
            result['playerFolder'] = folder
        index = saved.get('playerIndex')
        if isinstance(index, int) and not isinstance(index, bool) and index >= 0:
            result['playerIndex'] = index
        enabled = saved.get('lyricEnabled')
        if isinstance(enabled, bool):
            result['lyricEnabled'] = enabled
        offset = saved.get('lyricOffset')
        if isinstance(offset, (int, float)) and not isinstance(offset, bool):
            result['lyricOffset'] = max(-120.0, min(120.0, float(offset)))
        result.update(_validate_hotkeys(saved.get('playerHotkeys')))
        return result

    @classmethod
    def mci(cls):
        return cls._mci

    @classmethod
    def system(cls):
        return cls._system

    @classmethod
    def charts(cls):
        return cls._charts

    @classmethod
    def lyrics(cls):
        return cls._lyrics

    @classmethod
    def audio(cls):
        if cls._audio is None:
            cls._audio = AudioProbe()
        return cls._audio

    # ---------------- 歌词 ----------------
    def lyric_enabled(self):
        return bool(self.bar.config.get('lyricEnabled', True))

    def toggle_lyric(self):
        enabled = not self.lyric_enabled()
        self.bar.config['lyricEnabled'] = enabled
        self.bar._save_config()
        self.bar.flash_hint('🎤 歌词跟随已开启' if enabled else '🎤 歌词跟随已关闭')
        self.bar._update_display()

    def nudge_lyric(self, delta):
        """歌词对时：正数表示让歌词往后追（当前行显示得更早）。"""
        offset = float(self.bar.config.get('lyricOffset') or 0) + delta
        offset = max(-120.0, min(120.0, offset))
        self.bar.config['lyricOffset'] = offset
        self.bar._save_config()
        self.bar.flash_hint(f'⏱ 歌词偏移 {offset:+.0f} 秒')
        self.bar._update_display()

    def restart_lyric(self):
        cls = type(self)
        cls._lyric_pos = 0.0
        cls._lyric_at = time.monotonic()
        cls._lyric_anchored = True
        self.bar.config['lyricOffset'] = 0.0
        self.bar._save_config()
        self.bar.flash_hint('⏱ 歌词已回到开头')
        self.bar._update_display()

    def sync_lyric_dialog(self):
        """切皮时歌已经播到一半，进度只能靠估；让用户点一下当前唱到哪句。"""
        cls = type(self)
        lines = cls._lyric_lines or []
        if not lines:
            self.bar.flash_hint('🎤 歌词还没取到，稍后再试')
            return

        win = tk.Toplevel(self.bar.root)
        win.title('歌词对时')
        win.configure(bg='#1e1e1e')
        win.attributes('-topmost', True)

        tk.Label(win, text='点一下现在正在唱的那句：', bg='#1e1e1e', fg='#cccccc',
                 font=self.bar.font_main).pack(anchor='w', padx=10, pady=(8, 4))

        listing = tk.Listbox(
            win, width=44, height=18, font=self.bar.font_main, bd=0, highlightthickness=0,
            bg='#252526', fg='#cccccc', selectbackground='#094771', selectforeground='#ffffff',
        )
        for seconds, text in lines:
            listing.insert(tk.END, f'{int(seconds) // 60:02d}:{int(seconds) % 60:02d}  {text}')
        listing.pack(fill=tk.BOTH, expand=True, padx=10)

        # 预选当前估算位置附近，省得从头翻
        offset = float(self.bar.config.get('lyricOffset') or 0)
        guess = cls._lyric_pos + offset
        near = max(0, min(len(lines) - 1, sum(1 for sec, _text in lines if sec <= guess) - 1))
        listing.selection_set(near)
        listing.see(near)

        def confirm(_event=None):
            picked = listing.curselection()
            if picked:
                cls._lyric_pos = max(0.0, lines[picked[0]][0])
                cls._lyric_at = time.monotonic()
                cls._lyric_anchored = True
                self.bar.config['lyricOffset'] = 0.0
                self.bar._save_config()
                self.bar.flash_hint('🎤 歌词已对齐')
            win.destroy()
            self.bar._update_display()

        row = tk.Frame(win, bg='#1e1e1e')
        row.pack(fill=tk.X, padx=10, pady=8)
        tk.Button(row, text='对齐', command=confirm, bg='#0e639c', fg='#ffffff',
                  bd=0, padx=14, pady=3).pack(side=tk.RIGHT)
        tk.Button(row, text='取消', command=win.destroy, bg='#333333', fg='#cccccc',
                  bd=0, padx=14, pady=3).pack(side=tk.RIGHT, padx=(0, 8))
        listing.bind('<Double-Button-1>', confirm)

    def _app_is_playing(self, exe=''):
        """这首歌的客户端是否真的在出声。

        设备峰值是全体混音：别的程序一响，暂停中的播放器也会被当成「在放」，
        歌词就会自己往前跑。优先看该客户端的音频会话状态，拿不到再退回峰值。
        """
        if exe:
            active = sessions().active_exes()
            if active is not None:
                return exe in active
        return self.audio().is_playing()

    def _advance_clock(self, key, playing):
        """按墙钟推进歌词进度；检测到暂停就冻结（探测不可用时宁可当在放）。"""
        cls = type(self)
        now = time.monotonic()
        if key != cls._lyric_key:
            # 之前已经在跟另一首 → 这首是我们眼看着开始的，起点可信；
            # 刚切到播放器皮就是 None → 歌可能已经播到一半，起点不可信。
            cls._lyric_anchored = cls._lyric_key is not None
            cls._lyric_key = key
            cls._lyric_pos = 0.0
            cls._lyric_at = now
            cls._lyric_lines = None
        else:
            delta = now - cls._lyric_at
            cls._lyric_at = now
            if playing is not False:
                cls._lyric_pos += max(0.0, delta)
        return cls._lyric_pos

    def _lyric_text(self, title, artist, position, app=''):
        """返回要写进输入框的一行；None 表示沿用静态占位文案。"""
        cls = type(self)
        if not self.lyric_enabled():
            return None
        key = f'{title}|{artist}'
        if key != cls._lyric_key:
            cls._lyric_key = key
            cls._lyric_lines = None
            cls._lyric_anchored = True      # 本地播放有真实进度，起点永远可信

        lines = cls._lyric_lines
        if lines is None:
            lines = self.lyrics().get(title, artist, app)
            if lines is None:
                return None          # 后台还在取，先显示静态文案
            cls._lyric_lines = lines
        if not lines:
            return None              # 确认没有歌词

        offset = float(self.bar.config.get('lyricOffset') or 0)
        text = current_line(lines, max(0.0, position + offset))
        if text:
            return f'♪  {text}'
        return '♪  前奏…' if cls._lyric_anchored else '♪  点右翼校准歌词'

    # ---------------- 手动指定（读不到歌名的客户端） ----------------
    def _manual_state(self):
        manual = type(self)._manual_track
        if not manual:
            return None
        return {'title': manual['title'], 'artist': manual['artist'],
                'app': '手动指定', 'playing': True}

    def _idle_text(self):
        """没读到歌名时的提示：能判断出是哪个客户端在放，就说得具体点。"""
        try:
            if self.audio().is_playing() and 'sodamusic.exe' in running_players():
                return '汽水音乐 · 正在播放（点右翼指定歌曲）'
        except Exception:
            pass
        return '播放器 · 未检测到正在播放的音乐'

    def set_manual_track(self):
        raw = simpledialog.askstring(
            '指定当前歌曲',
            '汽水音乐不对外暴露歌名，手动填一下（歌名 - 歌手）：',
            parent=self.bar.root,
        )
        if not raw or not raw.strip():
            return
        title, artist = parse_name(raw.strip())
        if not title:
            return
        cls = type(self)
        cls._manual_track = {'title': title, 'artist': artist}
        # 手动指定的歌多半已经播到一半，让用户方便对时
        cls._lyric_key = None
        cls._lyric_lines = None
        self.bar.flash_hint(f'🎵 已指定：{title}' + (f' - {artist}' if artist else ''))
        self.bar._update_display()

    def clear_manual_track(self):
        type(self)._manual_track = None
        type(self)._lyric_key = None
        type(self)._lyric_lines = None
        self.bar.flash_hint('🎵 已清除手动指定的歌曲')
        self.bar._update_display()

    def _lyric_menu(self):
        menu = make_menu(self.bar)
        menu.add_command(
            label='🎤 歌词跟随：开' if self.lyric_enabled() else '🎤 歌词跟随：关',
            command=self.bar._cmd(self.toggle_lyric),
        )
        sync = make_menu(self.bar)
        sync.add_command(label='点选当前句...', command=self.bar._cmd(self.sync_lyric_dialog))
        sync.add_separator()
        sync.add_command(label='提前 5 秒', command=self.bar._cmd(lambda: self.nudge_lyric(5)))
        sync.add_command(label='延后 5 秒', command=self.bar._cmd(lambda: self.nudge_lyric(-5)))
        sync.add_separator()
        sync.add_command(label='回到开头', command=self.bar._cmd(self.restart_lyric))
        menu.add_cascade(label='⏱ 歌词对时', menu=sync)
        return menu

    def source(self):
        return self.bar.config.get('playerSource', 'system')

    def switch_source(self, source):
        if source not in ('system', 'local') or source == self.source():
            return
        self.bar.config['playerSource'] = source
        self.bar._save_config()
        self.bar.flash_hint('🎵 播放器来源: ' + ('系统播放器' if source == 'system' else '本地音乐'))
        self.bar._update_display()

    # ---------------- 系统播放器模式 ----------------
    def show_hotkey_help(self):
        mapping = self._hotkey_map()
        lines = [
            '媒体键只会发给注册了系统媒体会话的客户端——目前只有网易云，',
            '所以 QQ 音乐 / 汽水点了没反应。',
            '',
            '要控制它们：',
            '1. 在 QQ 音乐 / 汽水的设置里开启「全局快捷键」；',
            '2. 改成不与网易云冲突的组合（默认的 Ctrl+Alt+P / ← / → 被网易云占了），',
            '   例如 Ctrl+Shift+Alt+P / ← / →；',
            '3. 把同样的组合写进 data/thief_bar_config.json：',
            '',
            '{',
            '  "playerHotkeys": {',
            '    "qqmusic.exe": {"toggle": "ctrl+shift+alt+p",',
            '                    "prev": "ctrl+shift+alt+left",',
            '                    "next": "ctrl+shift+alt+right"},',
            '    "sodamusic.exe": {"toggle": "ctrl+shift+alt+p",',
            '                      "prev": "ctrl+shift+alt+left",',
            '                      "next": "ctrl+shift+alt+right"}',
            '  }',
            '}',
        ]
        if mapping:
            lines += ['', '当前已配置：']
            lines += [f'  {exe}: {values}' for exe, values in mapping.items()]
        messagebox.showinfo('播放器控制', '\n'.join(lines), parent=self.bar.root)

    def _hotkey_map(self):
        raw = self.bar.config.get('playerHotkeys')
        return raw if isinstance(raw, dict) else {}

    def _control(self, action):
        """控制当前显示的那个客户端。

        优先用它自己的全局快捷键（QQ 音乐 / 汽水不注册系统媒体会话，
        媒体键只会打到网易云）；没配快捷键就发媒体键。
        """
        state = self.system().snapshot() or {}
        exe = (state.get('exe') or '').lower()
        combo = (self._hotkey_map().get(exe) or {}).get(action)
        sent = send_combo(combo) if combo else False
        if not sent:
            getattr(self.system(), action)()
        self.bar.root.after(350, self.bar._update_display)

    def system_toggle(self):
        self._control('toggle')

    def system_next(self):
        self._control('next')

    def system_prev(self):
        self._control('prev')

    # ---------------- 本地音乐模式 ----------------
    def folder(self):
        return self.bar.config.get('playerFolder') or ''

    def tracks(self, refresh=False):
        cls = type(self)
        if refresh or cls._tracks_cache is None:
            cls._tracks_cache = scan_tracks(self.folder())
        return cls._tracks_cache

    def current_index(self):
        tracks = self.tracks()
        if not tracks:
            return None
        index = self.bar.config.get('playerIndex', 0)
        if not isinstance(index, int) or isinstance(index, bool) or not (0 <= index < len(tracks)):
            index = 0
        return index

    def current_track(self):
        index = self.current_index()
        return self.tracks()[index] if index is not None else None

    def play(self, index=None):
        tracks = self.tracks()
        if not tracks:
            self.pick_folder()
            return False
        if index is None:
            index = self.current_index() or 0
        index %= len(tracks)
        track = tracks[index]
        if not self.mci().open(track['path']):
            self.bar.flash_hint('⚠️ 无法解码这个音频文件')
            type(self)._playing = False
            return False
        self.mci().play()
        type(self)._playing = True
        self.bar.config['playerIndex'] = index
        self.bar._save_config()
        return True

    def toggle(self):
        cls = type(self)
        if cls._playing:
            self.mci().pause()
            cls._playing = False
        elif self.mci().mode() == 'paused':
            self.mci().resume()
            cls._playing = True
        else:
            self.play()
        self.bar._update_display()

    def next(self):
        tracks = self.tracks()
        if not tracks:
            self.pick_folder()
            return
        self.play((self.current_index() + 1) % len(tracks))
        self.bar._update_display()

    def prev(self):
        tracks = self.tracks()
        if not tracks:
            self.pick_folder()
            return
        self.play((self.current_index() - 1) % len(tracks))
        self.bar._update_display()

    def set_folder(self, folder):
        cls = type(self)
        self.mci().close()
        cls._playing = False
        cls._tracks_cache = None
        self.bar.config['playerFolder'] = folder
        self.bar.config['playerIndex'] = 0
        self.bar._save_config()
        count = len(self.tracks(refresh=True))
        self.bar.flash_hint(f'🎵 已找到 {count} 首歌' if count else '🎵 这个文件夹里没有 mp3 / wav')
        self.bar._update_display()

    def pick_folder(self):
        folder = filedialog.askdirectory(
            parent=self.bar.root,
            title='选择音乐文件夹',
            initialdir=self.folder() or os.path.expanduser('~'),
        )
        if folder:
            self.set_folder(folder)

    def rescan(self):
        count = len(self.tracks(refresh=True))
        self.bar.flash_hint(f'🔄 重新扫描：{count} 首歌')
        self.bar._update_display()

    def warmup(self):
        # 重新进入这套皮时不知道这首歌播到哪儿了，起点要重新判定
        type(self)._lyric_key = None
        if self.source() == 'system':
            # 预取四个榜单，右翼菜单点开时通常已有缓存
            for _name, chart_id in CHARTS:
                self.charts().get(chart_id)
            state = self.system().snapshot()
            if state and self.lyric_enabled():
                self.lyrics().get(state['title'], state['artist'], state['app'])
        else:
            self.tracks(refresh=True)
            track = self.current_track()
            if track and self.lyric_enabled():
                self.lyrics().get(track['title'], track['artist'])

    def close(self):
        self.mci().close()
        type(self)._playing = False

    # ---------------- 渲染 / 菜单 / 设置 ----------------
    def render(self):
        if self.source() == 'system':
            state = self.system().snapshot()
            if not state:
                state = self._manual_state()
            if not state:
                return {
                    'branch': '▶',
                    'text': self._idle_text(),
                    'right': '',
                }
            name = f"{state['title']} - {state['artist']}" if state['artist'] else state['title']
            key = f"{state['title']}|{state['artist']}"
            position = self._advance_clock(key, self._app_is_playing(state.get('exe')))
            parts = {
                'branch': '▶',
                'text': f"{name}   {state['app']}",
                'right': '',
            }
            lyric = self._lyric_text(state['title'], state['artist'], position, state['app'])
            if lyric:
                parts['reply'] = lyric
            return parts

        cls = type(self)
        tracks = self.tracks()
        if not tracks:
            return {
                'branch': '▶',
                'text': '播放器 · 右键点击这里选择音乐文件夹',
                'right': '',
            }
        index = self.current_index()
        if cls._playing and self.mci().mode() == 'stopped':
            self.play((index + 1) % len(tracks))
            index = self.current_index()
        track = tracks[index]

        length = self.mci().length()
        position = self.mci().position()
        right = f'{fmt_time(position)} / {fmt_time(length)}' if length else '--:-- / --:--'
        name = f"{track['title']} - {track['artist']}" if track['artist'] else track['title']
        parts = {
            'branch': '▶' if cls._playing else '⏸',
            'text': f'{name}   本地文件',
            'right': right,
        }
        # 本地模式有真实进度，歌词直接按 MCI 的位置走，不需要估算
        lyric = self._lyric_text(track['title'], track['artist'], position / 1000.0)
        if lyric:
            parts['reply'] = lyric
        return parts

    def menu(self):
        menu = make_menu(self.bar)
        if self.source() == 'system':
            menu.add_command(label='⏯ 播放/暂停', command=self.bar._cmd(self.system_toggle))
            menu.add_command(label='⏮ 上一首', command=self.bar._cmd(self.system_prev))
            menu.add_command(label='⏭ 下一首', command=self.bar._cmd(self.system_next))
            menu.add_separator()
            menu.add_cascade(label='🎤 歌词', menu=self._lyric_menu())
            menu.add_cascade(label='🏆 音乐榜单', menu=self._chart_menu())
            menu.add_command(label='⌨ 控制快捷键…', command=self.bar._cmd(self.show_hotkey_help))
            if type(self)._manual_track:
                menu.add_command(label='🧹 清除手动指定',
                                 command=self.bar._cmd(self.clear_manual_track))
            elif not self.system().snapshot():
                # 汽水这类读不到歌名的客户端，只能手动填一次
                menu.add_command(label='🎵 指定当前歌曲...',
                                 command=self.bar._cmd(self.set_manual_track))
            menu.add_separator()
            menu.add_command(label='🎵 切换为本地音乐',
                             command=self.bar._cmd(lambda: self.switch_source('local')))
            return menu

        menu.add_command(
            label='⏸ 暂停' if type(self)._playing else '▶ 播放',
            command=self.bar._cmd(self.toggle),
        )
        menu.add_command(label='⏮ 上一首', command=self.bar._cmd(self.prev))
        menu.add_command(label='⏭ 下一首', command=self.bar._cmd(self.next))
        menu.add_separator()
        menu.add_command(label='📁 选择音乐文件夹...', command=self.bar._cmd(self.pick_folder))
        menu.add_command(label='🔄 重新扫描', command=self.bar._cmd(self.rescan))
        menu.add_separator()
        menu.add_cascade(label='🎤 歌词', menu=self._lyric_menu())
        menu.add_separator()
        menu.add_command(label='📻 切换为系统播放器',
                         command=self.bar._cmd(lambda: self.switch_source('system')))
        return menu

    def _chart_menu(self):
        """网易云四个榜单的子菜单；点歌调起客户端，点底部复制整榜。"""
        root = make_menu(self.bar)
        for name, chart_id in CHARTS:
            sub = make_menu(self.bar)
            tracks = self.charts().get(chart_id)
            if tracks:
                for index, track in enumerate(tracks, 1):
                    label = (f'{index}. {track["name"]} - {track["artist"]}'
                             if track['artist'] else f'{index}. {track["name"]}')
                    sub.add_command(
                        label=label,
                        command=self.bar._cmd(lambda t=track: self.play_song(t)),
                    )
                sub.add_separator()
                sub.add_command(
                    label=f'📋 复制本榜单（{len(tracks)} 首）',
                    command=self.bar._cmd(lambda t=tracks: self.copy_chart(t)),
                )
            else:
                sub.add_command(label='加载中，请稍后再点', state='disabled')
            root.add_cascade(label=name, menu=sub)
        return root

    def play_song(self, track):
        song_id = track.get('id')
        if not song_id:
            return
        try:
            os.startfile(f'orpheus://song/{song_id}')
            self.bar.flash_hint(f'▶ 已发送到网易云：{track["name"]}')
        except Exception:
            self.bar.flash_hint('⚠️ 未找到网易云客户端（orpheus:// 未注册）')

    def copy_chart(self, tracks):
        lines = [
            f"{index}. {track['name']} - {track['artist']}" if track['artist']
            else f"{index}. {track['name']}"
            for index, track in enumerate(tracks, 1)
        ]
        try:
            self.bar.root.clipboard_clear()
            self.bar.root.clipboard_append('\n'.join(lines))
        except Exception:
            pass
        self.bar.flash_hint(f'📋 已复制榜单：{len(tracks)} 首')

    def settings_row(self, parent):
        row = tk.Frame(parent, bg='#1c1e22')
        tk.Label(row, text='播放器来源:', font=self.bar.font_main,
                 bg='#1c1e22', fg='#cccccc').pack(side=tk.LEFT, padx=(0, 6))
        var = tk.StringVar(value='系统播放器' if self.source() == 'system' else '本地音乐')
        opt = tk.OptionMenu(
            row, var, '系统播放器', '本地音乐',
            command=lambda name: self.switch_source('system' if name == '系统播放器' else 'local'),
        )
        opt.configure(bg='#252526', fg='#4ec9b0', bd=0, highlightthickness=0,
                      activebackground='#094771', activeforeground='#ffffff',
                      font=self.bar.font_main)
        opt['menu'].configure(bg='#1e1e1e', fg='#cccccc', font=self.bar.font_main,
                              activebackground='#094771', activeforeground='#ffffff')
        opt.pack(side=tk.LEFT)

        label = tk.Label(row, text=self.folder() or '(未选本地文件夹)', font=self.bar.font_main,
                         bg='#1c1e22', fg='#888888', anchor='w')
        label.pack(side=tk.LEFT, padx=(10, 6))

        def choose():
            folder = filedialog.askdirectory(
                parent=row.winfo_toplevel(),
                title='选择音乐文件夹',
                initialdir=self.folder() or os.path.expanduser('~'),
            )
            if not folder:
                return
            self.set_folder(folder)
            if row.winfo_exists():
                label.configure(text=folder)

        tk.Button(row, text='选择...', command=choose,
                  bg='#333333', fg='#cccccc', bd=0, padx=8, pady=2,
                  cursor='hand2').pack(side=tk.LEFT)
        return row
