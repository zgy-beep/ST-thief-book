/**
 * 回复发送、Swipe/重试、中止与生成状态判定。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { STATE, BRIDGE_PROTOCOL_VERSION } from './state.js';
import { getActiveChatId, refreshFollowingMessage } from './tavern.js';
import { syncToDesktop } from './bridge.js';

  // ------------------------------------------------------------------------------------
  // 回复发送与 AI 生成控制
  // ------------------------------------------------------------------------------------
  function lastGenerationMessage() {
    const id = typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
    const msg = id >= 0 && typeof getChatMessages === 'function' ? getChatMessages(id)?.[0] : null;
    const user = msg?.is_user || msg?.role === 'user';
    const live = typeof SillyTavern !== 'undefined' ? SillyTavern.chat?.[id] : null;
    return { id, user, assistant: Boolean(msg && !user && msg.role !== 'system'),
      text: (msg?.message || '').trim(), stamp: live?.gen_finished ?? live?.send_date };
  }

  function activeStreamingProcessor() {
    return typeof SillyTavern !== 'undefined' ? SillyTavern.streamingProcessor : null;
  }

  function beginGeneration(command, managed) {
    const attempt = { command, managed, chatId: getActiveChatId(), before: lastGenerationMessage(),
      previousStream: activeStreamingProcessor() };
    STATE.generation = attempt;
    STATE.generationId++;
    STATE.isGenerating = true;
    STATE.generationStatus = 'running';
    STATE.generationRetry = null;
    syncToDesktop();
    return attempt;
  }

  function generationStreamFailed(attempt) {
    const stream = activeStreamingProcessor();
    return Boolean(stream !== attempt.previousStream && stream?.isStopped && !stream.isFinished);
  }

  function finishGeneration(attempt, status, unsent = '') {
    if (STATE.generation !== attempt) return;
    const last = lastGenerationMessage();
    const changedReply = last.assistant && !['', '...', '…'].includes(last.text)
      && (last.id !== attempt.before.id || last.text !== attempt.before.text || last.stamp !== attempt.before.stamp);
    const outcome = status || (changedReply && !attempt.streamFailed && !generationStreamFailed(attempt) ? 'complete' : 'failed');
    if (outcome === 'failed') {
      const command = unsent || (attempt.command === '/trigger' && !(last.assistant && last.id > attempt.before.id))
        ? '/trigger' : '/regenerate';
      STATE.generationRetry = { chatId: attempt.chatId, floor: last.id, text: last.text, command, unsent };
    }
    STATE.generation = null;
    STATE.isGenerating = false;
    STATE.generationStatus = outcome;
    refreshFollowingMessage();
  }

  async function runGeneration(command, draft = '') {
    if (STATE.isGenerating) return;
    STATE.followLatest = true;
    const attempt = beginGeneration(command, true);
    let unsent = draft;
    try {
      if (draft) {
        if (typeof createChatMessages !== 'function') throw new Error('酒馆助手未提供发送接口');
        await createChatMessages([{ role: 'user', message: draft }]);
        unsent = '';
      }
      if (STATE.generation !== attempt || getActiveChatId() !== attempt.chatId) return;
      attempt.before = lastGenerationMessage();
      if (typeof triggerSlash !== 'function') throw new Error('酒馆助手未提供生成接口');
      await triggerSlash(command + ' await=true');
      finishGeneration(attempt);
    } catch (e) {
      const last = lastGenerationMessage();
      if (unsent && last.id > attempt.before.id && last.user && last.text === unsent) unsent = '';
      console.warn('[ST-Thief-Book] 生成请求失败:', e);
      finishGeneration(attempt, 'failed', unsent);
    }
  }

  function submitReply(userInput) {
    const text = typeof userInput === 'string' ? userInput.trim() : '';
    if (text) return runGeneration('/trigger', text);
  }

  // 桌面端「发送回复」事务：带 requestId 幂等；先回执 accepted，用户消息真正写入后再回执 committed。
  function sendReplyReceipt(data, status, reason) {
    try {
      if (!STATE.wsClient || STATE.wsClient.readyState !== WebSocket.OPEN) return;
      const requestId = data && typeof data.requestId === 'string' ? data.requestId : '';
      if (!requestId) return;
      const payload = { action: 'reply_result', requestId, status };
      if (reason) payload.reason = reason;
      if (data && data.target) payload.target = data.target;
      STATE.wsClient.send(JSON.stringify(payload));
    } catch (e) {}
  }

  // 事务日志持久化到 localStorage：页面刷新后仍能识别已提交的 requestId，
  // 或核对"已受理但回执中断"的 in_flight 记录，避免重复写入用户消息。
  const REPLY_TX_STORAGE_KEY = 'ST_THIEF_REPLY_TX_V1';
  // 长期幂等标记：完整事务日志只保留最近 100 条，被淘汰的已提交事务在这里
  // 留下紧凑标记（不含草稿原文，只保留内容指纹与身份字段），永久阻止重放写入。
  const REPLY_TX_MARKERS_KEY = 'ST_THIEF_REPLY_TX_MARKERS_V1';
  // 本页面正在执行中的事务（requestId → 执行上下文）。它只存在于内存，
  // 用于区分"本页正在写"与"页面重启后的未知事务"：前者重复到达只等待/回执，
  // 后者绝不能凭聊天记录里搜到相似文本就自动补提交。
  const replyExecutions = new Map();
  const REPLY_TX_STATUSES = ['in_flight', 'committed', 'unknown'];

  function replyTextFingerprint(text) {
    const s = String(text);
    let h1 = 0xdeadbeef ^ s.length;
    let h2 = 0x41c6ce57 ^ s.length;
    for (let i = 0; i < s.length; i++) {
      const ch = s.charCodeAt(i);
      h1 = Math.imul(h1 ^ ch, 2654435761);
      h2 = Math.imul(h2 ^ ch, 1597334677);
    }
    h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
    h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
    return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36) + ':' + s.length;
  }

  function normalizeReplyMarker(rec) {
    if (!rec || typeof rec !== 'object' || rec.status !== 'committed') return null;
    const h = typeof rec.h === 'string' && rec.h ? rec.h
      : (typeof rec.textHash === 'string' && rec.textHash ? rec.textHash
        : (typeof rec.text === 'string' ? replyTextFingerprint(rec.text) : ''));
    if (!h) return null;
    return {
      status: 'committed',
      chatId: typeof rec.chatId === 'string' ? rec.chatId : '',
      text: '',
      target: typeof rec.target === 'string' ? rec.target : '',
      textHash: h,
      baseline: Number.isInteger(rec.baseline) ? rec.baseline : -1,
      updatedAt: Number.isFinite(rec.updatedAt) ? rec.updatedAt : 0,
      durable: true,
      marker: true
    };
  }

  function serializeReplyMarker(rec) {
    const h = typeof rec.h === 'string' && rec.h ? rec.h
      : (typeof rec.textHash === 'string' && rec.textHash ? rec.textHash : replyTextFingerprint(rec.text || ''));
    return {
      status: 'committed',
      chatId: typeof rec.chatId === 'string' ? rec.chatId : '',
      target: typeof rec.target === 'string' ? rec.target : '',
      h,
      updatedAt: Number.isFinite(rec.updatedAt) ? rec.updatedAt : 0
    };
  }

  function readStoredReplyMarkers() {
    const markers = {};
    try {
      if (typeof localStorage === 'undefined') return markers;
      const raw = localStorage.getItem(REPLY_TX_MARKERS_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      if (!parsed || typeof parsed !== 'object') return markers;
      Object.keys(parsed).forEach(k => {
        const rec = normalizeReplyMarker(parsed[k]);
        if (rec) markers[k] = rec;
      });
    } catch (e) {}
    return markers;
  }

  function normalizeReplyTransaction(rec) {
    if (!rec || typeof rec !== 'object') return null;
    if (rec.marker === true || (typeof rec.textHash === 'string' && rec.textHash)) {
      return normalizeReplyMarker(rec);
    }
    if (!REPLY_TX_STATUSES.includes(rec.status)) return null;
    return {
      status: rec.status,
      chatId: typeof rec.chatId === 'string' ? rec.chatId : '',
      text: typeof rec.text === 'string' ? rec.text : '',
      target: typeof rec.target === 'string' ? rec.target : '',
      baseline: Number.isInteger(rec.baseline) ? rec.baseline : -1,
      updatedAt: Number.isFinite(rec.updatedAt) ? rec.updatedAt : 0,
      durable: rec.durable === true
    };
  }

  function replyTxRecordKey(requestId) {
    return REPLY_TX_STORAGE_KEY + ':' + requestId;
  }

  function serializeReplyTransaction(rec) {
    const out = {
      status: rec.status, chatId: rec.chatId, text: rec.text, target: rec.target,
      baseline: rec.baseline, updatedAt: rec.updatedAt
    };
    if (rec.status === 'committed') out.durable = true;
    return out;
  }

  // 读取事务日志的完整并集：兼容旧版单键索引（ST_THIEF_REPLY_TX_V1），
  // 也兼容每事务独立键（ST_THIEF_REPLY_TX_V1:<requestId>）。多标签页并发写入时
  // 各自只改自己的键，不会把另一页刚写入的事务覆盖掉。
  function readStoredFullReplyTransactions() {
    const stored = {};
    try {
      if (typeof localStorage === 'undefined') return stored;
      try {
        const raw = localStorage.getItem(REPLY_TX_STORAGE_KEY);
        const parsed = raw ? JSON.parse(raw) : null;
        if (parsed && typeof parsed === 'object') {
          Object.keys(parsed).forEach(k => {
            const rec = normalizeReplyTransaction(parsed[k]);
            if (!rec) return;
            if (rec.status === 'committed') rec.durable = true;
            stored[k] = rec;
          });
        }
      } catch (e) {}
      try {
        const prefix = REPLY_TX_STORAGE_KEY + ':';
        if (typeof localStorage.key === 'function' && typeof localStorage.length === 'number') {
          const keys = [];
          for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i);
            if (typeof k === 'string' && k.startsWith(prefix)) keys.push(k);
          }
          keys.forEach(k => {
            const rid = k.slice(prefix.length);
            if (!rid) return;
            try {
              const rec = normalizeReplyTransaction(JSON.parse(localStorage.getItem(k)));
              if (!rec) return;
              if (rec.status === 'committed') rec.durable = true;
              const merged = mergeReplyTransaction(stored[rid], rec);
              const out = Object.assign({}, merged);
              if (out.status === 'committed') {
                out.durable = (stored[rid] && stored[rid].status === 'committed' && stored[rid].durable === true)
                  || (rec.status === 'committed' && rec.durable === true);
              } else {
                delete out.durable;
              }
              stored[rid] = out;
            } catch (e) {}
          });
        }
      } catch (e) {}
    } catch (e) {}
    return stored;
  }

  function readStoredReplyTransactions() {
    const stored = readStoredFullReplyTransactions();
    const markers = readStoredReplyMarkers();
    Object.keys(markers).forEach(k => {
      const cur = stored[k];
      if (!cur || cur.status !== 'committed') stored[k] = markers[k];
    });
    return stored;
  }

  function hydrateReplyTransactions() {
    const txs = STATE.replyTransactions || (STATE.replyTransactions = {});
    try {
      if (typeof localStorage === 'undefined') return txs;
      const stored = readStoredReplyTransactions();
      Object.keys(stored).forEach(k => {
        const rec = stored[k];
        const current = normalizeReplyTransaction(txs[k]);
        if (!current) { txs[k] = rec; return; }
        const merged = mergeReplyTransaction(current, rec);
        const out = Object.assign({}, merged);
        if (out.status === 'committed') {
          out.durable = (current.status === 'committed' && current.durable === true)
            || (rec.status === 'committed' && rec.durable === true);
        } else {
          delete out.durable;
        }
        txs[k] = out;
      });
    } catch (e) {}
    return txs;
  }

  // 合并两页共享同一 localStorage 日志时，committed 优先于 in_flight/unknown；
  // 同状态取较新记录，避免多标签先后写入互相覆盖。
  function mergeReplyTransaction(older, newer) {
    if (!older) return newer;
    if (!newer) return older;
    if (older.status === 'committed' && newer.status !== 'committed') return older;
    if (newer.status === 'committed' && older.status !== 'committed') return newer;
    return (newer.updatedAt || 0) >= (older.updatedAt || 0) ? newer : older;
  }

  // 返回 true 才表示事务状态已持久化。失败时不改动内存日志、不淘汰记录，
  // 由调用方安全拒绝或停在未知状态，绝不能当作已落盘继续写入用户消息。
  function saveReplyTransactions() {
    try {
      if (typeof localStorage === 'undefined') return false;
      const txs = STATE.replyTransactions || (STATE.replyTransactions = {});
      const stored = readStoredFullReplyTransactions();
      const markers = readStoredReplyMarkers();
      const records = {};
      Object.keys(stored).forEach(k => { records[k] = stored[k]; });
      Object.keys(txs).forEach(k => {
        if (txs[k] && txs[k].marker === true) return;
        const rec = normalizeReplyTransaction(txs[k]);
        if (!rec) return;
        const merged = mergeReplyTransaction(records[k], rec);
        const out = Object.assign({}, merged);
        if (out.status !== 'committed') delete out.durable;
        else if (merged.status === 'committed') {
          out.durable = (records[k] && records[k].status === 'committed' && records[k].durable === true)
            || (rec.status === 'committed' && rec.durable === true);
        }
        records[k] = out;
      });
      const evicted = [];
      let keys = Object.keys(records);
      if (keys.length > 100) {
        // 只淘汰最旧的已提交记录；未确认事务（in_flight/unknown）无限期保留。
        const committedKeys = keys
          .filter(k => records[k].status === 'committed')
          .sort((a, b) => (records[a].updatedAt || 0) - (records[b].updatedAt || 0));
        const overflow = keys.length - 100;
        committedKeys.slice(0, overflow).forEach(k => {
          evicted.push(k);
          const marker = serializeReplyMarker(records[k]);
          const oldMarker = markers[k];
          if (!oldMarker || (marker.updatedAt || 0) >= (oldMarker.updatedAt || 0)) markers[k] = marker;
          delete records[k];
        });
      }
      keys = Object.keys(records);
      const serialized = {};
      Object.keys(records).forEach(k => { serialized[k] = serializeReplyTransaction(records[k]); });
      const markerSerialized = {};
      Object.keys(markers).forEach(k => { markerSerialized[k] = serializeReplyMarker(markers[k]); });
      // 先快照将被改动的键，任何一步失败都回滚，避免留下半写的事务日志。
      const touched = new Set([REPLY_TX_STORAGE_KEY, REPLY_TX_MARKERS_KEY]);
      keys.forEach(k => touched.add(replyTxRecordKey(k)));
      evicted.forEach(k => touched.add(replyTxRecordKey(k)));
      const backup = [];
      touched.forEach(k => {
        let value = null;
        try { value = localStorage.getItem(k); } catch (e) {}
        backup.push([k, value]);
      });
      try {
        keys.forEach(k => {
          localStorage.setItem(replyTxRecordKey(k), JSON.stringify(serialized[k]));
        });
        evicted.forEach(k => {
          localStorage.removeItem(replyTxRecordKey(k));
        });
        localStorage.setItem(REPLY_TX_MARKERS_KEY, JSON.stringify(markerSerialized));
        localStorage.setItem(REPLY_TX_STORAGE_KEY, JSON.stringify(serialized));
      } catch (err) {
        // best-effort 回滚：恢复旧值/删除新建键，保持调用方看到“未持久化成功”。
        backup.forEach(([k, value]) => {
          try {
            if (value === null) localStorage.removeItem(k);
            else localStorage.setItem(k, value);
          } catch (e) {}
        });
        return false;
      }
      // 写入成功后再同步内存：被淘汰记录的键与已落盘记录保持一致。
      Object.keys(txs).forEach(k => {
        if (txs[k] && txs[k].marker === true) {
          if (markerSerialized[k]) txs[k] = normalizeReplyMarker(markerSerialized[k]);
          else delete txs[k];
          return;
        }
        const rec = normalizeReplyTransaction(txs[k]);
        if (!rec) { delete txs[k]; return; }
        const merged = serialized[k] || markerSerialized[k];
        if (!merged) { delete txs[k]; return; }
        if (!serialized[k] && markerSerialized[k]) {
          txs[k] = normalizeReplyMarker(markerSerialized[k]);
          return;
        }
        rec.status = merged.status;
        rec.chatId = merged.chatId;
        rec.text = merged.text;
        rec.target = merged.target;
        rec.baseline = merged.baseline;
        rec.updatedAt = merged.updatedAt;
        if (rec.status === 'committed') rec.durable = true;
        else delete rec.durable;
        txs[k] = rec;
      });
      return true;
    } catch (e) {
      return false;
    }
  }

  function replyTxIdentityError(rec, data, text, chatId) {
    if (!rec) return '';
    if (rec.marker === true) {
      const expected = rec.textHash || rec.h || '';
      if (!expected || expected !== replyTextFingerprint(text)) return 'target_mismatch';
    } else if (rec.text !== text) return 'target_mismatch';
    // v4.10.16 落盘的历史记录没有 target 字段：只对带 target 的记录做强校验；
    // 历史记录也仅用于重发 committed 回执或返回 unknown，绝不会据此再次写入。
    if (rec.target && rec.target !== (data.target || '')) return 'target_mismatch';
    const incomingChat = typeof chatId === 'string' ? chatId : '';
    const storedChat = typeof rec.chatId === 'string' ? rec.chatId : '';
    if (storedChat !== incomingChat) return 'chat_changed';
    return '';
  }

  async function handleReplyRequest(data) {
    const requestId = data && typeof data.requestId === 'string' ? data.requestId : '';
    // 只有协商到同一协议版本的桌面端才走回复事务；旧桌面/旧脚本一律不在这里写入
    if (STATE.wsBridgeProtocol !== BRIDGE_PROTOCOL_VERSION) return;
    if (STATE.wsBridgeActive !== true || !STATE.clientId || !data?.target || data.target !== STATE.clientId) {
      sendReplyReceipt(data, 'rejected', 'target_mismatch');
      return;
    }
    const text = typeof data?.text === 'string' ? data.text.trim() : '';
    if (!text) {
      sendReplyReceipt(data, 'rejected', 'empty');
      return;
    }
    if (!requestId) {
      sendReplyReceipt(data, 'rejected', 'target_mismatch');
      return;
    }
    // 聊天身份：优先取消息里的 chatId；旧调用未带时按本页当前聊天归一化后再做严格比对。
    const rawChatId = typeof data?.chatId === 'string' && data.chatId ? data.chatId : '';
    const chatId = rawChatId || getActiveChatId();

    // 1) 同一页面正在执行的请求：只等待/回执，绝不因 isGenerating=false 而再次写入。
    const active = replyExecutions.get(requestId);
    if (active) {
      const activeError = active.text !== text ? 'target_mismatch'
        : (active.target !== data.target ? 'target_mismatch'
          : (active.chatId !== chatId ? 'chat_changed' : ''));
      if (activeError) {
        sendReplyReceipt(data, 'rejected', activeError);
        return;
      }
      if (active.settled) {
        if (active.outcome === 'committed') sendReplyReceipt(data, 'committed');
        else if (active.outcome === 'rejected') sendReplyReceipt(data, 'rejected', active.reason || 'write_failed');
        else sendReplyReceipt(data, 'unknown', active.reason || 'persist_failed');
        return;
      }
      sendReplyReceipt(data, 'accepted');
      const outcome = await active.promise;
      if (outcome === 'committed') sendReplyReceipt(data, 'committed');
      else if (outcome === 'rejected') sendReplyReceipt(data, 'rejected', active.reason || 'write_failed');
      else sendReplyReceipt(data, 'unknown', active.reason || 'persist_failed');
      return;
    }

    // 2) 页面重启后恢复出的历史事务：只信持久化状态，绝不用相同文本推断“已完成”。
    const txs = hydrateReplyTransactions();
    const prev = normalizeReplyTransaction(txs[requestId]);
    if (prev) {
      const identityError = replyTxIdentityError(prev, data, text, chatId);
      if (identityError) {
        sendReplyReceipt(data, 'rejected', identityError);
        return;
      }
      if (prev.status === 'committed' && txs[requestId]?.durable !== false) {
        // 只有持久化记录明确标为 committed 时才重发回执。
        sendReplyReceipt(data, 'committed');
        return;
      }
      // in_flight / unknown：结果不确定，只告知未知，等待用户核对，不自动重放写入。
      sendReplyReceipt(data, 'unknown', 'unconfirmed');
      return;
    }

    // 3) 全新事务：先完成所有校验与原子日志落盘，再发 accepted 并写入。
    if (getActiveChatId() !== chatId) {
      sendReplyReceipt(data, 'rejected', 'chat_changed');
      return;
    }
    if (STATE.isGenerating) {
      sendReplyReceipt(data, 'rejected', 'busy');
      return;
    }
    // 本页已有慢写入尚未结束时，新的 requestId 也必须等待，不能并行写入第二条消息。
    for (const [rid, exec] of replyExecutions) {
      if (rid !== requestId && exec && !exec.settled) {
        sendReplyReceipt(data, 'rejected', 'busy');
        return;
      }
    }
    if (typeof createChatMessages !== 'function') {
      sendReplyReceipt(data, 'rejected', 'write_failed');
      return;
    }
    const txChatId = chatId;
    const baseline = typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
    txs[requestId] = {
      status: 'in_flight', chatId: txChatId, text, target: data.target,
      baseline: Number.isInteger(baseline) ? baseline : -1, updatedAt: Date.now()
    };
    if (!saveReplyTransactions()) {
      // 持久化失败：安全拒绝，绝不静默继续写用户消息。
      delete txs[requestId];
      sendReplyReceipt(data, 'rejected', 'persist_failed');
      return;
    }
    let resolveOutcome;
    const promise = new Promise(resolve => { resolveOutcome = resolve; });
    const execution = { text, chatId: txChatId, target: data.target, settled: false,
      outcome: 'unknown', reason: '', promise };
    replyExecutions.set(requestId, execution);
    while (replyExecutions.size > 100) {
      const oldest = replyExecutions.keys().next().value;
      if (oldest === requestId) break;
      const oldestExec = replyExecutions.get(oldest);
      if (oldestExec && !oldestExec.settled) {
        // 跳过仍在执行的慢写入，绝不淘汰未结算事务的执行上下文。
        let removed = false;
        for (const [rid, exec] of replyExecutions) {
          if (rid === requestId) continue;
          if (exec && exec.settled) {
            replyExecutions.delete(rid);
            removed = true;
            break;
          }
        }
        if (!removed) break;
      } else {
        replyExecutions.delete(oldest);
      }
    }
    // 先登记执行上下文再回执：任何并发/重入的相同 requestId 都只会等待同一个 Promise。
    sendReplyReceipt(data, 'accepted');

    let outcome = 'unknown';
    let reason = 'persist_failed';
    try {
      await createChatMessages([{ role: 'user', message: text }]);
      // 写入期间聊天已切换：不能确认结果属于哪个聊天，也不能在新聊天里触发续写。
      if (getActiveChatId() !== txChatId) {
        txs[requestId] = {
          status: 'unknown', chatId: txChatId, text, target: data.target,
          baseline: Number.isInteger(baseline) ? baseline : -1, updatedAt: Date.now()
        };
        saveReplyTransactions();
        outcome = 'unknown';
        reason = 'chat_changed';
        sendReplyReceipt(data, 'unknown', 'chat_changed');
      } else {
        // 消息已写入：尝试持久化为 committed。写日志失败则停在未知，不继续触发生成。
        txs[requestId] = {
          status: 'committed', chatId: txChatId, text, target: data.target,
          baseline: Number.isInteger(baseline) ? baseline : -1, updatedAt: Date.now(), durable: false
        };
        if (saveReplyTransactions() && txs[requestId]?.status === 'committed' && txs[requestId]?.durable === true) {
          outcome = 'committed';
          reason = '';
          sendReplyReceipt(data, 'committed');
        } else {
          outcome = 'unknown';
          reason = 'persist_failed';
          sendReplyReceipt(data, 'unknown', 'persist_failed');
        }
      }
    } catch (e) {
      console.warn('[ST-Thief-Book] 写入用户消息失败:', e);
      // 写入抛出后结果可能不确定：落盘为 unknown，并回执 unknown（不是可安全重试的 rejected），
      // 后续同 ID 只返回未确认，绝不自动再写一次。
      txs[requestId] = {
        status: 'unknown', chatId: txChatId, text, target: data.target,
        baseline: Number.isInteger(baseline) ? baseline : -1, updatedAt: Date.now()
      };
      saveReplyTransactions();
      outcome = 'unknown';
      reason = 'write_failed';
      sendReplyReceipt(data, 'unknown', 'write_failed');
    }
    execution.settled = true;
    execution.outcome = outcome;
    execution.reason = reason;
    resolveOutcome(outcome);
    if (outcome !== 'committed') return;
    STATE.followLatest = true;
    if (STATE.isGenerating) return;
    const attempt = beginGeneration('/trigger', true);
    try {
      attempt.before = lastGenerationMessage();
      if (typeof triggerSlash !== 'function') throw new Error('酒馆助手未提供生成接口');
      await triggerSlash('/trigger await=true');
      finishGeneration(attempt);
    } catch (e) {
      console.warn('[ST-Thief-Book] 生成请求失败:', e);
      finishGeneration(attempt, 'failed');
    }
  }

  function swipeMessage() {
    return runGeneration('/swipe');
  }

  function retryGeneration() {
    const retry = STATE.generationRetry;
    if (!retry || STATE.isGenerating) return;
    const last = lastGenerationMessage();
    if (getActiveChatId() !== retry.chatId || last.id !== retry.floor || last.text !== retry.text) {
      STATE.generationRetry = null;
      syncToDesktop();
      return;
    }
    return runGeneration(retry.command, retry.unsent);
  }

  function stopGeneration() {
    try {
      if (typeof SillyTavern !== 'undefined' && SillyTavern.stopGeneration) {
        SillyTavern.stopGeneration();
      } else if (typeof triggerSlash === 'function') {
        triggerSlash('/stop');
      }
      if (STATE.generation) finishGeneration(STATE.generation, 'stopped');
    } catch (e) {
      console.warn('[ST-Thief-Book] 中止生成失败:', e);
    }
  }


export {
  lastGenerationMessage,
  activeStreamingProcessor,
  beginGeneration,
  generationStreamFailed,
  finishGeneration,
  runGeneration,
  submitReply,
  sendReplyReceipt,
  handleReplyRequest,
  swipeMessage,
  retryGeneration,
  stopGeneration
};
