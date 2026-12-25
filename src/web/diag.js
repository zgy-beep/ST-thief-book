/**
 * 现场诊断报告：把"这一层到底为什么没有正文"一次性摊开，方便直接复制。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG, STATE } from './state.js';
import { VERSION } from './version.js';
import { pickMessageText, inspectFloor } from './tavern.js';
import { filterThinkingAndTags, recoverVisibleText, findDominantBlacklistTag, filterBlacklisted,
         describeBlockEvents } from './engine/filter.js';

  // 标签形状扫描：ASCII 与中文标签名都算，用于把原文结构摊成一行
  const DIAG_TAG_RE = /<\/?[A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5~:.\-]*(?:\s[^<>]{0,80})?\/?>/g;

  function tagSequence(raw, limit = 60) {
    const out = [];
    let hit;
    DIAG_TAG_RE.lastIndex = 0;
    while ((hit = DIAG_TAG_RE.exec(raw)) && out.length < limit) {
      out.push(hit.index + ':' + hit[0].slice(0, 28));
    }
    return out.join('  ');
  }

  /** 统计某个标签在原文里开/闭各出现多少次——开闭不平衡就是"正文被连带截断"的典型现场 */
  function countTag(raw, tag) {
    const name = String(tag).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const open = (raw.match(new RegExp('<' + name + '(?=[\\s>/])', 'gi')) || []).length;
    const close = (raw.match(new RegExp('</' + name, 'gi')) || []).length;
    return { open, close };
  }

  function readFloorMsg(id) {
    try {
      const got = typeof getChatMessages === 'function' ? getChatMessages(id, { include_swipes: true }) : null;
      return got && got[0] ? got[0] : null;
    } catch (e) {
      return null;
    }
  }

  function buildFloorReport(floorId, opts) {
    const skipScan = !!(opts && opts.skipScan);
    const lastId = typeof getLastMessageId === 'function' ? getLastMessageId() : -1;
    const parsed = parseInt(floorId, 10);
    const id = Number.isNaN(parsed) ? STATE.currentMsgId : parsed;
    const lines = [];

    lines.push(`=== ST-Thief-Book 诊断 v${VERSION} ===`);
    lines.push(`时间: ${new Date().toLocaleString()}`);
    lines.push(`聊天: ${STATE.chatId || '(未识别)'}    最后一楼: #${lastId}`);
    lines.push(`当前显示: #${STATE.currentMsgId} 第 ${STATE.currentSentenceIndex + 1}/${STATE.sentences.length} 句  followLatest=${STATE.followLatest} isGenerating=${STATE.isGenerating}`);
    lines.push(`配置: 白名单=${CONFIG.enableWhitelist} 过滤模式=${CONFIG.filterMode} 过滤动作=${CONFIG.filterActions} 显示用户消息=${CONFIG.showUserMessages}`);
    lines.push(`黑名单(${CONFIG.tagBlacklist.length}): ${CONFIG.tagBlacklist.join(', ')}`);
    lines.push(`白名单(${CONFIG.tagWhitelist.length}): ${CONFIG.tagWhitelist.join(', ')}`);

    if (Number.isNaN(id) || id < 0) {
      lines.push('');
      lines.push('（当前没有可诊断的楼层：会话为空或尚未同步）');
      return lines.join('\n');
    }

    const msg = readFloorMsg(id);
    if (!msg) {
      lines.push('');
      lines.push(`第 #${id} 楼读取失败（getChatMessages 返回空）`);
      return lines.join('\n');
    }

    const raw = pickMessageText(msg);
    const strict = filterThinkingAndTags(raw, id);
    const recovered = recoverVisibleText(raw);
    const blockedBy = strict.trim() || recovered.trim() ? '' : findDominantBlacklistTag(raw);
    const tier = strict.trim() ? 'strict' : recovered.trim() ? 'recovered' : 'empty';

    lines.push('');
    lines.push(`--- 第 #${id} 楼 ---`);
    lines.push(`role=${msg.role} is_user=${!!msg.is_user} swipe_id=${msg.swipe_id} swipes=${Array.isArray(msg.swipes) ? msg.swipes.length : '-'} name=${msg.name || '-'}`);
    lines.push(`rawLength=${raw.length}  strictLength=${strict.length}  recoveredLength=${recovered.length}`);
    lines.push(`tier=${tier}  blockedBy=${blockedBy || '(无)'}`);

    if (blockedBy) {
      const c = countTag(raw, blockedBy);
      const unbalance = c.open !== c.close ? `  ⚠ 开闭不平衡（开 ${c.open} / 闭 ${c.close}），正文可能被连带截断` : '';
      lines.push(`  → <${blockedBy}> 开 ${c.open} 次 / 闭 ${c.close} 次${unbalance}`);
    }

    const trayEnd = (() => {
      try { return filterBlacklisted(raw).end; } catch (e) { return raw.length; }
    })();
    if (trayEnd > 0 && trayEnd < raw.length) {
      lines.push('  ⚠ 黑名单剥离只保留前 ' + trayEnd + ' 字，之后的正文被判为不可见');
      // 事件表比"原文切片"可靠：这里的下标是过滤后文本的坐标，切原文会错位
      const events = describeBlockEvents(raw, 40)
        .map(ev => ev.at + (ev.kind === 'open' ? '+' : '-') + ev.name + (ev.phantom ? '(转义)' : ''))
        .join('  ');
      lines.push('  标签事件: ' + (events || '(无)'));
    }

    lines.push('');
    lines.push('--- 标签序列（位置:标签，前 60 个）---');
    lines.push(tagSequence(raw) || '(无标签)');

    lines.push('');
    lines.push('--- 原文头部 240 字 ---');
    lines.push(raw.slice(0, 240).replace(/\n/g, '\\n'));
    lines.push('--- 原文尾部 240 字 ---');
    lines.push(raw.slice(-240).replace(/\n/g, '\\n'));
    lines.push('--- 抽出的正文头部 160 字 ---');
    lines.push(((strict || recovered) || '').slice(0, 160).replace(/\n/g, '\\n') || '(空)');

    // 最近楼层扫描：解释"为什么跟随最新会停在更早的楼层"
    const span = 14;
    if (skipScan) return lines.join('\n');
    lines.push('');
    lines.push(`--- 最近 ${span + 1} 层可读性（#${lastId} 起往前）---`);
    for (let i = lastId; i >= Math.max(0, lastId - span); i--) {
      let info = null;
      try { info = inspectFloor(i); } catch (e) { info = null; }
      if (!info || !info.ok) {
        lines.push(`#${i} <读取失败>`);
        continue;
      }
      const mark = i === id ? ' ←当前诊断' : (i === STATE.currentMsgId ? ' ←摸鱼条显示' : '');
      const tagHint = info.tier === 'empty' && info.tags && info.tags.length
        ? ' tags=' + info.tags.slice(0, 12).join('')
        : '';
      const headHint = info.tier === 'empty' && info.rawHead
        ? ' head=' + JSON.stringify(info.rawHead.slice(0, 60))
        : '';
      const cutHint = info.rawAtEnd
        ? '\n    atEnd=' + JSON.stringify(info.rawAtEnd)
        : '';
      lines.push(`#${i} ${info.tier}${info.blockedBy ? ' blockedBy=' + info.blockedBy : ''}`
        + ` raw=${info.rawLength} strict=${info.strictLength} recovered=${info.recoveredLength} end=${info.visibleEnd}`
        + ` role=${info.role || '-'}${info.is_user ? '(user)' : ''}${tagHint}${headHint}${mark}${cutHint}`);
    }
    if (lastId > id) {
      lines.push(`（#${id + 1}–#${lastId} 全部不可读时，跟随最新只能停在第 #${id} 楼）`);
    }

    // 单独诊断的是旧楼层时，顺手把"最后一楼"的完整详情也带上，省一次来回
    if (!skipScan && lastId !== id && lastId >= 0) {
      const sub = buildFloorReport(lastId, { skipScan: true }).split('\n');
      const bodyStart = sub.findIndex(line => line.startsWith('--- 第 #'));
      if (bodyStart > 0) lines.push('', `=== 最后一楼 #${lastId} 详情 ===`, ...sub.slice(bodyStart));
    }

    return lines.join('\n');
  }

  /** 控制台一键诊断：STThiefBook.diagnose() / STThiefBook.diagnose(767) */
  function describeFloor(floorId) {
    const report = buildFloorReport(floorId);
    try {
      console.log('%c[ST-Thief-Book] 诊断报告（可整段复制）', 'color:#4ec9b0;font-weight:bold');
      console.log(report);
    } catch (e) {}
    return report;
  }


export {
  buildFloorReport,
  describeFloor,
  countTag,
  tagSequence
};
