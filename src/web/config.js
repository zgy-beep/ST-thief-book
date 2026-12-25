/**
 * 本地持久化配置的读取与保存。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, CONFIG_ENUMS, DEFAULT_TAG_BLACKLIST, DEFAULT_TAG_WHITELIST } from './state.js';
import { sanitizeTagList } from './engine/filter.js';

  function isBarWidth(value) {
    return Number.isInteger(value) && value >= 360 && value <= 3840;
  }

  // 读取持久化配置
  function loadSavedConfig() {
    try {
      const raw = localStorage.getItem('ST_THIEF_CONFIG_V3') || localStorage.getItem('ST_THIEF_CONFIG_V2');
      if (raw) {
        const saved = JSON.parse(raw);
        if (typeof saved.enableDesktopSync === 'boolean') {
          CONFIG.enableDesktopSync = saved.enableDesktopSync;
        }
        if (typeof saved.showUserMessages === 'boolean') {
          CONFIG.showUserMessages = saved.showUserMessages;
        }
        if (Array.isArray(saved.tagBlacklist)) {
          const cleanedBlacklist = sanitizeTagList(saved.tagBlacklist) || [];
          const merged = Array.from(new Set([...DEFAULT_TAG_BLACKLIST, ...cleanedBlacklist]));
          CONFIG.tagBlacklist = merged;
        }
        if (Array.isArray(saved.tagWhitelist)) {
          const cleanedWhitelist = sanitizeTagList(saved.tagWhitelist);
          if (cleanedWhitelist) CONFIG.tagWhitelist = cleanedWhitelist;
        }
        if (typeof saved.bridgeToken === 'string') {
          CONFIG.bridgeToken = saved.bridgeToken.slice(0, 128);
        }
        if (typeof saved.enableWhitelist === 'boolean') {
          CONFIG.enableWhitelist = saved.enableWhitelist;
        }
        if (typeof saved.filterActions === 'boolean') {
          CONFIG.filterActions = saved.filterActions;
        }
        if (CONFIG_ENUMS.filterMode.includes(saved.filterMode)) {
          CONFIG.filterMode = saved.filterMode;
        }
        if (typeof saved.opacity === 'number') {
          CONFIG.opacity = Math.max(0.15, Math.min(1, saved.opacity));
        }
        if (CONFIG_ENUMS.layoutMode.includes(saved.layoutMode)) {
          CONFIG.layoutMode = saved.layoutMode;
        }
        if (CONFIG_ENUMS.charNameMode.includes(saved.charNameMode)) {
          CONFIG.charNameMode = saved.charNameMode;
        }
        if (CONFIG_ENUMS.wrapMode.includes(saved.wrapMode)) {
          CONFIG.wrapMode = saved.wrapMode;
        }
        if (typeof saved.minimalMode === 'boolean') {
          CONFIG.minimalMode = saved.minimalMode;
        }
        if (typeof saved.privacyMode === 'boolean') {
          CONFIG.privacyMode = saved.privacyMode;
        }
        if (isBarWidth(saved.barWidth)) {
          CONFIG.barWidth = saved.barWidth;
          CONFIG.barWidthPending = saved.barWidthPending === true;
        }
      }
    } catch (e) {
      console.warn('[ST-Thief-Book] 读取本地配置异常:', e);
    }
  }

  // 保存持久化配置
  function saveCurrentConfig() {
    try {
      const data = {
        enableDesktopSync: CONFIG.enableDesktopSync,
        bridgeToken: CONFIG.bridgeToken,
        showUserMessages: CONFIG.showUserMessages,
        enableWhitelist: CONFIG.enableWhitelist,
        tagWhitelist: CONFIG.tagWhitelist,
        tagBlacklist: CONFIG.tagBlacklist,
        filterActions: CONFIG.filterActions,
        filterMode: CONFIG.filterMode,
        charNameMode: CONFIG.charNameMode,
        wrapMode: CONFIG.wrapMode,
        minimalMode: CONFIG.minimalMode,
        privacyMode: CONFIG.privacyMode,
        opacity: CONFIG.opacity,
        layoutMode: CONFIG.layoutMode,
        barWidth: CONFIG.barWidth,
        barWidthPending: CONFIG.barWidthPending
      };
      localStorage.setItem('ST_THIEF_CONFIG_V3', JSON.stringify(data));

      if (typeof replaceVariables === 'function') {
        try {
          replaceVariables(data, { type: 'script' });
        } catch (e) {}
      }
    } catch (e) {}
  }


export {
  isBarWidth,
  loadSavedConfig,
  saveCurrentConfig
};
