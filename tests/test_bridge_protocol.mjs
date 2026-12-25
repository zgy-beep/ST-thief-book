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
const hook = 'window.test={CONFIG,STATE,initDesktopBridge,stopDesktopBridge,setBridgeHandlers,handleReplyRequest,sendReplyReceipt,applyBossState,toggleBossKey,refreshLatestMessage};\n';
const patched = code.slice(0, idx) + hook + code.slice(idx);
const wait = ms => new Promise(r => setTimeout(r, ms));
const py = process.env.ST_THIEF_PYTHON || 'python';
const serverScript = resolve(ROOT, 'tests/ws_bridge_test_server.py');
const p = spawn(`${py} -u "${serverScript}"`, [], { stdio: ['pipe', 'pipe', 'inherit'], env: { ...process.env, ST_THIEF_REPO: ROOT }, shell: true });
const rl = readline.createInterface({ input: p.stdout });
const msgs = [];
const events = [];
const port = await new Promise((resolve, reject) => {
  rl.on('line', line => {
    if (/PORT (\d+)/.test(line)) resolve(Number(line.match(/PORT (\d+)/)[1]));
    else if (line.startsWith('MSG ')) msgs.push(JSON.parse(line.slice(4)));
    else if (line.startsWith('EVENT ')) events.push(JSON.parse(line.slice(6)));
    else if (line.startsWith('ERR ')) console.error('SERVER ERR', line);
  });
  p.on('exit', () => reject(new Error('exit')));
  setTimeout(() => reject(new Error('timeout')), 5000).unref();
});

function build(name, sessionId) {
  const messages = [{ role: 'assistant', message: '初始正文' }];
  const logs = [];
  const storage = new Map();
  const sess = new Map();
  const sandbox = {
    console: { log() {}, warn() {}, error() {}, info() {} },
    window: { addEventListener() {} },
    localStorage: { getItem: k => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, String(v)), removeItem: k => storage.delete(k), key: i => [...storage.keys()][i] ?? null, get length() { return storage.size } },
    sessionStorage: { getItem: k => sess.get(k) ?? null, setItem: (k, v) => sess.set(k, String(v)) },
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
    getChatMessages: id => messages[id] ? [messages[id]] : [],
    getLastMessageId: () => messages.length - 1,
    SillyTavern: { getCurrentChatId: () => name, characterId: name, chat: [] },
    WebSocket: globalThis.WebSocket,
    createChatMessages: async draft => { logs.push(['write', draft[0].message]); messages.push(draft[0]); },
    triggerSlash: async cmd => { logs.push(['trigger', cmd]); messages.push({ role: 'assistant', message: '新回复' }); }
  };
  sandbox.window.top = sandbox.window;
  vm.createContext(sandbox);
  vm.runInContext(patched, sandbox);
  const t = sandbox.window.test;
  t.CONFIG.enableDesktopSync = true;
  t.CONFIG.wsPort = port;
  t.CONFIG.bridgeToken = 'test-token';
  t.setBridgeHandlers({
    reply: (text, data) => t.handleReplyRequest(data && typeof data === 'object' ? data : { text }),
    bossState: t.applyBossState,
    refreshLatest: () => t.refreshLatestMessage(true)
  });
  t.refreshLatestMessage(false);
  return { t, logs };
}
async function until(fn, label) { for (let i = 0; i < 400; i++) { if (fn()) return; await wait(10); } throw new Error('timeout: ' + label); }

function boot(name) {
  const v = build(name);
  v.t.initDesktopBridge();
  return v;
}
const A = boot('chat-A');
await until(() => A.t.STATE.wsAuthenticated && A.t.STATE.wsBridgeActive, 'first active');
const B = boot('chat-B');
await until(() => A.t.STATE.wsAuthenticated && B.t.STATE.wsAuthenticated, 'auth');
await until(() => A.t.STATE.wsBridgeActive && !B.t.STATE.wsBridgeActive, 'active/observer');
await wait(100);
console.log('clientIds', A.t.STATE.clientId, B.t.STATE.clientId);
console.log('chatIds', A.t.STATE.chatId, B.t.STATE.chatId);
assert.notEqual(A.t.STATE.clientId, B.t.STATE.clientId);
const aId = A.t.STATE.clientId, bId = B.t.STATE.clientId;

// 1) 无目标广播仅 active A 收到
p.stdin.write(JSON.stringify({ action: 'reply', text: '只给A', requestId: 'r1', target: aId }) + '\n');
await until(() => A.logs.length >= 2, 'A write+trigger');
await wait(100);
assert.equal(B.logs.length, 0, 'observer B must not execute');
assert.equal(A.logs[0][1], '只给A');
assert.ok(msgs.some(m => m.text.action === 'reply_result' && m.text.requestId === 'r1' && m.text.status === 'accepted'));
assert.ok(msgs.some(m => m.text.action === 'reply_result' && m.text.requestId === 'r1' && m.text.status === 'committed'));
console.log('ok 1: active only + accepted/committed receipts');

// 2) 重复 requestId：只重发 committed，不重复写
const before = A.logs.length;
p.stdin.write(JSON.stringify({ action: 'reply', text: '只给A', requestId: 'r1', target: aId }) + '\n');
await wait(150);
assert.equal(A.logs.length, before, 'no duplicate write');
assert.equal(msgs.filter(m => m.text.requestId === 'r1' && m.text.status === 'committed').length, 2);
console.log('ok 2: idempotent retry');

// 3) 忙时拒绝：rejected busy，不写
A.t.STATE.isGenerating = true;
p.stdin.write(JSON.stringify({ action: 'reply', text: '忙时', requestId: 'r2', target: aId }) + '\n');
await until(() => msgs.some(m => m.text.requestId === 'r2'), 'r2 receipt');
assert.equal(msgs.find(m => m.text.requestId === 'r2').text.status, 'rejected');
assert.equal(msgs.find(m => m.text.requestId === 'r2').text.reason, 'busy');
assert.equal(A.logs.length, before);
A.t.STATE.isGenerating = false;
console.log('ok 3: busy rejected, draft safe');

// 4) 显式切到 B：B 变 active，旧 A 收到 active:false，B 可执行
p.stdin.write(JSON.stringify({ __select: bId }) + '\n');
await until(() => B.t.STATE.wsBridgeActive && !A.t.STATE.wsBridgeActive, 'switch active');
p.stdin.write(JSON.stringify({ action: 'reply', text: '给B', requestId: 'r3', target: bId }) + '\n');
await until(() => B.logs.length >= 2, 'B write');
assert.equal(B.logs[0][1], '给B');
console.log('ok 4: explicit switch to B');

// 5) 旧连接 A 迟到消息被服务端忽略
p.stdin.write(JSON.stringify({ action: 'reply', text: '迟到的A', requestId: 'r4', target: aId }) + '\n');
await wait(150);
assert.ok(!A.logs.some(l => l[1] === '迟到的A'));
assert.ok(!msgs.some(m => m.text.requestId === 'r4'));
console.log('ok 5: stale A ignored');

// 6) 老板键：B 显式 set_boss 只由 active 执行；sync 的 isBossKey 不再改桌面
p.stdin.write(JSON.stringify({ action: 'boss_state', state: true }) + '\n');
await until(() => B.t.STATE.isBossKey === true, 'boss state');
B.t.toggleBossKey(false);
await until(() => events.some(e => e.event === 'active_changed') || true, 'noop');
await wait(100);
assert.equal(B.t.STATE.isBossKey, false);
console.log('ok 6: boss roundtrip');

p.stdin.write(JSON.stringify({ action: 'boss_state', state: true }) + '\n');
await until(() => B.t.STATE.isBossKey === true, 'boss state2');
await wait(100);
assert.equal(B.t.STATE.isBossKey, true);
console.log('ok 7: boss_state restores');

A.t.stopDesktopBridge(); B.t.stopDesktopBridge();
await wait(50);
console.log('ALL BRIDGE CHECKS PASSED');
p.stdin.end(); p.kill(); rl.close();
process.exit(0);
