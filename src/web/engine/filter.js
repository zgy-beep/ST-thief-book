/**
 * 白名单提取 + 黑名单剥离 + HTML/实体清洗引擎。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

import { CONFIG } from '../state.js';

  function sanitizeTagList(arr) {
    if (!Array.isArray(arr)) return null;
    const cleaned = arr.slice(0, 100)
      .filter(t => typeof t === 'string')
      .map(t => preDecodeEntities(t).trim().replace(/^[<\[]+\s*\/?|\/?\s*[>\]]+$/g, '').trim().toLowerCase())
      .filter(t => t && t.length <= 64);
    return Array.from(new Set(cleaned));
  }

  const TAG_ENTITIES = {
    lt: '<', gt: '>', quot: '"', apos: "'", amp: '&',
    lsqb: '[', lbrack: '[', rsqb: ']', rbrack: ']'
  };
  const TAG_ENTITY_RE = /&(?:(?:amp|#0*38|#x0*26);)*(lt|gt|quot|apos|amp|lsqb|lbrack|rsqb|rbrack|#0*\d{1,7}|#x0*[\da-f]{1,6});/gi;

  function decodeEntity(entity, name) {
    name = name.toLowerCase();
    if (name[0] !== '#') return TAG_ENTITIES[name];
    const hex = name[1] === 'x';
    const code = Number.parseInt(name.slice(hex ? 2 : 1), hex ? 16 : 10);
    if (code === 0 || code > 0x10FFFF || (code >= 0xD800 && code <= 0xDFFF)) return entity;
    return String.fromCodePoint(code);
  }

  function preDecodeEntities(str) {
    if (!str || typeof str !== 'string') return '';
    return str.replace(TAG_ENTITY_RE, decodeEntity);
  }

  /**
   * 解码实体，同时记下"哪些 < 是从 &lt; 解出来的"。
   *
   * 为什么需要这个标记：卡片的思考内容里经常**引用**格式示例，写成 &lt;options&gt;、&lt;summary&gt;
   * 这类转义形式。解码后它们会变成货真价实的开启标签，把黑名单嵌套深度一层层抬高，
   * 真正的闭合标签只能降一层，深度永远回不到 0 —— 整层被判"未闭合"，正文连带截断。
   * 这些转义标签是引用文字，不该参与结构判定。
   */
  function decodeWithMarks(str) {
    const ltAt = new Set();
    if (!str || typeof str !== 'string') return { text: '', ltAt };
    const re = new RegExp(TAG_ENTITY_RE.source, TAG_ENTITY_RE.flags);
    let out = '';
    let last = 0;
    let hit;
    while ((hit = re.exec(str))) {
      const decoded = decodeEntity(hit[0], hit[1]);
      out += str.slice(last, hit.index);
      if (decoded === '<') ltAt.add(out.length);
      out += decoded;
      last = re.lastIndex;
    }
    out += str.slice(last);
    return { text: out, ltAt };
  }

  function cleanHtmlAndStyles(html) {
    if (!html || typeof html !== 'string') return '';
    let text = html;

    // 1. 彻底剔除样式表与脚本内容（防止 CSS 规则如 .bubble { color: red; } 变为文本！）
    text = stripHtmlNoise(text);
    // 残留的注释定界符去掉、内容保留（里面的标签已经处理过了）
    text = text.replace(/<!--/g, ' ').replace(/-->/g, ' ');

    // 2. 利用 DOMParser 剔除明确的 UI 干扰元素
    if (text.includes('<') || text.includes('&')) {
      try {
        const doc = new DOMParser().parseFromString(text, 'text/html');
        doc.querySelectorAll('style, script, svg, img, video, audio, noscript, iframe, link, meta').forEach(el => el.remove());
        doc.querySelectorAll('.mes_reasoning, .reasoning_block, .thinking, .thinking-block, details, think, thought, reasoning, status').forEach(el => el.remove());
        doc.querySelectorAll('.avatar, .avatar-container, .mes_button_menu, .badge, .extra-badges').forEach(el => el.remove());

        const validSelectors = getFilterRegexes().selector;
        if (validSelectors) {
          try { doc.querySelectorAll(validSelectors).forEach(el => el.remove()); } catch (e) {}
        }

        text = doc.body.innerText || doc.body.textContent || '';
      } catch (e) {
        // DOMParser 降级
      }
    }

    // 3. 解码常见 HTML 实体
    text = preDecodeEntities(text);

    // 4. 剥离残留的标签（替换为空格，保留标签内文字，绝不删字！）
    //    只吃"标签形状"的尖括号：正文里的 `5 < 10 且 10 > 5`、`<3` 这类比较符号/颜文字必须留下。
    text = text.replace(/<\/?[!]?[A-Za-z_][A-Za-z0-9_\-~:.]*(?:\s[^<>]{0,400})?\/?>/g, ' ');

    // 5. 剥离 BBCode 格式化标记如 [b], [/b], [color] 等（保留内容）
    text = text.replace(/\[\/?(?:b|i|u|s|color|size|font)[^\]]*\]/gi, ' ');

    return text.replace(/[ \t\r]+/g, ' ').replace(/\n\s*\n/g, '\n').trim();
  }

  // 样式/脚本/注释合并为单遍扫描；{0,100000}? 上限防恶意未闭合长文引发 O(n²) 回溯
  const HTML_JUNK_RE = /<style[\s\S]{0,100000}?<\/style>|<script[\s\S]{0,100000}?<\/script>|<svg[\s\S]{0,100000}?<\/svg>/gi;

  // 只删"内部不含标签"的注释。
  // 卡片常把收尾标记写成 <!--🔒-->，注释里包着真实的闭合标签；
  // 若按 <!--…--> 整段删除，思考块就永远闭合不了 —— 正文会被整段截断（#767 现场）。
  const HTML_COMMENT_RE = /<!--(?:(?!-->)[^<])*-->/g;

  function stripHtmlNoise(text) {
    if (!text || typeof text !== 'string') return '';
    return text.replace(HTML_JUNK_RE, '').replace(HTML_COMMENT_RE, '');
  }

  // 过滤正则缓存：标签列表不变时直接复用；所有标签合并为 alternation，10 遍扫描替代 标签数×10 遍
  const CHOICE_TAGS = new Set(['options', 'choices', '选项', '可选行动', 'option', 'choice']);
  const _filterCache = {};
  function getFilterRegexes(forChoices = false) {
    const wl = sanitizeTagList(CONFIG.tagWhitelist) || [];
    const blacklist = sanitizeTagList(CONFIG.tagBlacklist) || [];
    // 独立选项面板可读取被正文隐藏的选项，其他黑名单规则仍适用。
    const bl = forChoices ? blacklist.filter(tag => !CHOICE_TAGS.has(tag)) : blacklist;
    const mode = forChoices ? 'choices' : 'body';
    const key = wl.join(',') + '|' + bl.join(',');
    if (_filterCache[mode]?.key === key) return _filterCache[mode];

    const esc = t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    // 长标签优先，避免 think 词干抢先匹配 thinking
    const alt = tags => tags.slice().sort((a, b) => b.length - a.length).map(esc).join('|');
    const wlAlt = alt(wl);
    const blAlt = alt(bl);
    const B = '{0,100000}?';
    const cache = { key, wlXml: null, wlBracket: null, bl: [], blOpen: null, selector: '' };
    if (wlAlt) {
      cache.wlXml = new RegExp('<\\s*(' + wlAlt + ')(?:[\\s:][^>]*)?>([\\s\\S]' + B + ')<\\/\\s*\\1\\s*>', 'gi');
      cache.wlBracket = new RegExp('\\[\\s*(' + wlAlt + ')(?:[\\s:][^\\]]*)?\\]([\\s\\S]' + B + ')\\[\\/\\s*\\1\\s*\\]', 'gi');
    }
    if (blAlt) {
      cache.bl = [
        // 冒号指令型单标签 [system: ...] <system: ...> (system: ...) {system: ...}
        new RegExp('\\[\\s*(?:' + blAlt + ')\\s*[:：][^\\]]*\\]', 'gi'),
        new RegExp('<\\s*(?:' + blAlt + ')\\s*[:：][^>]*>', 'gi'),
        new RegExp('\\(\\s*(?:' + blAlt + ')\\s*[:：][^\\)]*\\)', 'gi'),
        new RegExp('\\{\\s*(?:' + blAlt + ')\\s*[:：][^\\}]*\\}', 'gi'),
        // 自闭合标签 <tag/>
        new RegExp('<\\s*(?:' + blAlt + ')(?:[\\s:][^>]*)?/\\s*>', 'gi')
      ];
      // 成对块扫描用的开/闭标签正则。刻意不用 \1 回引要求同名闭合：
      // 真实卡片经常写 <think_nya>…</think> 这种名字对不上的块，酒馆自己宽松配对照常显示正文，
      // 我们若坚持同名闭合就会配不上，落到"未闭合一路截断"把正文一起吃掉。
      // 闭合名允许带 -_~: 后缀（think 可被 </think_nya>、</think~> 收掉）。
      // 闭合名允许带词尾（think 可被 </thinking>、</think_nya>、</think~> 收掉）。
      const blCloseAlt = bl
        .slice().sort((a, b) => b.length - a.length)
        .map(t => esc(t) + '[\\w\\-~:.]*').join('|');
      cache.blockOpen = new RegExp(
        '<\\s*(?:' + blAlt + ')(?:[\\s:][^>]*)?>'
        + '|\\[\\s*(?:' + blAlt + ')(?:[\\s:][^\\]]*)?\\]', 'gi');
      cache.blockClose = new RegExp(
        '<\\/\\s*(?:' + blCloseAlt + ')(?:[\\s:][^>]*)?>'
        + '|\\[\\/\\s*(?:' + blCloseAlt + ')(?:[\\s:][^\\]]*)?\\]', 'gi');
      cache.blOpen = new RegExp('<\\s*(?:' + blAlt + ')(?:[\\s:][^>]*)?>'
        + '|\\[\\s*(?:' + blAlt + ')(?:[\\s:][^\\]]*)?\\]', 'i');
    }
    cache.selector = bl.filter(t => /^[a-zA-Z_][a-zA-Z0-9_-]*$/.test(t)).join(',');
    _filterCache[mode] = cache;
    return cache;
  }

  // 纯思考/推理类标签：整层被它们包住时要说明"只有思考"，不能说成"正文被黑名单吃掉"
  const THINKING_TAGS = new Set([
    'think', 'thought', 'thinking', 'cot', 'scratchpad', 'reasoning', 'analysis',
    'plan', 'internal_monologue', 'thought_process', 'system_note', 'report_nya~'
  ]);

  function isThinkingTag(tag) {
    return !!tag && THINKING_TAGS.has(String(tag).toLowerCase());
  }

  /**
   * 逐层配对黑名单块并整段删除。
   *
   * 三条硬规则：
   * 1. 任何黑名单开启标签进入块，**任何**黑名单闭合标签都能收一层（不要求同名，容忍 `<x>…</think>`）；
   * 2. 块内内容一律丢弃，嵌套块整块跟着外层一起丢；
   * 3. 到文末仍未闭合 → 从块起点截断，绝不把未闭合块里的字当正文放出去（黑名单是硬约束）。
   *
   * 用 indexOf 式单遍扫描替代 `{0,100000}?` 的惰性量词：既没有长度上限，
   * 也不存在超长文本回溯爆炸。
   */
  function stripBlacklistedBlocks(text, openRe, closeRe, ltAt) {
    if (!openRe || !closeRe) return { text, end: text.length };
    const events = [];
    for (const [re, kind] of [[openRe, 'open'], [closeRe, 'close']]) {
      re.lastIndex = 0;
      let hit;
      while ((hit = re.exec(text))) events.push({ at: hit.index, stop: re.lastIndex, kind });
    }
    events.sort((a, b) => a.at - b.at);

    let out = '';
    let last = 0;
    // 每层块记 { phantom, start }。转义标签必须"成对"处理：
    // 只认转义闭合，会让思考内容里成对的引用标签（&lt;prex&gt;…&lt;/prex&gt;）把真实块提前收掉，
    // 深度被搅乱 → 截断点落进思考内容里 → 兜底把思考当正文（#767 现场）。
    const stack = [];
    let sawClose = false;
    let lastCloseStop = -1;

    for (const ev of events) {
      const phantom = !!(ltAt && ltAt.has(ev.at));
      const topPhantom = stack.length ? stack[stack.length - 1].phantom : false;

      if (ev.kind === 'open') {
        // 真实块里的转义开启 = 引用文字，不开块
        if (phantom && stack.length && !topPhantom) continue;
        if (!stack.length) {
          sawClose = false;
          lastCloseStop = -1;
        }
        stack.push({ phantom, start: ev.at });
        continue;
      }

      if (!stack.length) {
        // 游离闭合标签：前面的正文照常保留，标签本身丢掉
        out += text.slice(last, ev.at);
        last = ev.stop;
        continue;
      }

      if (phantom && !topPhantom) {
        // 转义闭合收不动真实块：不参与结构，但记下"确实闭过"，
        // 整层真没闭合时还能靠它收尾，不至于把后面正文全截掉
        sawClose = true;
        lastCloseStop = ev.stop;
        continue;
      }

      const closing = stack.pop();
      if (!stack.length) {
        out += text.slice(last, closing.start);
        last = ev.stop;
      } else {
        sawClose = true;
        lastCloseStop = ev.stop;
      }
    }

    const outerStart = stack.length ? stack[0].start : 0;
    if (stack.length && sawClose) {
      // 外层没闭、但中途确实闭过（重复开启所致）：按最后一次闭合收块
      out += text.slice(last, outerStart);
      out += text.slice(lastCloseStop);
      return { text: out, end: out.length };
    }
    if (stack.length) {
      // 真的一个闭合都没有：原文保留，只报"可见前缀终点"，由调用方按 end 截断
      out += text.slice(last, outerStart);
      const end = out.length;
      out += text.slice(outerStart);
      return { text: out, end };
    }
    out += text.slice(last);
    return { text: out, end: out.length };
  }

  function filterBlacklisted(content, forChoices = false) {
    // 先在原文上剔掉样式/脚本/注释噪声（解码前做，实体标记的下标才准）
    const source = typeof content === 'string' ? stripHtmlNoise(content) : '';
    // 解码实体（防止 &lt;tag&gt; 绕过黑名单），同时记下哪些 < 是转义来的
    const decoded = decodeWithMarks(source);
    let text = decoded.text;

    const rx = getFilterRegexes(forChoices);

    // 先删除冒号指令型单标签与自闭合标签（它们没有配对问题）
    for (const re of rx.bl) {
      text = text.replace(re, '');
    }

    // 再按开/闭标签逐层配对剥离成对块，避免块里嵌套的白名单容器被提取出来
    const scanned = stripBlacklistedBlocks(text, rx.blockOpen, rx.blockClose, decoded.ltAt);
    text = scanned.text;

    // 剥离 Markdown 思考代码块 ```thought ... ```
    text = text.replace(/```(?:thought|thinking|think|cot|reasoning)[\s\S]*?```/gi, '');

    return { text, end: Math.min(scanned.end, text.length), rx };
  }

  function processWhitelistAndBlacklist(content) {
    const { text, end, rx } = filterBlacklisted(content);
    if (CONFIG.enableWhitelist && rx.wlXml) {
      const matches = [...text.matchAll(rx.wlXml), ...text.matchAll(rx.wlBracket)];
      const visible = matches.filter(match => match.index < end);
      if (visible.length > 0) {
        visible.sort((a, b) => a.index - b.index);
        return visible.map(match => {
          const body = match[2];
          const hidden = rx.blOpen ? rx.blOpen.exec(body) : null;
          return body.slice(0, hidden?.index ?? body.length).trim();
        }).filter(Boolean).join('\n');
      }
    }
    return text.slice(0, end);
  }

  function extractReplyChoices(rawText) {
    const { text, end } = filterBlacklisted(rawText, true);
    const visible = text.slice(0, end);
    const sections = visible.matchAll(/<(options|choices|选项|可选行动)(?:\s[^>]*)?>([\s\S]{0,16000}?)<\/\1\s*>|\[(options|choices|选项|可选行动)\]([\s\S]{0,16000}?)\[\/\3\]/gi);
    const lines = [];
    for (const section of sections) {
      const body = section[2] ?? section[4];
      const items = [...body.matchAll(/<(option|choice|li)(?:\s[^>]*)?>([\s\S]{0,4000}?)<\/\1\s*>/gi)];
      lines.push(...(items.length ? items.map(item => item[2]) : body.split(/\r?\n/)));
    }
    if (!lines.length) {
      const rawLines = visible.split(/\r?\n/);
      const heading = rawLines.findIndex(line => /^(?:#{1,6}\s*)?(?:【\s*)?(?:剧情选项|行动选项|可选行动|选项|choices?|options?)\s*(?:】|[:：])?$/i
        .test(line.replace(/[*_]/g, '').trim()));
      if (heading !== -1) {
        for (const line of rawLines.slice(heading + 1)) {
          if (!line.trim() && !lines.length) continue;
          if (!/^\s*(?:\*\*)?(?:[-*+]\s+|[A-ZＡ-Ｚ\d０-９]{1,2}[.．、)）:：])/i.test(line)) break;
          lines.push(line);
        }
      }
    }
    return [...new Set(lines.map(line => cleanHtmlAndStyles(line.replace(/^\s*[-*+]\s+/, '').replace(/\*\*/g, '')))
      .filter(choice => choice && choice.length <= 2000))].slice(0, 12);
  }

  /**
   * 从"完整闭合的白名单容器"里取正文，不看 visibleEnd。
   *
   * 为什么需要它：思考内容里若出现一个游离闭合标签，外层块会被提前关掉，后面再冒出一个
   * 没闭合的黑名单标签，剥离器就会把 visibleEnd 钉在那一位；真正的 <content>/<maintext>/<game>
   * 整块落在截断点之后，于是被判"不可见"，整层只剩几个字。
   * 这类白名单容器本身是闭合的，内容也成段，比一个可疑的截断点可信得多；
   * 容器内部照旧重跑一遍黑名单剥离（硬约束不放松）。
   */
  function bodiesFromClosedContainers(rawText, minChars = 200) {
    if (!rawText || typeof rawText !== 'string') return '';
    const rx = getFilterRegexes();
    if (!rx.wlXml) return '';
    const text = decodeWithMarks(stripHtmlNoise(rawText)).text;
    const matches = [...text.matchAll(rx.wlXml), ...text.matchAll(rx.wlBracket)];
    if (!matches.length) return '';
    const picked = [];
    for (const match of matches) {
      const inner = filterBlacklisted(match[2] || '').text;
      // 安全闸：容器里若还残留黑名单标签，说明剥离不干净，宁可不取也不能把黑名单内容放进摸鱼条
      if (hasBlacklistTag(inner)) continue;
      const cleaned = cleanHtmlAndStyles(inner);
      if (cleaned.trim().length >= minChars) picked.push(cleaned);
    }
    return picked.join('\n');
  }

  function hasBlacklistTag(text) {
    if (!text) return false;
    const rx = getFilterRegexes();
    for (const re of [rx.blockOpen, rx.blockClose]) {
      if (!re) continue;
      re.lastIndex = 0;
      if (re.test(text)) return true;
    }
    return false;
  }

  /**
   * 排查用：把扫描器"看到的"开/闭标签按位置列出来（含是否为转义引用）。
   * 正文莫名其妙被截断时，看这张表就知道是哪个标签在作怪。
   */
  function describeBlockEvents(rawText, limit = 40) {
    if (!rawText || typeof rawText !== 'string') return [];
    const decoded = decodeWithMarks(stripHtmlNoise(rawText));
    let text = decoded.text;
    const rx = getFilterRegexes();
    for (const re of rx.bl) text = text.replace(re, ' ');
    const events = [];
    for (const [re, kind] of [[rx.blockOpen, 'open'], [rx.blockClose, 'close']]) {
      if (!re) continue;
      re.lastIndex = 0;
      let hit;
      while ((hit = re.exec(text)) && events.length < limit * 2) {
        const name = (hit[0].match(/^[<\[]\s*\/?\s*([A-Za-z_][\w\-~:.]*)/) || [])[1] || '?';
        events.push({ at: hit.index, kind, name: name.toLowerCase(), phantom: decoded.ltAt.has(hit.index) });
      }
    }
    events.sort((a, b) => a.at - b.at);
    return events.slice(0, limit);
  }

  function filterThinkingAndTags(rawText, messageId) {
    if (!rawText || typeof rawText !== 'string') return '';

    // 1. 白名单提取 + 黑名单剥离
    let text = processWhitelistAndBlacklist(rawText);

    // 2. 动作描写过滤 (*xxx*)
    if (CONFIG.filterActions) {
      text = text.replace(/\*[^*]+\*/g, '').trim();
    }

    if (!text.trim()) return '';

    if (CONFIG.filterMode !== 'pure') {
      // 原文有内容被过滤时，格式化过滤后的文本，避免渲染副本带回已排除的内容。
      const hasFloor = typeof messageId === 'number' && messageId >= 0;
      if (text === rawText && hasFloor && typeof retrieveDisplayedMessage === 'function') {
        try {
          const $mes = retrieveDisplayedMessage(messageId);
          if ($mes && $mes.length > 0) {
            const $clone = $mes.clone();
            $clone.find('.mes_reasoning, .reasoning_block, .thinking, .thinking-block, details, script, style, .st-hidden, .mes_button_menu').remove();
            const validSelectors = getFilterRegexes().selector;
            if (validSelectors) {
              try { $clone.find(validSelectors).remove(); } catch (e) {}
            }
            const rendered = $clone.html();
            if (typeof rendered === 'string') {
              return cleanHtmlAndStyles(processWhitelistAndBlacklist(rendered));
            }
          }
        } catch (e) {}
      }

      if (hasFloor && typeof formatAsDisplayedMessage === 'function') {
        try {
          const formatted = formatAsDisplayedMessage(text, { message_id: messageId });
          if (typeof formatted === 'string') return cleanHtmlAndStyles(processWhitelistAndBlacklist(formatted));
        } catch (e) {}
      }

      if (typeof formatAsTavernRegexedString === 'function') {
        try {
          const formatted = formatAsTavernRegexedString(text, 'ai_output', 'display', { depth: 0 });
          if (typeof formatted === 'string') return cleanHtmlAndStyles(processWhitelistAndBlacklist(formatted));
        } catch (e) {}
      }

    }

    return cleanHtmlAndStyles(text);
  }

  /**
   * 兜底取文：严格过滤（白名单提取 + 黑名单剥离）一无所获时，退回"忽略白名单、但完整尊重黑名单"的可见文本。
   *
   * 为什么需要它：白名单里只要出现一个空壳容器（例如卡片顺带输出的 <content></content>），
   * 严格模式就会认为"白名单没抽到正文"而整层返回空，摸鱼条于是卡在旧楼层。
   * 兜底只放弃白名单，黑名单仍然一字不让：已闭合的块整段删除，未闭合的块连它后面的内容一起截断，
   * 所以 <think>/<prex>/<details> 这些用户明确要隐藏的标签绝不会因为兜底被放出来。
   */
  function recoverVisibleText(rawText) {
    if (!rawText || typeof rawText !== 'string') return '';
    const { text, end } = filterBlacklisted(rawText);
    const visible = end < text.length ? text.slice(0, end) : text;
    if (!visible.trim()) return '';
    return cleanHtmlAndStyles(visible);
  }

  /**
   * 诊断用：整层内容都被某个黑名单标签包住时，返回那个标签名（否则返回空串）。
   * 摸鱼条据此提示"整层在 <prex> 里，已按黑名单隐藏"，避免用户以为黑名单没生效。
   */
  function findDominantBlacklistTag(rawText) {
    if (!rawText || typeof rawText !== 'string') return '';
    const trimmed = rawText.trim();
    if (!trimmed) return '';
    // 剥离后还有可见正文 = 不是"整层被吃掉"，不报标签（避免误导出"黑名单吃正文"的假象）
    const { text, end } = filterBlacklisted(trimmed);
    if (text.slice(0, end).trim()) return '';
    const rx = getFilterRegexes();
    const open = rx.blOpen ? rx.blOpen.exec(trimmed) : null;
    if (!open || open.index > 8) return '';
    const name = (open[0].match(/^[<\[]\s*\/?\s*([A-Za-z_][\w\-~:.]*)/) || [])[1];
    return name ? name.toLowerCase() : '';
  }

export {
  sanitizeTagList,
  preDecodeEntities,
  decodeWithMarks,
  cleanHtmlAndStyles,
  stripHtmlNoise,
  getFilterRegexes,
  isThinkingTag,
  stripBlacklistedBlocks,
  filterBlacklisted,
  processWhitelistAndBlacklist,
  extractReplyChoices,
  filterThinkingAndTags,
  recoverVisibleText,
  bodiesFromClosedContainers,
  hasBlacklistTag,
  describeBlockEvents,
  findDominantBlacklistTag
};
