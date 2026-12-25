/**
 * 酒馆事件绑定与入口初始化。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { STATE } from './state.js';
import { loadSavedConfig } from './config.js';
import { filterThinkingAndTags, describeBlockEvents } from './engine/filter.js';
import { splitIntoSentences } from './engine/sentences.js';
import { getSafeTopDoc } from './host.js';
import { refreshLatestMessage, refreshFollowingMessage, jumpToMessageFloor,
         restoreDesktopPosition, changeMessageFloor, followLatestMessage, inspectFloor } from './tavern.js';
import { nextSentence, prevSentence, toggleBossKey, toggleCharNameMode, toggleWrapMode,
         toggleMinimalMode, toggleLayoutMode, toggleShowUserMessages, togglePrivacyMode, applyBossState } from './actions.js';
import { beginGeneration, finishGeneration, generationStreamFailed, swipeMessage, retryGeneration,
         stopGeneration, submitReply, runGeneration, handleReplyRequest } from './generation.js';
import { initDesktopBridge, stopDesktopBridge, toggleDesktopSync, syncToDesktop,
         setBridgeHandlers } from './bridge.js';
import { openSettingsModal } from './ui/settings.js';
import { describeFloor } from './diag.js';
import { setupHostGlobalShortcuts, ensureWandMenu, wandObserver, wandRetryTimer } from './shell.js';

  // ------------------------------------------------------------------------------------
  // 酒馆事件监听绑定
  // ------------------------------------------------------------------------------------
  function initTavernEvents() {
    // 入口已迁移到魔法棒（扩展）菜单；清空脚本按钮栏（含旧版本残留）
    if (typeof replaceScriptButtons === 'function') {
      try { replaceScriptButtons([]); } catch (e) {}
    }

    if (typeof tavern_events !== 'undefined' && typeof eventOn === 'function') {
      eventOn(tavern_events.MESSAGE_RECEIVED, refreshFollowingMessage);

      eventOn(tavern_events.MESSAGE_UPDATED, messageId => {
        if (messageId === undefined || messageId === STATE.currentMsgId) refreshLatestMessage(true);
      });

      eventOn(tavern_events.CHAT_CHANGED, () => {
        const chatId = getActiveChatId();
        if (chatId !== null && chatId === STATE.chatId) {
          // 重载同一会话时，酒馆可能先清空楼层再填回，等数据回来再同步。
          if (typeof getLastMessageId !== 'function' || getLastMessageId() >= 0) refreshFollowingMessage();
        } else {
          refreshLatestMessage(false, true);
        }
      });

      if (tavern_events.MESSAGE_DELETED) {
        eventOn(tavern_events.MESSAGE_DELETED, refreshFollowingMessage);
      }

      eventOn(tavern_events.GENERATION_STARTED, (type, _options, dryRun) => {
        if (dryRun || type === 'quiet' || type === 'impersonate') return;
        if (!STATE.generation) beginGeneration(type === 'regenerate' || type === 'swipe' || type === 'continue'
          ? '/regenerate' : '/trigger', false);
      });

      eventOn(tavern_events.GENERATION_ENDED, () => {
        const attempt = STATE.generation;
        if (!attempt) return;
        attempt.streamFailed ||= generationStreamFailed(attempt);
        if (!attempt.managed) setTimeout(() => finishGeneration(attempt), 0);
      });

      if (tavern_events.GENERATION_STOPPED) {
        eventOn(tavern_events.GENERATION_STOPPED, () => {
          if (STATE.generation) finishGeneration(STATE.generation, 'stopped');
        });
      }

      if (tavern_events.CHARACTER_MESSAGE_RENDERED) {
        eventOn(tavern_events.CHARACTER_MESSAGE_RENDERED, messageId => {
          if (STATE.followLatest || messageId === STATE.currentMsgId) refreshFollowingMessage();
        });
      }

      if (tavern_events.USER_MESSAGE_RENDERED) {
        eventOn(tavern_events.USER_MESSAGE_RENDERED, () => {
          if (STATE.followLatest) refreshFollowingMessage();
        });
      }

      if (tavern_events.MESSAGE_SWIPED) {
        eventOn(tavern_events.MESSAGE_SWIPED, messageId => {
          if (messageId === undefined || messageId === STATE.currentMsgId) refreshLatestMessage(true);
        });
      }

      if (tavern_events.STREAM_TOKEN_RECEIVED) {
        //  trailing-edge 节流：token 高频到达时最多每 150ms 全量刷新一次，GENERATION_ENDED 会兜底最终态
        eventOn(tavern_events.STREAM_TOKEN_RECEIVED, () => {
          if (STATE.streamRenderTimer || !STATE.isGenerating || !STATE.followLatest) return;
          STATE.streamRenderTimer = setTimeout(() => {
            STATE.streamRenderTimer = null;
            if (!STATE.isGenerating || !STATE.followLatest) return;
            try {
              const lastId = typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
              if (lastId >= 0) {
                const msgs = getChatMessages(lastId);
                if (msgs?.[0] && msgs[0].role !== 'user' && !msgs[0].is_user) {
                  const firstPage = STATE.currentMsgId !== lastId;
                  STATE.replyChoices = [];
                  STATE.currentMsgId = lastId;
                  STATE.characterName = msgs[0].name || (typeof SillyTavern !== 'undefined' ? SillyTavern.name2 : 'AI');
                  const raw = msgs[0].message || '';
                  const clean = filterThinkingAndTags(raw, lastId);
                  STATE.sentences = clean ? splitIntoSentences(clean) : ['(AI 正在思考中，思考完成后将自动切入小说正文...)'];
                  STATE.currentSentenceIndex = firstPage ? 0
                    : Math.min(STATE.currentSentenceIndex, STATE.sentences.length - 1);
                  syncToDesktop(firstPage ? 'first' : undefined);
                }
              }
            } catch (e) {}
          }, 150);
        });
      }
    }
  }

  // ------------------------------------------------------------------------------------
  // 入口初始化
  // ------------------------------------------------------------------------------------
  function init() {
    console.log('[ST-Thief-Book] 插件正在初始化...');
    setBridgeHandlers({
      next: nextSentence,
      prev: prevSentence,
      boss: toggleBossKey,
      swipe: swipeMessage,
      retry: retryGeneration,
      stop: stopGeneration,
      reply: (text, data) => handleReplyRequest(data && typeof data === 'object' ? data : { text }),
      bossState: applyBossState,
      refreshLatest: () => refreshLatestMessage(true),
      openSettings: openSettingsModal,
      jumpFloor: jumpToMessageFloor,
      resume: restoreDesktopPosition,
      followLatest: followLatestMessage,
      changeFloor: changeMessageFloor,
      toggleUserMessages: toggleShowUserMessages,
      toggleCharMode: toggleCharNameMode,
      toggleWrapMode: toggleWrapMode,
      toggleMinimal: toggleMinimalMode,
      toggleLayout: toggleLayoutMode
    });
    loadSavedConfig();
    initTavernEvents();
    setupHostGlobalShortcuts();
    ensureWandMenu();
    initDesktopBridge();
    refreshLatestMessage(false);
    console.log('[ST-Thief-Book] 初始化完成！入口在魔法棒（扩展）菜单，阅读请使用桌面摸鱼条 (start_desktop.bat)。');
  }

  // 脚本被禁用/重载时（Tavern Helper 销毁本 iframe）清理宿主侧残留，避免泄漏的监听器
  window.addEventListener('unload', () => {
    stopDesktopBridge();
    if (wandRetryTimer) clearTimeout(wandRetryTimer);
    if (wandObserver) {
      wandObserver.disconnect();
      wandObserver = null;
    }
    try {
      const topDoc = getSafeTopDoc();
      if (topDoc) {
        topDoc.getElementById('st_thief_wand_container')?.remove();
        if (topDoc._tbHostKeydownHandler) {
          topDoc.removeEventListener('keydown', topDoc._tbHostKeydownHandler);
          topDoc._tbHostKeydownHandler = null;
        }
      }
    } catch (e) {}
  });

  setTimeout(init, 500);

  window.STThiefBook = {
    boss: toggleBossKey,
    next: nextSentence,
    prev: prevSentence,
    reply: submitReply,
    swipe: swipeMessage,
    stop: stopGeneration,
    toggleLayout: toggleLayoutMode,
    toggleFilter: toggleFilterMode,
    jumpFloor: jumpToMessageFloor,
    followLatest: followLatestMessage,
    inspectFloor,
    diagnose: describeFloor,
    blockEvents: describeBlockEvents,
    toggleUserMessages: toggleShowUserMessages,
    toggleCharMode: toggleCharNameMode,
    toggleWrap: toggleWrapMode,
    toggleMinimal: toggleMinimalMode,
    togglePrivacy: togglePrivacyMode,
    openSettings: openSettingsModal,
    toggleDesktopSync: toggleDesktopSync,
    connectDesktop: () => toggleDesktopSync(true),
    disconnectDesktop: () => toggleDesktopSync(false),
    addWhitelistTag: tag => {
      if (tag && !CONFIG.tagWhitelist.includes(tag)) {
        CONFIG.tagWhitelist.push(tag);
        saveCurrentConfig();
        refreshLatestMessage(false);
      }
    },
    addBlacklistTag: tag => {
      if (tag && !CONFIG.tagBlacklist.includes(tag)) {
        CONFIG.tagBlacklist.push(tag);
        saveCurrentConfig();
        refreshLatestMessage(false);
      }
    }
  };

  // 酒馆助手把脚本跑在 iframe 里，顶层控制台默认拿不到 STThiefBook。
  // 顺手挂一份到顶层：F12 → Console 直接敲 STThiefBook.diagnose() 就能用。
  try {
    if (window.top && window.top !== window) window.top.STThiefBook = window.STThiefBook;
  } catch (e) {}
