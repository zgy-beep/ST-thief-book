/**
 * 全局配置默认值、运行态与枚举白名单。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

  // 默认标签黑名单预设 (严格仅包含纯思考/推理/状态/提示元数据标签，绝不包含正文容器！)
  const DEFAULT_TAG_BLACKLIST = [
    'think', 'thought', 'cot', 'scratchpad', 'reasoning', 'analysis', 'plan',
    'internal_monologue', 'system_note', 'thought_process', 'thinking', 'status',
    'bbi_image', 'fox_hugou', 'fox_selc', 'fox_tip', 'fox_input', 'think_fox~', 'so_seq', 'details', 'system'
  ];

  // 默认白名单容器标签预设 (用于提取包裹在特定标签内的正文，如 <content>、<output>、<response>、<dialogue>)
  const DEFAULT_TAG_WHITELIST = [
    'content', 'output', 'response', 'dialogue', 'story', 'reply', 'text', 'narration', 'message', '正文'
  ];

  // ------------------------------------------------------------------------------------
  // 配置与状态管理
  // ------------------------------------------------------------------------------------
  const CONFIG = {
    // 是否启用本地 Python 桌面端 (WebSocket) 同步 (默认 false：浏览器对失败连接必报控制台错误，纯网页用户零报错；用桌面端时在设置手动开启，之后自动连接/重连)
    enableDesktopSync: false,
    // 布局模式: 'double' (双行边看边回) | 'single' (32px极窄单行)
    layoutMode: 'double',
    // 文本过滤模式: 'pure' (纯净模式：绝不引入美化HTML，剥离思考块与标签) | 'regex' (正则清洗模式)
    filterMode: 'pure',
    // 是否显示用户输入消息 (默认 false：摸鱼只看AI/小说回复，自动跳过用户消息；设为 true 则允许显示和阅读用户消息)
    showUserMessages: false,
    // 是否启用白名单提取模式：若开启且消息中存在白名单标签，则提取白名单内容并在其中剔除黑名单；若未找到则自动安全降级读取全文
    enableWhitelist: true,
    // 严格白名单模式：白名单容器命中时只显示容器正文（哪怕很短或为空），只有完全未命中才回退到遮罩后的可见正文
    strictWhitelist: true,
    // 白名单容器列表 (若文本中有这些标签，只提取其中的正文)
    tagWhitelist: [...DEFAULT_TAG_WHITELIST],
    // 自定义标签黑名单 (这些标签及其内部思考内容将被彻底删除)
    tagBlacklist: [...DEFAULT_TAG_BLACKLIST],
    // 角色名展示模式: 'compact' (精简68px胶囊，不占位) | 'hidden' (隐藏角色名留出最大空间) | 'full' (完整展示)
    charNameMode: 'compact',
    // 换行模式: 'wrap' (默认：长句自动折行显示全部文字，绝不截断) | 'single' (强制单行)
    wrapMode: 'wrap',
    // 极简模式: true (纯文字+背景无边框，极度隐蔽) | false (标准 VS Code 状态栏)
    minimalMode: false,
    // 隐私模式: true (鼠标悬浮在窗口上方时才显示，移开时窗口隐藏) | false (常驻显示)
    privacyMode: false,
    // 尺寸配置
    barWidth: 840,
    barWidthPending: false,
    // 透明度 (0.2 ~ 1.0)
    opacity: 0.95,
    // 是否过滤动作描写括号 *xxx*
    filterActions: false,
    // 单句最小与最大长度
    minSentenceLen: 6,
    maxSentenceLen: 42,
    // WebSocket 桌面同步端口
    wsPort: 18899,
    // 桌面端桥接密钥 (桌面端右键菜单 → 复制桥接密钥)
    bridgeToken: '',
    // 老板键伪装文本模板
    bossTemplates: [
      '⎇ main*  ✓ 0 ⨉ 0  |  TypeScript 5.4.5  UTF-8  LF  Ln 142, Col 8  Ready',
      '[webpack 5.89.0] Compiled successfully in 1240 ms. Watching for file changes...'
    ]
  };

  const STATE = {
    currentMsgId: -1,
    currentSentenceIndex: 0,
    sentences: [],
    chatId: null,
    pendingResume: null,
    followLatest: true,
    replyChoices: [],
    characterName: 'AI',
    userName: 'User',
    isGenerating: false,
    generationId: 0,
    generation: null,
    generationStatus: 'idle',
    generationRetry: null,
    isBossKey: false,
    isSettingsOpen: false,
    wsClient: null,
    wsReconnectTimer: null,
    wsConnecting: false,
    wsAuthenticated: false,
    wsBridgeActive: true,
    wsBridgeProtocol: 0,
    clientId: '',
    replyTransactions: {},
    streamRenderTimer: null
  };

  // 配置枚举合法值与标签列表清洗（本地加载与 WS update_config 共用同一防线）
  const CONFIG_ENUMS = {
    filterMode: ['pure', 'regex'],
    charNameMode: ['compact', 'hidden', 'full'],
    wrapMode: ['wrap', 'single'],
    layoutMode: ['single', 'double']
  };

  // 桥接协议版本：2 起 hello/hello_ok 协商事务回执与按标签页定向；旧桌面缺省按 0。
  const BRIDGE_PROTOCOL_VERSION = 2;


export {
  DEFAULT_TAG_BLACKLIST,
  DEFAULT_TAG_WHITELIST,
  CONFIG,
  STATE,
  CONFIG_ENUMS,
  BRIDGE_PROTOCOL_VERSION
};
