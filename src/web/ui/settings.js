/**
 * 魔法棒菜单里的设置面板（含样式、标签 chips 与桥接配对）。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, STATE, CONFIG_ENUMS, DEFAULT_TAG_BLACKLIST, DEFAULT_TAG_WHITELIST } from '../state.js';
import { saveCurrentConfig, isBarWidth } from '../config.js';
import { getSafeTopDoc, flashStatusHint } from '../host.js';
import { sanitizeTagList } from '../engine/filter.js';
import { refreshLatestMessage } from '../tavern.js';
import { initDesktopBridge, stopDesktopBridge } from '../bridge.js';
import { buildFloorReport } from '../diag.js';

  function escapeHtml(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function ensureStandaloneSettingsStyles(topDoc) {
    if (!topDoc || topDoc.getElementById('st-thief-standalone-settings-style')) return;
    const style = topDoc.createElement('style');
    style.id = 'st-thief-standalone-settings-style';
    style.textContent = `
      #st-thief-standalone-settings-modal {
        position: fixed;
        top: 0; left: 0; right: 0; bottom: 0;
        width: 100vw; height: 100vh;
        background: rgba(0, 0, 0, 0.75);
        backdrop-filter: blur(5px);
        -webkit-backdrop-filter: blur(5px);
        display: flex;
        align-items: center;
        justify-content: center;
        z-index: 10000000;
        padding: 16px;
        box-sizing: border-box;
        animation: stThiefFadeIn 0.15s ease-out;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", Roboto, Consolas, sans-serif;
        color: #cccccc;
      }
      @keyframes stThiefFadeIn {
        from { opacity: 0; transform: scale(0.98); }
        to { opacity: 1; transform: scale(1); }
      }
      #st-thief-standalone-settings-modal * {
        box-sizing: border-box;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-card {
        background: #1e1e1e;
        color: #cccccc;
        border: 1px solid #333333;
        border-radius: 8px;
        width: 100%;
        max-width: 680px;
        max-height: 90vh;
        box-shadow: 0 16px 40px rgba(0, 0, 0, 0.85);
        display: flex;
        flex-direction: column;
        overflow: hidden;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 10px 16px;
        background: #252526;
        border-bottom: 1px solid #333333;
        user-select: none;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-title {
        font-size: 13px;
        font-weight: 600;
        color: #cccccc;
        display: flex;
        align-items: center;
        gap: 8px;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-close {
        cursor: pointer;
        font-size: 16px;
        line-height: 1;
        color: #888888;
        padding: 4px 8px;
        border-radius: 4px;
        transition: all 0.15s;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-close:hover {
        background: rgba(255, 255, 255, 0.12);
        color: #ffffff;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-body {
        padding: 14px 16px;
        overflow-y: auto;
        display: flex;
        flex-direction: column;
        gap: 12px;
        font-size: 11px;
        line-height: 1.5;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-body::-webkit-scrollbar {
        width: 6px;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-body::-webkit-scrollbar-thumb {
        background: #333333;
        border-radius: 3px;
      }
      #st-thief-standalone-settings-modal .st-thief-section {
        background: #252526;
        border: 1px solid #2d2d2d;
        border-radius: 6px;
        padding: 10px 12px;
        display: flex;
        flex-direction: column;
        gap: 6px;
      }
      #st-thief-standalone-settings-modal .st-thief-section-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
      }
      #st-thief-standalone-settings-modal .st-thief-section-title {
        font-size: 11px;
        font-weight: 600;
        color: #cccccc;
      }
      #st-thief-standalone-settings-modal .st-thief-btn-link {
        font-size: 11px;
        color: #888888;
        cursor: pointer;
        text-decoration: underline;
        transition: color 0.15s;
      }
      #st-thief-standalone-settings-modal .st-thief-btn-link:hover {
        color: #cccccc;
      }
      #st-thief-standalone-settings-modal .st-thief-textarea {
        width: 100%;
        height: 38px;
        background: #181818;
        color: #cccccc;
        border: 1px solid #3c3c3c;
        border-radius: 4px;
        padding: 5px 8px;
        font-family: Consolas, 'Courier New', monospace;
        font-size: 11px;
        resize: none;
        outline: none;
        line-height: 1.4;
        transition: border-color 0.15s;
      }
      #st-thief-standalone-settings-modal .st-thief-textarea:focus {
        border-color: #007acc;
      }
      #st-thief-standalone-settings-modal .st-thief-chips-row {
        display: flex;
        flex-wrap: wrap;
        gap: 4px;
        align-items: center;
      }
      #st-thief-standalone-settings-modal .st-thief-chips-label {
        font-size: 10px;
        color: #777777;
      }
      #st-thief-standalone-settings-modal .tb-wl-chip,
      #st-thief-standalone-settings-modal .tb-bl-chip {
        padding: 2px 7px;
        background: #1e1e1e;
        border: 1px solid #3c3c3c;
        border-radius: 3px;
        font-size: 10px;
        cursor: pointer;
        user-select: none;
        transition: all 0.15s;
      }
      #st-thief-standalone-settings-modal .tb-wl-chip { color: #4ec9b0; }
      #st-thief-standalone-settings-modal .tb-wl-chip:hover {
        background: #1e3a35;
        color: #73e6cf;
        border-color: #4ec9b0;
      }
      #st-thief-standalone-settings-modal .tb-bl-chip { color: #f48771; }
      #st-thief-standalone-settings-modal .tb-bl-chip:hover {
        background: #3c2420;
        color: #ffa593;
        border-color: #f48771;
      }
      #st-thief-standalone-settings-modal .st-thief-current-chips {
        display: flex;
        flex-wrap: wrap;
        gap: 4px;
        align-items: center;
      }
      #st-thief-standalone-settings-modal .tb-cur-chip {
        display: inline-flex;
        align-items: center;
        gap: 2px;
        padding: 1px 3px 1px 6px;
        background: #252526;
        border: 1px solid #3c3c3c;
        border-radius: 3px;
        font-size: 10px;
        user-select: none;
      }
      #st-thief-standalone-settings-modal .tb-cur-wl { color: #4ec9b0; }
      #st-thief-standalone-settings-modal .tb-cur-bl { color: #f48771; }
      #st-thief-standalone-settings-modal .tb-cur-x {
        cursor: pointer;
        color: #888888;
        padding: 0 3px;
        border-radius: 2px;
        font-weight: bold;
        transition: all 0.12s;
      }
      #st-thief-standalone-settings-modal .tb-cur-x:hover {
        color: #ffffff;
        background: #e06c75;
      }
      #st-thief-standalone-settings-modal .st-thief-hint {
        font-size: 10px;
        color: #777777;
        line-height: 1.3;
      }
      #st-thief-standalone-settings-modal .st-thief-form-grid {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 8px 16px;
      }
      @media (max-width: 600px) {
        #st-thief-standalone-settings-modal .st-thief-form-grid {
          grid-template-columns: 1fr;
        }
      }
      #st-thief-standalone-settings-modal .st-thief-form-item {
        display: flex;
        align-items: center;
        gap: 8px;
      }
      #st-thief-standalone-settings-modal .st-thief-form-item label {
        font-size: 11px;
        color: #9cdcfe;
        font-weight: 500;
        width: 70px;
        flex-shrink: 0;
        text-align: right;
      }
      #st-thief-standalone-settings-modal .st-thief-form-item select,
      #st-thief-standalone-settings-modal .st-thief-form-item input[type="number"] {
        flex: 1;
        background: #181818;
        color: #cccccc;
        border: 1px solid #3c3c3c;
        border-radius: 4px;
        padding: 4px 8px;
        font-size: 11px;
        outline: none;
        transition: border-color 0.15s;
      }
      #st-thief-standalone-settings-modal .st-thief-form-item select:focus,
      #st-thief-standalone-settings-modal .st-thief-form-item input[type="number"]:focus {
        border-color: #007acc;
      }
      #st-thief-standalone-settings-modal .st-thief-checkbox-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
        gap: 8px 12px;
        padding-top: 6px;
        border-top: 1px solid #2d2d2d;
      }
      #st-thief-standalone-settings-modal .st-thief-checkbox-item {
        display: flex;
        align-items: center;
        gap: 6px;
        font-size: 11px;
        color: #cccccc;
        cursor: pointer;
        user-select: none;
      }
      #st-thief-standalone-settings-modal .st-thief-checkbox-item input[type="checkbox"] {
        cursor: pointer;
        accent-color: #007acc;
        width: 14px;
        height: 14px;
      }
      #st-thief-standalone-settings-modal .st-thief-status-btn {
        padding: 3px 10px;
        font-size: 11px;
        border-radius: 3px;
        cursor: pointer;
        transition: all 0.15s;
        white-space: nowrap;
      }
      #st-thief-standalone-settings-modal .st-thief-settings-footer {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 10px 16px;
        background: #181818;
        border-top: 1px solid #2d2d2d;
        user-select: none;
      }
      #st-thief-standalone-settings-modal .tb-btn-primary {
        padding: 5px 18px;
        background: #0e639c;
        color: #ffffff;
        border: none;
        border-radius: 4px;
        cursor: pointer;
        font-size: 12px;
        font-weight: 500;
        transition: background 0.15s;
      }
      #st-thief-standalone-settings-modal .tb-btn-primary:hover {
        background: #1177bb;
      }
      #st-thief-standalone-settings-modal .tb-btn-secondary {
        padding: 5px 14px;
        background: #2a2a2a;
        color: #cccccc;
        border: 1px solid #444;
        border-radius: 4px;
        cursor: pointer;
        font-size: 11px;
        transition: background 0.15s;
      }
      #st-thief-standalone-settings-modal .tb-btn-secondary:hover {
        background: #333333;
      }
      #st-thief-standalone-settings-modal .tb-btn-danger {
        padding: 5px 12px;
        background: #2a2a2a;
        color: #999999;
        border: 1px solid #3a3a3a;
        border-radius: 4px;
        cursor: pointer;
        font-size: 11px;
        transition: all 0.15s;
      }
      #st-thief-standalone-settings-modal .tb-btn-danger:hover {
        background: #333333;
        color: #cccccc;
      }
    `;
    topDoc.head.appendChild(style);
  }

  function openSettingsModal() {
    STATE.isSettingsOpen = true;
    const topDoc = getSafeTopDoc();
    if (!topDoc || !topDoc.body) return;

    ensureStandaloneSettingsStyles(topDoc);

    let modal = topDoc.getElementById('st-thief-standalone-settings-modal');
    if (!modal) {
      modal = topDoc.createElement('div');
      modal.id = 'st-thief-standalone-settings-modal';
      topDoc.body.appendChild(modal);
    }

    const wlList = Array.isArray(CONFIG.tagWhitelist) ? CONFIG.tagWhitelist : DEFAULT_TAG_WHITELIST;
    const blList = Array.isArray(CONFIG.tagBlacklist) ? CONFIG.tagBlacklist : DEFAULT_TAG_BLACKLIST;
    const whitelistVal = escapeHtml(wlList.join(', '));
    const blacklistVal = escapeHtml(blList.join(', '));
    const barWidthVal = CONFIG.barWidth || 840;

    const wlChecked = CONFIG.enableWhitelist ? 'checked' : '';
    const strictChecked = CONFIG.strictWhitelist !== false ? 'checked' : '';
    const minChecked = CONFIG.minimalMode ? 'checked' : '';
    const privacyChecked = CONFIG.privacyMode ? 'checked' : '';
    const userMsgChecked = CONFIG.showUserMessages ? 'checked' : '';
    const actChecked = CONFIG.filterActions ? 'checked' : '';
    const deskSyncChecked = CONFIG.enableDesktopSync ? 'checked' : '';

    const filterModePure = CONFIG.filterMode === 'pure' ? 'selected' : '';
    const filterModeRegex = CONFIG.filterMode === 'regex' ? 'selected' : '';

    const charModeCompact = CONFIG.charNameMode === 'compact' ? 'selected' : '';
    const charModeHidden = CONFIG.charNameMode === 'hidden' ? 'selected' : '';
    const charModeFull = CONFIG.charNameMode === 'full' ? 'selected' : '';

    let deskStatusText = '未开启';
    let deskBtnStyle = 'background:#252526; color:#888888; border:1px solid #3c3c3c;';
    if (CONFIG.enableDesktopSync) {
      if (STATE.wsAuthenticated) {
        deskStatusText = '● 已连接';
        deskBtnStyle = 'background:#1b3a24; color:#81c784; border:1px solid #2e7d32;';
      } else if (STATE.wsClient) {
        deskStatusText = '○ 待认证 (填密钥)';
        deskBtnStyle = 'background:#3d3322; color:#ffd54f; border:1px solid #8d6e63;';
      } else {
        deskStatusText = '○ 未连接 (重试)';
        deskBtnStyle = 'background:#3d3322; color:#ffd54f; border:1px solid #8d6e63;';
      }
    }

    modal.innerHTML = `
      <div class="st-thief-settings-card" id="st-thief-settings-card">
        <div class="st-thief-settings-header">
          <div class="st-thief-settings-title">ST-Thief-Book 设置与规则过滤</div>
          <span class="st-thief-settings-close" id="btn-standalone-close-settings" title="关闭设置 (Esc)">✕</span>
        </div>
        <div class="st-thief-settings-body">
          <!-- 1. 白名单提取容器 -->
          <div class="st-thief-section">
            <div class="st-thief-section-header">
              <label class="st-thief-checkbox-item" style="font-weight:600; color:#4ec9b0;">
                <input type="checkbox" id="setting-enable-whitelist" ${wlChecked} />
                <span>启用正文白名单提取</span>
              </label>
              <span id="btn-clear-whitelist" class="st-thief-btn-link">清空白名单</span>
            </div>
            <textarea id="setting-whitelist" class="st-thief-textarea" placeholder="输入标签名，以英文逗号分隔">${whitelistVal}</textarea>
            <div class="st-thief-current-chips" id="current-whitelist-chips"></div>
            <div class="st-thief-chips-row">
              <span class="st-thief-chips-label">快选:</span>
              <span class="tb-wl-chip" data-tag="content">+content</span>
              <span class="tb-wl-chip" data-tag="output">+output</span>
              <span class="tb-wl-chip" data-tag="response">+response</span>
              <span class="tb-wl-chip" data-tag="dialogue">+dialogue</span>
              <span class="tb-wl-chip" data-tag="story">+story</span>
              <span class="tb-wl-chip" data-tag="reply">+reply</span>
              <span class="tb-wl-chip" data-tag="text">+text</span>
              <span class="tb-wl-chip" data-tag="正文">+正文</span>
            </div>
            <label class="st-thief-checkbox-item" style="margin-top:6px;">
              <input type="checkbox" id="setting-strict-whitelist" ${strictChecked} />
              <span>严格白名单：命中容器时只显示容器正文（再短也不降级；完全未命中才回退遮罩后的可见正文）</span>
            </label>
            <div class="st-thief-hint">优先提取白名单标签内的正文内容；未匹配任何白名单时安全降级读取全文（黑名单始终生效）。</div>
          </div>

          <!-- 2. 黑名单剥离 -->
          <div class="st-thief-section">
            <div class="st-thief-section-header">
              <span class="st-thief-section-title" style="color:#f48771;">思考与元数据黑名单 (彻底清除标签及其内部内容)</span>
              <span><span id="btn-restore-blacklist" class="st-thief-btn-link">恢复默认黑名单</span> · <span id="btn-clear-blacklist" class="st-thief-btn-link">清空黑名单</span></span>
            </div>
            <textarea id="setting-blacklist" class="st-thief-textarea" placeholder="输入黑名单标签，以英文逗号分隔">${blacklistVal}</textarea>
            <div class="st-thief-current-chips" id="current-blacklist-chips"></div>
            <div class="st-thief-chips-row">
              <span class="st-thief-chips-label">快选:</span>
              <span class="tb-bl-chip" data-tag="think">+think</span>
              <span class="tb-bl-chip" data-tag="thought">+thought</span>
              <span class="tb-bl-chip" data-tag="cot">+cot</span>
              <span class="tb-bl-chip" data-tag="status">+status</span>
              <span class="tb-bl-chip" data-tag="bbi_image">+bbi_image</span>
              <span class="tb-bl-chip" data-tag="fox_hugou">+fox_hugou</span>
              <span class="tb-bl-chip" data-tag="fox_selc">+fox_selc</span>
              <span class="tb-bl-chip" data-tag="fox_tip">+fox_tip</span>
              <span class="tb-bl-chip" data-tag="so_seq">+so_seq</span>
              <span class="tb-bl-chip" data-tag="details">+details</span>
            </div>
            <div class="st-thief-hint">彻底剥离上述标签块及内容；其他普通排版标签仅剥除尖括号保留纯文字。</div>
          </div>

          <!-- 3. 阅读与界面参数 -->
          <div class="st-thief-section">
            <div class="st-thief-form-grid">
              <div class="st-thief-form-item">
                <label for="setting-filtermode">正文过滤</label>
                <select id="setting-filtermode">
                  <option value="pure" ${filterModePure}>纯净小说模式 (过滤多余标签，短小精炼)</option>
                  <option value="regex" ${filterModeRegex}>酒馆正则清洗模式 (执行正则后清洗)</option>
                </select>
              </div>
              <div class="st-thief-form-item">
                <label for="setting-charmode">角色名显示</label>
                <select id="setting-charmode">
                  <option value="compact" ${charModeCompact}>精简胶囊 (限制宽度并省略)</option>
                  <option value="hidden" ${charModeHidden}>完全隐藏 (最大正文空间)</option>
                  <option value="full" ${charModeFull}>完整显示</option>
                </select>
              </div>
              <div class="st-thief-form-item">
                <label for="setting-barwidth">摸鱼条长度</label>
                <div style="display:flex; align-items:center; gap:6px; flex:1;">
                  <input type="number" id="setting-barwidth" value="${barWidthVal}" min="360" max="3840" step="1" />
                  <span style="font-size:11px; color:#888;">px</span>
                </div>
              </div>
            </div>

            <!-- 功能开关 -->
            <div class="st-thief-checkbox-grid">
              <label class="st-thief-checkbox-item">
                <input type="checkbox" id="setting-minimal-mode" ${minChecked} />
                <span>极简模式 (纯文字无边框)</span>
              </label>
              <label class="st-thief-checkbox-item">
                <input type="checkbox" id="setting-privacy-mode" ${privacyChecked} />
                <span>隐私模式 (悬停显示/移开隐藏)</span>
              </label>
              <label class="st-thief-checkbox-item">
                <input type="checkbox" id="setting-filter-actions" ${actChecked} />
                <span>过滤动作描写 (*xxx*)</span>
              </label>
              <label class="st-thief-checkbox-item">
                <input type="checkbox" id="setting-show-user-messages" ${userMsgChecked} />
                <span>显示用户消息 (默认仅阅读AI)</span>
              </label>
            </div>
          </div>

          <!-- 4. 桌面端同步 -->
          <div class="st-thief-section">
            <div style="display:flex; justify-content:space-between; align-items:center;">
              <label class="st-thief-checkbox-item" style="font-weight:500;">
                <input type="checkbox" id="setting-enable-desktopsync" ${deskSyncChecked} />
                <span>启用本地桌面端同步 (start_desktop.bat)</span>
              </label>
              <button type="button" id="btn-reconnect-desktop" class="st-thief-status-btn" style="${deskBtnStyle}">
                ${deskStatusText}
              </button>
            </div>
            <div style="display:flex; align-items:center; gap:8px; margin-top:8px;">
              <span style="font-size:12px; color:#cccccc; white-space:nowrap;">桥接密钥</span>
              <input type="text" id="setting-bridge-token" value="${escapeHtml(CONFIG.bridgeToken)}"
                     placeholder="桌面端右键菜单 → 复制桥接密钥，粘贴到此处"
                     style="flex:1; background:#1e1e1e; color:#cccccc; border:1px solid #3c3c3c; border-radius:3px; padding:4px 8px; font-size:12px; font-family:Consolas,monospace;" />
            </div>
            <div class="st-thief-hint">桌面同步默认关闭，纯网页使用零报错；使用桌面摸鱼条 (start_desktop.bat) 时勾选启用并填入桥接密钥完成配对，之后自动连接/重连。</div>
          </div>
        <!-- 5. 诊断 -->
          <div class="st-thief-section">
            <div class="st-thief-section-header">
              <span class="st-thief-section-title">诊断日志（出问题时整段复制）</span>
              <span id="btn-copy-diag" class="st-thief-btn-link">复制诊断</span>
            </div>
            <textarea id="setting-diag" class="st-thief-textarea" style="height:132px" readonly></textarea>
            <div class="st-thief-hint">含黑白名单、当前楼层原文长度、标签序列与判定结果 blockedBy；控制台随时可敲 STThiefBook.diagnose() 再打印一次。</div>
          </div>
        </div>

        <!-- 6. 底部操作栏 -->
        <div class="st-thief-settings-footer">
          <button id="btn-reset-settings" class="tb-btn-danger">恢复默认预设</button>
          <div style="display:flex; gap:8px;">
            <button id="btn-cancel-settings" class="tb-btn-secondary">取消</button>
            <button id="btn-save-settings" class="tb-btn-primary">保存生效</button>
          </div>
        </div>
      </div>
    `;

    bindStandaloneSettingsEvents(modal, topDoc);
    const diagArea = modal.querySelector('#setting-diag');
    if (diagArea) diagArea.value = buildFloorReport(STATE.currentMsgId);
  }

  function bindStandaloneSettingsEvents(modal, topDoc) {
    if (!modal) return;

    modal.addEventListener('click', e => {
      if (e.target === modal) {
        closeSettingsModal();
      }
    });

    const card = modal.querySelector('.st-thief-settings-card');
    card?.addEventListener('click', e => {
      e.stopPropagation();
    });

    const parseTags = val => sanitizeTagList(val.split(/[,，\n]/));

    // 当前标签 chips 与 textarea 同步：点 × 移除，输入/快选/清空/重置后自动刷新
    function syncCurrentChips() {
      [['#setting-whitelist', '#current-whitelist-chips', 'wl'], ['#setting-blacklist', '#current-blacklist-chips', 'bl']].forEach(([areaSel, rowSel, kind]) => {
        const area = modal.querySelector(areaSel);
        const row = modal.querySelector(rowSel);
        if (!area || !row) return;
        const tags = parseTags(area.value);
        row.innerHTML = '<span class="st-thief-chips-label">当前:</span>' + (tags.length
          ? tags.map(t => `<span class="tb-cur-chip tb-cur-${kind}">${escapeHtml(t)}<span class="tb-cur-x" data-tag="${escapeHtml(t)}" title="点击移除 ${escapeHtml(t)}">×</span></span>`).join('')
          : '<span class="st-thief-chips-label">(空)</span>');
      });
    }

    card?.addEventListener('click', e => {
      const x = e.target.closest('.tb-cur-x');
      if (!x) return;
      const row = x.closest('.st-thief-current-chips');
      const area = modal.querySelector(row && row.id === 'current-whitelist-chips' ? '#setting-whitelist' : '#setting-blacklist');
      if (!area) return;
      const tag = x.getAttribute('data-tag');
      area.value = parseTags(area.value).filter(t => t !== tag).join(', ');
      syncCurrentChips();
    });
    card?.addEventListener('input', e => {
      if (e.target.id === 'setting-whitelist' || e.target.id === 'setting-blacklist') syncCurrentChips();
    });

    modal.querySelector('#btn-standalone-close-settings')?.addEventListener('click', closeSettingsModal);
    modal.querySelector('#btn-cancel-settings')?.addEventListener('click', closeSettingsModal);

    modal.querySelector('#btn-copy-diag')?.addEventListener('click', () => {
      const area = modal.querySelector('#setting-diag');
      if (!area) return;
      if (!area.value) area.value = buildFloorReport(STATE.currentMsgId);
      area.focus();
      area.select();
      let copied = false;
      try { copied = area.ownerDocument.execCommand('copy'); } catch (e) {}
      if (!copied) {
        try {
          navigator.clipboard?.writeText(area.value);
          copied = true;
        } catch (e) {}
      }
      try { console.log(area.value); } catch (e) {}
      flashStatusHint(copied ? '诊断信息已复制，可直接粘贴' : '复制被浏览器拦下：文本已全选，按 Ctrl+C');
    });

    modal.querySelector('#setting-diag')?.addEventListener('focus', e => {
      if (!e.target.value) e.target.value = buildFloorReport(STATE.currentMsgId);
    });

    modal.querySelector('#btn-clear-whitelist')?.addEventListener('click', () => {
      const area = modal.querySelector('#setting-whitelist');
      if (area) {
        area.value = '';
        area.focus();
        syncCurrentChips();
      }
    });

    modal.querySelector('#btn-clear-blacklist')?.addEventListener('click', () => {
      const area = modal.querySelector('#setting-blacklist');
      if (area) {
        area.value = '';
        area.focus();
        syncCurrentChips();
      }
    });

    modal.querySelector('#btn-restore-blacklist')?.addEventListener('click', () => {
      const area = modal.querySelector('#setting-blacklist');
      if (area) {
        area.value = DEFAULT_TAG_BLACKLIST.join(', ');
        syncCurrentChips();
      }
    });

    modal.querySelectorAll('.tb-wl-chip').forEach(chip => {
      chip.addEventListener('click', () => {
        const tag = chip.getAttribute('data-tag');
        const area = modal.querySelector('#setting-whitelist');
        if (!tag || !area) return;
        const curTags = parseTags(area.value);
        if (!curTags.includes(tag)) {
          curTags.push(tag);
          area.value = curTags.join(', ');
          syncCurrentChips();
        }
      });
    });

    modal.querySelectorAll('.tb-bl-chip').forEach(chip => {
      chip.addEventListener('click', () => {
        const tag = chip.getAttribute('data-tag');
        const area = modal.querySelector('#setting-blacklist');
        if (!tag || !area) return;
        const curTags = parseTags(area.value);
        if (!curTags.includes(tag)) {
          curTags.push(tag);
          area.value = curTags.join(', ');
          syncCurrentChips();
        }
      });
    });

    syncCurrentChips();

    modal.querySelector('#btn-reset-settings')?.addEventListener('click', () => {
      const wlArea = modal.querySelector('#setting-whitelist');
      if (wlArea) wlArea.value = DEFAULT_TAG_WHITELIST.join(', ');
      const blArea = modal.querySelector('#setting-blacklist');
      if (blArea) blArea.value = DEFAULT_TAG_BLACKLIST.join(', ');
      const wlEnable = modal.querySelector('#setting-enable-whitelist');
      if (wlEnable) wlEnable.checked = true;
      const strictWl = modal.querySelector('#setting-strict-whitelist');
      if (strictWl) strictWl.checked = true;
      const charMode = modal.querySelector('#setting-charmode');
      if (charMode) charMode.value = 'compact';
      const minMode = modal.querySelector('#setting-minimal-mode');
      if (minMode) minMode.checked = false;
      const userMsg = modal.querySelector('#setting-show-user-messages');
      if (userMsg) userMsg.checked = false;
      const actions = modal.querySelector('#setting-filter-actions');
      if (actions) actions.checked = false;
      const privacy = modal.querySelector('#setting-privacy-mode');
      if (privacy) privacy.checked = false;
      const mode = modal.querySelector('#setting-filtermode');
      if (mode) mode.value = 'pure';
      const barW = modal.querySelector('#setting-barwidth');
      if (barW) barW.value = '840';
      const deskSync = modal.querySelector('#setting-enable-desktopsync');
      if (deskSync) deskSync.checked = false;
      const bridgeToken = modal.querySelector('#setting-bridge-token');
      if (bridgeToken) bridgeToken.value = '';
      syncCurrentChips();
    });

    modal.querySelector('#btn-reconnect-desktop')?.addEventListener('click', () => {
      const deskSync = modal.querySelector('#setting-enable-desktopsync');
      if (deskSync) deskSync.checked = true;
      CONFIG.enableDesktopSync = true;
      saveCurrentConfig();
      flashStatusHint('正在连接本地桌面端 127.0.0.1:18899...');
      initDesktopBridge(true);
    });

    modal.querySelector('#btn-save-settings')?.addEventListener('click', () => {
      const wlArea = modal.querySelector('#setting-whitelist');
      const blArea = modal.querySelector('#setting-blacklist');
      const wlEnable = modal.querySelector('#setting-enable-whitelist');
      const strictWl = modal.querySelector('#setting-strict-whitelist');
      const charMode = modal.querySelector('#setting-charmode');
      const minMode = modal.querySelector('#setting-minimal-mode');
      const userMsg = modal.querySelector('#setting-show-user-messages');
      const actions = modal.querySelector('#setting-filter-actions');
      const privacy = modal.querySelector('#setting-privacy-mode');
      const mode = modal.querySelector('#setting-filtermode');
      const barW = modal.querySelector('#setting-barwidth');
      const deskSync = modal.querySelector('#setting-enable-desktopsync');

      if (wlEnable) CONFIG.enableWhitelist = wlEnable.checked;
      if (strictWl) CONFIG.strictWhitelist = strictWl.checked;
      if (charMode) CONFIG.charNameMode = charMode.value;
      if (minMode) CONFIG.minimalMode = minMode.checked;
      if (privacy) CONFIG.privacyMode = privacy.checked;
      if (userMsg) CONFIG.showUserMessages = userMsg.checked;
      if (barW && barW.value !== barW.defaultValue && isBarWidth(barW.valueAsNumber)) {
        CONFIG.barWidth = barW.valueAsNumber;
        CONFIG.barWidthPending = true;
      }

      if (wlArea) {
        const list = parseTags(wlArea.value);
        CONFIG.tagWhitelist = list.length > 0 ? list : [...DEFAULT_TAG_WHITELIST];
      }

      if (blArea) {
        const list = parseTags(blArea.value);
        // 用户清空黑名单也是一种明确选择：原样保存空数组，不再偷偷恢复默认项
        CONFIG.tagBlacklist = list;
      }

      if (actions) CONFIG.filterActions = actions.checked;
      if (mode) CONFIG.filterMode = mode.value;

      const tokenInput = modal.querySelector('#setting-bridge-token');
      const tokenChanged = tokenInput && tokenInput.value.trim().slice(0, 128) !== CONFIG.bridgeToken;
      if (tokenInput) CONFIG.bridgeToken = tokenInput.value.trim().slice(0, 128);

      if (deskSync) {
        const oldState = CONFIG.enableDesktopSync;
        CONFIG.enableDesktopSync = deskSync.checked;
        if (!oldState && CONFIG.enableDesktopSync) {
          initDesktopBridge(true);
        } else if (oldState && !CONFIG.enableDesktopSync) {
          stopDesktopBridge();
        } else if (CONFIG.enableDesktopSync && tokenChanged) {
          stopDesktopBridge();
          initDesktopBridge(true);
        }
      }

      saveCurrentConfig();
      closeSettingsModal();
      flashStatusHint('设置已保存并生效');
      refreshLatestMessage(true);
    });
  }

  function closeSettingsModal() {
    STATE.isSettingsOpen = false;
    const topDoc = getSafeTopDoc();
    const modal = topDoc?.getElementById('st-thief-standalone-settings-modal');
    if (modal) {
      modal.remove();
    }
  }


export {
  escapeHtml,
  openSettingsModal,
  closeSettingsModal
};
