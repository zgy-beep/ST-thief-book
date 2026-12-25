# -*- coding: utf-8 -*-
"""桌面用户体验回归：真实状态转换、草稿关闭、提示防叠加与伪装隔离。"""
import os
import sys
import tempfile
import types
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
features = types.ModuleType('desktop_bar.features')
features.FEATURES = {}
features.get_feature = lambda *a: None
sys.modules['desktop_bar.features'] = features

from desktop_bar.ui.core import ConfigMixin
from desktop_bar.ui.input import InputMixin
from desktop_bar.ui.menus import MenuMixin
from desktop_bar.paths import pending_is_completed
import desktop_bar.ui.input as input_mod
import desktop_bar.ui.menus as menus_mod

class Entry:
    def __init__(self, value=''):
        self.value = value
    def get(self): return self.value
    def delete(self, *_): self.value = ''
    def insert(self, _, text): self.value = text

class Button:
    def __init__(self): self.calls = []
    def configure(self, **kw): self.calls.append(kw)

class Root:
    def after(self, *args): return 1
    def after_cancel(self, *_): pass
    def clipboard_clear(self): self.clipboard = ''
    def clipboard_append(self, text): self.clipboard += text
    def winfo_x(self): return 50
    def winfo_y(self): return 100

class Server:
    def __init__(self): self.frames = []
    def broadcast(self, data):
        self.frames.append(data)
        return True

class Bar(ConfigMixin, InputMixin, MenuMixin):
    def __init__(self, directory):
        self.config_file = os.path.join(directory, 'thief_bar_config.json')
        self.root = Root()
        self.btn_send = Button()
        self.entry_reply = Entry('原始草稿')
        self.server = Server()
        self.is_boss_key = False
        self.is_generating = False
        self._bound_client_id = None
        self._bound_client_protocol = 0
        self._bound_chat_id = 'chatA'
        self._pending_reply = None
        self._pending_reply_job = None
        self.hints = []
    def flash_hint(self, text):
        self.hints.append(text)
        self._refresh_reply_control()

def bind(bar, protocol=3):
    bar._apply_client_event(dict(event='client_auth', clientId='A', active=True, protocol=protocol))
    bar._bound_chat_id = 'chatA'
    bar._refresh_reply_control()

def test_state(directory):
    b = Bar(directory)
    b._refresh_reply_control()
    assert b.btn_send.calls[-1]['text'] == '未连接'
    bind(b, 2)
    assert b.btn_send.calls[-1]['text'] == '需升级'
    b._submit_reply()
    assert b.entry_reply.get() == '原始草稿' and not any(f.get('action')=='reply' for f in b.server.frames)
    bind(b)
    b._bound_chat_id=None;b._refresh_reply_control()
    assert b.btn_send.calls[-1]['text']=='同步中'
    b._submit_reply();assert b._pending_reply is None
    b._bound_chat_id='chatA';b._refresh_reply_control()
    assert b.btn_send.calls[-1]['text'] == '发送'
    n = len(b.btn_send.calls)
    b._refresh_reply_control()
    assert len(b.btn_send.calls) == n # 不重复绘制相同状态
    b._submit_reply()
    rid = b._pending_reply['requestId']
    assert b.btn_send.calls[-1]['text'] == '发送中'
    b._handle_reply_result(dict(requestId=rid,status='accepted'))
    assert b.btn_send.calls[-1]['text'] == '已受理'
    b._pending_reply_timeout(rid)
    assert b.btn_send.calls[-1]['text'] == '待确认'
    b._apply_client_event(dict(event='client_disconnect', clientId='A', was_active=True))
    assert b.btn_send.calls[-1]['text'] == '未连接' and b._pending_reply['requestId'] == rid
    bind(b)
    assert b.btn_send.calls[-1]['text'] == '待确认'
    b._submit_reply()
    assert b._pending_reply['requestId'] == rid
    b._handle_reply_result(dict(requestId=rid,status='committed'))
    assert b.entry_reply.get() == '' and b.btn_send.calls[-1]['text']=='发送'
    b.is_generating = True
    b._refresh_reply_control()
    assert b.btn_send.calls[-1]['text']=='生成中'

def test_resolution(directory):
    b = Bar(directory)
    bind(b)
    b._submit_reply()
    rid = b._pending_reply['requestId']
    b._pending_reply_timeout(rid)
    b.entry_reply.value = '新编辑的草稿'
    b._copy_pending_reply()
    assert b.root.clipboard == '原始草稿' and b.entry_reply.get() == '新编辑的草稿'
    n = len(b.server.frames)
    with patch.object(input_mod.messagebox, 'askyesno', return_value=False):
        b._confirm_pending_written()
    assert b._pending_reply['requestId'] == rid
    with patch.object(input_mod.messagebox, 'askyesno', return_value=True), patch.object(input_mod,'mark_pending_completed',return_value=False):
        b._confirm_pending_written()
    assert b._pending_reply['requestId'] == rid
    with patch.object(input_mod.messagebox, 'askyesno', return_value=True):
        b._confirm_pending_written()
    assert b._pending_reply is None and b.entry_reply.get()=='新编辑的草稿'
    assert len(b.server.frames)==n and pending_is_completed(directory,rid)
    fresh = Bar(directory)
    fresh.entry_reply.value = ''
    fresh._restore_pending_reply()
    assert fresh._pending_reply is None and fresh.entry_reply.get() == ''

def test_boss_receipt(directory):
    b = Bar(directory); bind(b); b._submit_reply()
    rid = b._pending_reply['requestId']
    b.is_boss_key = True
    b._boss_reply_draft = '原始草稿'
    b.entry_reply.value = '伪装占位'
    b._refresh_reply_control()
    assert b.btn_send.calls[-1]['text']=='发送'
    b._handle_reply_result(dict(requestId=rid,status='committed'))
    assert b.entry_reply.get()=='伪装占位' and b._boss_reply_draft==''
    assert b._pending_reply is None
    b.is_boss_key=False; b.entry_reply.value='第二条'; b._submit_reply()
    rid=b._pending_reply['requestId']; b.is_boss_key=True;b._boss_reply_draft='新编辑内容'; b.entry_reply.value='伪装占位'
    b._handle_reply_result(dict(requestId=rid,status='committed'))
    assert b._boss_reply_draft=='新编辑内容'

class Popup:
    def __init__(self, *_): self.destroyed=False
    def destroy(self): self.destroyed=True
    def overrideredirect(self, *_): pass
    def wm_attributes(self, *_): pass
    def configure(self, **_): pass
    def update_idletasks(self): pass
    def winfo_reqwidth(self): return 130
    def winfo_reqheight(self): return 32
    def geometry(self, *_): pass
    def after(self, _, callback): self.expire=callback
class Label:
    def __init__(self, *_, **k): pass
    def pack(self): pass

def test_hint(directory):
    b=Bar(directory); b.width=860; b.font_main='font'
    with patch.object(menus_mod.tk,'Toplevel',Popup), patch.object(menus_mod.tk,'Label',Label):
        first=MenuMixin.flash_hint(b,'一');second=MenuMixin.flash_hint(b,'二')
        assert first.destroyed and not second.destroyed
        first.expire()
        assert not second.destroyed
        b.is_boss_key=True
        assert MenuMixin.flash_hint(b,'敏感提示') is None and second.destroyed
        b.is_boss_key=False;b._hidden=True
        assert MenuMixin.flash_hint(b,'收起时提示') is None
        b._hidden=False
        third=MenuMixin.flash_hint(b,'恢复');third.expire()
        assert third.destroyed and b._hint_window is None

for case in (test_state,test_resolution,test_boss_receipt,test_hint):
    for r in range(3):
        with tempfile.TemporaryDirectory() as d: case(d)
        print(f'PASS {case.__name__} {r+1}/3')
