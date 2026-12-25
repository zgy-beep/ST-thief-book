# -*- coding: utf-8 -*-
"""v4.10.16 回归：协议协商、旧网页兼容、重启草稿恢复、配置来源统一。"""
import base64
import json
import os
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
    def __init__(self, jobs=None):
        self.jobs = jobs if jobs is not None else {}
        self.seq = 0

    def after(self, delay, fn, *args):
        self.seq += 1
        self.jobs[self.seq] = (fn, args)
        return self.seq

    def after_cancel(self, job):
        self.jobs.pop(job, None)


class Bar(InputMixin, ConfigMixin):
    def __init__(self, td, jobs=None):
        self.is_boss_key = False
        self.is_generating = False
        self.server = Server()
        self.config = {'strictWhitelist': True, 'filterMode': 'pure'}
        self.config_file = os.path.join(td, 'thief_bar_config.json')
        self.root = Root(jobs)
        self.entry_reply = Entry()
        self.hints = []
        self.width = 860
        self.alpha = .95
        self.theme_name = 'vscode-dark'
        self.THEMES = {'vscode-dark': {}}
        self.theme = {}
        self._bound_client_id = 'cid1'
        self._bound_chat_id = 'character:chat-A/chat-A'
        self._bound_client_protocol = 3
        self._pending_reply = None
        self._pending_reply_job = None
        self._pending_floor_step = None
        self._resume_offset = None
        self._synced_once = False
        self._reading_offset = 0
        self._is_resizing = False
        self.reply_choices = ()
        self.floor = 1
        self.cur_idx = 1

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


# ---------------- 1) 新桌面 + 旧网页（hello 无 protocol）：只读，禁用写入并保留草稿 ----------------
with tempfile.TemporaryDirectory() as td:
    b = Bar(td)
    b._bound_client_protocol = 0
    b.entry_reply.v = '旧页面'
    b._submit_reply()
    assert b.server.frames == [], 'legacy page must not receive reply/write commands'
    assert b.entry_reply.v == '旧页面', 'draft must stay when peer protocol is too old'
    assert b._pending_reply is None
    assert not os.path.exists(b._pending_reply_file())
    assert any('升级' in h for h in b.hints), b.hints
    # 旧页面即使断线也保持只读：不广播、不清稿
    b2 = Bar(td)
    b2._bound_client_protocol = 0
    b2.server.ok = False
    b2.entry_reply.v = '断线草稿'
    b2._submit_reply()
    assert b2.entry_reply.v == '断线草稿'
    assert b2._pending_reply is None
    assert b2.server.frames == []
    # 已落盘的待确认事务遇到旧页面：保留草稿与事务，不重发
    b3 = Bar(td)
    b3._bound_client_protocol = 3
    b3.entry_reply.v = '待确认'
    b3._submit_reply()
    rid = b3._pending_reply['requestId']
    frames = len(b3.server.frames)
    b3._bound_client_protocol = 0
    b3._submit_reply()
    assert len(b3.server.frames) == frames, 'legacy page must not auto-retry a pending transaction'
    assert b3.entry_reply.v == '待确认' and b3._pending_reply['requestId'] == rid
    print('ok old web on new desktop: read-only, write disabled, draft and pending preserved')

# ---------------- 2) 新桌面重启恢复待确认事务 ----------------
with tempfile.TemporaryDirectory() as td:
    jobs = {}
    b1 = Bar(td, jobs)
    b1.entry_reply.v = '重启恢复我'
    b1._submit_reply()
    rid = b1._pending_reply['requestId']
    assert os.path.exists(b1._pending_reply_file())
    # 模拟重启：新对象共享同一数据目录，状态全空
    b2 = Bar(td, jobs)
    b2._restore_pending_reply()
    assert b2.entry_reply.v == '重启恢复我', b2.entry_reply.v
    assert b2._pending_reply['requestId'] == rid
    assert b2._pending_reply['status'] == 'unknown'
    assert b2._pending_reply['target'] == 'cid1'
    # 同文重试：复用同一 requestId 与目标
    b2._submit_reply()
    f = b2.server.frames[-1]
    assert f['requestId'] == rid and f['target'] == 'cid1' and f['action'] == 'reply'
    assert b2._pending_reply['status'] == 'sent'
    # 再重启一次仍能读到同一事务
    b3 = Bar(td, jobs)
    b3._restore_pending_reply()
    assert b3.entry_reply.v == '重启恢复我' and b3._pending_reply['requestId'] == rid
    # 旧页面重连时不允许重发
    b3._bound_client_protocol = 0
    frames = len(b3.server.frames)
    b3._submit_reply()
    assert len(b3.server.frames) == frames and b3.entry_reply.v == '重启恢复我'
    print('ok desktop restart restores pending draft and reuses requestId')

# ---------------- 3) 配置来源统一：主配置仍在，较新的备用配置不能被旧主配置盖掉 ----------------
with tempfile.TemporaryDirectory() as td:
    old_home = os.environ.get('HOME')
    os.environ['HOME'] = td
    try:
        primary = os.path.join(td, 'bad-dir', 'thief_bar_config.json')
        fallback = td + '/.st_thief_bar_config.json'
        os.makedirs(os.path.dirname(primary), exist_ok=True)
        with open(primary, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 860, 'savedAt': 100.0}, f)
        with open(fallback, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 1010, 'savedAt': 200.0}, f)
        b = Bar(td)
        b.root.wm_attributes = lambda *a, **k: None
        b.config_file = primary
        b._load_config()
        assert b.config_file == fallback, b.config_file
        assert b.width == 1010, b.width
        # 主配置之后有更新保存 → 优先主配置
        with open(primary, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 900, 'savedAt': 300.0}, f)
        b2 = Bar(td)
        b2.root.wm_attributes = lambda *a, **k: None
        b2.config_file = primary
        b2._load_config()
        assert b2.config_file == primary and b2.width == 900, (b2.config_file, b2.width)
        # 备用配置更新 → 备用优先
        with open(fallback, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 1020, 'savedAt': 400.0}, f)
        b3 = Bar(td)
        b3.root.wm_attributes = lambda *a, **k: None
        b3.config_file = primary
        b3._load_config()
        assert b3.config_file == fallback and b3.width == 1020, (b3.config_file, b3.width)
        print('ok config picks newest valid source; fallback survives restart while primary still exists')
    finally:
        if old_home is None:
            os.environ.pop('HOME', None)
        else:
            os.environ['HOME'] = old_home

# ---------------- 4) 服务端协议字段/旧客户端按 0 ----------------
evts = []
srv = SimpleWebSocketServer('127.0.0.1', 0, lambda text, info=None: None, token='tok',
                            on_client_event=lambda info: evts.append(info))
srv.start()
for _ in range(300):
    try:
        port = srv.server_sock.getsockname()[1]
        if port:
            break
    except Exception:
        time.sleep(.01)


def ws_connect():
    s = socket.create_connection(('127.0.0.1', port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
    s.sendall(req.encode())
    resp = b''
    while b'\r\n\r\n' not in resp:
        resp += s.recv(1024)
    assert b'101' in resp.split(b'\r\n')[0]
    return s


def ws_send_text(s, text):
    payload = text.encode('utf-8')
    mask = os.urandom(4)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    n = len(payload)
    header = bytes([0x81, 0x80 | n]) if n <= 125 else struct.pack('>BBH', 0x81, 0x80 | 126, n)
    s.sendall(header + mask + masked)


def ws_recv_text(s, timeout=3):
    s.settimeout(timeout)
    head = s.recv(2)
    if not head or len(head) < 2:
        return None
    n = head[1] & 0x7F
    if n == 126:
        n = struct.unpack('>H', s.recv(2))[0]
    payload = b''
    while len(payload) < n:
        chunk = s.recv(n - len(payload))
        if not chunk:
            return None
        payload += chunk
    return payload.decode('utf-8')


try:
    old = ws_connect()
    ws_send_text(old, json.dumps({'action': 'hello', 'token': 'tok'}))
    hello = json.loads(ws_recv_text(old))
    assert hello['action'] == 'hello_ok' and hello['protocol'] == 3 and hello['clientProtocol'] == 0
    assert hello['active'] is True
    new = ws_connect()
    ws_send_text(new, json.dumps({'action': 'hello', 'token': 'tok', 'role': 'browser',
                                  'clientId': 'new-1', 'protocol': 3}))
    hello2 = json.loads(ws_recv_text(new))
    assert hello2['protocol'] == 3 and hello2['clientProtocol'] == 3 and hello2['active'] is False
    time.sleep(.1)
    ca = [e for e in evts if e.get('event') == 'client_auth']
    assert ca and ca[0]['protocol'] == 0 and any(e['protocol'] == 3 for e in ca)
    print('ok server negotiates protocol: legacy client handled as protocol 0')
finally:
    try:
        old.close(); new.close()
    except Exception:
        pass
    srv.running = False
    try:
        srv.server_sock.close()
    except Exception:
        pass

print('ALL PROTOCOL COMPAT CHECKS PASSED')
