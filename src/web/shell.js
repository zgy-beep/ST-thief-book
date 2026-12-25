/**
 * 宿主全局快捷键与魔法棒菜单入口。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, STATE } from './state.js';
import { getSafeTopDoc } from './host.js';
import { closeSettingsModal } from './ui/settings.js';
import { initDesktopBridge } from './bridge.js';

  function setupHostGlobalShortcuts() {
    try {
      const topDoc = getSafeTopDoc();
      // 脚本重载时旧 handler 闭包已随旧 iframe 销毁，必须先卸载再绑新实例
      if (topDoc._tbHostKeydownHandler) {
        topDoc.removeEventListener('keydown', topDoc._tbHostKeydownHandler);
      }

      const handler = e => {
        if (e.key === 'Escape' && STATE.isSettingsOpen) {
          const activeEl = topDoc.activeElement;
          const isInputActive = activeEl && (activeEl.tagName === 'INPUT' || activeEl.tagName === 'TEXTAREA' || activeEl.isContentEditable);
          if (isInputActive) return;
          e.preventDefault();
          closeSettingsModal();
        }
      };
      topDoc._tbHostKeydownHandler = handler;
      topDoc.addEventListener('keydown', handler);

      // 当用户从桌面切回酒馆窗口且开启了桌面同步时，顺手轻量探测连接一次
      window.addEventListener('focus', () => {
        if (CONFIG.enableDesktopSync && !STATE.wsClient && !STATE.wsConnecting) {
          initDesktopBridge(false);
        }
      });
    } catch (e) {
      console.warn('[ST-Thief-Book] 注入宿主按键监听受限:', e);
    }
  }

  // ------------------------------------------------------------------------------------
  // 魔法棒（扩展）菜单入口：摸鱼条设置
  // ------------------------------------------------------------------------------------
  let wandObserver = null;
  let wandRetryTimer = null;

  function injectWandMenu() {
    const topDoc = getSafeTopDoc();
    const menu = topDoc && topDoc.getElementById('extensionsMenu');
    if (!menu || topDoc.getElementById('st_thief_wand_container')) return;

    const container = topDoc.createElement('div');
    container.id = 'st_thief_wand_container';
    container.className = 'extension_container';
    container.innerHTML = `
      <div id="st_thief_wand_settings" class="list-group-item flex-container flexGap5" title="打开摸鱼条设置与桥接密钥配对">
        <div class="fa-solid fa-fish extensionsMenuExtensionButton"></div>摸鱼条
      </div>`;
    menu.appendChild(container);
    container.querySelector('#st_thief_wand_settings').addEventListener('click', () => openSettingsModal());
  }

  function ensureWandMenu() {
    const topDoc = getSafeTopDoc();
    if (!topDoc || !topDoc.body) {
      wandRetryTimer = setTimeout(ensureWandMenu, 1000);
      return;
    }
    injectWandMenu();
    if (wandObserver) return;
    // 魔法棒菜单由酒馆启动时动态 append 到 body；整体重建时自动补回我们的条目
    wandObserver = new MutationObserver(() => injectWandMenu());
    wandObserver.observe(topDoc.body, { childList: true });
  }


export {
  setupHostGlobalShortcuts,
  injectWandMenu,
  ensureWandMenu,
  wandObserver,
  wandRetryTimer
};
