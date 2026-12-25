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

  function hydrateReplyTransactions() {
    const txs = STATE.replyTransactions || (STATE.replyTransactions = {});
    try {
      if (typeof localStorage === 'undefined') return txs;
      const raw = localStorage.getItem(REPLY_TX_STORAGE_KEY);
      if (!raw) return txs;
      const saved = JSON.parse(raw);
      if (!saved || typeof saved !== 'object') return txs;
      Object.keys(saved).forEach(k => {
        const rec = saved[k];
        if (txs[k] || !rec || typeof rec !== 'object') return;
        if (rec.status !== 'in_flight' && rec.status !== 'committed') return;
        txs[k] = {
          status: rec.status,
          chatId: typeof rec.chatId === 'string' ? rec.chatId : '',
          text: typeof rec.text === 'string' ? rec.text : '',
          baseline: Number.isInteger(rec.baseline) ? rec.baseline : -1,
          updatedAt: Number.isFinite(rec.updatedAt) ? rec.updatedAt : 0
        };
      });
    } catch (e) {}
    return txs;
  }

  function saveReplyTransactions() {
    try {
      if (typeof localStorage === 'undefined') return;
      const txs = STATE.replyTransactions || {};
      const records = {};
      Object.keys(txs).forEach(k => {
        const rec = txs[k];
        if (rec && typeof rec === 'object' && (rec.status === 'in_flight' || rec.status === 'committed')) records[k] = rec;
      });
      const keys = Object.keys(records);
      if (keys.length > 100) {
        keys.sort((a, b) => (records[a].updatedAt || 0) - (records[b].updatedAt || 0));
        keys.slice(0, keys.length - 100).forEach(k => { delete records[k]; delete txs[k]; });
      }
      localStorage.setItem(REPLY_TX_STORAGE_KEY, JSON.stringify(records));
    } catch (e) {}
  }

  function messagePlainTexts(msg) {
    if (!msg) return [];
    const raw = [msg.message, msg.mes].concat(Array.isArray(msg.swipes) ? msg.swipes : []);
    return raw.filter(t => typeof t === 'string').map(t => t.trim());
  }

  function findCommittedUserMessage(record) {
    try {
      if (typeof getLastMessageId !== 'function' || typeof getChatMessages !== 'function') return false;
      const last = getLastMessageId();
      const start = Math.max(0, Number.isInteger(record.baseline) ? record.baseline + 1 : 0);
      for (let i = start; i <= last; i++) {
        const msg = getChatMessages(i)?.[0];
        if (!msg) continue;
        const isUser = Boolean(msg.is_user) || msg.role === 'user';
        if (!isUser) continue;
        if (messagePlainTexts(msg).includes(record.text)) return true;
      }
    } catch (e) {}
    return false;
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
    const txs = hydrateReplyTransactions();
    if (requestId) {
      const prev = txs[requestId];
      const prevStatus = prev && typeof prev === 'object' ? prev.status : prev;
      if (prevStatus === 'committed') {
        // 回执丢过一次也没关系：只重发 committed，绝不重复创建用户消息
        sendReplyReceipt(data, 'committed');
        return;
      }
      if (prevStatus === 'in_flight') {
        if (prev && typeof prev === 'object' && prev.text && prev.text !== text) {
          sendReplyReceipt(data, 'rejected', 'target_mismatch');
          return;
        }
        if (prev && typeof prev === 'object' && prev.chatId && data?.chatId && prev.chatId !== data.chatId) {
          sendReplyReceipt(data, 'rejected', 'chat_changed');
          return;
        }
        if (prev && typeof prev === 'object' && findCommittedUserMessage(prev)) {
          // 上次已真正写入（回执中断/页面刷新）：补记 committed 并补发回执，不重复写入
          prev.status = 'committed';
          prev.updatedAt = Date.now();
          saveReplyTransactions();
          sendReplyReceipt(data, 'committed');
          return;
        }
        // 上次只做到 accepted、聊天记录里找不到该消息；继续复核前先确认当前不忙
        if (STATE.isGenerating) {
          sendReplyReceipt(data, 'rejected', 'busy');
          return;
        }
      }
    }
    if (typeof data?.chatId === 'string' && data.chatId && getActiveChatId() !== data.chatId) {
      sendReplyReceipt(data, 'rejected', 'chat_changed');
      return;
    }
    if (STATE.isGenerating) {
      sendReplyReceipt(data, 'rejected', 'busy');
      return;
    }
    if (typeof createChatMessages !== 'function') {
      sendReplyReceipt(data, 'rejected', 'write_failed');
      return;
    }
    const baseline = typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
    if (requestId) {
      txs[requestId] = {
        status: 'in_flight', chatId: typeof data.chatId === 'string' ? data.chatId : getActiveChatId(),
        text, baseline: Number.isInteger(baseline) ? baseline : -1, updatedAt: Date.now()
      };
      saveReplyTransactions();
      sendReplyReceipt(data, 'accepted');
    }
    try {
      await createChatMessages([{ role: 'user', message: text }]);
    } catch (e) {
      console.warn('[ST-Thief-Book] 写入用户消息失败:', e);
      if (requestId) {
        delete txs[requestId];
        saveReplyTransactions();
        sendReplyReceipt(data, 'rejected', 'write_failed');
      }
      return;
    }
    if (requestId) {
      txs[requestId] = {
        status: 'committed', chatId: typeof data.chatId === 'string' ? data.chatId : getActiveChatId(),
        text, baseline: Number.isInteger(baseline) ? baseline : -1, updatedAt: Date.now()
      };
      saveReplyTransactions();
      sendReplyReceipt(data, 'committed');
    }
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
