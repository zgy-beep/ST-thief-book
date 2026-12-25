// v4.10.17 真实 WebSocket + 模拟酒馆回归：
// 慢写入同 ID 并发、事务日志落盘失败、回执丢失刷新、多标签并发事务日志与淘汰。
import vm from 'node:vm';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { spawn } from 'node:child_process';
import readline from 'node:readline';
import assert from 'node:assert/strict';

const ROOT = process.env.ST_THIEF_REPO || resolve(dirname(fileURLToPath(import.meta.url)), '..');
const code = fs.readFileSync(ROOT + '/dist/st-thief-book.js', 'utf8');
const idx = code.lastIndexOf('})();');
const hook = 'window.test={CONFIG,STATE,initDesktopBridge,stopDesktopBridge,setBridgeHandlers,handleReplyRequest,sendReplyReceipt,refreshLatestMessage,BRIDGE_PROTOCOL_VERSION};\n';
const patched = code.slice(0, idx) + hook + code.slice(idx);
const wait = ms => new Promise(r => setTimeout(r, ms));
const py = process.env.ST_THIEF_PYTHON || 'python';
const serverScript = resolve(ROOT, 'tests/ws_bridge_test_server.py');
const p = spawn(`${py} -u "${serverScript}"`, [], { stdio: ['pipe', 'pipe', 'inherit'], env: { ...process.env, ST_THIEF_REPO: ROOT }, shell: true });
const rl = readline.createInterface({ input: p.stdout });
const msgs = [];
let port = await new Promise((resolvePort, reject) => {
  rl.on('line', line => {
    if (line.startsWith('PORT ')) resolvePort(Number(line.slice(5)));
    else if (line.startsWith('MSG ')) msgs.push(JSON.parse(line.slice(4)));
  });
  p.on('exit', () => reject(new Error('server exited early')));
  setTimeout(() => reject(new Error('server start timeout')), 5000).unref();
});
const send = obj => p.stdin.write(JSON.stringify(obj) + '\n');

function makeStorage() {
  const map = new Map();
  const store = {
    map, fail: null,
    getItem: k => map.has(k) ? map.get(k) : null,
    setItem: (k, v) => {
      const s = String(v);
      if (store.fail && store.fail(k, s)) throw new Error('simulated localStorage failure: ' + k);
      map.set(k, s);
    },
    removeItem: k => { map.delete(k); },
    key: i => Array.from(map.keys())[i] ?? null,
    get length() { return map.size; }
  };
  return store;
}

function makeSandbox(opts) {
  const messages = opts.messages || [{ role: 'assistant', message: '初始正文' }];
  const writes = opts.writes || [];
  const triggers = opts.triggers || [];
  const consoleLogs = opts.consoleLogs || [];
  const logs = {
    log: (...a) => consoleLogs.push(a.join(' ')), warn: (...a) => consoleLogs.push(a.join(' ')),
    error: (...a) => consoleLogs.push(a.join(' ')), info: (...a) => consoleLogs.push(a.join(' '))
  };
  const sandbox = {
    console: logs, window: { addEventListener() {} },
    localStorage: opts.storage, sessionStorage: opts.sess,
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
    getChatMessages: id => messages[id] ? [messages[id]] : [],
    getLastMessageId: () => messages.length - 1,
    SillyTavern: { getCurrentChatId: () => opts.name, characterId: opts.name, chat: [] },
    WebSocket: globalThis.WebSocket,
    createChatMessages: async draft => {
      writes.push(draft[0].message);
      if (opts.onWrite) await opts.onWrite(draft);
      messages.push({ role: 'user', message: draft[0].message });
    },
    triggerSlash: async cmd => { triggers.push(cmd); messages.push({ role: 'assistant', message: '新回复' }); }
  };
  sandbox.window.top = sandbox.window;
  vm.createContext(sandbox);
  vm.runInContext(patched, sandbox);
  const t = sandbox.window.test;
  return { t, messages, writes, triggers, consoleLogs };
}

async function buildConnected(opts) {
  const v = makeSandbox(opts);
  const t = v.t;
  t.CONFIG.enableDesktopSync = true;
  t.CONFIG.wsPort = port;
  t.CONFIG.bridgeToken = 'test-token';
  t.setBridgeHandlers({
    reply: (text, data) => t.handleReplyRequest(data && typeof data === 'object' ? data : { text }),
    refreshLatest: () => t.refreshLatestMessage(true)
  });
  t.refreshLatestMessage(false);
  t.initDesktopBridge();
  await until(() => t.STATE.wsAuthenticated && t.STATE.wsBridgeProtocol === t.BRIDGE_PROTOCOL_VERSION && t.STATE.wsBridgeActive, 'web auth');
  return v;
}

async function buildDirect(opts) {
  const v = makeSandbox(opts);
  const t = v.t;
  t.STATE.chatId = `character:${opts.name}/${opts.name}`;
  t.STATE.clientId = opts.clientId || 'cid-direct';
  t.STATE.wsBridgeProtocol = t.BRIDGE_PROTOCOL_VERSION;
  t.STATE.wsBridgeActive = true;
  t.STATE.wsAuthenticated = true;
  t.STATE.replyTransactions = {};
  t.STATE.wsClient = { readyState: 1, send: raw => (opts.receipts || []).push(JSON.parse(raw)) };
  return v;
}

async function until(fn, label, timeout = 4000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (fn()) return;
    await wait(10);
  }
  throw new Error('timeout: ' + label);
}
function receipts(id) { return msgs.map(m => m.text).filter(x => x && x.action === 'reply_result' && x.requestId === id); }
async function waitReceipt(id, status, min = 1, reason = null) {
  await until(() => receipts(id).filter(r => r.status === status && (reason === null || r.reason === reason)).length >= min,
    `${id} ${status} x${min} receipts=${JSON.stringify(receipts(id))}`);
}
function gate() { let release; const promise = new Promise(r => { release = r; }); return { promise, release }; }
async function rounds(name, fn, n = 3) {
  for (let r = 1; r <= n; r++) {
    await fn(r);
    console.log(`ok ${name} ${r}/${n}`);
  }
}

// ---------------- P1-01 慢写入：同 ID 重发只等待，不重写；身份不符拒绝；新 ID 并行拒绝 ----------------
await rounds('P1-01 slow write same requestId waits/identity checks', async r => {
  const g = gate();
  const storage = makeStorage(), sess = makeStorage();
  const writes = [], triggers = [];
  const v = await buildConnected({ name: 'slow-chat-' + r, storage, sess, writes, triggers,
    onWrite: async () => { await g.promise; } });
  const t = v.t;
  const cid = t.STATE.clientId, chatId = t.STATE.chatId;
  const rid = `slow-${r}`;
  const base = { action: 'reply', text: '慢写入同ID' + r, requestId: rid, target: cid, chatId };
  send(base);
  await until(() => writes.length === 1, 'slow write entered');
  await waitReceipt(rid, 'accepted');
  assert.equal(t.STATE.isGenerating, false, 'still inside createChatMessages, not generating yet');
  // 桌面超时重试同 ID（同时消息尚未出现在聊天记录里）
  send(base);
  await waitReceipt(rid, 'accepted', 2);
  // 同 ID 但改文本/目标/聊天：全部拒绝
  send({ ...base, text: '慢写入同ID' + r + '-篡改' });
  await waitReceipt(rid, 'rejected', 1, 'target_mismatch');
  // 错误 target 在真实服务端就被定向路由拦截；这里直接调用网页入口验证其身份校验仍会拒绝。
  await t.handleReplyRequest({ ...base, target: 'someone-else' });
  await waitReceipt(rid, 'rejected', 2, 'target_mismatch');
  send({ ...base, chatId: chatId + '-other' });
  await waitReceipt(rid, 'rejected', 1, 'chat_changed');
  // 不同 requestId 在慢写入期间必须繁忙拒绝
  send({ ...base, requestId: `slow-other-${r}`, text: '并发另一条' });
  await waitReceipt(`slow-other-${r}`, 'rejected', 1, 'busy');
  assert.equal(writes.length, 1, 'only first write call');
  assert.equal(triggers.length, 0, 'generation not started before write completes');
  g.release();
  await waitReceipt(rid, 'committed', 2);
  await until(() => triggers.length === 1, 'trigger once');
  assert.equal(writes.length, 1, 'retry must not double-write');
  // 已提交后再重发：只回执 committed，不重写
  send(base);
  await waitReceipt(rid, 'committed', 3);
  await wait(60);
  assert.equal(writes.length, 1, 'committed retry writes nothing');
  assert.equal(triggers.length, 1, 'committed retry triggers nothing');
  assert.ok(!receipts(`slow-other-${r}`).some(x => x.status === 'committed'));
  t.stopDesktopBridge();
  await wait(150);
});

// ---------------- P1-02 首次事务日志落盘失败：安全拒绝、不写、无日志残留 ----------------
await rounds('P1-02 persistence failure before write rejects safely', async r => {
  const storage = makeStorage(), sess = makeStorage();
  const writes = [], triggers = [];
  storage.fail = (k) => k.startsWith('ST_THIEF_REPLY_TX_V1');
  const v = await buildConnected({ name: 'persist-a-' + r, storage, sess, writes, triggers });
  const t = v.t;
  const rid = `pf-reject-${r}`;
  send({ action: 'reply', text: '落盘失败第一条' + r, requestId: rid, target: t.STATE.clientId, chatId: t.STATE.chatId });
  await waitReceipt(rid, 'rejected', 1, 'persist_failed');
  await wait(80);
  assert.equal(writes.length, 0, 'no write when transaction log is not durable');
  assert.equal(triggers.length, 0, 'no trigger when rejected');
  assert.equal([...storage.map.keys()].filter(k => k.startsWith('ST_THIEF_REPLY_TX_V1')).length, 0, 'no partial tx keys left');
  // 存储恢复后重发同 ID 才能安全写一次
  storage.fail = null;
  send({ action: 'reply', text: '落盘失败第一条' + r, requestId: rid, target: t.STATE.clientId, chatId: t.STATE.chatId });
  await waitReceipt(rid, 'committed', 1);
  await until(() => triggers.length === 1, 'trigger after recover');
  assert.equal(writes.length, 1);
  t.stopDesktopBridge();
  await wait(150);
});

// ---------------- P1-02 写入后提交日志失败：停在 unknown，刷新后同 ID 不重写 ----------------
await rounds('P1-02 committed-persist failure stays unknown across refresh', async r => {
  const g = gate();
  const storage = makeStorage(), sess = makeStorage(), messages = [{ role: 'assistant', message: '初始正文' }];
  const writes = [], triggers = [];
  const opts = { name: 'persist-b-' + r, storage, sess, messages, writes, triggers, onWrite: async () => { await g.promise; } };
  const v1 = await buildConnected(opts);
  const t1 = v1.t;
  const rid = `pf-unknown-${r}`;
  const base = { action: 'reply', text: '写下后落盘失败' + r, requestId: rid, target: t1.STATE.clientId, chatId: t1.STATE.chatId };
  send(base);
  await until(() => writes.length === 1, 'write entered');
  await waitReceipt(rid, 'accepted');
  storage.fail = (k, v) => k.startsWith('ST_THIEF_REPLY_TX_V1') && v.includes('"status":"committed"');
  g.release();
  await waitReceipt(rid, 'unknown', 1, 'persist_failed');
  await wait(80);
  assert.equal(writes.length, 1, 'message written once');
  assert.equal(triggers.length, 0, 'generation must not start while commit unknown');
  const indexNow = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_V1') || '{}');
  assert.equal(indexNow[rid] && indexNow[rid].status, 'in_flight', 'failed commit must not mark committed');
  const committedKeys = [...storage.map.entries()].filter(([k, val]) => k.startsWith('ST_THIEF_REPLY_TX_V1:') && val.includes('"status":"committed"'));
  assert.equal(committedKeys.length, 0, 'no per-key committed record left after rollback');
  t1.stopDesktopBridge();
  await wait(150);
  // 刷新：共享 storage/sessionStorage/聊天记录，但内存与执行上下文全新
  storage.fail = null;
  const v2 = await buildConnected(opts);
  const t2 = v2.t;
  send({ ...base, target: t2.STATE.clientId });
  await waitReceipt(rid, 'unknown', 1, 'unconfirmed');
  await wait(80);
  assert.equal(writes.length, 1, 'refresh retry must not rewrite');
  assert.equal(triggers.length, 0, 'refresh retry must not trigger');
  t2.stopDesktopBridge();
  await wait(150);
});

// ---------------- 丢 committed 回执后刷新：只重发回执，不重写 ----------------
await rounds('P1-02 committed receipt lost then refresh resends only receipt', async r => {
  const storage = makeStorage(), sess = makeStorage(), messages = [{ role: 'assistant', message: '初始正文' }];
  const writes = [], triggers = [];
  const opts = { name: 'receipt-lost-' + r, storage, sess, messages, writes, triggers };
  const v1 = await buildConnected(opts);
  const t1 = v1.t;
  const rid = `lost-${r}`;
  const base = { action: 'reply', text: '丢回执刷新' + r, requestId: rid, target: t1.STATE.clientId, chatId: t1.STATE.chatId };
  send(base);
  await waitReceipt(rid, 'committed');
  await until(() => triggers.length === 1, 'trigger once');
  const saved = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_V1'));
  assert.equal(saved[rid].status, 'committed');
  t1.stopDesktopBridge();
  await wait(150);
  // 新页面沿用本标签 sessionStorage 的 clientId（真实刷新）
  const v2 = await buildConnected(opts);
  const t2 = v2.t;
  assert.equal(t2.STATE.clientId, t1.STATE.clientId, 'refresh keeps same clientId');
  send({ ...base, target: t2.STATE.clientId });
  await waitReceipt(rid, 'committed', 2);
  await wait(80);
  assert.equal(writes.length, 1, 'lost receipt refresh must not rewrite');
  assert.equal(triggers.length, 1, 'lost receipt refresh must not retrigger');
  t2.stopDesktopBridge();
  await wait(150);
});

// ---------------- 多标签并发事务日志：index 与独立键合并，互不覆盖；未知事务不被淘汰 ----------------
await rounds('P1-02 concurrent multi-tab transaction log merge & retention', async r => {
  const storage = makeStorage(), receipts = [];
  const gateA = gate(), gateB = gate();
  const chat = 'multi-' + r;
  const vA = await buildDirect({ name: chat, storage, clientId: 'cid-A', receipts, onWrite: async () => { await gateA.promise; } });
  const vB = await buildDirect({ name: chat, storage, clientId: 'cid-B', receipts, onWrite: async () => { await gateB.promise; } });
  const ridA = `multi-a-${r}`, ridB = `multi-b-${r}`;
  const pA = vA.t.handleReplyRequest({ action: 'reply', text: '并发A' + r, requestId: ridA, target: 'cid-A', chatId: vA.t.STATE.chatId });
  await until(() => vA.writes.length === 1, 'A entered write');
  const pB = vB.t.handleReplyRequest({ action: 'reply', text: '并发B' + r, requestId: ridB, target: 'cid-B', chatId: vB.t.STATE.chatId });
  await until(() => vB.writes.length === 1, 'B entered write');
  const mid = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_V1') || '{}');
  assert.equal(mid[ridA] && mid[ridA].status, 'in_flight', 'B save must not drop A');
  assert.equal(mid[ridB] && mid[ridB].status, 'in_flight');
  gateA.release();
  await pA;
  const mid2 = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_V1'));
  assert.equal(mid2[ridA].status, 'committed');
  assert.equal(mid2[ridB].status, 'in_flight', 'A commit must not drop B');
  gateB.release();
  await pB;
  const final = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_V1'));
  assert.equal(final[ridA].status, 'committed');
  assert.equal(final[ridB].status, 'committed');
  // 刷新后读取并集：两个都已 committed，不重写
  const fresh = await buildDirect({ name: chat, storage, receipts, clientId: 'cid-A' });
  const beforeWrites = fresh.writes.length;
  await fresh.t.handleReplyRequest({ action: 'reply', text: '并发A' + r, requestId: ridA, target: 'cid-A', chatId: fresh.t.STATE.chatId });
  assert.equal(fresh.writes.length, beforeWrites, 'hydrated committed transactions never rewrite');
  assert.equal(receipts.filter(x => x.requestId === ridA && x.status === 'committed').length >= 2, true);
  // 另一个标签页沿用 B 的 clientId 刷新：B 的 committed 记录同样从共享日志恢复，不重写
  const freshB = await buildDirect({ name: chat, storage, receipts, clientId: 'cid-B' });
  await freshB.t.handleReplyRequest({ action: 'reply', text: '并发B' + r, requestId: ridB, target: 'cid-B', chatId: freshB.t.STATE.chatId });
  assert.equal(freshB.writes.length, 0, 'hydrated committed transactions never rewrite');
  assert.equal(receipts.filter(x => x.requestId === ridB && x.status === 'committed').length >= 2, true);
  // 淘汰：只淘汰最旧 committed，unknown/in_flight 永远保留
  const evStorage = makeStorage();
  const seed = {};
  for (let i = 0; i < 100; i++) seed[`seed-${i}`] = { status: 'committed', chatId: 'c', text: 't' + i, target: 'cid', baseline: 0, updatedAt: i + 1 };
  seed['keep-unknown'] = { status: 'unknown', chatId: 'c', text: '未知', target: 'cid', baseline: 0, updatedAt: 0 };
  evStorage.map.set('ST_THIEF_REPLY_TX_V1', JSON.stringify(seed));
  const vC = await buildDirect({ name: 'evict-' + r, storage: evStorage, clientId: 'cid', receipts: [] });
  await vC.t.handleReplyRequest({ action: 'reply', text: '新事务' + r, requestId: 'evict-new-' + r, target: 'cid', chatId: vC.t.STATE.chatId });
  const ev = JSON.parse(evStorage.map.get('ST_THIEF_REPLY_TX_V1'));
  assert.equal(Object.keys(ev).length, 100, 'index capped at 100');
  assert.equal(ev['keep-unknown'].status, 'unknown', 'unknown transaction must never be evicted');
  assert.equal(ev['evict-new-' + r].status, 'committed');
  assert.equal(ev['seed-0'], undefined, 'oldest committed evicted first');
  assert.equal(ev['seed-99'].status, 'committed');
});

p.stdin.end(); p.kill(); rl.close();

// ---------------- P1-04 混版：旧桌面（hello_ok 无协议版本）+ 新版网页：只读、拒绝写操作并提示升级 ----------------
for (let r = 1; r <= 3; r++) {
  const lp = spawn(`${py} -u "${serverScript}"`, [], {
    stdio: ['pipe', 'pipe', 'inherit'],
    env: { ...process.env, ST_THIEF_REPO: ROOT, ST_THIEF_LEGACY_SERVER: '1' },
    shell: true
  });
  const lrl = readline.createInterface({ input: lp.stdout });
  port = await new Promise((resolvePort, reject) => {
    lrl.on('line', line => { if (line.startsWith('PORT ')) resolvePort(Number(line.slice(5))); });
    lp.on('exit', () => reject(new Error('legacy server exited early')));
    setTimeout(() => reject(new Error('legacy server start timeout')), 5000).unref();
  });
  const lsend = obj => lp.stdin.write(JSON.stringify(obj) + '\n');
  const storage = makeStorage(), sess = makeStorage();
  const writes = [], triggers = [], consoleLogs = [];
  const v = makeSandbox({ name: 'legacy-desktop-' + r, storage, sess, writes, triggers, consoleLogs });
  const t = v.t;
  t.CONFIG.enableDesktopSync = true;
  t.CONFIG.wsPort = port;
  t.CONFIG.bridgeToken = 'test-token';
  t.setBridgeHandlers({
    reply: (text, data) => t.handleReplyRequest(data && typeof data === 'object' ? data : { text }),
    refreshLatest: () => t.refreshLatestMessage(true)
  });
  t.refreshLatestMessage(false);
  t.initDesktopBridge();
  await until(() => t.STATE.wsAuthenticated && t.STATE.wsBridgeProtocol === 0 && t.STATE.wsBridgeActive, 'legacy desktop auth');
  assert.equal(t.STATE.wsBridgeProtocol, 0, 'old desktop must be negotiated as read-only');
  // 旧桌面 69e46e7/b75e364 的写指令没有 requestId/target，也没有回执协议
  lsend({ action: 'reply', text: '旧桌面直接写入' + r });
  lsend({ action: 'swipe' });
  lsend({ action: 'retry_generation' });
  lsend({ action: 'stop' });
  await wait(180);
  assert.equal(writes.length, 0, 'new web must not execute legacy reply write');
  assert.equal(triggers.length, 0, 'new web must not execute legacy generation controls');
  assert.ok(consoleLogs.some(s => s.includes('升级') || s.includes('较旧')), 'must explicitly tell user to upgrade: ' + JSON.stringify(consoleLogs));
  t.stopDesktopBridge();
  await wait(100);
  lp.stdin.end(); lp.kill(); lrl.close();
  console.log(`ok P1-04 old desktop + new web read-only upgrade hint ${r}/3`);
}

console.log('ALL v4.10.17 BRIDGE CHECKS PASSED');
process.exit(0);
