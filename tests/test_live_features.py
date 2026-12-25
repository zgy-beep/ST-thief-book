# -*- coding: utf-8 -*-
"""live 功能模块测试：时钟城市/天气、监控指标、右翼菜单分流。"""

import gzip
import json
import os
import sys
import tempfile
import time
import types
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
os.environ.setdefault('ST_THIEF_OFFLINE', '1')   # 天气测试不联网

import desktop_bar.ui.menus as menus_mod
from desktop_bar.features.clock import (CLOCK_CITIES, ClockFeature, ClockWeather,
                                        DEFAULT_CITY, WMO_TEXT, find_city, resolve_city)
from desktop_bar.features.sysmon import DEFAULT_SYSMON_ITEMS, SysmonFeature
from desktop_bar.features.player import PlayerFeature, fmt_time, parse_name, scan_tracks
from desktop_bar.features.player.lyrics import current_line, parse_lrc, score_song
from desktop_bar.features.player.nowplaying import looks_like_song, parse_combo, parse_title
from desktop_bar.features.player.charts import CHARTS, ChartService, parse_chart
import desktop_bar.features.net as net
from desktop_bar.features.player import soda
from desktop_bar.features.player.lyrics import netease
from desktop_bar.features.player import lyrics as lyrics_mod
from desktop_bar.features.player.lyrics import service as lyrics_service
from desktop_bar.ui.menus import MenuMixin
from desktop_bar.ui.layout import LayoutMixin
from desktop_bar.ui.input import InputMixin

passed = 0


def check(name, fn):
    global passed
    fn()
    passed += 1
    print(f"[PASS] {name}")


def make_bar(config=None):
    bar = SimpleNamespace(config=dict(config or {}), is_boss_key=False)
    bar.flash_hint = lambda *a, **k: None
    bar._save_config = lambda: None
    bar._update_display = lambda: None
    bar._boss_style = lambda: {}
    return bar


def fake_weather(payload):
    """替换 ClockFeature 的天气客户端，返回还原函数。"""
    old = ClockFeature._weather
    ClockFeature._weather = SimpleNamespace(current=lambda city: payload)
    return lambda: setattr(ClockFeature, '_weather', old)


def fake_sampler(data):
    old = SysmonFeature._sampler
    SysmonFeature._sampler = SimpleNamespace(read=lambda: data)
    return lambda: setattr(SysmonFeature, '_sampler', old)


def test_preset_lookup():
    assert len(CLOCK_CITIES) >= 12
    assert find_city('北京')['lat'] == 39.9042
    assert find_city('北京')['code'] == '101010100'
    assert find_city('beijing')['name'] == '北京'
    assert find_city(' 上海 ')['name'] == '上海'
    # 旧配置只有 name/lat/lon，也要自动补上国内城市代码
    assert find_city({'name': '北京', 'lat': 1, 'lon': 2})['code'] == '101010100'
    assert find_city({'name': '测试城', 'lat': 1.5, 'lon': 2.5})['name'] == '测试城'
    assert find_city({'name': '自定义城', 'code': '101250101'})['code'] == '101250101'
    assert find_city('101250101')['code'] == '101250101'
    assert find_city('') is None
    assert find_city({'name': '缺坐标'}) is None
    assert find_city(None) is None


def test_cn_payload_parse():
    payload = '{"temp":"11.9","SD":"35%","weather":"晴","cityname":"北京"}'
    assert ClockWeather._parse_cn(payload) == {'text': '晴 12°C   湿度 35%', 'offset': 28800}
    assert ClockWeather._parse_cn('{"temp":"-3.2","weather":"小雪"}')['text'] == '小雪 -3°C'
    try:
        ClockWeather._parse_cn('{"SD":"35%"}')
    except ValueError:
        pass
    else:
        raise AssertionError('缺温度应抛错，交给调用方降级')


def test_wmo_mapping():
    assert WMO_TEXT[0] == '晴'
    assert WMO_TEXT[3] == '阴'
    assert WMO_TEXT[95] == '雷阵雨'
    assert WMO_TEXT[75] == '大雪'


def test_offline_degrades():
    assert ClockWeather().current(DEFAULT_CITY) is None
    assert resolve_city('不存在的城市xyz') is None
    assert resolve_city('成都')['name'] == '成都'


def test_clock_render_fallback():
    restore = fake_weather(None)
    try:
        parts = ClockFeature(make_bar({'clockCity': dict(DEFAULT_CITY)})).render()
    finally:
        restore()
    assert len(parts['branch']) == 8 and parts['branch'].count(':') == 2, parts['branch']
    assert parts['text'].startswith('周')
    assert '湿度' in parts['text']
    assert parts['right'] == '北京'


def test_clock_render_live():
    restore = fake_weather({'text': '晴 20°C   湿度 40%', 'offset': 28800})
    try:
        parts = ClockFeature(make_bar({'clockCity': dict(DEFAULT_CITY)})).render()
    finally:
        restore()
    assert '晴 20°C' in parts['text']
    assert parts['right'] == '北京'
    assert len(parts['branch']) == 8


def test_clock_city_switch():
    restore = fake_weather(None)
    try:
        bar = make_bar({'clockCity': dict(DEFAULT_CITY)})
        feature = ClockFeature(bar)
        assert feature.set_city('上海') is True
        assert bar.config['clockCity']['name'] == '上海'
        assert find_city(bar.config['clockCity'])['lon'] == 121.4737

        custom = {'name': '自定义城', 'lat': 12.34, 'lon': 56.78}
        assert feature.set_city(custom) is True
        assert bar.config['clockCity']['name'] == '自定义城'
        assert feature.set_city('') is False
    finally:
        restore()


def test_sysmon_render():
    data = {'cpu': 12.3, 'mem': 45.6, 'gpu': None, 'disk': 3.0, 'proc': 200,
            'net_down': 1024, 'net_up': 512}
    restore = fake_sampler(data)
    try:
        bar = make_bar({'sysmonItems': ['cpu', 'mem', 'net']})
        parts = SysmonFeature(bar).render()
        assert parts['branch'] == 'CPU 12%'
        assert parts['text'] == '内存 46%'
        assert parts['right'] == '↓ 1.0K ↑ 512B'

        bar.config['sysmonItems'] = ['cpu', 'gpu']
        parts = SysmonFeature(bar).render()
        assert '磁盘 3%' in parts['text']
        assert parts['right'] == ''

        bar.config['sysmonItems'] = ['cpu']
        parts = SysmonFeature(bar).render()
        assert parts['right'] == ''
    finally:
        restore()


def test_sysmon_toggle():
    bar = make_bar({'sysmonItems': ['cpu', 'mem']})
    feature = SysmonFeature(bar)
    feature.toggle_item('net')
    assert bar.config['sysmonItems'] == ['cpu', 'mem', 'net']
    feature.toggle_item('mem')
    assert bar.config['sysmonItems'] == ['cpu', 'net']
    bar.config['sysmonItems'] = ['cpu']
    feature.toggle_item('cpu')
    assert bar.config['sysmonItems'] == ['cpu']
    feature.reset_items()
    assert bar.config['sysmonItems'] == list(DEFAULT_SYSMON_ITEMS)


def test_right_info_click_routing():
    class FakeFeature:
        def __init__(self, key):
            self.key = key

        def menu(self):
            return SimpleNamespace(name=self.key)

    old_get = menus_mod.get_feature
    menus_mod.get_feature = lambda key, bar: FakeFeature(key) if key else None
    try:
        bar = make_bar()
        calls = []
        bar._popup_menu = lambda menu, event: calls.append(menu.name)
        bar.open_floor_jump_dialog = lambda: calls.append('floor')

        bar.is_boss_key = True
        bar._boss_style = lambda: {'live': 'clock'}
        assert MenuMixin._on_right_info_click(bar, None) == 'break'
        assert calls == ['clock']

        bar._boss_style = lambda: {'live': 'sysmon'}
        assert MenuMixin._on_right_info_click(bar, None) == 'break'
        assert calls == ['clock', 'sysmon']

        # 静态伪装皮：吞掉点击，不能在伪装态弹楼层跳转
        bar._boss_style = lambda: {}
        assert MenuMixin._on_right_info_click(bar, None) == 'break'
        assert calls == ['clock', 'sysmon']

        bar.is_boss_key = False
        assert MenuMixin._on_right_info_click(bar, None) is None
        assert calls == ['clock', 'sysmon', 'floor']
    finally:
        menus_mod.get_feature = old_get


def test_player_parse_and_scan():
    assert fmt_time(102000) == '01:42'
    assert fmt_time(245000) == '04:05'
    assert fmt_time(None) == '00:00'
    assert parse_name('周杰伦 - 七里香.mp3') == ('七里香', '周杰伦')
    assert parse_name('错误音效.mp3') == ('错误音效', '')

    with tempfile.TemporaryDirectory() as td:
        for name in ('周杰伦 - 七里香.mp3', 'a.wav', 'b.txt'):
            open(os.path.join(td, name), 'w').close()
        tracks = scan_tracks(td)
        assert len(tracks) == 2
        assert any(t['title'] == '七里香' and t['artist'] == '周杰伦' for t in tracks)

    assert scan_tracks('') == []
    assert scan_tracks('/no/such/folder') == []


class _FakeMci:
    def __init__(self):
        self.length_ms = 245000
        self.position_ms = 102000
        self.mode_str = 'playing'

    def open(self, path):
        return True

    def play(self):
        return True

    def pause(self):
        return True

    def resume(self):
        return True

    def close(self):
        pass

    def length(self):
        return self.length_ms

    def position(self):
        return self.position_ms

    def mode(self):
        return self.mode_str


def test_player_render_and_validate():
    old_mci, old_playing, old_cache = PlayerFeature._mci, PlayerFeature._playing, PlayerFeature._tracks_cache
    PlayerFeature._mci = _FakeMci()
    PlayerFeature._tracks_cache = None
    try:
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, '周杰伦 - 七里香.mp3'), 'w').close()
            bar = make_bar({'playerSource': 'local', 'playerFolder': td, 'playerIndex': 0})

            PlayerFeature._playing = True
            parts = PlayerFeature(bar).render()
            assert parts['branch'] == '▶'
            assert '七里香 - 周杰伦' in parts['text']
            assert parts['right'] == '01:42 / 04:05'

            PlayerFeature._playing = False
            parts = PlayerFeature(bar).render()
            assert parts['branch'] == '⏸'

            assert PlayerFeature.validate({'playerSource': 'local'})['playerSource'] == 'local'
            assert PlayerFeature.validate({'playerSource': 'bad'}) == {}
            assert PlayerFeature.validate({'playerFolder': td})['playerFolder'] == td
            assert PlayerFeature.validate({'playerFolder': '/no/such/dir'}) == {}
            assert PlayerFeature.validate({'playerIndex': 3})['playerIndex'] == 3

        # 没选文件夹时给出引导，而不是崩
        bar = make_bar({'playerSource': 'local', 'playerFolder': ''})
        PlayerFeature._tracks_cache = None
        parts = PlayerFeature(bar).render()
        assert '选择音乐文件夹' in parts['text']
    finally:
        PlayerFeature._mci = old_mci
        PlayerFeature._playing = old_playing
        PlayerFeature._tracks_cache = old_cache


def test_player_system_mode():
    class FakeSystem:
        def __init__(self, state):
            self.state = state

        def snapshot(self):
            return self.state

        def toggle(self):
            return True

        def next(self):
            return True

        def prev(self):
            return True

    old = PlayerFeature._system
    old_audio = PlayerFeature._audio
    try:
        PlayerFeature._audio = _FakeAudio(False)   # 不让真实音频探测影响「没歌」分支
        PlayerFeature._system = FakeSystem({'title': '七里香', 'artist': '周杰伦',
                                            'app': '网易云音乐', 'playing': True})
        bar = make_bar({'playerSource': 'system'})
        parts = PlayerFeature(bar).render()
        assert parts['branch'] == '▶'
        assert parts['text'] == '七里香 - 周杰伦   网易云音乐'

        PlayerFeature._system = FakeSystem(None)
        parts = PlayerFeature(bar).render()
        assert '未检测到' in parts['text']
    finally:
        PlayerFeature._system = old
        PlayerFeature._audio = old_audio


def test_charts_parse_and_cache():
    sample = {'result': {'tracks': [
        {'id': 1, 'name': '降温', 'artists': [{'name': 'Zzh'}]},
        {'id': 2, 'name': '无歌手', 'artists': []},
        {'id': 3, 'name': '', 'artists': [{'name': 'X'}]},
    ]}}
    tracks = parse_chart(sample)
    assert len(tracks) == 2
    assert tracks[0] == {'id': 1, 'name': '降温', 'artist': 'Zzh'}
    assert tracks[1]['artist'] == ''
    assert len(CHARTS) == 4

    old = net.open_url
    net.open_url = lambda *a, **k: json.dumps(sample).encode('utf-8')
    try:
        service = ChartService()
        assert service.get(3778678) is None      # 首次返回 None，后台加载
        got = None
        for _ in range(40):
            time.sleep(0.05)
            got = service.get(3778678)
            if got:
                break
        assert got and got[0]['name'] == '降温'
        assert service.get(3778678) is got       # 命中缓存
    finally:
        net.open_url = old


def test_config_persists():
    """feature 改配置 → _save_config 落盘 → 重启 _load_config 读回。"""
    from desktop_bar.bar import ThiefDesktopBar

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, 'cfg.json')
        bar = make_bar({
            'clockCity': {'name': '上海', 'lat': 31.2304, 'lon': 121.4737, 'code': '101020100'},
            'sysmonItems': ['cpu', 'net'],
        })
        bar.config_file = path
        bar.width = 860
        bar.alpha = 0.95
        bar.theme_name = 'vscode-dark'
        bar._atomic_write_json = ThiefDesktopBar._atomic_write_json
        ThiefDesktopBar._save_config(bar)

        with open(path, encoding='utf-8') as f:
            saved = json.load(f)
        assert saved['clockCity']['name'] == '上海'
        assert saved['clockCity']['code'] == '101020100'
        assert saved['sysmonItems'] == ['cpu', 'net']

        # 模拟重启：只靠磁盘配置恢复
        bar2 = make_bar()
        bar2.config_file = path
        bar2.root = SimpleNamespace(wm_attributes=lambda *a: None)
        bar2.theme_name = 'vscode-dark'
        bar2.theme = ThiefDesktopBar.THEMES['vscode-dark']
        bar2.THEMES = ThiefDesktopBar.THEMES
        bar2._merge_sync_config = types.MethodType(ThiefDesktopBar._merge_sync_config, bar2)
        for name in ('_clamp_font_size', '_clamp_auto_boss', '_clean_tag_list'):
            setattr(bar2, name, getattr(ThiefDesktopBar, name))
        bar2._BOOL_CONFIG_KEYS = ThiefDesktopBar._BOOL_CONFIG_KEYS
        bar2._ENUM_CONFIG_KEYS = ThiefDesktopBar._ENUM_CONFIG_KEYS
        ThiefDesktopBar._load_config(bar2)
        assert bar2.config['clockCity']['name'] == '上海'
        assert bar2.config['clockCity']['code'] == '101020100'
        assert bar2.config['sysmonItems'] == ['cpu', 'net']


def test_lyrics_parse():
    raw = '\n'.join([
        '[ti:歌名]',
        '[ar:歌手]',
        '[offset:0]',
        '[00:00.00]歌名 - 歌手',
        '[00:02.00]作词：张三',
        '[00:03.50]音乐总监：李四',
        '[00:04.00]Program：王五',
        '[00:05.00]第一句',
        '[00:05.00]第一句',
        '[00:12.00][00:20.00]重复句',
        '[01:02.50]第二句',
        '[01:10.123]第三句',
    ])
    lines = parse_lrc(raw, title='歌名')
    assert lines == [(5.0, '第一句'), (12.0, '重复句'), (20.0, '重复句'),
                     (62.5, '第二句'), (70.123, '第三句')], lines

    # offset 会让整首歌词平移
    shifted = parse_lrc('[offset:500]\n[00:10.00]一句', title='歌名')
    assert shifted == [(9.5, '一句')], shifted

    assert parse_lrc('') == []
    assert parse_lrc('[00:01.00]') == []


def test_lyrics_current_line():
    lines = [(5.0, 'A'), (10.0, 'B'), (20.0, 'C')]
    assert current_line(lines, -3) == ''
    assert current_line(lines, 4.999) == ''
    assert current_line(lines, 5.0) == 'A'
    assert current_line(lines, 19.9) == 'B'
    assert current_line(lines, 10 ** 9) == 'C'
    assert current_line([], 10) == ''


def test_lyrics_score():
    original = {'name': '晴天', 'singer': [{'name': '周杰伦'}]}
    cover = {'name': '晴天 (原唱 周杰伦)', 'singer': [{'name': 'RyaVocal'}]}
    other = {'name': '十年', 'singer': [{'name': '陈奕迅'}]}
    best = score_song(original, '晴天', '周杰伦')
    assert best > score_song(cover, '晴天', '周杰伦')
    assert best > score_song(other, '晴天', '周杰伦')
    # 多歌手要能拆开比对
    assert score_song({'name': '如果可以', 'singer': [{'name': '汪苏泷'}]},
                      '如果可以 (Live版)', '汪苏泷/徐佳莹') > 6


def test_title_parsing():
    # 三个客户端的常见标题格式
    assert parse_title('晴天 - 周杰伦 - 网易云音乐', '网易云音乐') == ('晴天', '周杰伦')
    assert parse_title('晴天 - 周杰伦 - QQ音乐', 'QQ音乐') == ('晴天', '周杰伦')
    assert parse_title('晴天 - 周杰伦 - 汽水音乐', '汽水音乐') == ('晴天', '周杰伦')
    # 汽水可能只给歌名
    assert parse_title('晴天', '汽水音乐') == ('晴天', '')
    assert parse_title('周杰伦 - 晴天', 'QQ音乐') == ('周杰伦', '晴天')


def test_nowplaying_filter():
    # 正常播放器窗口
    assert looks_like_song('晴天', '周杰伦', 'cloudmusic.exe')
    assert looks_like_song('晴天', '周杰伦', 'qqmusic.exe')
    # 浏览器标签页：标题也长成「歌名 - 网站」，但只是网页标题
    assert not looks_like_song(
        'QQ音乐-千万正版音乐海量无损曲库新歌热歌天天畅听的高品质音乐平台！', 'Google Chrome', 'chrome.exe')
    assert not looks_like_song('晴天', 'Google Chrome', 'unknown.exe')
    assert not looks_like_song('晴天', 'Microsoft Edge', 'unknown.exe')
    # 播放器辅助窗口 / 超长网页标题
    assert not looks_like_song('桌面歌词', '', 'cloudmusic.exe')
    assert not looks_like_song('x' * 41, '', 'cloudmusic.exe')
    assert not looks_like_song('', '周杰伦', 'cloudmusic.exe')


def test_netease_playlist():
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, 'webdata', 'file'))
        path = os.path.join(td, 'webdata', 'file', 'playingList')
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump({'list': [
                {'track': {'id': 111, 'name': '晴天', 'duration': 269000,
                           'artists': [{'name': '周杰伦'}]}},
                {'track': {'id': 222, 'name': '晴天', 'duration': 200000,
                           'artists': [{'name': '翻唱歌手'}]}},
                {'track': {'id': 333, 'name': '没有歌手字段', 'duration': 100000}},
            ]}, handle, ensure_ascii=False)

        old = os.environ.get('ST_THIEF_NETEASE_DIR')
        os.environ['ST_THIEF_NETEASE_DIR'] = td
        try:
            index = netease.PlaylistIndex()
            track = index.find('晴天', '周杰伦')
            assert track['id'] == '111' and track['duration'] == 269000, track
            # 同名不同歌手也能兜底，但排在正主之后
            assert index.find('晴天', '某翻唱')['id'] in ('111', '222')
            assert index.find('没有歌手字段', '')['id'] == '333'
            assert index.find('不存在的歌', '') is None
            assert index.find('', '') is None
            assert netease.playlist_path().endswith('playingList')
        finally:
            if old is None:
                os.environ.pop('ST_THIEF_NETEASE_DIR', None)
            else:
                os.environ['ST_THIEF_NETEASE_DIR'] = old

    # 目录不存在时安静返回 None，不抛异常
    old = os.environ.get('ST_THIEF_NETEASE_DIR')
    os.environ['ST_THIEF_NETEASE_DIR'] = os.path.join(tempfile.gettempdir(), 'no-such-netease-dir')
    try:
        assert netease.playlist_path() is None
        assert netease.PlaylistIndex().find('晴天', '周杰伦') is None
    finally:
        if old is None:
            os.environ.pop('ST_THIEF_NETEASE_DIR', None)
        else:
            os.environ['ST_THIEF_NETEASE_DIR'] = old


def test_resolve_lyrics_source():
    class FakeIndex:
        def find(self, title, artist):
            return {'id': '9876', 'duration': 300000}

    old_fetch = netease.fetch_lyric
    old_qq_search = lyrics_service.search_song
    old_qq_fetch = lyrics_service.fetch_lyric
    try:
        calls = []

        def fake_netease(song_id):
            calls.append(('netease', song_id))
            return '[00:01.00]网易云一句'

        netease.fetch_lyric = fake_netease
        lyrics_service.search_song = lambda title, artist: calls.append(('qq', title)) or None
        lines, source = lyrics_mod.resolve_lyrics('歌', '手', FakeIndex())
        assert source == 'netease' and lines == [(1.0, '网易云一句')], (source, lines)
        assert calls == [('netease', '9876')], calls

        # 网易云这首没词 → 落到 QQ
        netease.fetch_lyric = lambda song_id: ''
        lyrics_service.search_song = lambda title, artist: {'mid': 'qqmid', 'interval': 200}
        lyrics_service.fetch_lyric = lambda mid: '[00:02.00]QQ一句'
        lines, source = lyrics_mod.resolve_lyrics('歌', '手', FakeIndex())
        assert source == 'qq' and lines == [(2.0, 'QQ一句')], (source, lines)

        # 用 QQ 音乐 / 汽水音乐播放时，不套用网易云歌单里的同名歌曲
        netease_calls = []
        netease.fetch_lyric = lambda song_id: netease_calls.append(song_id) or '[00:01.00]网易云'
        lyrics_service.search_song = lambda title, artist: {'mid': 'm', 'interval': 200}
        lyrics_service.fetch_lyric = lambda mid: '[00:02.00]QQ一句'
        lines, source = lyrics_mod.resolve_lyrics('歌', '手', FakeIndex(), app='QQ音乐')
        assert source == 'qq' and not netease_calls, (source, netease_calls)

        # 两家都没有 → 空列表，交给静态占位
        netease.fetch_lyric = lambda song_id: ''
        lyrics_service.search_song = lambda title, artist: None
        assert lyrics_mod.resolve_lyrics('歌', '手', FakeIndex()) == ([], '')
    finally:
        netease.fetch_lyric = old_fetch
        lyrics_service.search_song = old_qq_search
        lyrics_service.fetch_lyric = old_qq_fetch


class _FakeAudio:
    def __init__(self, playing):
        self.playing = playing

    def is_playing(self):
        return self.playing


class _FakeLyrics:
    def __init__(self, lines):
        self.lines = lines
        self.calls = []

    def get(self, title, artist, app=''):
        self.calls.append((title, artist, app))
        return self.lines


def test_player_lyric_text():
    old_lyrics = PlayerFeature._lyrics
    old_state = (PlayerFeature._lyric_key, PlayerFeature._lyric_lines, PlayerFeature._lyric_anchored)
    try:
        PlayerFeature._lyrics = _FakeLyrics([(5.0, '第一句'), (30.0, '第二句')])
        PlayerFeature._lyric_key = None
        PlayerFeature._lyric_lines = None
        bar = make_bar({'lyricEnabled': True})
        feature = PlayerFeature(bar)

        # 看着这首歌开始（锚点可信）→ 第一句之前是前奏
        PlayerFeature._lyric_anchored = True
        assert feature._lyric_text('歌', '手', 0) == '♪  前奏…'
        assert feature._lyric_text('歌', '手', 6) == '♪  第一句'
        assert feature._lyric_text('歌', '手', 40) == '♪  第二句'

        # 切皮时歌已播到一半（锚点不可信）→ 提示校准，而不是假装还在前奏
        PlayerFeature._lyric_key = None
        PlayerFeature._lyric_lines = None
        feature._advance_clock('歌|手', True)
        assert PlayerFeature._lyric_anchored is False
        assert feature._lyric_text('歌', '手', 0) == '♪  点右翼校准歌词'

        # 歌词偏移：+10 秒 = 让进度看起来更靠后
        bar.config['lyricOffset'] = 10
        assert feature._lyric_text('歌', '手', 21) == '♪  第二句'
        bar.config['lyricOffset'] = 0.0

        # 关掉歌词 → 回落静态占位
        bar.config['lyricEnabled'] = False
        assert feature._lyric_text('歌', '手', 40) is None
        bar.config['lyricEnabled'] = True

        # 确认没有歌词 → 也回落静态占位
        PlayerFeature._lyrics = _FakeLyrics([])
        PlayerFeature._lyric_lines = None
        PlayerFeature._lyric_key = None
        assert feature._lyric_text('无词歌', '某人', 5) is None
    finally:
        PlayerFeature._lyrics = old_lyrics
        PlayerFeature._lyric_key, PlayerFeature._lyric_lines, PlayerFeature._lyric_anchored = old_state


def test_player_hotkey_routing():
    import desktop_bar.features.player.feature as feature_mod

    assert parse_combo('ctrl+shift+alt+p') == ([0x11, 0x10, 0x12], ord('P'))
    assert parse_combo('ctrl+alt+right') == ([0x11, 0x12], 0x27)
    assert parse_combo('') is None and parse_combo('ctrl+nope') is None

    # 配置里的脏数据不会进内存
    valid = PlayerFeature.validate({'playerHotkeys': {
        'sodamusic.exe': {'toggle': 'ctrl+shift+alt+p', 'next': 'ctrl+shift+alt+left', 'bad': 'x'},
        'qqmusic.exe': {'toggle': 'ctrl+nope'},
        'broken': 'not-a-dict',
    }})
    assert valid['playerHotkeys'] == {'sodamusic.exe': {
        'toggle': 'ctrl+shift+alt+p', 'next': 'ctrl+shift+alt+left'}}

    calls = []
    old_send = feature_mod.send_combo
    old_system = PlayerFeature._system
    try:
        class FakeSystem:
            def snapshot(self):
                return {'title': '泪海', 'artist': '柯以汀', 'app': '汽水音乐',
                        'exe': 'sodamusic.exe', 'playing': True}

            def toggle(self):
                calls.append('media-toggle')

            def next(self):
                calls.append('media-next')

            def prev(self):
                calls.append('media-prev')

        PlayerFeature._system = FakeSystem()
        feature_mod.send_combo = lambda combo: calls.append(('combo', combo)) or True
        bar = make_bar({'playerSource': 'system',
                        'playerHotkeys': {'sodamusic.exe': {'toggle': 'ctrl+shift+alt+p'}}})
        bar.root = SimpleNamespace(after=lambda *a, **k: None)
        feature = PlayerFeature(bar)

        feature._control('toggle')        # 配了快捷键 → 发组合键
        assert calls[-1] == ('combo', 'ctrl+shift+alt+p'), calls
        feature._control('next')          # 没配 → 退回媒体键
        assert calls[-1] == 'media-next', calls
    finally:
        feature_mod.send_combo = old_send
        PlayerFeature._system = old_system


def test_audio_session_priority():
    import desktop_bar.features.player.nowplaying as np_mod
    import desktop_bar.features.player.feature as feature_mod
    from desktop_bar.features.player import audio as audio_mod

    old_windows = np_mod.window_titles
    old_soda = np_mod.soda.state
    old_sessions = audio_mod.sessions
    old_feature_sessions = feature_mod.sessions
    old_audio = PlayerFeature._audio
    try:
        # 窗口里有 QQ 的歌，但真正在出声的是汽水
        np_mod.window_titles = lambda: [('晴天 - 周杰伦', 'qqmusic.exe')]
        np_mod.soda.state = lambda: {'title': '泪海', 'artist': '柯以汀',
                                     'app': '汽水音乐', 'exe': 'sodamusic.exe', 'playing': True}
        audio_mod.sessions = lambda: SimpleNamespace(active_exes=lambda: {'sodamusic.exe'})
        state = np_mod.SystemMedia().snapshot()
        assert state['app'] == '汽水音乐', state

        # 汽水暂停（不在 Active 列表）→ 回到 QQ
        audio_mod.sessions = lambda: SimpleNamespace(active_exes=lambda: {'qqmusic.exe'})
        state = np_mod.SystemMedia().snapshot()
        assert state['app'] == 'QQ音乐', state

        # 会话接口不可用 → 退回「谁开始得晚」
        audio_mod.sessions = lambda: SimpleNamespace(active_exes=lambda: None)
        assert np_mod.SystemMedia().snapshot()['app'] in ('QQ音乐', '汽水音乐')

        # 歌词时间轴：只认本客户端的会话状态，别的程序响不算
        bar = make_bar({'playerSource': 'system'})
        feature = PlayerFeature(bar)
        PlayerFeature._audio = _FakeAudio(True)
        feature_mod.sessions = lambda: SimpleNamespace(active_exes=lambda: {'sodamusic.exe'})
        assert feature._app_is_playing('sodamusic.exe') is True
        assert feature._app_is_playing('qqmusic.exe') is False
        # 拿不到会话就退回设备峰值
        feature_mod.sessions = lambda: SimpleNamespace(active_exes=lambda: None)
        assert feature._app_is_playing('qqmusic.exe') is True
    finally:
        np_mod.window_titles = old_windows
        np_mod.soda.state = old_soda
        audio_mod.sessions = old_sessions
        feature_mod.sessions = old_feature_sessions
        PlayerFeature._audio = old_audio


def test_soda_queue():
    import time as _time

    def write(path, feed):
        with open(path, 'wb') as handle:
            handle.write(b'LUNA' + gzip.compress(json.dumps(feed, ensure_ascii=False).encode('utf-8')))

    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, 'LunaStorage'))
        path = os.path.join(td, 'LunaStorage', 'QueueCache')
        feed = {'u_1:feed': {
            'lastPlayedKey': 'track-222',
            'playables': [
                {'key': 'track-111', 'track': {'id': '111', 'name': '旧歌', 'artists': [{'name': 'A'}]}},
                {'key': 'track-222', 'track': {'id': '222', 'name': '泪海', 'duration': 200000,
                                               'artists': [{'name': '柯以汀'}]}},
                {'key': 'track-333', 'track': {'id': '333', 'name': '无歌手'}},
            ],
        }}
        write(path, feed)

        old = os.environ.get('ST_THIEF_SODA_DIR')
        os.environ['ST_THIEF_SODA_DIR'] = td
        try:
            queue = soda.SodaQueue()
            assert queue.current()['title'] == '泪海'
            assert queue.state() == {'title': '泪海', 'artist': '柯以汀',
                                     'app': '汽水音乐', 'exe': 'sodamusic.exe',
                                     'playing': True}

            # 切歌后缓存更新（mtime 变了才重读）
            feed['u_1:feed']['lastPlayedKey'] = 'track-333'
            write(path, feed)
            os.utime(path, (_time.time() + 5, _time.time() + 5))
            assert queue.current()['title'] == '无歌手' and queue.current()['artist'] == ''
        finally:
            if old is None:
                os.environ.pop('ST_THIEF_SODA_DIR', None)
            else:
                os.environ['ST_THIEF_SODA_DIR'] = old

    # 没装汽水 / 缓存缺失时安静返回 None
    old = os.environ.get('ST_THIEF_SODA_DIR')
    os.environ['ST_THIEF_SODA_DIR'] = os.path.join(tempfile.gettempdir(), 'no-such-soda')
    try:
        assert soda.cache_path() is None
        assert soda.SodaQueue().current() is None
    finally:
        if old is None:
            os.environ.pop('ST_THIEF_SODA_DIR', None)
        else:
            os.environ['ST_THIEF_SODA_DIR'] = old


def test_player_manual_track():
    class NoSystem:
        def snapshot(self):
            return None

    old_system = PlayerFeature._system
    old_lyrics = PlayerFeature._lyrics
    old_audio = PlayerFeature._audio
    old_manual = PlayerFeature._manual_track
    old_state = (PlayerFeature._lyric_key, PlayerFeature._lyric_lines, PlayerFeature._lyric_anchored)
    try:
        PlayerFeature._system = NoSystem()
        PlayerFeature._audio = _FakeAudio(False)     # 探测不到出声，不会去枚举进程
        PlayerFeature._lyrics = _FakeLyrics([(5.0, '第一句')])
        PlayerFeature._manual_track = None
        PlayerFeature._lyric_key, PlayerFeature._lyric_lines = None, None

        bar = make_bar({'playerSource': 'system', 'lyricEnabled': True})
        feature = PlayerFeature(bar)
        assert '未检测到' in feature.render()['text']

        # 手动指定（汽水这类读不到歌名的客户端）
        PlayerFeature._manual_track = {'title': '晴天', 'artist': '周杰伦'}
        parts = feature.render()
        assert parts['text'] == '晴天 - 周杰伦   手动指定', parts
        assert parts['reply'] == '♪  点右翼校准歌词', parts
    finally:
        PlayerFeature._system = old_system
        PlayerFeature._lyrics = old_lyrics
        PlayerFeature._audio = old_audio
        PlayerFeature._manual_track = old_manual
        PlayerFeature._lyric_key, PlayerFeature._lyric_lines, PlayerFeature._lyric_anchored = old_state


def test_player_lyric_clock():
    cls = PlayerFeature
    old_audio = cls._audio
    old_state = (cls._lyric_key, cls._lyric_pos, cls._lyric_at, cls._lyric_lines, cls._lyric_anchored)
    try:
        cls._audio = _FakeAudio(True)
        cls._lyric_key, cls._lyric_pos, cls._lyric_at, cls._lyric_lines = None, 0.0, 0.0, None
        feature = cls(make_bar({}))

        assert feature._advance_clock('a|b', True) == 0.0
        assert cls._lyric_key == 'a|b'

        cls._lyric_at -= 3.0          # 假装过了 3 秒
        assert abs(feature._advance_clock('a|b', True) - 3.0) < 0.05

        cls._lyric_at -= 5.0          # 暂停期间不该继续走
        assert abs(feature._advance_clock('a|b', False) - 3.0) < 0.05

        # 探测不可用（None）时按「在放」处理，宁可多走也别卡住
        cls._lyric_at -= 2.0
        assert abs(feature._advance_clock('a|b', None) - 5.0) < 0.05

        # 换歌归零，并清掉上一首的歌词行
        cls._lyric_lines = [(1.0, '上一首')]
        assert feature._advance_clock('c|d', True) == 0.0
        assert cls._lyric_lines is None
        # 一直在跟歌 → 新歌是我们眼看着开始的，起点可信
        assert cls._lyric_anchored is True
    finally:
        cls._audio = old_audio
        cls._lyric_key, cls._lyric_pos, cls._lyric_at, cls._lyric_lines, cls._lyric_anchored = old_state


class _FakeEntry:
    def __init__(self):
        self.text = ''

    def get(self):
        return self.text

    def delete(self, *args):
        self.text = ''

    def insert(self, index, value):
        self.text = value

    def xview_moveto(self, value):
        pass

    def winfo_width(self):
        return 0


def test_boss_reply_ghost():
    # 只借 LayoutMixin 的两个方法，输入框换成假的，不建真实窗口
    bar = types.SimpleNamespace.__new__(types.SimpleNamespace)
    bar.entry_reply = _FakeEntry()
    bar._boss_reply_user = False
    bar._boss_reply_ghost = ''
    bar.is_boss_key = True
    bar._fit_reply_text = types.MethodType(LayoutMixin._fit_reply_text, bar)
    bar._set_boss_reply_text = types.MethodType(LayoutMixin._set_boss_reply_text, bar)
    bar._release_boss_reply_ghost = types.MethodType(InputMixin._release_boss_reply_ghost, bar)

    bar._set_boss_reply_text('♪  第一句')
    assert bar.entry_reply.get() == '♪  第一句'
    assert bar._boss_reply_ghost == '♪  第一句'

    # 下一句自动替换（仍是假文案，不算用户输入）
    bar._set_boss_reply_text('♪  第二句')
    assert bar.entry_reply.get() == '♪  第二句'

    # 方向键不该把假文案清掉
    assert bar._release_boss_reply_ghost(
        SimpleNamespace(char='', keysym='Left')) is False
    assert bar.entry_reply.get() == '♪  第二句'

    # 真开始打字 → 先清空假文案，交还控制权
    assert bar._release_boss_reply_ghost(SimpleNamespace(char='你', keysym='n')) is True
    assert bar.entry_reply.get() == ''
    assert bar._boss_reply_user is True

    bar._set_boss_reply_text('♪  第三句')
    assert bar.entry_reply.get() == '', "交还控制权后不该再被歌词覆盖"

    # 用户自己的草稿也不能被覆盖
    bar._boss_reply_user = False
    bar._boss_reply_ghost = ''
    bar.entry_reply.text = '我自己写的'
    bar._set_boss_reply_text('♪  第四句')
    assert bar.entry_reply.get() == '我自己写的'


def main():
    check('预置城市 / id / dict 解析', test_preset_lookup)
    check('中国天气网 dataSK 解析', test_cn_payload_parse)
    check('WMO 天气代码映射', test_wmo_mapping)
    check('离线模式不发请求并降级', test_offline_degrades)
    check('时钟兜底文案 + 秒级格式', test_clock_render_fallback)
    check('实时天气与城市名注入', test_clock_render_live)
    check('城市切换与持久化', test_clock_city_switch)
    check('监控项过滤 / 渲染 / 清空右翼', test_sysmon_render)
    check('监控项勾选 / 至少保留一项 / 恢复默认', test_sysmon_toggle)
    check('右翼点击分流（城市 / 监控 / 楼层）', test_right_info_click_routing)
    check('播放器曲目解析 / 扫描 / 真实进度', test_player_render_and_validate)
    check('播放器读取系统播放器 / 降级', test_player_system_mode)
    check('网易云榜单解析 / 缓存', test_charts_parse_and_cache)
    check('LRC 解析（制作信息 / offset / 去重）', test_lyrics_parse)
    check('歌词当前行定位', test_lyrics_current_line)
    check('搜索结果打分（优先原唱）', test_lyrics_score)
    check('输入框歌词渲染 / 偏移 / 关闭', test_player_lyric_text)
    check('控制通道（快捷键优先，否则媒体键）', test_player_hotkey_routing)
    check('音频会话优先（暂停的客户端不顶掉在放的）', test_audio_session_priority)
    check('汽水本地队列 → 当前曲目', test_soda_queue)
    check('读不到歌名时手动指定', test_player_manual_track)
    check('歌词时间轴（暂停冻结 / 换歌归零）', test_player_lyric_clock)
    check('三客户端窗口标题解析', test_title_parsing)
    check('窗口标题过滤（浏览器标签不算歌）', test_nowplaying_filter)
    check('网易云本地歌单 → 歌曲 ID', test_netease_playlist)
    check('歌词来源优先级（网易云 ID → QQ）', test_resolve_lyrics_source)
    check('输入框假文案与用户接管', test_boss_reply_ghost)
    check('feature 配置落盘与重启读回', test_config_persists)
    print(f"\n全部 {passed} 项测试通过")


if __name__ == '__main__':
    main()
