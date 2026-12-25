/**
 * 回复发送、Swipe/重试、中止与生成状态判定。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { STATE } from './state.js';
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
  swipeMessage,
  retryGeneration,
  stopGeneration
};
