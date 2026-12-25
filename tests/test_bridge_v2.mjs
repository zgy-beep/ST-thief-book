// 桥接协议 v2 回归：旧桌面兼容、刷新后事务持久化去重、无重复写入
import vm from 'node:vm';
import fs from 'node:fs';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const ROOT = process.env.ST_THIEF_REPO || resolve(dirname(fileURLToPath(import.meta.url)), '..');
const code = fs.readFileSync(ROOT + '/dist/st-thief-book.js', 'utf8');
const idx = code.lastIndexOf('})();');
const hook = 'window.test={CONFIG,STATE,handleReplyRequest,refreshLatestMessage};\n';
const patched = code.slice(0, idx) + hook + code.slice(idx);

function makeStorage() {
  const map = new Map();
  return { map, getItem: k => map.get(k) ?? null, setItem: (k, v) => map.set(k, String(v)), removeItem: k => map.delete(k) };
}

// page 可共享 storage/messages/logs，模拟刷新后新页面（内存状态全新，localStorage/sessionStorage 与聊天记录保留）
function build(name, shared = {}) {
  const storage = shared.storage = shared.storage || makeStorage();
  const sess = shared.sess = shared.sess || makeStorage();
  const messages = shared.messages = shared.messages || [{ role: 'assistant', message: '初始正文' }];
  const logs = shared.logs = shared.logs || [];
  const receipts = [];
  const sandbox = {
    console: { log() {}, warn() {}, error() {}, info() {} },
    window: { addEventListener() {} },
    localStorage: storage,
    sessionStorage: sess,
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
    getChatMessages: id => messages[id] ? [messages[id]] : [],
    getLastMessageId: () => messages.length - 1,
    SillyTavern: { getCurrentChatId: () => name, characterId: name, chat: [] },
    WebSocket: globalThis.WebSocket,
    createChatMessages: async draft => { logs.push(['write', draft[0].message]); messages.push({ role: 'user', message: draft[0].message }); },
    triggerSlash: async cmd => { logs.push(['trigger', cmd]); messages.push({ role: 'assistant', message: '新回复' }); },
  };
  sandbox.window.top = sandbox.window;
  vm.createContext(sandbox);
  vm.runInContext(patched, sandbox);
  const t = sandbox.window.test;
  const chatId = `character:${name}/${name}`;
  t.STATE.chatId = chatId;
  t.STATE.clientId = 'cid-A';
  t.STATE.wsBridgeProtocol = 2;
  t.STATE.wsBridgeActive = true;
  t.STATE.wsAuthenticated = true;
  t.STATE.replyTransactions = {};
  t.STATE.wsClient = { readyState: sandbox.WebSocket.OPEN, send: raw => receipts.push(JSON.parse(raw)) };
  return { t, logs, receipts, messages, storage, sess, chatId, shared };
}

const tick = () => new Promise(r => setTimeout(r, 10));

// 1) 旧桌面（无协议字段）→ 新网页：不得写入、不得回执
{
  const v = build('chat-A');
  v.t.STATE.wsBridgeProtocol = 0;
  await v.t.handleReplyRequest({ action: 'reply', text: '旧桌面', requestId: 'old-1', target: 'cid-A', chatId: v.chatId });
  assert.equal(v.logs.length, 0, 'old desktop must not trigger writes');
  assert.equal(v.receipts.length, 0, 'old desktop needs no receipts');
  // 非活动/目标不匹配同样不写
  v.t.STATE.wsBridgeProtocol = 2;
  await v.t.handleReplyRequest({ action: 'reply', text: '错目标', requestId: 'bad-1', target: 'cid-B', chatId: v.chatId });
  assert.equal(v.logs.length, 0);
  assert.equal(v.receipts.at(-1).reason, 'target_mismatch');
  v.t.STATE.wsBridgeActive = false;
  await v.t.handleReplyRequest({ action: 'reply', text: '观察者', requestId: 'obs-1', target: 'cid-A', chatId: v.chatId });
  assert.equal(v.logs.length, 0);
  console.log('ok 1: old desktop / observer / wrong target cannot reply');
}

// 2) 回执丢失后刷新重试：持久化 committed，重发回执且不重复写入
{
  const shared = {};
  const p1 = build('chat-A', shared);
  await p1.t.handleReplyRequest({ action: 'reply', text: '回执丢了', requestId: 'r-1', target: 'cid-A', chatId: p1.chatId });
  assert.deepEqual(p1.logs.map(l => l[0]), ['write', 'trigger']);
  assert.deepEqual(p1.receipts.map(r => r.status), ['accepted', 'committed']);
  assert.equal(p1.messages.length, 3);
  const saved = JSON.parse(p1.storage.getItem('ST_THIEF_REPLY_TX_V1'));
  assert.equal(saved['r-1'].status, 'committed');
  assert.equal(saved['r-1'].text, '回执丢了');
  // 刷新：新 VM、共享 localStorage/聊天记录；旧日志清零
  shared.logs = [];
  const p2 = build('chat-A', shared);
  await p2.t.handleReplyRequest({ action: 'reply', text: '回执丢了', requestId: 'r-1', target: 'cid-A', chatId: p2.chatId });
  assert.equal(p2.logs.length, 0, 'refresh retry must not write again');
  assert.deepEqual(p2.receipts.map(r => r.status), ['committed'], 'must resend committed receipt');
  assert.equal(p2.messages.length, 3);
  console.log('ok 2: committed survives refresh; retry only resends receipt');
}

// 3) accepted 后中断刷新：重启后的事务结果未知，即使聊天里出现相同文本也不推断完成、不重写
{
  const shared = {};
  const p0 = build('chat-A', shared);
  // 3a) 消息已在聊天记录中：仍只回 unknown，不把它当成 committed 的证据
  shared.messages = [{ role: 'assistant', message: '初始正文' }, { role: 'user', message: '核对A' }];
  p0.storage.setItem('ST_THIEF_REPLY_TX_V1', JSON.stringify({
    'r-2': { status: 'in_flight', chatId: p0.chatId, text: '核对A', baseline: 0, updatedAt: 1 }
  }));
  const p1 = build('chat-A', shared);
  await p1.t.handleReplyRequest({ action: 'reply', text: '核对A', requestId: 'r-2', target: 'cid-A', chatId: p1.chatId });
  assert.equal(p1.logs.length, 0, 'existing user message must not be written twice');
  assert.deepEqual(p1.receipts.map(r => r.status), ['unknown']);
  assert.equal(p1.receipts.at(-1).reason, 'unconfirmed');
  assert.equal(JSON.parse(p1.storage.getItem('ST_THIEF_REPLY_TX_V1'))['r-2'].status, 'in_flight');
  // 3b) 聊天记录里没有：暂时查不到也可能是写入尚未完成，绝不能自动再写一次
  shared.logs = [];
  shared.messages = [{ role: 'assistant', message: '初始正文' }];
  const p2s = build('chat-B', shared);
  p2s.storage.setItem('ST_THIEF_REPLY_TX_V1', JSON.stringify({
    'r-3': { status: 'in_flight', chatId: p2s.chatId, text: '核对B', baseline: 0, updatedAt: 1 }
  }));
  const p2 = build('chat-B', shared);
  await p2.t.handleReplyRequest({ action: 'reply', text: '核对B', requestId: 'r-3', target: 'cid-A', chatId: p2.chatId });
  assert.equal(p2.logs.length, 0, 'unconfirmed transaction after reload must not write');
  assert.deepEqual(p2.receipts.map(r => r.status), ['unknown']);
  assert.equal(p2.receipts.at(-1).reason, 'unconfirmed');
  assert.equal(JSON.parse(p2.storage.getItem('ST_THIEF_REPLY_TX_V1'))['r-3'].status, 'in_flight');
  console.log('ok 3: in_flight after reload stays unknown, never rewritten');
}

// 4) 同一 requestId 不同文本/不同聊天：拒绝，不写
{
  const v = build('chat-A');
  await v.t.handleReplyRequest({ action: 'reply', text: '第一条', requestId: 'r-4', target: 'cid-A', chatId: v.chatId });
  const before = v.logs.length;
  v.receipts.length = 0;
  await v.t.handleReplyRequest({ action: 'reply', text: '别的文本', requestId: 'r-4', target: 'cid-A', chatId: v.chatId });
  const last = v.receipts.at(-1);
  assert.equal(v.logs.length, before);
  assert.equal(last.status, 'rejected');
  assert.equal(last.reason, 'target_mismatch');
  console.log('ok 4: duplicate requestId never writes twice');
}

console.log('ALL BRIDGE V2 CHECKS PASSED');
