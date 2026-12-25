# -*- coding: utf-8 -*-
import os, sys, json, types, tempfile
ROOT = os.environ.get('ST_THIEF_REPO') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
features = types.ModuleType('desktop_bar.features')
features.FEATURES = {}
features.get_feature = lambda *a: None
sys.modules['desktop_bar.features'] = features
from desktop_bar.ui.core import ConfigMixin
from desktop_bar.ui.boss import BossMixin
from desktop_bar.ui.input import InputMixin


class Server:
    def __init__(self, ok=True):
        self.frames = []
        self.ok = ok
        self.events = []

    def broadcast(self, frame):
        self.frames.append(frame)
        self.events.append(frame)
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
        self.after_calls = []

    def after(self, delay, fn, *args):
        self.seq += 1
        self.jobs[self.seq] = (fn, args)
        self.after_calls.append((delay, fn, args))
        return self.seq

    def after_cancel(self, job):
        self.jobs.pop(job, None)


class Bar(ConfigMixin, BossMixin, InputMixin):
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
        self.alpha = .95
        self.theme_name = 'vscode-dark'
        self.THEMES = {'vscode-dark': {}}
        self.theme = {}
        self.root = Root()
        self.entry_reply = Entry()
        self.hints = []
        self._bound_client_id = 'cid1'
        self._bound_chat_id = 'chatA'
        self._bound_client_protocol = 3
        self.rendered = []

    def _update_display(self):
        self.rendered.append(('boss' if self.is_boss_key else 'reader', getattr(self, 'current_sentence', '')))

    def _apply_generation_status(self, d):
        pass

    def _close_reply_choices(self):
        pass

    def flash_hint(self, text):
        self.hints.append(text)

    def set_window_width(self, width):
        self.width = width

    def toggle_boss(self, forced_state=None):
        BossMixin.toggle_boss(self, forced_state)


with tempfile.TemporaryDirectory() as td:
    # ---- P1-04: sync 不能解除伪装 ----
    b = Bar(td)
    b.toggle_boss(True)
    assert b.is_boss_key is True
    b._apply_ws_message(json.dumps({'type': 'sync', 'chatId': 'chatA', 'floor': 1, 'curIdx': 1,
                                    'totalSentences': 1, 'currentSentence': '正文', 'fullText': '正文',
                                    'isBossKey': False}))
    assert b.is_boss_key is True and b.rendered[-1][0] == 'boss'
    assert any(f.get('action') == 'boss' and f.get('state') is True for f in b.server.frames)
    # 显式用户动作可以切回
    b.server.frames.clear()
    b._apply_ws_message(json.dumps({'action': 'set_boss', 'state': False, 'requestId': 'b1'}),
                        {'role': 'browser', 'clientId': 'cid1', 'active': True})
    assert b.is_boss_key is False
    assert any(f.get('action') == 'boss' and f.get('state') is False for f in b.server.frames)
    # tool 角色不能发 set_boss
    b._apply_ws_message(json.dumps({'action': 'set_boss', 'state': True}), {'role': 'tool', 'active': True})
    assert b.is_boss_key is False
    print('ok P1-04 sync does not clear disguise; explicit set_boss works')

    # ---- P1-02: 事务回执 / 草稿保留 ----
    b = Bar(td)
    b.entry_reply.v = '你好'
    assert b._submit_reply() == 'break'
    f = b.server.frames[-1]
    assert f['action'] == 'reply' and f['target'] == 'cid1' and f['chatId'] == 'chatA' and f['requestId']
    assert b.entry_reply.v == '你好', 'must keep draft until committed'
    assert os.path.exists(b._pending_reply_file())
    rid = f['requestId']
    info = {'role': 'browser', 'clientId': 'cid1', 'active': True}
    b._apply_ws_message(json.dumps({'action': 'reply_result', 'requestId': rid, 'status': 'accepted'}), info)
    assert b.entry_reply.v == '你好' and b._pending_reply['status'] == 'accepted'
    # 别的客户端回执无效
    b._apply_ws_message(json.dumps({'action': 'reply_result', 'requestId': rid, 'status': 'committed'}),
                        {'role': 'browser', 'clientId': 'cidX', 'active': True})
    assert b.entry_reply.v == '你好'
    # 同文本重复点按：复用同 requestId 不重复建事务
    before = len(b.server.frames)
    b._submit_reply()
    assert len(b.server.frames) == before, 'accepted 后重复点按不再发新事务'
    b._apply_ws_message(json.dumps({'action': 'reply_result', 'requestId': rid, 'status': 'committed'}), info)
    assert b.entry_reply.v == '' and b._pending_reply is None
    assert not os.path.exists(b._pending_reply_file())
    print('ok P1-02 committed clears draft; foreign receipt ignored')

    # rejected(busy) 保留草稿
    b = Bar(td)
    b.entry_reply.v = '再试'
    b._submit_reply()
    rid = b.server.frames[-1]['requestId']
    b._apply_ws_message(json.dumps({'action': 'reply_result', 'requestId': rid, 'status': 'rejected', 'reason': 'busy'}), info)
    assert b.entry_reply.v == '再试' and b._pending_reply is None
    assert '正在生成' in b.hints[-1]
    print('ok P1-02 rejected keeps draft')

    # broadcast 失败：unknown，草稿保留
    b = Bar(td)
    b.server.ok = False
    b.entry_reply.v = '断线草稿'
    b._submit_reply()
    assert b.entry_reply.v == '断线草稿' and b._pending_reply['status'] == 'unknown'
    # 超时 → unknown，再次提交复用同 requestId
    b = Bar(td)
    b.entry_reply.v = '慢回执'
    b._submit_reply()
    rid1 = b.server.frames[-1]['requestId']
    job = max(b.root.jobs)
    fn, args = b.root.jobs[job]
    if fn == b._pending_reply_timeout:
        fn(*args)
    else:
        b._pending_reply_timeout(rid1)
    assert b._pending_reply['status'] == 'unknown' and b.entry_reply.v == '慢回执'
    b._submit_reply()
    assert b.server.frames[-1]['requestId'] == rid1, 'retry reuse requestId'
    print('ok P1-02 unknown/timeout keeps draft and reuses requestId')

    # 目标标签页变化：降级为本地草稿，不沿用旧事务
    b = Bar(td)
    b.entry_reply.v = '换标签'
    b._submit_reply()
    rid = b.server.frames[-1]['requestId']
    b._apply_client_event({'event': 'active_changed', 'clientId': 'cid2', 'role': 'browser', 'active': True})
    assert b._bound_client_id == 'cid2' and b._pending_reply is None and b.entry_reply.v == '换标签'
    assert not os.path.exists(b._pending_reply_file())
    # 旧 cid1 的迟到快照/回执被忽略
    b._apply_ws_message(json.dumps({'type': 'sync', 'chatId': 'chatB', 'floor': 3, 'curIdx': 1,
                                    'totalSentences': 1, 'currentSentence': '别的聊天', 'fullText': '别的聊天'}),
                        {'role': 'browser', 'clientId': 'cid1', 'active': True})
    assert b._chat_id == 'chatA'
    print('ok P1-01/P1-02 rebind keeps draft, stale client snapshot ignored')

    # 事务进行中拒绝异 chatId 快照
    b = Bar(td)
    b.entry_reply.v = '事务中'
    b._submit_reply()
    b._apply_ws_message(json.dumps({'type': 'sync', 'chatId': 'chatB', 'floor': 3, 'curIdx': 1,
                                    'totalSentences': 1, 'currentSentence': '别的聊天', 'fullText': '别的聊天'}),
                        {'role': 'browser', 'clientId': 'cid1', 'active': True})
    assert b._chat_id == 'chatA', 'chat switch snapshot rejected during pending reply'
    print('ok P1-01/P1-02 chat-change snapshot blocked while reply pending')

# ---- P1-03/P2-04: 保存失败不切权威位置；选定来源后统一迁移配置、密钥、事务等 ----
import time as _time
with tempfile.TemporaryDirectory() as td:
    home = os.path.join(td, 'home')
    primary_dir = os.path.join(td, 'data-dir')
    os.makedirs(home); os.makedirs(primary_dir)
    fallback = os.path.join(home, '.st_thief_bar_config.json')
    old_home = os.environ.get('HOME')
    os.environ['HOME'] = home
    try:
        p = os.path.join(primary_dir, 'thief_bar_config.json')
        b = Bar(td)
        b.config_file = p
        b.width = 1010
        b.entry_reply.v = '原目录待确认草稿'
        b._submit_reply()
        rid = b._pending_reply['requestId']
        with open(os.path.join(primary_dir, 'thief_bar_bridge.token'), 'w', encoding='utf-8') as f:
            f.write('tok-primary')

        def guarded(path, data):
            if str(path) == p:
                raise OSError('simulated unwritable')
            return ConfigMixin._atomic_write_json(path, data)

        b._atomic_write_json = guarded
        assert b._save_config() is False, 'save must report failure'
        assert b.config_file == p, 'failed save must not switch authoritative config path'
        assert not os.path.exists(fallback), 'failed save must not silently write HOME fallback'
        assert os.path.exists(b._pending_reply_file()), 'pending transaction stays in original data dir'
        assert not os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json'))

        # 备用配置更新（例如此前失败保存留下的新文件）：启动选中它，缺失的密钥/事务复制过去，原文件保留
        # 主目录原先已有旧配置（宽度 860）；保存失败没有改写它
        base_saved = _time.time() - 100
        with open(p, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 860, 'savedAt': base_saved}, f)
        with open(fallback, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 1020, 'savedAt': base_saved + 100}, f)
        with open(os.path.join(home, 'thief_bar_bridge.token'), 'w', encoding='utf-8') as f:
            f.write('tok-fallback')
        n = Bar(td)
        n.config_file = p
        n.config = {'strictWhitelist': True}
        ConfigMixin._load_config(n)
        n._load_or_create_bridge_token()
        assert os.path.normpath(n.config_file) == os.path.normpath(fallback) and n.width == 1020, (n.config_file, n.width)
        assert os.path.dirname(n.token_file) == home
        assert open(n.token_file, encoding='utf-8').read() == 'tok-fallback', 'existing target token kept'
        assert os.path.exists(os.path.join(home, 'thief_bar_bridge.token'))
        assert os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json')), 'pending migrated to chosen root'
        assert json.load(open(os.path.join(home, 'thief_bar_pending_reply.json'), encoding='utf-8'))['requestId'] == rid
        assert os.path.exists(os.path.join(primary_dir, 'thief_bar_pending_reply.json')), 'source pending preserved'
        assert open(os.path.join(primary_dir, 'thief_bar_bridge.token'), encoding='utf-8').read() == 'tok-primary'
        n._restore_pending_reply()
        assert n.entry_reply.v == '原目录待确认草稿' and n._pending_reply['requestId'] == rid
        assert n._pending_reply['status'] == 'unknown'

        # 主配置重新变为更新：选回主目录，把主目录缺失的运行时文件从备用目录迁回，已有主密钥不被覆盖
        with open(p, 'w', encoding='utf-8') as f:
            json.dump({'barWidth': 900, 'savedAt': base_saved + 200}, f)
        os.remove(os.path.join(primary_dir, 'thief_bar_pending_reply.json'))
        r = Bar(td)
        r.config_file = p
        r.config = {'strictWhitelist': True}
        ConfigMixin._load_config(r)
        r._load_or_create_bridge_token()
        assert r.config_file == p and r.width == 900, (r.config_file, r.width)
        assert open(r.token_file, encoding='utf-8').read() == 'tok-primary'
        assert os.path.exists(os.path.join(primary_dir, 'thief_bar_pending_reply.json')), 'missing runtime file restored'
        assert os.path.exists(os.path.join(home, 'thief_bar_pending_reply.json')), 'fallback source preserved'
        print('ok P1-03/P2-04 failed save keeps authority; chosen source migrates secrets/pending without overwrite')
    finally:
        if old_home is None:
            os.environ.pop('HOME', None)
        else:
            os.environ['HOME'] = old_home

# ---- paths.resolve_data_dir fallback and restoration ----
import importlib
import desktop_bar.paths as paths
with tempfile.TemporaryDirectory() as td:
    home = os.path.join(td, 'home')
    os.makedirs(home)
    old_home = os.environ.get('HOME')
    os.environ['HOME'] = home
    try:
        file_in_the_way = os.path.join(td, 'notadir')
        open(file_in_the_way, 'w').close()
        assert paths.dir_writable(os.path.join(td, 'okdir'))
        assert not paths.dir_writable(os.path.join(file_in_the_way, 'sub'))  # path under a file -> not writable
        assert paths.resolve_data_dir(file_in_the_way) == __import__('pathlib').Path(home)
        assert paths.resolve_data_dir(os.path.join(td, 'okdir')) == __import__('pathlib').Path(os.path.join(td, 'okdir'))
        print('ok P2-04 paths resolve_data_dir fallback / primary restore')
    finally:
        if old_home is None:
            os.environ.pop('HOME', None)
        else:
            os.environ['HOME'] = old_home

print('ALL CORE CHECKS PASSED')
