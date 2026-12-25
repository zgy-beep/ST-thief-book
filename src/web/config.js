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
      const rawV3 = localStorage.getItem('ST_THIEF_CONFIG_V3');
      const raw = rawV3 || localStorage.getItem('ST_THIEF_CONFIG_V2');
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
          // 默认黑名单只在首次使用（无存档）或从 V2 老配置升级时合并一次；
          // V3 起用户删掉/清空的默认项必须原样保留，不能每次读取又并回来。
          CONFIG.tagBlacklist = rawV3
            ? cleanedBlacklist
            : Array.from(new Set([...DEFAULT_TAG_BLACKLIST, ...cleanedBlacklist]));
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
        if (typeof saved.strictWhitelist === 'boolean') {
          CONFIG.strictWhitelist = saved.strictWhitelist;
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
        strictWhitelist: CONFIG.strictWhitelist,
        tagWhitelist: CONFIG.tagWhitelist,
        tagBlacklist: CONFIG.tagBlacklist,
        removedDefaults: DEFAULT_TAG_BLACKLIST.filter(t => !CONFIG.tagBlacklist.includes(t)),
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

  // 恢复默认黑名单（显式用户动作；把被删掉的默认标签加回来）
  function restoreDefaultTagBlacklist() {
    CONFIG.tagBlacklist = [...DEFAULT_TAG_BLACKLIST];
    saveCurrentConfig();
  }

export {
  isBarWidth,
  loadSavedConfig,
  saveCurrentConfig,
  restoreDefaultTagBlacklist
};
