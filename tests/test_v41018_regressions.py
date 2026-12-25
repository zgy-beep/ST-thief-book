# -*- coding: utf-8 -*-
"""v4.10.18 回归：迁移台账阻止已确认草稿复活、协议 3 双向混版门槛。"""
import base64
import json
import os
import select as _select
import socket
import struct
import sys
import tempfile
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
from desktop_bar.ui.reading import ReadingMixin
from desktop_bar.ws_server import SimpleWebSocketServer, BRIDGE_PROTOCOL_VERSION
import desktop_bar.paths as paths
import desktop_bar.ui.core as core_mod

assert BRIDGE_PROTOCOL_VERSION == 3
assert SimpleWebSocketServer.PROTOCOL_VERSION == 3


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
    def __init__(self, td, protocol=3):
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
        self._bound_client_protocol = protocol
        self._pending_reply = None
        self._pending_reply_job = None
        self._boss_seq = 0

    def flash_hint(self, text):
        self.hints.append(text)

    def _update_display(self):
        pass

    def _apply_generation_status(self, d):
        pass

    def _close_reply_choices(self):
        pass

    def set_window_width(self, width):
        self.width = width


def rounds(name, fn, n=3):
    for r in range(1, n + 1):
        fn(r)
        print(f'ok {name} {r}/{n}')


def write_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)


# ---------------- P1-01 迁移台账：已确认旧草稿不复活，新消息可发送 ----------------
def test_migration_completed_tombstone(r):
    with tempfile.TemporaryDirectory() as td:
        home = os.path.join(td, 'home')
        primary_dir = os.path.join(td, 'primary')
        os.makedirs(home)
        os.makedirs(primary_dir)
        old_home = os.environ.get('HOME')
        os.environ['HOME'] = home
        try:
            primary_cfg = os.path.join(primary_dir, 'thief_bar_config.json')
            fallback_cfg = os.path.join(home, '.st_thief_bar_config.json')
            write_json(primary_cfg, {'barWidth': 860, 'savedAt': 100.0})
            write_json(fallback_cfg, {'barWidth': 1010, 'savedAt': 200.0})
            with open(os.path.join(primary_dir, 'thief_bar_bridge.token'), 'w', encoding='utf-8') as f:
                f.write('tok-primary-' + str(r))
            rid_old = 'r-old-confirmed-' + str(r)
            old_pending = {'requestId': rid_old, 'text': '旧草稿已确认' + str(r),
                           'target': 'cid-old', 'chatId': 'chatA', 'status': 'accepted', 'createdAt': 1.0}
            write_json(os.path.join(primary_dir, 'thief_bar_pending_reply.json'), old_pending)

            # 首次选择较新的备用根，迁移缺失运行时文件并保留原文件
            copied = paths.migrate_runtime_files(primary_dir, home)
            assert 'thief_bar_pending_reply.json' in copied and 'thief_bar_bridge.token' in copied
            assert os.path.exists(os.path.join(primary_dir, 'thief_bar_pending_reply.json'))
            assert os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json'))

            # 旧事务已在备用根确认：写完成墓碑并删除 pending
            b = Bar(td)
            # 已选择备用权威根的桌面实例：事务文件位于备用根（config_file 同目录）
            b.config_file = fallback_cfg
            b._pending_reply = dict(old_pending)
            b._remove_pending_reply_file(old_pending, 'committed')
            assert not os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json'))
            ledger = paths.load_migration_ledger(home)
            assert rid_old in ledger['completed_pending'], ledger

            # 旧来源仍保留旧草稿，再次迁移/重启不得复制回来
            paths.migrate_runtime_files(primary_dir, home)
            assert not os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json'))
            # 模拟重启：新实例从主配置路径出发，但较新的备用配置仍是权威根
            n = Bar(td)
            n.config_file = primary_cfg
            n._load_config()
            assert os.path.abspath(n.config_file) == os.path.abspath(fallback_cfg), n.config_file
            assert n.width == 1010, n.width
            n._load_or_create_bridge_token()
            assert n.bridge_token == 'tok-primary-' + str(r), n.bridge_token
            n._restore_pending_reply()
            assert n._pending_reply is None, n._pending_reply
            assert n.entry_reply.v.strip() == '', n.entry_reply.v
            assert not os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json'))

            # 旧草稿不再阻塞新消息发送，且新请求使用新的 requestId
            n.entry_reply.v = '重启后的新消息' + str(r)
            n._bound_client_id = 'cid-new'
            n._bound_chat_id = 'chatA'
            n._bound_client_protocol = 3
            n._submit_reply()
            assert n.server.frames and n.server.frames[-1]['action'] == 'reply', n.server.frames
            assert n._pending_reply['requestId'] != rid_old
            assert n._pending_reply['text'] == '重启后的新消息' + str(r)
            assert n.entry_reply.v == '重启后的新消息' + str(r), 'committed receipt only clears draft'
            n._apply_ws_message(json.dumps({'action': 'reply_result', 'requestId': n._pending_reply['requestId'],
                                            'status': 'committed'}),
                                {'role': 'browser', 'clientId': 'cid-new', 'active': True})
            assert n._pending_reply is None and n.entry_reply.v == ''

            # 主配置后来更新为最新：权威切回主目录时合并完成墓碑并清理主目录残留旧草稿
            write_json(primary_cfg, {'barWidth': 900, 'savedAt': 300.0})
            m = Bar(td)
            m.config_file = primary_cfg
            m._load_config()
            assert os.path.abspath(m.config_file) == os.path.abspath(primary_cfg), m.config_file
            assert m.width == 900, m.width
            assert not os.path.exists(os.path.join(primary_dir, 'thief_bar_pending_reply.json')), 'old source pending must be cleared by tombstone'
            m._restore_pending_reply()
            assert m._pending_reply is None and m.entry_reply.v == ''
        finally:
            if old_home is None:
                os.environ.pop('HOME', None)
            else:
                os.environ['HOME'] = old_home


rounds('P1-01 migration tombstone prevents confirmed pending resurrection', test_migration_completed_tombstone)


def test_tombstone_write_failure_does_not_resurrect(r):
    with tempfile.TemporaryDirectory() as td:
        b = Bar(td)
        pending = {'requestId': 'terminal-fallback-' + str(r), 'text': '已完成草稿' + str(r),
                   'target': 'cid', 'chatId': 'chatA', 'status': 'accepted', 'createdAt': 1.0}
        write_json(b._pending_reply_file(), pending)
        b._pending_reply = dict(pending)
        orig = core_mod.mark_pending_completed
        core_mod.mark_pending_completed = lambda *a, **k: False
        try:
            b._remove_pending_reply_file(pending, 'committed')
        finally:
            core_mod.mark_pending_completed = orig
        fp = b._pending_reply_file()
        assert os.path.isfile(fp), '终态文件保留现场，不直接丢失'
        with open(fp, 'r', encoding='utf-8') as f:
            terminal = json.load(f)
        assert terminal.get('status') == 'terminal' and terminal.get('outcome') == 'committed', terminal
        # 重启加载：终态文件不得被当作未确认事务恢复，也不阻塞新消息
        b._pending_reply = None
        b.entry_reply.v = ''
        b._restore_pending_reply()
        assert b._pending_reply is None and b.entry_reply.v == '', (b._pending_reply, b.entry_reply.v)


rounds('P1-01 tombstone write failure keeps terminal state, no resurrection', test_tombstone_write_failure_does_not_resurrect)


# ---------------- P1-03 新桌面(3)+旧网页(2)：只读、禁用写入、保留草稿 ----------------
def ws_connect(port):
    s = socket.create_connection(('127.0.0.1', port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
    s.sendall(req.encode())
    resp = b''
    while b'\r\n\r\n' not in resp:
        chunk = s.recv(1024)
        if not chunk:
            raise RuntimeError('handshake closed')
        resp += chunk
    assert b'101' in resp.split(b'\r\n')[0], resp
    return s


def ws_send_text(s, text):
    payload = text.encode('utf-8')
    mask = os.urandom(4)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    n = len(payload)
    if n <= 125:
        header = bytes([0x81, 0x80 | n])
    elif n <= 65535:
        header = struct.pack('>BBH', 0x81, 0x80 | 126, n)
    else:
        header = struct.pack('>BBQ', 0x81, 0x80 | 127, n)
    s.sendall(header + mask + masked)


def ws_recv_text(s, timeout=3.0):
    s.settimeout(timeout)
    try:
        head = s.recv(2)
    except socket.timeout:
        return None
    if not head or len(head) < 2:
        return None
    n = head[1] & 0x7F
    if n == 126:
        n = struct.unpack('>H', s.recv(2))[0]
    elif n == 127:
        n = struct.unpack('>Q', s.recv(8))[0]
    payload = b''
    while len(payload) < n:
        chunk = s.recv(n - len(payload))
        if not chunk:
            return None
        payload += chunk
    return payload.decode('utf-8')


class ReadingStub:
    def __init__(self, bar):
        self.is_generating = False
        self._bound_client_protocol = bar._bound_client_protocol
        self.server = bar.server
        self.hints = bar.hints
        self._can_retry_generation = False

    def flash_hint(self, text):
        self.hints.append(text)


def test_new_desktop_old_web_protocol2(r):
    # 4.10.16 旧网页不发 protocol 字段（服务端记为 0）；4.10.17 网页声明 protocol=2。
    for old_proto in (2, 0):
        _run_new_desktop_old_web(r, old_proto)


def _run_new_desktop_old_web(r, old_proto):
    suffix = 'old-web-p%s-%s' % (old_proto, r)
    events = []

    def on_event(info):
        events.append(info)

    srv = SimpleWebSocketServer('127.0.0.1', 0, lambda text, info=None: None, token='tok', on_client_event=on_event)
    srv.start()
    c = None
    try:
        for _ in range(300):
            try:
                port = srv.server_sock.getsockname()[1]
                if port:
                    break
            except Exception:
                pass
            time.sleep(.01)
        c = ws_connect(port)
        hello_payload = {'action': 'hello', 'token': 'tok', 'role': 'browser', 'clientId': suffix}
        if old_proto:
            hello_payload['protocol'] = old_proto
        ws_send_text(c, json.dumps(hello_payload))
        hello = json.loads(ws_recv_text(c))
        assert hello['action'] == 'hello_ok'
        assert hello['protocol'] == 3 and hello['clientProtocol'] == old_proto, hello
        assert hello['active'] is True
        for _ in range(300):
            if any(e.get('event') == 'client_auth' and e.get('clientId') == suffix for e in events):
                break
            time.sleep(.01)
        with tempfile.TemporaryDirectory() as td:
            b = Bar(td)
            b._apply_client_event({'event': 'client_auth', 'clientId': suffix,
                                   'role': 'browser', 'active': True, 'protocol': old_proto})
            assert b._bound_client_protocol == old_proto and b._bound_client_id == suffix
            b.server.frames.clear()
            b.entry_reply.v = '旧网页草稿%s-%s' % (old_proto, r)
            b._submit_reply()
            assert b.server.frames == [], 'old web must receive no reply write: ' + repr(b.server.frames)
            assert b.entry_reply.v == '旧网页草稿%s-%s' % (old_proto, r)
            assert b._pending_reply is None and not os.path.exists(b._pending_reply_file())
            assert any(('升级' in h or '不一致' in h) for h in b.hints), b.hints
            # 生成/重试/停止控制同样停用
            rs = ReadingStub(b)
            ReadingMixin.action_swipe(rs)
            ReadingMixin.action_stop(rs)
            assert b.server.frames == [], 'old web must receive no generation control: ' + repr(b.server.frames)
            assert len(rs.hints) >= 2 and any('升级' in h or '不一致' in h for h in rs.hints)
    finally:
        try:
            if c:
                c.close()
        except Exception:
            pass
        srv.running = False
        try:
            if srv.server_sock:
                srv.server_sock.close()
        except Exception:
            pass


rounds('P1-03 new desktop (protocol 3) + old web (protocol 2) read-only', test_new_desktop_old_web_protocol2)

print('ALL v4.10.18 DESKTOP CHECKS PASSED')
