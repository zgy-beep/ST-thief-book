/**
 * 本地桌面端 WebSocket 客户端与同步协议。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, CONFIG_ENUMS, STATE, BRIDGE_PROTOCOL_VERSION } from './state.js';
import { saveCurrentConfig, isBarWidth } from './config.js';
import { flashStatusHint } from './host.js';
import { sanitizeTagList } from './engine/filter.js';

// 桌面端指令的业务回调由 main.js 注入：bridge 只负责连接与协议，不反向依赖上层模块。
let handlers = {};

function setBridgeHandlers(next) {
  handlers = next || {};
}

  // ------------------------------------------------------------------------------------
  // 本地桌面端 WebSocket 同步机制
  // ------------------------------------------------------------------------------------
  function stopDesktopBridge() {
    if (STATE.wsReconnectTimer) {
      clearTimeout(STATE.wsReconnectTimer);
      STATE.wsReconnectTimer = null;
    }
    if (STATE.wsClient) {
      try {
        STATE.wsClient.onopen = null;
        STATE.wsClient.onmessage = null;
        STATE.wsClient.onclose = null;
        STATE.wsClient.onerror = null;
        STATE.wsClient.close();
      } catch (e) {}
      STATE.wsClient = null;
    }
    STATE.wsConnecting = false;
    STATE.wsAuthenticated = false;
    STATE.wsBridgeActive = true;
    STATE.wsBridgeProtocol = 0;
  }

  function toggleDesktopSync(forcedState) {
    const target = typeof forcedState === 'boolean' ? forcedState : !CONFIG.enableDesktopSync;
    CONFIG.enableDesktopSync = target;
    saveCurrentConfig();

    if (CONFIG.enableDesktopSync) {
      flashStatusHint('🖥️ 已开启桌面同步，正在连接 127.0.0.1:18899...');
      initDesktopBridge(true);
    } else {
      stopDesktopBridge();
      flashStatusHint('⚪ 已关闭桌面同步 (桌面摸鱼条将停止接收消息)');
    }
  }

  function initDesktopBridge(isManual = false) {
    // 关键守卫：用户显式关闭桌面同步后，绝不发起任何 WebSocket 连接与重连
    if (!CONFIG.enableDesktopSync) {
      stopDesktopBridge();
      return;
    }

    if (STATE.wsClient && (STATE.wsClient.readyState === WebSocket.OPEN || STATE.wsClient.readyState === WebSocket.CONNECTING)) {
      if (isManual) flashStatusHint('🟢 桌面端已在连接中');
      return;
    }

    if (STATE.wsReconnectTimer) {
      clearTimeout(STATE.wsReconnectTimer);
      STATE.wsReconnectTimer = null;
    }

    STATE.wsConnecting = true;

    try {
      const wsUrl = `ws://127.0.0.1:${CONFIG.wsPort}`;
      const ws = new WebSocket(wsUrl);
      STATE.wsClient = ws;

      ws.onopen = () => {
        STATE.wsConnecting = false;
        STATE.wsAuthenticated = false;
        console.log('[ST-Thief-Book] 已连接桌面端，发送 hello 认证...');
        try {
          ws.send(JSON.stringify({
            action: 'hello', token: CONFIG.bridgeToken, role: 'browser',
            clientId: ensureClientId(), chatId: STATE.chatId || undefined,
            protocol: BRIDGE_PROTOCOL_VERSION
          }));
        } catch (e) {}
      };

      ws.onmessage = e => {
        try {
          const data = JSON.parse(e.data);
          if (data.action === 'hello_ok') {
            if (typeof data.clientId === 'string' && data.clientId) STATE.clientId = data.clientId;
            STATE.wsAuthenticated = true;
            // 只有桌面端声明同一协议版本才启用事务/控制；旧桌面仅保留阅读同步
            STATE.wsBridgeProtocol = data.protocol === BRIDGE_PROTOCOL_VERSION ? BRIDGE_PROTOCOL_VERSION : 0;
            STATE.wsBridgeActive = data.active !== false;
            if (!STATE.wsBridgeActive) {
              console.log('[ST-Thief-Book] 桌面端已有活动标签页，本页作为观察者连接');
              flashStatusHint('👀 已有其他页面连接桌面端，本页仅观察，不干扰当前阅读');
              return;
            }
            if (STATE.wsBridgeProtocol !== BRIDGE_PROTOCOL_VERSION) {
              console.log('[ST-Thief-Book] 桌面端协议较旧，仅同步阅读');
              flashStatusHint('ℹ️ 桌面端版本较旧：仅同步阅读，发送回复请升级桌面端');
              syncToDesktop();
              return;
            }
            console.log('[ST-Thief-Book] 桌面端桥接认证成功');
            flashStatusHint('🟢 桌面端认证成功，同步已开启');
            syncToDesktop();
            return;
          }
          if (data.action === 'hello_fail') {
            STATE.wsAuthenticated = false;
            flashStatusHint('⚠️ 桥接密钥错误：桌面端右键 → 复制桥接密钥，填入脚本设置');
            return;
          }
          if (!STATE.wsAuthenticated) return;
          if (data.action === 'client_role') {
            if (data.target && STATE.clientId && data.target !== STATE.clientId) return;
            STATE.wsBridgeActive = data.active === true && STATE.wsBridgeProtocol === BRIDGE_PROTOCOL_VERSION;
            if (STATE.wsBridgeActive) {
              flashStatusHint('🟢 已切换到本页作为活动标签页');
              syncToDesktop();
            } else {
              flashStatusHint('👀 本页已转为观察者，不再向桌面端发送快照');
            }
            return;
          }
          // 混版保护：旧协议桌面端只能同步阅读；新网页绝不执行发送/生成等写操作。
          const legacyWriteActions = ['swipe', 'retry_generation', 'stop', 'reply'];
          if (STATE.wsBridgeProtocol !== BRIDGE_PROTOCOL_VERSION && legacyWriteActions.includes(data.action)) {
            flashStatusHint('ℹ️ 桌面端协议较旧：仅同步阅读，发送/生成操作已停用，请同时升级双端');
            return;
          }
          if (data.action === 'next') handlers.next?.();
          else if (data.action === 'prev') handlers.prev?.();
          else if (data.action === 'boss') {
            if (typeof data.state === 'boolean') handlers.bossState?.(data.state);
            else handlers.boss?.();
          }
          else if (data.action === 'boss_state') {
            if (typeof data.state === 'boolean') handlers.bossState?.(data.state);
          }
          else if (data.action === 'swipe') handlers.swipe?.();
          else if (data.action === 'retry_generation') handlers.retry?.();
          else if (data.action === 'stop') handlers.stop?.();
          else if (data.action === 'reply') handlers.reply?.(data.text, data);
          else if (data.action === 'open_settings') handlers.openSettings?.();
          else if (data.action === 'jump_floor') handlers.jumpFloor?.(data.floor);
          else if (data.action === 'resume') handlers.resume?.(data);
          else if (data.action === 'follow_latest') handlers.followLatest?.();
          else if (data.action === 'change_floor') handlers.changeFloor?.(data.delta, data.fromFloor, data.floorRequest, data.quiet);
          else if (data.action === 'toggle_user_messages') handlers.toggleUserMessages?.();
          else if (data.action === 'toggle_char_mode') handlers.toggleCharMode?.();
          else if (data.action === 'toggle_wrap_mode') handlers.toggleWrapMode?.();
          else if (data.action === 'toggle_minimal_mode') handlers.toggleMinimal?.(data.minimalMode);
          else if (data.action === 'toggle_layout_mode') handlers.toggleLayout?.();
          else if (data.action === 'set_window_width' && isBarWidth(data.barWidth)) {
            if (!CONFIG.barWidthPending && CONFIG.barWidth !== data.barWidth) {
              CONFIG.barWidth = data.barWidth;
              saveCurrentConfig();
            }
          }
          else if (data.action === 'update_config' && data.config) {
            if (typeof data.config.showUserMessages === 'boolean') CONFIG.showUserMessages = data.config.showUserMessages;
            if (typeof data.config.enableWhitelist === 'boolean') CONFIG.enableWhitelist = data.config.enableWhitelist;
            const wl = sanitizeTagList(data.config.tagWhitelist);
            if (wl) CONFIG.tagWhitelist = wl;
            const bl = sanitizeTagList(data.config.tagBlacklist);
            if (bl) CONFIG.tagBlacklist = bl;
            if (typeof data.config.filterActions === 'boolean') CONFIG.filterActions = data.config.filterActions;
            if (CONFIG_ENUMS.filterMode.includes(data.config.filterMode)) CONFIG.filterMode = data.config.filterMode;
            if (CONFIG_ENUMS.charNameMode.includes(data.config.charNameMode)) CONFIG.charNameMode = data.config.charNameMode;
            if (CONFIG_ENUMS.wrapMode.includes(data.config.wrapMode)) CONFIG.wrapMode = data.config.wrapMode;
            if (typeof data.config.minimalMode === 'boolean') CONFIG.minimalMode = data.config.minimalMode;
            if (typeof data.config.privacyMode === 'boolean') CONFIG.privacyMode = data.config.privacyMode;
            if (typeof data.config.strictWhitelist === 'boolean') CONFIG.strictWhitelist = data.config.strictWhitelist;
            if (CONFIG_ENUMS.layoutMode.includes(data.config.layoutMode)) CONFIG.layoutMode = data.config.layoutMode;
            if (typeof data.config.opacity === 'number') CONFIG.opacity = Math.max(0.15, Math.min(1, data.config.opacity));
            saveCurrentConfig();
            if (typeof handlers.refreshLatest === 'function') handlers.refreshLatest();
          }
        } catch (err) {
          console.warn('[ST-Thief-Book] 处理桌面端消息错误:', err);
        }
      };

      ws.onclose = () => {
        if (STATE.wsClient !== ws) return;
        STATE.wsClient = null;
        STATE.wsConnecting = false;
        STATE.wsAuthenticated = false;
        STATE.wsBridgeActive = true;
        STATE.wsBridgeProtocol = 0;

        // 只有当用户依然开启了桌面同步时，才温和安排重连，若未开启则完全静默
        if (CONFIG.enableDesktopSync) {
          if (STATE.wsReconnectTimer) clearTimeout(STATE.wsReconnectTimer);
          STATE.wsReconnectTimer = setTimeout(() => {
            if (CONFIG.enableDesktopSync) {
              initDesktopBridge(false);
            }
          }, 10000);
        }
      };

      ws.onerror = () => {
        if (STATE.wsClient !== ws) return;
        STATE.wsAuthenticated = false;
        if (isManual) {
          flashStatusHint('⚠️ 桌面端未开启，请先运行 start_desktop.bat');
        }
      };
    } catch (e) {
      STATE.wsClient = null;
      STATE.wsConnecting = false;
      STATE.wsAuthenticated = false;
      STATE.wsBridgeProtocol = 0;
    }
  }

  function syncToDesktop(pageEdge, floorRequest = null, resumeFloor = null) {
    if (!CONFIG.enableDesktopSync || !STATE.wsAuthenticated || STATE.wsBridgeActive === false || !STATE.wsClient || STATE.wsClient.readyState !== WebSocket.OPEN) return;

    try {
      if (CONFIG.barWidthPending) {
        STATE.wsClient.send(JSON.stringify({ action: 'set_window_width', barWidth: CONFIG.barWidth }));
        CONFIG.barWidthPending = false;
        saveCurrentConfig();
      }
      const payload = {
        type: 'sync',
        charName: STATE.characterName,
        userName: STATE.userName,
        floor: STATE.currentMsgId,
        curIdx: STATE.currentSentenceIndex + 1,
        totalSentences: STATE.sentences.length,
        currentSentence: STATE.sentences[STATE.currentSentenceIndex] || '',
        // 整条消息连成一段：桌面端据此整段分屏（不再按标点一句一翻）
        fullText: STATE.sentences.join(''),
        // 当前句在整段里的字符偏移，供桌面端"跳句"定位
        sentenceOffset: Array.from(STATE.sentences.slice(0, STATE.currentSentenceIndex).join('')).length,
        pageEdge,
        floorRequest,
        resumeFloor,
        chatId: STATE.chatId,
        clientId: STATE.clientId,
        isBossKey: STATE.isBossKey,
        isGenerating: STATE.isGenerating,
        generationId: STATE.generationId,
        generationStatus: STATE.generationStatus,
        canRetryGeneration: STATE.generationRetry !== null,
        replyChoices: STATE.replyChoices,
        // 兼容仍用此字段控制末屏跟随的桌面版本。
        followGenerating: false,
        config: {
          showUserMessages: CONFIG.showUserMessages,
          enableWhitelist: CONFIG.enableWhitelist,
          tagWhitelist: CONFIG.tagWhitelist,
          tagBlacklist: CONFIG.tagBlacklist,
          filterActions: CONFIG.filterActions,
          filterMode: CONFIG.filterMode,
          strictWhitelist: CONFIG.strictWhitelist,
          charNameMode: CONFIG.charNameMode,
          wrapMode: CONFIG.wrapMode,
          minimalMode: CONFIG.minimalMode,
          privacyMode: CONFIG.privacyMode,
          layoutMode: CONFIG.layoutMode,
          opacity: CONFIG.opacity
        }
      };
      STATE.wsClient.send(JSON.stringify(payload));
    } catch (e) {}
  }

  // 每个标签页一个稳定的 clientId（sessionStorage：刷新保持、新标签页独立、不共享）。
  function ensureClientId() {
    if (STATE.clientId) return STATE.clientId;
    let id = '';
    try {
      id = sessionStorage.getItem('ST_THIEF_CLIENT_ID') || '';
      if (!id) {
        id = 'c-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
        sessionStorage.setItem('ST_THIEF_CLIENT_ID', id);
      }
    } catch (e) {
      id = 'c-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
    }
    STATE.clientId = id;
    return id;
  }

  function sendBridgeMessage(payload) {
    try {
      if (!STATE.wsClient || STATE.wsClient.readyState !== WebSocket.OPEN) return false;
      STATE.wsClient.send(JSON.stringify(payload));
      return true;
    } catch (e) {
      return false;
    }
  }


export {
  stopDesktopBridge,
  toggleDesktopSync,
  setBridgeHandlers,
  initDesktopBridge,
  syncToDesktop,
  ensureClientId,
  sendBridgeMessage
};
