/**
 * 智能小说断句：强标点断句 + 软标点切短句。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG } from '../state.js';

  // ------------------------------------------------------------------------------------
  // 智能小说断句引擎
  // ------------------------------------------------------------------------------------
  function splitIntoSentences(text) {
    if (!text || typeof text !== 'string') return ['(暂无消息)'];

    const content = text.trim();
    if (!content) return ['(无对白内容)'];

    // 保持句序与浏览器视口无关，桌面端按实际宽度分页或截断。
    const lineCapChars = CONFIG.maxSentenceLen;

    // 句子切分：支持在强句末标点（。！？!?；…\n）切分；
    // 当单句较长遇到逗号、顿号、破折号时，自然切分成单行小短句，超长文字顺延在下一行显示，绝不向下撑高窗口
    const rawSegments = content.split(/([。！？!?；…\n]+["”』」]?|[，,、—~～]+)/g);
    const result = [];
    let currentSentence = '';

    function appendSentence() {
      const chars = Array.from(currentSentence.replace(/\r?\n+/g, ' '));
      for (let start = 0; start < chars.length;) {
        let end = Math.min(start + lineCapChars, chars.length);
        if (end < chars.length) {
          for (let p = end; p > end - 8; p--) {
            if (/[，,、 ；;。！？!?—~～…]/.test(chars[p - 1])) {
              end = p;
              break;
            }
          }
        }
        result.push(chars.slice(start, end).join(''));
        start = end;
      }
      currentSentence = '';
    }

    for (const seg of rawSegments) {
      if (!seg) continue;

      currentSentence += seg;

      const isHardPunct = /[。！？!?；…\n]/.test(seg);
      const isSoftPunct = /[，,、—~～]/.test(seg);
      const curLen = currentSentence.trim().length;

      const shouldBreakHard = isHardPunct && curLen >= CONFIG.minSentenceLen;
      const shouldBreakSoft = isSoftPunct && curLen >= Math.max(16, lineCapChars - 10);
      const isOverMax = curLen >= lineCapChars;

      if (shouldBreakHard || shouldBreakSoft || isOverMax) appendSentence();
    }
    appendSentence();

    return result.length > 0 ? result : [content];
  }


export {
  splitIntoSentences
};
