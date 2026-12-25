/**
 * 翻句、布局/过滤开关与老板键切换。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, STATE } from './state.js';
import { saveCurrentConfig } from './config.js';
import { flashStatusHint } from './host.js';
import { refreshLatestMessage, changeMessageFloor } from './tavern.js';
import { syncToDesktop, sendBridgeMessage } from './bridge.js';

  function toggleCharNameMode() {
    if (CONFIG.charNameMode === 'compact') {
      CONFIG.charNameMode = 'hidden';
      flashStatusHint('角色名已完全隐藏 (享受最大正文空间)');
    } else if (CONFIG.charNameMode === 'hidden') {
      CONFIG.charNameMode = 'full';
      flashStatusHint(`角色名完整显示: [${STATE.characterName}]`);
    } else {
      CONFIG.charNameMode = 'compact';
      flashStatusHint('角色名已切为精简胶囊 (68px)');
    }
    saveCurrentConfig();
    syncToDesktop();
  }

  function toggleWrapMode() {
    CONFIG.wrapMode = CONFIG.wrapMode === 'wrap' ? 'single' : 'wrap';
    saveCurrentConfig();
    flashStatusHint(`换行模式: ${CONFIG.wrapMode === 'wrap' ? '↩️ 自动折行全显' : '↔️ 单行切片'}`);
    syncToDesktop();
  }

  function toggleMinimalMode(forcedState) {
    CONFIG.minimalMode = typeof forcedState === 'boolean' ? forcedState : !CONFIG.minimalMode;
    saveCurrentConfig();
    flashStatusHint(`极简模式: ${CONFIG.minimalMode ? '✨ 已开启 (纯文字+背景)' : '📋 已关闭 (标准状态栏)'}`);
    syncToDesktop();
  }

  function togglePrivacyMode(forcedState) {
    CONFIG.privacyMode = typeof forcedState === 'boolean' ? forcedState : !CONFIG.privacyMode;
    saveCurrentConfig();
    flashStatusHint(`隐私模式: ${CONFIG.privacyMode ? '👻 已开启 (移开隐藏 / 悬浮显示)' : '👁️ 已关闭 (常驻显示)'}`);
    syncToDesktop();
  }

  function toggleShowUserMessages() {
    CONFIG.showUserMessages = !CONFIG.showUserMessages;
    saveCurrentConfig();
    flashStatusHint(CONFIG.showUserMessages ? '已开启显示用户消息' : '已隐藏用户消息 (仅阅读AI与小说)');
    refreshLatestMessage(true);
  }

  function nextSentence() {
    if (STATE.isBossKey) {
      return;
    }
    STATE.pendingResume = null;

    if (STATE.currentSentenceIndex < STATE.sentences.length - 1) {
      STATE.currentSentenceIndex++;
      syncToDesktop();
    } else {
      const lastId = typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
      if (STATE.currentMsgId < lastId) {
        changeMessageFloor(1);
      } else {
        flashStatusHint('已读完最新句，可直接在下方输入框回复');
      }
    }
  }

  function prevSentence() {
    if (STATE.isBossKey) {
      return;
    }
    STATE.pendingResume = null;

    if (STATE.currentSentenceIndex > 0) {
      STATE.currentSentenceIndex--;
      syncToDesktop();
    } else if (STATE.currentMsgId > 0) {
      changeMessageFloor(-1);
    }
  }

  // 桌面端是伪装状态的权威：收到广播/确认时只更新本地显示，不再反推 toggle。
  function applyBossState(state) {
    const next = typeof state === 'boolean' ? state : !!state;
    if (STATE.isBossKey === next) return;
    STATE.isBossKey = next;
    syncToDesktop();
  }

  function toggleBossKey(forcedState) {
    const desired = typeof forcedState === 'boolean' ? forcedState : !STATE.isBossKey;
    if (CONFIG.enableDesktopSync && STATE.wsAuthenticated && STATE.wsBridgeActive !== false) {
      const requestId = 'boss-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
      if (sendBridgeMessage({ action: 'set_boss', state: desired, requestId })) {
        applyBossState(desired);
        return;
      }
    }
    applyBossState(desired);
  }

  function toggleLayoutMode() {
    CONFIG.layoutMode = CONFIG.layoutMode === 'double' ? 'single' : 'double';
    saveCurrentConfig();
    syncToDesktop();
  }

  function toggleFilterMode() {
    CONFIG.filterMode = CONFIG.filterMode === 'pure' ? 'regex' : 'pure';
    saveCurrentConfig();
    flashStatusHint(`模式: ${CONFIG.filterMode === 'pure' ? '🧹 纯净小说(去HTML美化)' : '🎨 酒馆正则清洗'}`);
    refreshLatestMessage(true);
  }


export {
  toggleCharNameMode,
  toggleWrapMode,
  toggleMinimalMode,
  togglePrivacyMode,
  toggleShowUserMessages,
  nextSentence,
  prevSentence,
  toggleBossKey,
  applyBossState,
  toggleLayoutMode,
  toggleFilterMode
};
