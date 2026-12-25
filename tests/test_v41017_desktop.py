# -*- coding: utf-8 -*-
"""v4.10.17 桌面端回归：pending 落盘失败/不覆盖、配置回退事务一致、混版只读、select_client 绑定。"""
import base64
import json
import os
import select as _select
import socket
import struct
import sys
import tempfile
import threading
import time
import types

ROOT = os.environ.get('ST_THIEF_REPO') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
features = types.ModuleType('desktop_bar.features')
features.FEATURES = {}
features.get_feature = lambda *a: None
sys.modules['desktop_bar.features'] = features
from desktop_bar.ui.core import ConfigMixin
from desktop_bar.ui.input import InputMixin
from desktop_bar.ws_server import SimpleWebSocketServer
import desktop_bar.paths as paths


class Server:
    def __init__(self, ok=True):
        self.frames = []
        self.ok = ok

    def broadcast(self, frame):
        self.frames.append(frame)
        return self.ok


class Entry:
    def __init__(self, text=''):
        self.v = text

    def get(self):
        return self.v

    def delete(self, *a):
        self.v = ''

    def insert(self, idx, text):
        self.v = self.v[:idx] + text + self.v[idx:]


class Root:
    def __init__(self):
        self.jobs = {}
        self.seq = 0

    def after(self, delay, fn, *args):
        self.seq += 1
        self.jobs[self.seq] = (fn, args)
        return self.seq

    def after_cancel(self, job):
        self.jobs.pop(job, None)

    def wm_attributes(self, *a, **k):
        pass


class Bar(ConfigMixin, InputMixin):
    def __init__(self, td):
        self.is_boss_key = False
        self.is_generating = False
        self.server = Server()
        self.config = {'strictWhitelist': True, 'filterMode': 'pure'}
        self.config_file = os.path.join(td, 'thief_bar_config.json')
        self._chat_id = 'chatA'
        self.floor = 1
        self.cur_idx = 1
        self._pending_floor_step = None
        self._resume_offset = None
        self.reply_choices = ()
        self._synced_once = True
        self._reading_offset = 0
        self._is_resizing = False
        self.width = 860
        self.alpha = 0.95
        self.theme_name = 'vscode-dark'
        self.THEMES = {'vscode-dark': {}}
        self.theme = {}
        self.root = Root()
        self.entry_reply = Entry()
        self.hints = []
        self._bound_client_id = 'cid1'
        self._bound_chat_id = 'chatA'
        self._bound_client_protocol = 3
        self._pending_reply = None
        self._pending_reply_job = None
        self.rendered = []

    def flash_hint(self, text):
        self.hints.append(text)

    def _update_display(self):
        self.rendered.append(('boss' if self.is_boss_key else 'reader', getattr(self, 'current_sentence', '')))

    def _apply_generation_status(self, d):
        pass

    def _close_reply_choices(self):
        pass

    def set_window_width(self, width):
        self.width = width

    def toggle_boss(self, forced_state=None):
        self.is_boss_key = bool(forced_state) if forced_state is not None else not self.is_boss_key
        self._update_display()


def rounds(name, fn, n=3):
    for r in range(1, n + 1):
        fn(r)
        print(f'ok {name} {r}/{n}')


# ---------------- P1-02 桌面 pending 落盘失败：安全拒绝发送，保留草稿 ----------------
def test_pending_persist_failure(r):
    with tempfile.TemporaryDirectory() as td:
        b = Bar(td)

        def deny(path, data):
            raise OSError('simulated pending write failure')
        b._atomic_write_json = deny
        b.entry_reply.v = '落盘失败桌面草稿' + str(r)
        b._submit_reply()
        assert b.server.frames == [], 'persist failure must not broadcast reply'
        assert b.entry_reply.v == '落盘失败桌面草稿' + str(r), 'draft must stay'
        assert b._pending_reply is None, 'no pending kept when log not durable'
        assert not os.path.exists(b._pending_reply_file()), 'no pending file created'
        assert any('无法保存发送事务' in h for h in b.hints), b.hints

rounds('P1-02 desktop pending persist failure refuses send & keeps draft', test_pending_persist_failure)

# ---------------- P1-02 未确认期间不可覆盖/淘汰 pending；同文重试复用 requestId ----------------
def test_pending_no_overwrite(r):
    with tempfile.TemporaryDirectory() as td:
        b = Bar(td)
        b.entry_reply.v = '第一笔待确认' + str(r)
        b._submit_reply()
        rid = b._pending_reply['requestId']
        first_frames = len(b.server.frames)
        assert first_frames == 1 and os.path.exists(b._pending_reply_file())
        saved = json.load(open(b._pending_reply_file(), encoding='utf-8'))
        assert saved['requestId'] == rid and saved['text'] == '第一笔待确认' + str(r)
        # 改文字再发送：不得另开事务/覆盖 pending 文件；草稿仍保留
        b.entry_reply.v = '第二笔新草稿' + str(r)
        b._submit_reply()
        assert len(b.server.frames) == first_frames, 'unresolved pending must block new requestId'
        assert b._pending_reply['requestId'] == rid and b._pending_reply['text'] == '第一笔待确认' + str(r)
        still = json.load(open(b._pending_reply_file(), encoding='utf-8'))
        assert still['requestId'] == rid and still['text'] == '第一笔待确认' + str(r)
        assert b.entry_reply.v == '第二笔新草稿' + str(r), 'new draft preserved'
        assert any('尚未确认' in h for h in b.hints), b.hints
        # 恢复原文本重试：复用同一 requestId 与 target
        b.entry_reply.v = '第一笔待确认' + str(r)
        b._submit_reply()
        assert len(b.server.frames) == first_frames + 1
        frame = b.server.frames[-1]
        assert frame['requestId'] == rid and frame['action'] == 'reply' and frame['text'] == '第一笔待确认' + str(r)

rounds('P1-02 unresolved pending blocks overwrite and reuses requestId', test_pending_no_overwrite)

# ---------------- P1-03 原子替换失败：不切权威位置；配置/密钥/事务/位置/PID/热键日志来源一致 ----------------
def test_config_fallback_failure(r):
    with tempfile.TemporaryDirectory() as td:
        home = os.path.join(td, 'home'); primary_dir = os.path.join(td, 'data-dir')
        os.makedirs(home); os.makedirs(primary_dir)
        old_home = os.environ.get('HOME')
        os.environ['HOME'] = home
        try:
            p = os.path.join(primary_dir, 'thief_bar_config.json')
            with open(p, 'w', encoding='utf-8') as f:
                json.dump({'barWidth': 860, 'savedAt': 100.0}, f)
            for name, content in (('thief_bar_bridge.token', 'tok-primary-' + str(r)),
                                  ('thief_bar_position.json', '{"floor": 3, "curIdx": 2, "pageOffset": 0}'),
                                  ('thief_bar_window_position.json', '{"x": 11, "y": 22}'),
                                  ('thief_bar.pid', '424242'),
                                  ('bar_hotkey_helper.log', 'primary-hotkey-log')):
                with open(os.path.join(primary_dir, name), 'w', encoding='utf-8') as f:
                    f.write(content)
            pending = {'requestId': 'r-main-' + str(r), 'text': '主目录待确认草稿' + str(r),
                       'target': 'cid1', 'chatId': 'chatA', 'status': 'accepted', 'createdAt': 1.0}
            with open(os.path.join(primary_dir, 'thief_bar_pending_reply.json'), 'w', encoding='utf-8') as f:
                json.dump(pending, f, ensure_ascii=False)
            b = Bar(td); b.config_file = p
            ConfigMixin._load_config(b)
            b._load_or_create_bridge_token()
            b._restore_pending_reply()
            assert b.width == 860 and b.bridge_token == 'tok-primary-' + str(r)
            assert b.entry_reply.v == '主目录待确认草稿' + str(r)
            # 新宽度保存时原子替换失败
            def guarded(path, data):
                if os.path.abspath(str(path)) == os.path.abspath(p):
                    raise OSError('simulated atomic replace failure')
                return ConfigMixin._atomic_write_json(path, data)
            b._atomic_write_json = guarded
            b.width = 1010
            assert b._save_config() is False
            assert os.path.abspath(b.config_file) == os.path.abspath(p), 'failed save must keep authority'
            assert not os.path.exists(os.path.join(home, '.st_thief_bar_config.json')), 'must not write HOME fallback'
            assert not os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json'))
            assert not os.path.exists(os.path.join(home, 'thief_bar_bridge.token'))
            assert json.load(open(p, encoding='utf-8'))['barWidth'] == 860, 'primary config untouched'
            assert open(os.path.join(primary_dir, 'thief_bar_bridge.token'), encoding='utf-8').read() == 'tok-primary-' + str(r)
            assert json.load(open(os.path.join(primary_dir, 'thief_bar_pending_reply.json'), encoding='utf-8'))['requestId'] == 'r-main-' + str(r)
            assert getattr(b, '_last_save_error', None) is not None
            # 重启：仍读主目录 860，草稿/事务/密钥不丢，全部运行时文件同根
            n = Bar(td); n.config_file = p
            ConfigMixin._load_config(n)
            n._load_or_create_bridge_token()
            n._restore_pending_reply()
            assert os.path.abspath(n.config_file) == os.path.abspath(p) and n.width == 860, (n.config_file, n.width)
            assert n.bridge_token == 'tok-primary-' + str(r)
            assert n.entry_reply.v == '主目录待确认草稿' + str(r)
            assert n._pending_reply['requestId'] == 'r-main-' + str(r) and n._pending_reply['status'] == 'unknown'
            for path in (n.token_file, n._pending_reply_file(), n._position_file(), n._window_position_file(), n._pid_file_path()):
                assert os.path.abspath(os.path.dirname(path)) == os.path.abspath(primary_dir), (path, primary_dir)
            # 主目录恢复可写：成功保存仍留在主目录，不新建 HOME 备用
            n._atomic_write_json = ConfigMixin._atomic_write_json
            n.width = 1010
            assert n._save_config() is True
            assert json.load(open(p, encoding='utf-8'))['barWidth'] == 1010
            assert not os.path.exists(os.path.join(home, '.st_thief_bar_config.json'))
        finally:
            if old_home is None: os.environ.pop('HOME', None)
            else: os.environ['HOME'] = old_home

rounds('P1-03 failed primary save keeps authority/pending/token across restart', test_config_fallback_failure)

# ---------------- P1-03 选定来源后整体迁移缺失运行时文件（保留原文件，不覆盖已有） ----------------
def test_config_runtime_migration(r):
    with tempfile.TemporaryDirectory() as td:
        home = os.path.join(td, 'home'); primary_dir = os.path.join(td, 'data-dir')
        os.makedirs(home); os.makedirs(primary_dir)
        old_home = os.environ.get('HOME'); os.environ['HOME'] = home
        try:
            p = os.path.join(primary_dir, 'thief_bar_config.json')
            fb = os.path.join(home, '.st_thief_bar_config.json')
            with open(p, 'w', encoding='utf-8') as f: json.dump({'barWidth': 900, 'savedAt': 100.0}, f)
            with open(fb, 'w', encoding='utf-8') as f: json.dump({'barWidth': 1020, 'savedAt': 200.0}, f)
            with open(os.path.join(home, 'thief_bar_bridge.token'), 'w', encoding='utf-8') as f: f.write('tok-fallback')
            with open(os.path.join(primary_dir, 'thief_bar_bridge.token'), 'w', encoding='utf-8') as f: f.write('tok-primary')
            for name, content in (('thief_bar_pending_reply.json', json.dumps({'requestId': 'r-mig-' + str(r), 'text': '迁移草稿', 'target': 'cid1', 'chatId': 'chatA', 'status': 'accepted'})),
                                  ('thief_bar_position.json', '{"floor": 7, "curIdx": 1, "pageOffset": 0}'),
                                  ('thief_bar_window_position.json', '{"x": 33, "y": 44}'),
                                  ('thief_bar.pid', '999'),
                                  ('bar_hotkey_helper.log', 'primary-log')):
                with open(os.path.join(primary_dir, name), 'w', encoding='utf-8') as f: f.write(content)
            m = Bar(td); m.config_file = p
            ConfigMixin._load_config(m)
            m._load_or_create_bridge_token()
            assert os.path.abspath(m.config_file) == os.path.abspath(fb) and m.width == 1020
            assert m.bridge_token == 'tok-fallback', 'existing target token not overwritten'
            assert open(os.path.join(primary_dir, 'thief_bar_bridge.token'), encoding='utf-8').read() == 'tok-primary', 'source kept'
            for name in ('thief_bar_pending_reply.json', 'thief_bar_position.json', 'thief_bar_window_position.json', 'thief_bar.pid', 'bar_hotkey_helper.log'):
                assert os.path.exists(os.path.join(home, name)), 'missing runtime file migrated to chosen root: ' + name
                assert os.path.exists(os.path.join(primary_dir, name)), 'source preserved: ' + name
            assert json.load(open(os.path.join(home, 'thief_bar_pending_reply.json'), encoding='utf-8'))['requestId'] == 'r-mig-' + str(r)
            m._restore_pending_reply()
            assert m.entry_reply.v == '迁移草稿' and m._pending_reply['requestId'] == 'r-mig-' + str(r) and m._pending_reply['status'] == 'unknown'
            assert os.path.abspath(os.path.dirname(m._pending_reply_file())) == os.path.abspath(home)
            # paths 统一解析：备用更新时选择 HOME；主恢复更新后选回主目录
            assert paths.resolve_data_dir(primary_dir) == paths.Path(home)
            with open(p, 'w', encoding='utf-8') as f: json.dump({'barWidth': 930, 'savedAt': 300.0}, f)
            assert paths.resolve_data_dir(primary_dir) == paths.Path(primary_dir)
        finally:
            if old_home is None: os.environ.pop('HOME', None)
            else: os.environ['HOME'] = old_home

rounds('P1-03 chosen root migrates all runtime files preserving sources', test_config_runtime_migration)

# ---------------- 通用真实 WebSocket 客户端助手 ----------------
def ws_connect(port):
    s = socket.create_connection(('127.0.0.1', port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
    s.sendall(req.encode())
    resp = b''
    while b'\r\n\r\n' not in resp:
        chunk = s.recv(1024)
        if not chunk: raise RuntimeError('handshake closed')
        resp += chunk
    assert b'101' in resp.split(b'\r\n')[0], resp
    return s


def ws_send_text(s, text):
    payload = text.encode('utf-8')
    mask = os.urandom(4)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    n = len(payload)
    if n <= 125: header = bytes([0x81, 0x80 | n])
    elif n <= 65535: header = struct.pack('>BBH', 0x81, 0x80 | 126, n)
    else: header = struct.pack('>BBQ', 0x81, 0x80 | 127, n)
    s.sendall(header + mask + masked)


def ws_recv_text(s, timeout=3.0):
    s.settimeout(timeout)
    try:
        head = s.recv(2)
    except socket.timeout:
        return None
    if not head or len(head) < 2: return None
    n = head[1] & 0x7F
    if n == 126: n = struct.unpack('>H', s.recv(2))[0]
    elif n == 127: n = struct.unpack('>Q', s.recv(8))[0]
    payload = b''
    while len(payload) < n:
        chunk = s.recv(n - len(payload))
        if not chunk: return None
        payload += chunk
    return payload.decode('utf-8')


def ws_drain(s, timeout=0.05):
    s.setblocking(False)
    try:
        while _select.select([s], [], [], timeout)[0]:
            try:
                data = s.recv(4096)
                if not data: break
            except BlockingIOError:
                break
        # 关闭非阻塞以便后续带超时 recv
        s.settimeout(3.0)
    finally:
        s.setblocking(True)


def start_server(on_msg=None, on_auth=None, on_event=None):
    srv = SimpleWebSocketServer('127.0.0.1', 0, on_msg or (lambda text, info=None: None), token='tok',
                                on_auth_callback=on_auth, on_client_event=on_event)
    srv.start()
    for _ in range(300):
        try:
            port = srv.server_sock.getsockname()[1]
            if port: return srv, port
        except Exception:
            pass
        time.sleep(.01)
    raise RuntimeError('server not started')


def stop_server(srv):
    srv.running = False
    try: srv.server_sock.close()
    except Exception: pass


# ---------------- P1-04 新桌面 + 旧网页（真实 WS hello 无 protocol）：proto=0，只读，保留草稿 ----------------
def test_new_desktop_old_web_real(r):
    events = []
    srv, port = start_server(on_event=lambda info: events.append(info))
    c = None
    try:
        c = ws_connect(port)
        ws_send_text(c, json.dumps({'action': 'hello', 'token': 'tok'}))
        hello = json.loads(ws_recv_text(c))
        assert hello['action'] == 'hello_ok' and hello['clientProtocol'] == 0 and hello['active'] is True
        for _ in range(300):
            if any(e.get('event') == 'client_auth' and e.get('clientId') == hello['clientId'] for e in events): break
            time.sleep(.01)
        b = Bar(os.path.join(tempfile.gettempdir(), 'v41017-unused'))
        for e in events:
            b._apply_client_event(e)
        assert b._bound_client_protocol == 0, b._bound_client_protocol
        assert b._bound_client_id == hello['clientId']
        # 绑定事件会立即向新绑定页声明一次 boss_state；清掉该合法广播后验证写入被禁止
        b.server.frames.clear()
        b.entry_reply.v = '旧网页忙时草稿' + str(r)
        b._submit_reply()
        assert b.server.frames == [], 'new desktop must not broadcast writes to legacy web'
        assert b.entry_reply.v == '旧网页忙时草稿' + str(r), 'draft preserved'
        assert b._pending_reply is None and not os.path.exists(b._pending_reply_file())
        assert any('升级' in h for h in b.hints), b.hints
        b._bound_client_protocol = 0
        b._submit_reply()
        assert b.server.frames == []
    finally:
        try: c.close()
        except Exception: pass
        stop_server(srv)

rounds('P1-04 new desktop + old web (real WS no protocol) read-only & draft kept', test_new_desktop_old_web_real)

# ---------------- P2-01 select_client 产生 active_changed active=true，桌面绑定随之切换，目标一致 ----------------
def test_select_client_binding(r):
    events = []
    srv, port = start_server(on_event=lambda info: events.append(info))
    a = b = None
    try:
        a = ws_connect(port); b = ws_connect(port)
        ws_send_text(a, json.dumps({'action': 'hello', 'token': 'tok', 'role': 'browser', 'clientId': 'tab-A-' + str(r), 'protocol': 3}))
        ha = json.loads(ws_recv_text(a))
        ws_send_text(b, json.dumps({'action': 'hello', 'token': 'tok', 'role': 'browser', 'clientId': 'tab-B-' + str(r), 'protocol': 3}))
        hb = json.loads(ws_recv_text(b))
        assert ha['active'] is True and hb['active'] is False, (ha, hb)
        for _ in range(300):
            if (any(e.get('event') == 'client_auth' and e.get('clientId') == 'tab-A-' + str(r) for e in events)
                    and any(e.get('event') == 'client_auth' and e.get('clientId') == 'tab-B-' + str(r) for e in events)):
                break
            time.sleep(.01)
        bar = Bar(tempfile.mkdtemp(prefix='v41017-bar-'))
        for e in events:
            if e.get('event') == 'client_auth':
                bar._apply_client_event(e)
        assert bar._bound_client_id == 'tab-A-' + str(r), (bar._bound_client_id, events)
        assert srv.select_client('tab-B-' + str(r)) is True
        for _ in range(300):
            if any(e.get('event') == 'active_changed' and e.get('clientId') == 'tab-B-' + str(r) for e in events): break
            time.sleep(.01)
        ev = [e for e in events if e.get('event') == 'active_changed' and e.get('clientId') == 'tab-B-' + str(r)][-1]
        assert ev.get('active') is True and ev.get('protocol') == 3, ev
        bar._apply_client_event(ev)
        assert bar._bound_client_id == 'tab-B-' + str(r) and bar._bound_client_protocol == 3, (bar._bound_client_id, bar._bound_client_protocol)
        # 服务端真实路由：无 target 的广播只到 B，不到 A
        while ws_recv_text(a, timeout=0.15) is not None:
            pass  # 清掉 A 收到的 client_role(active=False) 通知
        srv.broadcast({'action': 'reply', 'text': '给新活动页' + str(r), 'requestId': 'r-' + str(r), 'target': 'tab-B-' + str(r)})
        got_b = None
        for _ in range(6):
            raw = ws_recv_text(b, timeout=2.0)
            if raw is None: break
            msg = json.loads(raw)
            if msg.get('action') == 'reply':
                got_b = msg
                break
        assert got_b.get('action') == 'reply' and got_b.get('text') == '给新活动页' + str(r), got_b
        assert ws_recv_text(a, timeout=0.15) is None, 'old active A must not receive targeted frame'
        # 桌面入口发送的 payload 目标与绑定一致
        bar.server.frames.clear()  # 绑定事件触发的 boss_state 声明不算写入
        bar.entry_reply.v = '切到B后发送' + str(r)
        bar._submit_reply()
        assert not bar.server.frames and bar.entry_reply.v == '切到B后发送' + str(r)
        # 新标签页首个 chatId 快照到达后才允许写入。
        bar._bound_chat_id = 'character:chat-B/chat-B'
        bar._submit_reply()
        frame = bar.server.frames[-1]
        assert frame['action'] == 'reply' and frame['target'] == 'tab-B-' + str(r) and frame['requestId']
        # 旧连接 A 迟到消息不再转发给桌面（on_msg 未提供，只验证 server 不转发；这里通过事件计数断言 active 已变）
        assert srv.active_client_id == 'tab-B-' + str(r)
    finally:
        for s in (a, b):
            try:
                if s: s.close()
            except Exception: pass
        stop_server(srv)

rounds('P2-01 select_client active_changed(active=true) binds desktop to B', test_select_client_binding)
print('ALL v4.10.17 DESKTOP CHECKS PASSED')
