// 楼层可读性回归测试：覆盖"正文已经到 767 楼、摸鱼条却停在 753 楼只剩暂无消息"与"翻不动页"这一类故障。
// 运行: node tests/test_floor_resync.mjs（需先 node scripts/build.mjs）
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert';

const src = readFileSync(new URL('../dist/st-thief-book.js', import.meta.url), 'utf8');
const idx = src.lastIndexOf('})();');
assert.ok(idx > 0, 'IIFE 收尾未找到');
const hook = `window.__tbTest = {
  CONFIG, STATE, filterThinkingAndTags, recoverVisibleText, findDominantBlacklistTag, splitIntoSentences,
  pickMessageText, readableFloor, readableMessage, floorState, latestReadableFloor, latestReadableMessage,
  loadMessageFloor, changeMessageFloor, refreshLatestMessage, jumpToMessageFloor,
  resumeTargetFloor, emptyFloorNote, followLatestMessage, restoreDesktopPosition,
  inspectFloor, syncToDesktop
};\n`;
const patched = src.slice(0, idx) + hook + src.slice(idx);

const hints = [];
const storage = new Map();
const sandbox = {
  console: { log() {}, warn() {}, error() {}, info() {} },
  window: {
    addEventListener() {},
    location: { href: 'about:blank' },
    toastr: { info: text => hints.push(text) }
  },
  localStorage: {
    getItem: k => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: k => storage.delete(k)
  },
  setTimeout: () => 0,
  clearTimeout() {},
  setInterval: () => 0,
  clearInterval() {}
};
sandbox.window.top = sandbox.window;
vm.createContext(sandbox);
vm.runInContext(patched, sandbox, { filename: 'st-thief-book.js' });

const T = sandbox.window.__tbTest;
assert.ok(T && typeof T.readableFloor === 'function', '测试导出失败');

let passed = 0;
const tests = [];
function test(name, fn) { tests.push([name, fn]); }

// 把酒馆楼层塞进插件，并记录发往桌面端的 frame
function mountFloors(messages) {
  const frames = [];
  sandbox.getChatMessages = id => (messages[id] ? [messages[id]] : []);
  sandbox.getLastMessageId = () => messages.length - 1;
  sandbox.WebSocket = { OPEN: 1 };
  T.CONFIG.enableDesktopSync = true;
  T.CONFIG.showUserMessages = false;
  T.CONFIG.enableWhitelist = true;
  // 本文件保留旧版“薄正文兜底”用例；严格白名单模式由 test_filter_engine 的专门用例覆盖
  T.CONFIG.strictWhitelist = false;
  T.CONFIG.filterMode = 'pure';
  T.STATE.wsAuthenticated = true;
  T.STATE.wsClient = { readyState: 1, send: payload => frames.push(JSON.parse(payload)) };
  T.STATE.isGenerating = false;
  T.STATE.pendingResume = null;
  return frames;
}

const textFloor = (id, text = `第${id}楼的正文。`) => ({ role: 'assistant', name: 'AI', swipe_id: 0, swipes: [text] });
const emptyFloor = () => ({ role: 'assistant', name: 'AI', swipe_id: 0, swipes: [''] });

test('末尾楼层没有正文时，最新可读楼层回溯到有正文的那层', () => {
  const messages = [textFloor(0), textFloor(1), textFloor(2), emptyFloor(), emptyFloor()];
  const frames = mountFloors(messages);
  T.refreshLatestMessage(false, false);
  assert.strictEqual(frames.at(-1).floor, 2, '应停在最后一层有正文的 #2');
  assert.match(frames.at(-1).fullText, /第2楼的正文/);
  assert.strictEqual(frames.at(-1).pageEdge, 'first');
});

test('翻到没有正文的楼层区间时仍然会动，并如实标注停在哪一层', () => {
  const messages = [textFloor(0), textFloor(1), textFloor(2), emptyFloor(), emptyFloor()];
  const frames = mountFloors(messages);
  T.STATE.currentMsgId = 2;
  hints.length = 0;
  T.changeMessageFloor(1, 2, 7);
  assert.strictEqual(frames.at(-1).floor, 4, '不能停在原地，否则表现就是"翻不动页"');
  assert.strictEqual(frames.at(-1).floorRequest, 7, '桌面端的翻楼请求必须被应答');
  assert.strictEqual(frames.at(-1).pageEdge, 'first');
  assert.match(frames.at(-1).fullText, /第 #4 楼没有可读正文/);
  assert.ok(hints.some(hint => /后面 2 层都没有可读正文/.test(hint)), `缺少说明: ${hints.join('|')}`);
});

test('空壳白名单容器不会让整层变成暂无消息', () => {
  const raw = '<content></content><maintext>第 4 楼真正的正文。</maintext>';
  const frames = mountFloors([textFloor(0), { role: 'assistant', name: 'AI', swipe_id: 0, swipes: [raw] }]);
  assert.strictEqual(T.filterThinkingAndTags(raw, 1), '', '严格过滤确实是空（这就是原 bug）');
  const floor = T.readableFloor(1);
  assert.ok(floor, '兜底后应判定为可读楼层');
  assert.match(floor.text, /第 4 楼真正的正文/);
  T.refreshLatestMessage(false, false);
  assert.strictEqual(frames.at(-1).floor, 1);
  assert.match(frames.at(-1).fullText, /真正的正文/);
});

test('黑名单标签是硬约束：整层被面板标签包住时判空并说明是谁吃掉正文', () => {
  const raw = '<comment>第 6 楼真正的正文。</comment>';
  const frames = mountFloors([textFloor(0), { role: 'assistant', name: 'AI', swipe_id: 0, swipes: [raw] }]);
  T.CONFIG.tagBlacklist = [...T.CONFIG.tagBlacklist, 'comment'];
  assert.strictEqual(T.filterThinkingAndTags(raw, 0), '', '面板标签命中黑名单后严格过滤为空');
  assert.strictEqual(T.recoverVisibleText(raw), '', '第二级同样为空（整块被删）');
  const state = T.floorState(1);
  assert.strictEqual(state.reason, 'empty');
  assert.strictEqual(state.blockedBy, 'comment', '要能指出整层在哪个标签里');
  assert.strictEqual(T.readableFloor(1), null);
  assert.strictEqual(T.findDominantBlacklistTag(raw), 'comment');
  // 自动跟随最新只会落到有正文的 #0，不会把黑名单里的面板推上去
  T.refreshLatestMessage(false, false);
  assert.strictEqual(frames.at(-1).floor, 0);
  // 指名跳过去时如实标注"整层在 <comment> 里"，且一个字都不漏
  T.jumpToMessageFloor(1);
  assert.strictEqual(frames.at(-1).floor, 1);
  assert.match(frames.at(-1).fullText, /整层在 <comment> 里，已按黑名单隐藏/);
  assert.doesNotMatch(frames.at(-1).fullText, /真正的正文/, '黑名单内容一个字都不许漏出来');
});

test('兜底不复活黑名单内容：已闭合的思考块、未闭合的面板标签都拦住', () => {
  mountFloors([{ role: 'assistant', name: 'AI', swipe_id: 0, swipes: ['<think>只有思考没有正文</think>'] }]);
  assert.strictEqual(T.recoverVisibleText('<think>只有思考没有正文</think>'), '');
  assert.strictEqual(T.readableFloor(0), null, '纯思考楼层仍是不可读楼层');
  T.CONFIG.tagBlacklist = [...T.CONFIG.tagBlacklist, 'prex'];
  assert.strictEqual(T.recoverVisibleText('<prex>未闭合面板\n正文第一段。'), '',
    '未闭合的黑名单标签要从标签处一路截断，不能借兜底把面板内容放出来');
  assert.strictEqual(T.findDominantBlacklistTag('<prex>未闭合面板\n正文第一段。'), 'prex',
    '未闭合时也要报出是谁吃掉整层');
  assert.strictEqual(T.recoverVisibleText('<prex>面板</prex>正文第一段。'), '正文第一段。',
    '闭合的面板块整段删除，外层正文照常保留');
});

test('当前消息页为空时退回 message 字段，不跨页读到废弃草稿', () => {
  assert.strictEqual(T.pickMessageText({ swipes: ['', '被弃用的草稿页'], swipe_id: 0, message: '回退正文。' }), '回退正文。');
  assert.strictEqual(T.pickMessageText({ swipes: [''], swipe_id: 0 }), '');
  assert.strictEqual(T.pickMessageText({ role: 'assistant', message: '老版本桥接只有 message。' }), '老版本桥接只有 message。');
});

test('正文里的比较符号和颜文字不会被当成标签删掉', () => {
  const text = T.filterThinkingAndTags('数值 5 < 10 且 10 > 5，血量<3 了。<b>加粗</b>保留文字。', 0);
  assert.match(text, /5 < 10 且 10 > 5/);
  assert.match(text, /血量<3/);
  assert.match(text, /保留文字/);
  assert.doesNotMatch(text, /<b>/);
});

test('指名跳转即使没有正文也停在指定楼层，绝不悄悄挪走', () => {
  const messages = [textFloor(0), textFloor(1), textFloor(2), emptyFloor(), emptyFloor()];
  const frames = mountFloors(messages);
  T.STATE.currentMsgId = 2;
  hints.length = 0;
  T.jumpToMessageFloor(4);
  assert.strictEqual(frames.at(-1).floor, 4);
  assert.match(frames.at(-1).fullText, /第 #4 楼没有可读正文/);
  assert.strictEqual(frames.at(-1).pageEdge, 'first');
  assert.ok(hints.some(hint => /第 #4 楼没有可读正文/.test(hint)), `缺少跳转提示: ${hints.join('|')}`);
});

test('跳转仍按指定句序定位，不因为兜底逻辑丢掉句偏移', () => {
  const messages = [textFloor(0, '第一句。第二句。第三句。'), emptyFloor()];
  const frames = mountFloors(messages);
  T.jumpToMessageFloor(0, 2);
  assert.strictEqual(frames.at(-1).floor, 0);
  assert.strictEqual(frames.at(-1).pageEdge, undefined);
  assert.ok(frames.at(-1).sentenceOffset > 0, '应带上一句结束处的字符偏移');
});

test('用户楼层在关闭显示时仍被跳过，但手动跳转依旧能读', () => {
  const messages = [textFloor(0), { role: 'user', name: 'User', message: '用户说的话。' }, textFloor(2)];
  const frames = mountFloors(messages);
  assert.strictEqual(T.readableFloor(1), null);
  T.STATE.currentMsgId = 0;
  T.changeMessageFloor(1, 0, 1);
  assert.strictEqual(frames.at(-1).floor, 2, '翻楼应跳过用户楼层');
  T.jumpToMessageFloor(1);
  assert.strictEqual(frames.at(-1).floor, 1, '手动跳转仍然可以读用户楼层');
});

test('inspectFloor 能报出一层楼被哪一级兜底救回或确实为空', () => {
  mountFloors([
    { role: 'assistant', name: 'AI', swipe_id: 0, swipes: ['<content></content><maintext>正文。</maintext>'] },
    emptyFloor(),
    { role: 'assistant', name: 'AI', swipe_id: 0, swipes: ['<comment>整层正文。</comment>'] }
  ]);
  T.CONFIG.tagBlacklist = [...T.CONFIG.tagBlacklist, 'comment'];
  const shell = T.inspectFloor(0);
  assert.strictEqual(shell.tier, 'recovered');
  assert.strictEqual(shell.strictLength, 0);
  assert.strictEqual(shell.recoveredLength, 3);
  const blank = T.inspectFloor(1);
  assert.strictEqual(blank.tier, 'empty');
  assert.strictEqual(blank.readable, false);
  assert.strictEqual(blank.rawLength, 0);
  const wrapped = T.inspectFloor(2);
  assert.strictEqual(wrapped.tier, 'empty');
  assert.strictEqual(wrapped.blockedBy, 'comment');
  assert.strictEqual(wrapped.readable, false);
  assert.ok(wrapped.rawLength > 0, '原文存在，只是被黑名单吃掉');
});

// 现场故障回归：摸鱼条整条只剩「第 #767 楼没有可读正文：整层在  里」，
// 正文和回复选项一起消失——根因是恢复阅读位置时跳进了一个没有正文的楼层，之后再也不跟随新消息。
const thinkOnlyFloor = () => ({ role: 'assistant', name: 'AI', swipe_id: 0, swipes: ['<thinking>只有推理，没有正文。</thinking>'] });

test('恢复位置落在"整层只有思考"的楼层时，自动退到最近可读楼层并跟随最新', () => {
  const messages = [textFloor(0, '第一楼正文。'), textFloor(1, '第二楼正文。'), thinkOnlyFloor()];
  const frames = mountFloors(messages);
  T.STATE.currentMsgId = 0;
  hints.length = 0;
  T.restoreDesktopPosition({ floor: 2, curIdx: 1 });
  const frame = frames.at(-1);
  assert.strictEqual(frame.floor, 1, '不能跳进纯思考楼层，否则摸鱼条只会显示占位文案');
  assert.match(frame.fullText, /第二楼正文/);
  assert.strictEqual(frame.resumeFloor, 2, '桌面端要收到 resume 回执，不能一直等');
  assert.strictEqual(frame.pageEdge, 'first');
  assert.strictEqual(T.STATE.followLatest, true, '落回可读楼层后应继续跟随最新');
  assert.ok(hints.some(hint => /第 #2 楼没有可读正文/.test(hint)), `缺少位置被调整的说明: ${hints.join('|')}`);
});

test('恢复位置本身有正文时保持原楼层与原句序', () => {
  const messages = [textFloor(0, '第一楼正文。'), textFloor(1, '甲句。乙句。丙句。')];
  const frames = mountFloors(messages);
  hints.length = 0;
  T.restoreDesktopPosition({ floor: 1, curIdx: 2 });
  const frame = frames.at(-1);
  assert.strictEqual(frame.floor, 1);
  assert.strictEqual(frame.curIdx, 2, '有正文时句序必须保持');
  assert.strictEqual(frame.resumeFloor, 1);
  assert.ok(!hints.some(hint => /已切到第/.test(hint)), '没有调整位置就不该提示');
});

test('整段会话都没有可读正文时，仍然回执 resume，不让桌面端干等', () => {
  const frames = mountFloors([thinkOnlyFloor(), emptyFloor()]);
  T.STATE.currentMsgId = 0;
  T.restoreDesktopPosition({ floor: 1, curIdx: 1 });
  const frame = frames.at(-1);
  assert.strictEqual(frame.resumeFloor, 1);
  assert.strictEqual(frame.floor, -1, '没有可读楼层就如实回到空状态');
});

test('占位文案不再把纯思考楼层说成"正文被黑名单吃掉"', () => {
  const thinkNote = T.emptyFloorNote(767, 'thinking');
  assert.match(thinkNote, /只有思考/);
  assert.match(thinkNote, /<thinking>/, '要报出是哪个标签，排查时才不用猜');
  assert.doesNotMatch(thinkNote, /黑名单/);
  assert.match(T.emptyFloorNote(12, 'prex'), /整层在 <prex> 里/);
  assert.strictEqual(T.emptyFloorNote(3, ''), '（第 #3 楼没有可读正文）');
});

test('回到最新楼层：最新楼层没正文就回溯到上一个可读楼层，并恢复跟随', () => {
  const messages = [textFloor(0, '第一楼正文。'), textFloor(1, '第二楼正文。'), thinkOnlyFloor()];
  const frames = mountFloors(messages);
  T.STATE.currentMsgId = 0;
  T.STATE.followLatest = false;
  hints.length = 0;
  T.followLatestMessage();
  const frame = frames.at(-1);
  assert.strictEqual(frame.floor, 1);
  assert.match(frame.fullText, /第二楼正文/);
  assert.strictEqual(T.STATE.followLatest, true);
  assert.ok(hints.some(hint => /没有可读正文/.test(hint)), `应说明为什么没停在最后一层: ${hints.join('|')}`);
});

// 现场（#767）：白名单只命中一个空壳 <content>，真正文在 <maintext>，结果 strictLength=3、整层近乎空。
test('白名单只捞到空壳容器时退回全文，黑名单仍然生效', () => {
  const raw = '<think>推理</think><type>剧情</type><prex>面板内容</prex>'
    + '<content>略</content><maintext>真正的正文内容，这一段很长很长。</maintext>';
  mountFloors([{ role: 'assistant', name: 'AI', swipe_id: 0, swipes: [raw] }]);
  const floor = T.readableFloor(0);
  assert.ok(floor, '不能因为白名单只捞到 1 个字就判空');
  assert.match(floor.text, /真正的正文内容/);
  assert.doesNotMatch(floor.text, /面板内容/, '黑名单照旧生效');
});

// 现场（#767）：思考里的游离闭合把块提前关掉，后面又冒出一个未闭合黑名单标签，
// visibleEnd 被钉在正文之前，于是 <content><maintext><game> 整块被判"不可见"，只剩 3 个字。
test('截断点之后完整闭合的白名单容器仍能取到正文', () => {
  const body = '八楼走廊的感应灯在两人走出电梯时逐一亮起。'.repeat(20);
  const raw = '<thinking><think_nya>' + '推理段落。'.repeat(60)
    + '</think><prex>面板内容</prex>'
    + '<content><maintext><game>' + body + '</game></maintext></content>';
  mountFloors([{ role: 'assistant', name: 'AI', swipe_id: 0, swipes: [raw] }]);
  const floor = T.readableFloor(0);
  assert.ok(floor, '正文不能因为一个可疑的截断点被判空');
  assert.match(floor.text, /八楼走廊的感应灯/);
  assert.doesNotMatch(floor.text, /面板内容/, '容器内部黑名单照旧生效');
});

// 现场（#767）：思考内容里成对的"转义引用标签"曾把真实块的深度搅乱，
// 截断点落进思考内容，兜底反而把思考当正文放了出来。
test('思考里成对的转义引用标签不会搅乱嵌套深度', () => {
  const raw = '<thinking><think_nya>'
    + '先梳理分析喵：' + '&lt;prex&gt;面板格式&lt;/prex&gt;'
    + ' 还有 ' + '&lt;options&gt;&lt;summary&gt;&lt;comment&gt;&lt;so_seq&gt;'
    + ' 再引用 ' + '&lt;prex&gt;x&lt;/prex&gt;'
    + '</think_nya></think>'
    + '<type>剧情</type>'
    + '<prex>面板内容</prex>'
    + '<content><maintext><game>' + '真正的正文段落。'.repeat(30) + '</game></maintext></content>';
  mountFloors([{ role: 'assistant', name: 'AI', swipe_id: 0, swipes: [raw] }]);
  const floor = T.readableFloor(0);
  assert.ok(floor, '正文必须能读出来');
  assert.match(floor.text, /真正的正文段落/);
  assert.doesNotMatch(floor.text, /先梳理分析喵/, '思考内容不许漏进摸鱼条');
  assert.doesNotMatch(floor.text, /面板内容/, '黑名单面板不许漏');
});

for (const [name, fn] of tests) {
  try {
    await fn();
    passed++;
    console.log(`[PASS] ${name}`);
  } catch (e) {
    console.error(`[FAIL] ${name}: ${e.message}`);
    process.exitCode = 1;
  }
}
console.log(`\n${passed} 项通过${process.exitCode ? '，存在失败项' : '，全部通过'}`);
