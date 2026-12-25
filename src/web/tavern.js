/**
 * 楼层读取、会话切换、阅读位置恢复与桌面同步入口。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, STATE } from './state.js';
import { filterThinkingAndTags, extractReplyChoices, recoverVisibleText, findDominantBlacklistTag,
         filterBlacklisted, bodiesFromClosedContainers, isThinkingTag, whitelistMatches } from './engine/filter.js';
import { splitIntoSentences } from './engine/sentences.js';
import { flashStatusHint } from './host.js';
import { syncToDesktop } from './bridge.js';

  // 数据同步与楼层读取
  // ------------------------------------------------------------------------------------
  function getActiveChatId() {
    if (typeof SillyTavern === 'undefined') return null;
    const id = SillyTavern.getCurrentChatId?.() || SillyTavern.chatId;
    if (typeof id !== 'string' || !id) return null;
    const owner = SillyTavern.groupId ? `group:${SillyTavern.groupId}` : `character:${SillyTavern.characterId ?? ''}`;
    return `${owner}/${id}`;
  }

  function lastFloorId() {
    return typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
  }

  /**
   * 一层的正文原文。带 include_swipes 的桥接只回 swipes / swipe_id，不回 message，
   * 所以按"当前消息页 → message → mes"的顺序取第一份非空文本；绝不跨页兜底（会读到被弃用的草稿页）。
   */
  function pickMessageText(msg) {
    if (!msg || typeof msg !== 'object') return '';
    const page = Number.isInteger(msg.swipe_id) ? msg.swipe_id : 0;
    const candidates = [Array.isArray(msg.swipes) ? msg.swipes[page] : undefined, msg.message, msg.mes];
    for (const candidate of candidates) {
      if (typeof candidate === 'string' && candidate.trim()) return candidate;
    }
    return '';
  }

  function isUserFloor(msg) {
    return !!msg && (msg.is_user === true || msg.role === 'user');
  }

  // 正在流式生成的那一层不做兜底：思考块可能还没闭合，避免把推理内容当正文推上摸鱼条
  function isLiveFloor(id) {
    return STATE.isGenerating && id === lastFloorId();
  }

  // 白名单只捞到"渣"（低于这个字数）就认为它命中的是空壳容器，改走兜底
  const THIN_EXTRACTION_CHARS = 30;

  function floorText(rawText, id) {
    if (!rawText) return '';
    const strict = filterThinkingAndTags(rawText, id);
    if (isLiveFloor(id)) return strict;
    if (CONFIG.strictWhitelist !== false) {
      // 严格白名单模式（默认）：
      // 1) 白名单容器里有非空正文 → 这就是唯一结果，哪怕只有一两个字也不降级；
      // 2) 白名单容器命中但为空（如 <content></content>）→ 尊重容器边界，不回退全文；
      // 3) 完全没命中任何白名单容器 → 回退到遮罩后的可见正文（黑名单仍生效）。
      if (strict.trim()) return strict;
      if (CONFIG.enableWhitelist && whitelistMatches(rawText)) return '';
      const recovered = recoverVisibleText(rawText);
      if (recovered.trim()) {
        console.warn(`[ST-Thief-Book] 第 #${id} 楼白名单未命中正文，已忽略白名单兜底显示（黑名单仍生效）`);
        return recovered;
      }
      return strict;
    }
    const thin = strict.trim().length < THIN_EXTRACTION_CHARS;
    // 旧行为：白名单命中且有实质正文 → 直接用它
    if (strict.trim() && !thin) return strict;
    // 优先信"完整闭合的白名单容器"：它是用户显式声明的正文位置，
    // 比一个可能落进思考内容里的截断点可靠（#767 就是靠截断点把思考当正文放出来了）
    const containers = bodiesFromClosedContainers(rawText);
    if (containers.length > strict.trim().length) {
      console.warn(`[ST-Thief-Book] 第 #${id} 楼白名单只捞到 ${strict.trim().length} 字，已改取闭合容器正文（黑名单仍生效）`);
      return containers;
    }
    // 再退一步：忽略白名单、黑名单照旧的可见正文
    const recovered = recoverVisibleText(rawText);
    if (recovered.trim() && recovered.trim().length > strict.trim().length) {
      console.warn(`[ST-Thief-Book] 第 #${id} 楼白名单未命中正文，已忽略白名单兜底显示（黑名单仍生效）`);
      return recovered;
    }
    return strict;
  }

  function floorAt(id) {
    if (!Number.isInteger(id) || id < 0) return null;
    const [msg] = getChatMessages(id, { include_swipes: true }) || [];
    return msg || null;
  }

  /**
   * 一层楼的状态：missing(不存在) / user(被配置隐藏的用户楼层) / empty(没有正文) / ok(可读)。
   * 把"用户楼层被配置跳过"和"这层真的没有正文"分开，翻楼提示才不会误报；
   * empty 时还会给出 blockedBy：整层被哪个黑名单标签包住了（没有则空串）。
   */
  function floorState(id, includeHiddenUser = false) {
    const msg = floorAt(id);
    if (!msg) return { id, msg: null, text: '', reason: 'missing', blockedBy: '' };
    if (!includeHiddenUser && !CONFIG.showUserMessages && isUserFloor(msg)) {
      return { id, msg, text: '', reason: 'user', blockedBy: '' };
    }
    const raw = pickMessageText(msg);
    const text = floorText(raw, id);
    if (text) return { id, msg, text, reason: 'ok', blockedBy: '' };
    const blockedBy = raw ? findDominantBlacklistTag(raw) : '';
    return { id, msg, text: '', reason: 'empty', blockedBy, rawLength: raw.length };
  }

  // 可读楼层 = 这一层存在 + 按配置可见 + 过滤后还有正文
  function readableFloor(id) {
    const floor = floorState(id);
    return floor.reason === 'ok' ? floor : null;
  }

  function readableMessage(id) {
    const floor = readableFloor(id);
    return floor ? floor.msg : null;
  }

  function latestReadableFloor(lastId) {
    for (let id = lastId; id >= 0; id--) {
      const floor = readableFloor(id);
      if (floor) return floor;
    }
    return null;
  }

  function latestReadableMessage(lastId) {
    const floor = latestReadableFloor(lastId);
    return floor ? { id: floor.id, msg: floor.msg } : null;
  }

  function refreshLatestMessage(keepFloor = false, reset = false) {
    try {
      const chatId = getActiveChatId();
      if (reset || (chatId !== null && chatId !== STATE.chatId)) {
        STATE.chatId = chatId;
        reset = true;
      }
      if (reset) {
        clearTimeout(STATE.streamRenderTimer);
        STATE.streamRenderTimer = null;
        STATE.followLatest = true;
        STATE.isGenerating = false;
        STATE.generation = null;
        STATE.generationStatus = 'idle';
        STATE.generationRetry = null;
      }
      const lastId = lastFloorId();
      const previousFloor = STATE.currentMsgId;
      const previousIndex = STATE.currentSentenceIndex;
      const current = !reset && keepFloor && previousFloor >= 0 && previousFloor <= lastId
        ? readableFloor(previousFloor) : null;
      const target = current || (lastId >= 0 ? latestReadableFloor(lastId) : null);
      if (!target) {
        STATE.currentMsgId = -1;
        STATE.currentSentenceIndex = 0;
        STATE.sentences = ['（当前会话暂无消息）'];
        STATE.replyChoices = [];
        STATE.characterName = typeof SillyTavern !== 'undefined' ? SillyTavern.name2 || 'AI' : 'AI';
        STATE.followLatest = true;
        if (!tryRestoreDesktopPosition(lastId, 'first')) syncToDesktop('first');
        return;
      }
      if (!current) STATE.followLatest = true;
      loadMessageFloor(target.msg, target.id, target.text, target.blockedBy);
      if (!reset && previousFloor === target.id) {
        STATE.currentSentenceIndex = Math.min(previousIndex, STATE.sentences.length - 1);
      }

      const pageEdge = reset || target.id !== previousFloor ? 'first' : undefined;
      if (!tryRestoreDesktopPosition(lastId, pageEdge)) syncToDesktop(pageEdge);
    } catch (err) {
      console.warn('[ST-Thief-Book] 读取最新消息异常:', err);
    }
  }

  function refreshFollowingMessage() {
    refreshLatestMessage(!STATE.followLatest);
  }

  function changeMessageFloor(delta, fromFloor, floorRequest, quiet = false) {
    try {
      if (fromFloor !== undefined && fromFloor !== STATE.currentMsgId) {
        if (floorRequest !== undefined) syncToDesktop(undefined, floorRequest);
        return;
      }
      STATE.pendingResume = null;
      const lastId = lastFloorId();
      const step = Math.sign(delta);
      if (!step) return;
      let skipped = 0;
      let blankEdge = -1;
      for (let targetId = STATE.currentMsgId + step; targetId >= 0 && targetId <= lastId; targetId += step) {
        const floor = floorState(targetId);
        if (floor.reason === 'missing' || floor.reason === 'user') continue;
        if (floor.reason === 'empty') {
          skipped++;
          blankEdge = targetId;
          continue;
        }
        loadMessageFloor(floor.msg, targetId, floor.text, floor.blockedBy);
        STATE.followLatest = targetId === latestReadableFloor(lastId)?.id;
        if (step < 0) {
          STATE.currentSentenceIndex = STATE.sentences.length - 1;
        }
        syncToDesktop(step < 0 ? 'last' : 'first', floorRequest);
        if (skipped > 0 && !quiet) flashStatusHint(`已跳过 ${skipped} 个没有正文的楼层`);
        return;
      }
      // 前方一层正文都没有：退到方向上最后一个存在的楼层并明确标注，别让翻页彻底没有反应
      const blankMsg = blankEdge >= 0 ? floorAt(blankEdge) : null;
      if (blankMsg) {
        loadMessageFloor(blankMsg, blankEdge, '', floorState(blankEdge).blockedBy);
        STATE.followLatest = false;
        if (step < 0) STATE.currentSentenceIndex = Math.max(0, STATE.sentences.length - 1);
        syncToDesktop(step < 0 ? 'last' : 'first', floorRequest);
        if (!quiet) {
          flashStatusHint(`${step > 0 ? '后面' : '前面'} ${skipped} 层都没有可读正文，已停在第 #${blankEdge} 层`);
        }
        return;
      }
      if (floorRequest !== undefined) syncToDesktop(undefined, floorRequest);
      if (!quiet) {
        const edge = step > 0 ? '最后一楼' : '第一楼';
        flashStatusHint(skipped ? `已到${edge}（跳过 ${skipped} 个没有正文的楼层）` : `已到${edge}`);
      }
    } catch (e) {
      console.error('[ST-Thief-Book] 切换楼层失败:', e);
    }
  }

  /**
   * 没有正文时给摸鱼条的占位文案。
   * 纯思考楼层被黑名单隐藏是正常行为，不能写成"正文被黑名单吃掉"，否则用户会以为名单配错了。
   */
  function emptyFloorNote(targetId, blockedBy) {
    if (!blockedBy) return `（第 #${targetId} 楼没有可读正文）`;
    if (isThinkingTag(blockedBy)) {
      return `（第 #${targetId} 楼只有思考/推理内容 <${blockedBy}>，没有正文）`;
    }
    return `（第 #${targetId} 楼没有可读正文：整层在 <${blockedBy}> 里，已按黑名单隐藏）`;
  }

  /**
   * 恢复阅读位置时挑一个真正能读的楼层。
   * 保存点可能正好落在"生成到一半只有思考""空消息""整层面板"的楼层上；
   * 直接跳过去会让摸鱼条永久停在占位文案上，还会被当成新的保存点写回去（越陷越深）。
   * 所以保存点没正文时改跳最近的可读楼层：后面有正文就跟随最新，没有就退回前面最后一个可读楼层。
   */
  function resumeTargetFloor(lastId, savedFloor) {
    const target = Math.max(0, Math.min(parseInt(savedFloor, 10) || 0, Math.max(lastId, 0)));
    const saved = readableFloor(target);
    if (saved) return { floor: saved, moved: false };
    return { floor: lastId >= 0 ? latestReadableFloor(lastId) : null, moved: true };
  }

  // 同一层只提醒一次：空楼层在流式生成时会反复经过，别把控制台刷爆
  const EMPTY_FLOOR_LOGS = new Set();

  function noteEmptyFloor(id, blockedBy, rawText) {
    const key = `${id}|${blockedBy}|${rawText ? rawText.length : 0}`;
    if (EMPTY_FLOOR_LOGS.has(key)) return;
    EMPTY_FLOOR_LOGS.add(key);
    try {
      console.warn(`[ST-Thief-Book] 第 #${id} 楼无可读正文（blockedBy=${blockedBy || '空消息'}）`
        + `——要完整报告请在控制台执行：STThiefBook.diagnose(${id})`);
    } catch (e) {}
  }

  function loadMessageFloor(msg, targetId, preparedText, blockedBy = '') {
    const rawText = pickMessageText(msg);
    const text = typeof preparedText === 'string' ? preparedText : floorText(rawText, targetId);
    const blankNote = emptyFloorNote(targetId, blockedBy);
    if (!text) noteEmptyFloor(targetId, blockedBy, rawText);
    STATE.sentences = text ? splitIntoSentences(text) : [blankNote];
    STATE.replyChoices = msg.role === 'user' || msg.is_user ? [] : extractReplyChoices(rawText);
    STATE.currentMsgId = targetId;
    STATE.currentSentenceIndex = 0;
    STATE.characterName = msg.name || (typeof SillyTavern !== 'undefined' ? SillyTavern.name2 : 'AI');
    STATE.userName = typeof SillyTavern !== 'undefined' ? SillyTavern.name1 : 'User';
  }

  function tryRestoreDesktopPosition(lastId, pageEdge) {
    const saved = STATE.pendingResume;
    if (!saved || (typeof saved.chatId === 'string' && STATE.chatId === null)) return false;
    if (typeof saved.chatId === 'string' && saved.chatId !== STATE.chatId) {
      STATE.pendingResume = null;
      syncToDesktop(pageEdge, null, saved.floor);
      return true;
    }
    if (lastId < 0) return false;
    STATE.pendingResume = null;
    const { floor: target, moved } = resumeTargetFloor(lastId, saved.floor);
    if (!target) {
      // 整个会话都没有可读正文：先回执 resume（桌面端才不会一直等），再如实进入空状态
      STATE.currentMsgId = -1;
      STATE.currentSentenceIndex = 0;
      STATE.sentences = ['（当前会话暂无消息）'];
      STATE.replyChoices = [];
      STATE.followLatest = true;
      syncToDesktop(pageEdge, null, saved.floor);
      return true;
    }
    if (!moved) {
      jumpToMessageFloor(saved.floor, saved.curIdx, saved.floor);
      return true;
    }
    // 保存点没正文：跳到最近可读楼层，并明确告诉用户位置被挪了（不悄悄改）
    flashStatusHint(`上次停的第 #${saved.floor} 楼没有可读正文，已切到第 #${target.id} 楼`);
    jumpToMessageFloor(target.id, undefined, saved.floor);
    return true;
  }

  /**
   * 回到最新：桌面端右键「回到最新楼层」和 / 恢复跟随都走这里。
   * 最新楼层没正文时 latestReadableFloor 会自然回溯到上一个可读楼层，不会停在占位文案上。
   */
  function followLatestMessage() {
    try {
      STATE.pendingResume = null;
      STATE.followLatest = true;
      refreshLatestMessage(false, false);
      const lastId = lastFloorId();
      const floor = STATE.currentMsgId;
      if (floor >= 0 && floor < lastId) flashStatusHint(`最新 ${lastId - floor} 层没有可读正文，已停在第 #${floor} 楼`);
      else if (floor >= 0) flashStatusHint(`已回到最新楼层 #${floor}`);
      else flashStatusHint('当前会话暂无消息');
    } catch (e) {
      console.error('[ST-Thief-Book] 回到最新楼层失败:', e);
    }
  }

  function restoreDesktopPosition(data) {
    STATE.pendingResume = data;
    refreshLatestMessage(true);
  }

  function jumpToMessageFloor(targetFloor, sentenceIdx, resumeFloor = null) {
    try {
      if (resumeFloor === null) STATE.pendingResume = null;
      const lastId = lastFloorId();
      let targetId = parseInt(targetFloor, 10);
      if (isNaN(targetId)) return;
      if (targetId < 0) targetId = 0;
      if (targetId > lastId) targetId = lastId;

      const msg = floorAt(targetId);
      if (!msg) {
        if (resumeFloor === null) flashStatusHint(`未找到第 #${targetId} 楼`);
        else syncToDesktop(undefined, null, resumeFloor);
        return;
      }

      // 指名跳转就停在指定楼层：即使这层没有正文，也如实标注，绝不悄悄把人挪到别处
      const state = floorState(targetId, true);
      loadMessageFloor(msg, targetId, state.text, state.blockedBy);
      STATE.followLatest = targetId === latestReadableFloor(lastId)?.id;
      // 可选句序（1 起）：桌面端重启恢复阅读位置时传入；缺省回第一句
      const idx = parseInt(sentenceIdx, 10);
      STATE.currentSentenceIndex = isNaN(idx) ? 0 : Math.max(0, Math.min(STATE.sentences.length - 1, idx - 1));

      syncToDesktop(isNaN(idx) ? 'first' : undefined, null, resumeFloor);
      if (resumeFloor === null) {
        const note = !state.blockedBy
          ? `第 #${targetId} 楼没有可读正文（空消息）`
          : isThinkingTag(state.blockedBy)
            ? `第 #${targetId} 楼只有思考/推理内容，没有正文`
            : `第 #${targetId} 楼整层在 <${state.blockedBy}> 里，已按黑名单隐藏`;
        flashStatusHint(state.text ? `已跳转至第 #${targetId} 楼` : note);
      }
    } catch (e) {
      console.error('[ST-Thief-Book] 跳转楼层失败:', e);
    }
  }

  /**
   * 排障用：在酒馆控制台执行 STThiefBook.inspectFloor(767) 就能看到
   * 这一层到底有没有原文、被哪一步吃掉了（严格过滤 / 兜底 / 真的空）。
   */
  function inspectFloor(floorId) {
    const targetId = parseInt(floorId, 10);
    if (isNaN(targetId)) return { ok: false, reason: 'invalid-floor' };
    const msg = floorAt(Math.max(0, targetId));
    if (!msg) return { ok: false, reason: 'not-found', floor: targetId };
    const raw = pickMessageText(msg);
    const strict = filterThinkingAndTags(raw, targetId);
    // 两个都要算：只算一个会让报告里另一个恒为 0，误判成"兜底没内容"
    const recovered = recoverVisibleText(raw);
    const blockedBy = strict.trim() || recovered.trim() ? '' : findDominantBlacklistTag(raw);
    return {
      ok: true,
      floor: targetId,
      role: msg.role,
      is_user: isUserFloor(msg),
      visible: !isUserFloor(msg) || CONFIG.showUserMessages,
      rawLength: raw.length,
      strictLength: strict.length,
      recoveredLength: recovered.length,
      // 两级：strict(白名单+黑名单) → recovered(忽略白名单、黑名单照旧)；blockedBy 说明整层被谁吃掉
      tier: strict.trim() ? 'strict' : recovered.trim() ? 'recovered' : 'empty',
      // 黑名单剥离后"可见前缀"有多长：等于它在哪一位被截断，排畸形的关键数
      visibleEnd: (() => {
        try { return filterBlacklisted(raw).end; } catch (e) { return -1; }
      })(),
      // 截断点前后各 120 字：畸形标签就藏在这里
      rawAtEnd: (() => {
        try {
          const end = filterBlacklisted(raw).end;
          if (!(end > 0) || end >= raw.length) return '';
          return raw.slice(Math.max(0, end - 120), Math.min(raw.length, end + 120));
        } catch (e) { return ''; }
      })(),
      blockedBy,
      readable: !!(strict.trim() || recovered.trim()),
      // 带位置：定位截断点靠它（0:<think 12:<think_nya …）
      tags: (() => {
        const re = /<\/?[A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5~:.\-]*(?:\s[^<>]{0,60})?\/?>/g;
        const list = [];
        let hit;
        while ((hit = re.exec(raw)) && list.length < 16) list.push(hit.index + ':' + hit[0].slice(0, 20));
        return list;
      })(),
      rawHead: raw.slice(0, 160)
    };
  }


export {
  getActiveChatId,
  pickMessageText,
  readableMessage,
  readableFloor,
  floorState,
  latestReadableMessage,
  latestReadableFloor,
  resumeTargetFloor,
  emptyFloorNote,
  refreshLatestMessage,
  refreshFollowingMessage,
  followLatestMessage,
  changeMessageFloor,
  loadMessageFloor,
  tryRestoreDesktopPosition,
  restoreDesktopPosition,
  jumpToMessageFloor,
  inspectFloor
};
