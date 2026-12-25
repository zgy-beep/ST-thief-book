// v4.10.18 真实 WebSocket + 模拟酒馆回归：
// 长期幂等标记（>100 笔淘汰后重放）、协议 3 与协议 2 混版只读。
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

async function until(fn, label, timeout = 5000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (fn()) return;
    await wait(10);
  }
  throw new Error('timeout: ' + label);
}

async function startServer(extraEnv = {}) {
  const p = spawn(`${py} -u "${serverScript}"`, [], {
    stdio: ['pipe', 'pipe', 'inherit'],
    env: { ...process.env, ST_THIEF_REPO: ROOT, ...extraEnv },
    shell: true
  });
  const rl = readline.createInterface({ input: p.stdout });
  const msgs = [];
  const port = await new Promise((resolvePort, reject) => {
    rl.on('line', line => {
      if (line.startsWith('PORT ')) resolvePort(Number(line.slice(5)));
      else if (line.startsWith('MSG ')) msgs.push(JSON.parse(line.slice(4)));
    });
    p.on('exit', () => reject(new Error('server exited early')));
    setTimeout(() => reject(new Error('server start timeout')), 5000).unref();
  });
  const send = obj => p.stdin.write(JSON.stringify(obj) + '\n');
  const receipts = id => msgs.map(m => m.text).filter(x => x && x.action === 'reply_result' && x.requestId === id);
  const waitReceipt = async (id, status, min = 1) => {
    await until(() => receipts(id).filter(r => r.status === status).length >= min,
      `${id} ${status} x${min} receipts=${JSON.stringify(receipts(id))}`);
  };
  const stop = () => { try { p.stdin.end(); } catch (e) {} try { p.kill(); } catch (e) {} rl.close(); };
  return { p, port, msgs, send, receipts, waitReceipt, stop };
}

async function buildConnected(port, opts) {
  const v = makeSandbox(opts);
  const t = v.t;
  assert.equal(t.BRIDGE_PROTOCOL_VERSION, 3);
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

async function rounds(name, fn, n = 3) {
  for (let r = 1; r <= n; r++) {
    await fn(r);
    console.log(`ok ${name} ${r}/${n}`);
  }
}

const normal = await startServer();
try {
  // ---------------- P1-02 长期幂等：105 笔后旧记录被淘汰，标记仍阻止重放 ----------------
  await rounds('P1-02 long-term idempotency markers survive eviction & refresh', async r => {
    const TOTAL = 105;
    const storage = makeStorage(), sess = makeStorage();
    const writes = [], triggers = [], messages = [{ role: 'assistant', message: '初始正文' }];
    const opts = { name: 'long-chat-' + r, storage, sess, writes, triggers, messages };
    const v1 = await buildConnected(normal.port, opts);
    const t1 = v1.t;
    const cid = t1.STATE.clientId, chatId = t1.STATE.chatId;
    assert.ok(cid && chatId);
    const rid = i => `long-${r}-${i}`;
    for (let i = 1; i <= TOTAL; i++) {
      normal.send({ action: 'reply', text: `长期去重-${r}-${i}`, requestId: rid(i), target: cid, chatId });
      await normal.waitReceipt(rid(i), 'committed', 1);
      await until(() => writes.length === i && triggers.length === i, `tx ${i} completion`);
      await wait(2);
    }
    let full = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_V1') || '{}');
    let markers = JSON.parse(storage.map.get('ST_THIEF_REPLY_TX_MARKERS_V1') || '{}');
    assert.equal(Object.keys(full).length, 100, 'full transaction index capped at 100');
    assert.equal(full[rid(1)], undefined, 'oldest committed evicted from full index');
    assert.equal(markers[rid(1)]?.status, 'committed', 'evicted committed has compact marker');
    assert.ok(Object.keys(markers).length >= 5, 'evicted count markers kept: ' + Object.keys(markers).length);
    const savedWrites = writes.length;
    const savedTriggers = triggers.length;
    t1.stopDesktopBridge();
    await wait(180);
    // 刷新：新执行上下文，沿用同一 storage/sessionStorage（同 clientId）与聊天记录
    const v2 = await buildConnected(normal.port, opts);
    const t2 = v2.t;
    assert.equal(t2.STATE.clientId, cid, 'refresh keeps clientId');
    // 重放最早被淘汰的已提交请求：只回 committed，不重写、不重触发
    normal.send({ action: 'reply', text: `长期去重-${r}-1`, requestId: rid(1), target: cid, chatId });
    await normal.waitReceipt(rid(1), 'committed', 2);
    await wait(80);
    assert.equal(writes.length, savedWrites, 'evicted committed replay must not rewrite');
    assert.equal(triggers.length, savedTriggers, 'evicted committed replay must not retrigger');
    // 被淘汰事务篡改内容：按标记指纹拒绝
    normal.send({ action: 'reply', text: `篡改-${r}`, requestId: rid(1), target: cid, chatId });
    await normal.waitReceipt(rid(1), 'rejected', 1);
    await wait(80);
    assert.equal(writes.length, savedWrites, 'tampered replay must not write');
    assert.ok(normal.receipts(rid(1)).some(x => x.status === 'rejected' && x.reason === 'target_mismatch'));
    // 仍在完整日志中的最近事务：重放同样不重写
    normal.send({ action: 'reply', text: `长期去重-${r}-${TOTAL}`, requestId: rid(TOTAL), target: cid, chatId });
    await normal.waitReceipt(rid(TOTAL), 'committed', 2);
    await wait(60);
    assert.equal(writes.length, savedWrites);
    assert.equal(triggers.length, savedTriggers);
    t2.stopDesktopBridge();
    await wait(180);
  });
} finally {
  normal.stop();
}

// ---------------- P1-03 旧桌面（协议 2）+ 新网页（协议 3）：新网页只读、拒绝写操作并提示升级 ----------------
await rounds('P1-03 old desktop (protocol 2) + new web read-only upgrade hint', async r => {
  const old = await startServer({ ST_THIEF_OLD_PROTOCOL: '2' });
  try {
    const storage = makeStorage(), sess = makeStorage();
    const writes = [], triggers = [], consoleLogs = [];
    const opts = { name: 'old-desktop-p2-' + r, storage, sess, writes, triggers, consoleLogs };
    const v = makeSandbox(opts);
    const t = v.t;
    t.CONFIG.enableDesktopSync = true;
    t.CONFIG.wsPort = old.port;
    t.CONFIG.bridgeToken = 'test-token';
    t.setBridgeHandlers({
      reply: (text, data) => t.handleReplyRequest(data && typeof data === 'object' ? data : { text }),
      refreshLatest: () => t.refreshLatestMessage(true)
    });
    t.refreshLatestMessage(false);
    t.initDesktopBridge();
    await until(() => t.STATE.wsAuthenticated && t.STATE.wsBridgeProtocol === 0 && t.STATE.wsBridgeActive, 'old desktop p2 auth');
    assert.equal(t.STATE.wsBridgeProtocol, 0, 'protocol 2 desktop is treated as read-only on protocol 3 web');
    // 模拟 4.10.17 旧桌面发送的写操作（带 requestId/target/chatId，但没有协议 3）
    const base = { action: 'reply', text: '旧桌面写入' + r, requestId: `old-desk-${r}`, target: t.STATE.clientId, chatId: t.STATE.chatId };
    old.send(base);
    old.send({ action: 'swipe' });
    old.send({ action: 'retry_generation' });
    old.send({ action: 'stop' });
    await wait(200);
    assert.equal(writes.length, 0, 'new web must not execute old desktop reply write');
    assert.equal(triggers.length, 0, 'new web must not execute old desktop generation controls');
    assert.ok(consoleLogs.some(s => s.includes('升级') || s.includes('较旧') || s.includes('停用')), 'must explicitly tell user to upgrade: ' + JSON.stringify(consoleLogs));
    // 即使直接调用入口，协议不匹配也必须安全拒绝且无写入
    await t.handleReplyRequest(base);
    await wait(60);
    assert.equal(writes.length, 0);
    t.stopDesktopBridge();
    await wait(120);
  } finally {
    old.stop();
  }
});

console.log('ALL v4.10.18 BRIDGE CHECKS PASSED');
process.exit(0);
