/**
 * 极简 i18n（2026-12-05）：没有第三方库，一个中文字典 + 一个可以缺键的英文字典。
 *
 * - 组件里写 t('auth.login.title')、t('plan.redeem.success', { date })；
 * - 英文缺的键回落到中文，所以英文字典可以一点点补；
 * - 默认还是中文：英文补齐之前，getLocale() 不会因为浏览器是英文就切过去。
 *
 * 加新文案：先在 zh 里加键，再（可选）在 en 里加同名键。详见仓库根目录 CONTRIBUTING.md。
 */

export type Locale = 'zh-CN' | 'en'

export const LOCALES: readonly Locale[] = ['zh-CN', 'en']
const STORAGE_KEY = 'infohub.locale'
export const LOCALE_EVENT = 'infohub:locale-changed'

// ------------------------------------------------------------------ 中文（基准，键以它为准）
const zh = {
  common: {
    loading: '加载中…',
    reading: '读取中…',
    close: '关闭',
    creatorBadge: '创作者会员',
    learnPlan: '了解会员',
    upgrade: '升级',
    subscribe: '订阅',
    subscribing: '订阅中…',
    subscribed: '已订阅',
    time: {
      today: '今天',
      yesterday: '昨天',
      daysAgo: '{n} 天前',
    },
  },
  auth: {
    login: {
      storyEyebrow: 'A HOME FOR YOUR CURIOSITY',
      storyTitle1: '好信息，',
      storyTitle2: '值得有个好去处。',
      storyBody1: '让分散的信息在此汇合。',
      storyBody2: '从阅读、思考，到下一次创作。',
      storyCard: '每天，发现一点新的可能。',
      storyFooter: 'READ. REFLECT. CREATE.',
      eyebrow: 'YOUR PERSONAL WORKSPACE',
      title: '欢迎回来。',
      subtitle: '登录你的信息空间，继续上一次的好奇。',
      username: '用户名',
      usernamePlaceholder: '用户名',
      password: '密码',
      passwordPlaceholder: '密码',
      submit: '登录工作空间',
      submitting: '登录中…',
      noAccount: '还没有账号？',
      toRegister: '免费注册',
      closed: '现在不开放注册。如需账号，请联系管理员。',
    },
    register: {
      eyebrow: 'CREATE YOUR WORKSPACE',
      title: '开一个信息空间。',
      subtitle: '免费注册即可订阅、分组、阅读；创作与发布需开通创作者会员。',
      usernamePlaceholder: '字母、数字和 _ . -，2 到 40 位',
      passwordPlaceholder: '至少 8 位',
      email: '邮箱（可选）',
      emailPlaceholder: '用于以后找回账号',
      inviteCode: '邀请码或兑换码',
      redeemCode: '兑换码（可选）',
      invitePlaceholder: '现在是邀请制，需要填写',
      redeemPlaceholder: '有兑换码可直接开通创作者',
      submit: '注册并进入',
      submitting: '注册中…',
      haveAccount: '已有账号？',
      toLogin: '登录',
    },
    account: {
      buttonTitle: '账号：{name}（{plan}）',
      title: '账号',
      tabMe: '我的账号',
      tabUsers: '用户管理',
      tabBilling: '会员与兑换码',
      creatorUntil: '创作者会员，到期 {date}',
      freeLimits: '免费版：订阅最多 {feeds} 个源，每天手动 AI {ai} 次',
      renew: '续费 / 兑换码',
      upgrade: '升级创作者',
      videoQuota: '今天已排出片 {used} / {quota} 条（北京时间 0 点清零）',
      logout: '退出登录',
    },
    password: {
      title: '修改密码',
      old: '原密码',
      new: '新密码（至少 8 位）',
      again: '再输一遍新密码',
      mismatch: '两次输入的新密码不一样',
      changed: '密码已改。别处登录着的已经退出。',
      submit: '改密码',
      saving: '保存中…',
    },
  },
  plan: {
    label: {
      admin: '管理员',
      creator: '创作者',
      free: '免费版',
    },
    title: '会员',
    current: '当前套餐',
    currentUntil: '当前套餐 · 到 {date}',
    free: {
      tag: '免费版',
      name: 'InfoHub 阅读器',
      perkOwn: '自己的订阅、分组、模块、已读与收藏',
      perkFeeds: '订阅最多 {n} 个源',
      perkAi: '每天手动 AI（摘要 / 翻译 / AI 页面）{n} 次',
      perkSources: 'RSS、网页、GitHub、HN、Reddit、V2EX、审美站点、热榜',
    },
    creator: {
      tag: '创作者',
      name: '阅读 + 创作 + 发布',
      limits: '订阅最多 {feeds} 个源，每天手动 AI {ai} 次',
    },
    adminNote: '你是管理员，不受套餐限制。兑换码在「账号 → 会员与兑换码」里生成。',
    usage: {
      feeds: '订阅',
      ai: '今天 AI',
      expires: '创作者到期',
      notActive: '未开通',
    },
    redeem: {
      title: '{action}：输入兑换码',
      renew: '续费',
      activate: '开通创作者',
      submit: '兑换',
      submitting: '兑换中…',
      success: '兑换成功：创作者会员到 {date}',
      note: '续费从原到期时间往后加，不会浪费剩下的天数。',
    },
    purchase: {
      title: '怎么买兑换码',
      empty: '管理员还没有填写购买方式，请联系管理员。',
    },
  },
  onboarding: {
    pasteTitle: '粘贴网址或 RSS',
    pasteDesc: '自动识别订阅地址，先看最近几条',
    browseTitle: '浏览订阅源目录',
    browseDesc: '8000+ 个中英文博客、媒体和 RSSHub 路由',
    importTitle: '导入 OPML',
    importDesc: '从其他阅读器搬过来，分组保留',
    compactTitle: '还没有订阅源',
    compactSub: '订阅后，新文章会汇总在这里。',
    eyebrow: '开始使用',
    title: '订阅你关心的内容',
    sub: '订阅源的新文章会自动汇总到阅读器。先选一个订阅包，或者添加你自己的。',
    presets: '订阅包 · 一键添加',
  },
  addSub: {
    title: '添加订阅',
    tabsLabel: '添加方式',
    tab: {
      add: '添加',
      discover: '发现',
      import: '导入 / 导出',
    },
    discoverEmptyBefore: '目录里没找到。可以换个说法，或回到',
    discoverEmptyLink: '「添加」',
    discoverEmptyAfter: '直接粘贴网址。',
    smart: {
      placeholder: '粘贴网址或 RSS 地址，也可以输入关键词搜索',
      inputLabel: '网址、RSS 地址或关键词',
      tipPrefix: '支持：网站或 RSS 地址 · GitHub 仓库 · ',
      tipX: '@X账号',
      tipSep: ' · ',
      tipReddit: 'r/Reddit版块',
      tipSuffix: ' · 关键词',
      done: '已订阅「{title}」{more}，新文章稍后出现在阅读器里。',
      doneMore: '等 {n} 个',
      finish: '完成',
      candidatesLabel: '识别到的订阅源',
      noRss: '没有 RSS：会定期读取这个网页，收集新文章链接。',
      twitterTitle: '关注 X 账号 @{handle}',
      twitterNote: '账号发的新帖会进阅读器。',
      twitterPlanReason: '关注 X 账号需要创作者会员',
      redditTitle: 'Reddit 版块 r/{name}',
      redditNote: '版块的新帖会进阅读器（Reddit 限流较严，更新会慢一些）。',
      searchHits: '目录里有 {n} 个相关订阅源',
      searchNone: '目录里没找到。试试换个说法，或直接粘贴网站地址。',
      viewAll: '在目录里查看全部 {n} 个',
      folder: '放进分组',
      noFolder: '未分组',
      newFolderOption: '＋ 新建分组…',
      newFolderPlaceholder: '分组名',
      newFolderLabel: '新分组名',
      browseCatalog: '浏览订阅源目录',
      trySspai: '试试：少数派',
      moreKinds: '更多来源类型（Hacker News、GitHub Trending、V2EX…）',
      creatorKindsLock: 'X、关键词搜索等来源需要创作者会员',
      newFeedFallback: '新订阅源',
      lockedNote: '这种来源需要创作者会员。',
    },
    io: {
      importTitle: '导入 OPML',
      importHint: '从 Feedly、Inoreader、NetNewsWire、Folo 等阅读器导出的 OPML 文件。原来的分组会保留。',
      tooLarge: 'OPML 文件超过 2 MB',
      importing: '导入中…',
      choose: '选择 OPML 文件',
      resultAdded: '新增 {n}',
      resultRest: ' 个 · 已订阅 {n} 个',
      resultSkipped: ' · 跳过 {n} 个',
      resultFailed: ' · 失败 {n} 个',
      limitReached: '已到套餐的订阅上限，后面的没有导入',
      upgradeReason: '升级创作者可订更多',
      fetching: '新订阅源会在后台陆续抓取。',
      viewSkipped: '查看跳过的 {n} 个',
      exportTitle: '导出 OPML',
      exportHint: '把你的订阅源按分组导出，可以导入其他阅读器。X、Reddit 等非 RSS 来源只记在文件注释里。',
      exporting: '导出中…',
      export: '导出 OPML',
      presetsTitle: '订阅包',
      presetsHint: '一组精选订阅源，一键订上，自动放进同名分组。',
    },
    presets: {
      none: '这个站点没有配置订阅包。',
      count: '{n} 个订阅源',
      folder: ' · 分组「{name}」',
      added: '已添加 {n} 个',
      allSubscribed: '都已订阅',
      limit: '已添加 {n} 个，到上限了',
      add: '添加',
      adding: '添加中…',
    },
  },
  entries: {
    retry: '重试',
    emptyUnread: '当前筛选下没有未读文章',
    emptySearch: '没有找到匹配的文章',
    emptyNone: '这里还没有内容',
    hintSearch: '可以换一个关键词，支持搜索原文和译文',
    hintUnread: '关闭“未读”筛选可查看已读文章',
    hintNone: '新内容会在订阅源抓取后显示',
  },
}

export type Dict = typeof zh
type DeepPartial<T> = { [K in keyof T]?: T[K] extends string ? string : DeepPartial<T[K]> }

/** 所有叶子键，比如 'auth.login.title'。 */
export type MessageKey = Leaves<Dict>
type Leaves<T, P extends string = ''> = {
  [K in keyof T & string]: T[K] extends string ? `${P}${K}` : Leaves<T[K], `${P}${K}.`>
}[keyof T & string]

// ------------------------------------------------------------------ English（可缺键，缺的回落中文）
const en: DeepPartial<Dict> = {
  common: {
    loading: 'Loading…',
    close: 'Close',
    upgrade: 'Upgrade',
  },
  auth: {
    login: {
      storyEyebrow: 'A HOME FOR YOUR CURIOSITY',
      storyTitle1: 'Good information',
      storyTitle2: 'deserves a good home.',
      storyBody1: 'Bring scattered sources together in one place.',
      storyBody2: 'From reading and thinking to your next creation.',
      storyCard: 'Discover something new every day.',
      storyFooter: 'READ. REFLECT. CREATE.',
      eyebrow: 'YOUR PERSONAL WORKSPACE',
      title: 'Welcome back.',
      subtitle: 'Sign in to your workspace and pick up where your curiosity left off.',
      username: 'Username',
      usernamePlaceholder: 'Username',
      password: 'Password',
      passwordPlaceholder: 'Password',
      submit: 'Sign in',
      submitting: 'Signing in…',
      noAccount: 'No account yet? ',
      toRegister: 'Sign up free',
      closed: 'Registration is closed. Ask an administrator for an account.',
    },
    register: {
      eyebrow: 'CREATE YOUR WORKSPACE',
      title: 'Create your workspace.',
      subtitle: 'Subscribing, grouping and reading are free; creating and publishing need a Creator plan.',
      usernamePlaceholder: 'Letters, digits and _ . -, 2 to 40 characters',
      passwordPlaceholder: 'At least 8 characters',
      email: 'Email (optional)',
      emailPlaceholder: 'Used to recover your account later',
      inviteCode: 'Invite or redeem code',
      redeemCode: 'Redeem code (optional)',
      invitePlaceholder: 'Registration is invite-only right now',
      redeemPlaceholder: 'A redeem code activates Creator right away',
      submit: 'Sign up',
      submitting: 'Signing up…',
      haveAccount: 'Already have an account? ',
      toLogin: 'Sign in',
    },
    account: {
      buttonTitle: 'Account: {name} ({plan})',
      title: 'Account',
      tabMe: 'My account',
      tabUsers: 'Users',
      tabBilling: 'Plans & codes',
      creatorUntil: 'Creator plan, expires {date}',
      freeLimits: 'Free plan: up to {feeds} feeds, {ai} manual AI runs per day',
      renew: 'Renew / redeem code',
      upgrade: 'Upgrade to Creator',
      videoQuota: 'Videos queued today: {used} / {quota} (resets at 00:00 Beijing time)',
      logout: 'Sign out',
    },
    password: {
      title: 'Change password',
      old: 'Current password',
      new: 'New password (at least 8 characters)',
      again: 'Repeat new password',
      mismatch: 'The new passwords do not match',
      changed: 'Password changed. Other sessions have been signed out.',
      submit: 'Change password',
      saving: 'Saving…',
    },
  },
  plan: {
    label: {
      admin: 'Admin',
      creator: 'Creator',
      free: 'Free',
    },
    title: 'Plan',
    current: 'Current plan',
    currentUntil: 'Current plan · until {date}',
    free: {
      tag: 'Free',
      name: 'InfoHub Reader',
      perkOwn: 'Your own subscriptions, groups, modules, read state and stars',
      perkFeeds: 'Up to {n} feeds',
      perkAi: '{n} manual AI runs per day (summary / translation / AI pages)',
      perkSources: 'RSS, web pages, GitHub, HN, Reddit, V2EX, design sites, trending lists',
    },
    creator: {
      tag: 'Creator',
      name: 'Read + create + publish',
      limits: 'Up to {feeds} feeds, {ai} manual AI runs per day',
    },
    adminNote: 'You are an administrator and have no plan limits. Create redeem codes under "Account → Plans & codes".',
    usage: {
      feeds: 'Feeds',
      ai: 'AI today',
      expires: 'Creator expires',
      notActive: 'Not active',
    },
    redeem: {
      title: '{action}: enter a redeem code',
      renew: 'Renew',
      activate: 'Activate Creator',
      submit: 'Redeem',
      submitting: 'Redeeming…',
      success: 'Redeemed: Creator plan until {date}',
      note: 'Renewals extend from the current expiry date, so no remaining days are lost.',
    },
    purchase: {
      title: 'How to buy a redeem code',
      empty: 'The administrator has not added purchase instructions yet. Please contact them.',
    },
  },
  onboarding: {},
  addSub: {},
  entries: {},
}

const DICTS: Record<Locale, DeepPartial<Dict>> = { 'zh-CN': zh, en }

// ------------------------------------------------------------------ 语言选择
function isLocale(v: unknown): v is Locale {
  return typeof v === 'string' && (LOCALES as readonly string[]).includes(v)
}

/**
 * 1. localStorage 里 infohub.locale 显式选过的；
 * 2. 浏览器语言以 zh 开头 → 中文；
 * 3. 其他也是中文（英文字典补齐之前不自动切英文）。
 */
export function getLocale(): Locale {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (isLocale(saved)) return saved
  } catch {
    /* 隐私模式 / 禁用存储：按浏览器语言走 */
  }
  const nav = typeof navigator !== 'undefined' ? navigator.language || '' : ''
  if (nav.toLowerCase().startsWith('zh')) return 'zh-CN'
  return 'zh-CN'
}

let current: Locale = getLocale()

export function currentLocale(): Locale {
  return current
}

/** 切换语言并记住。已渲染的组件不会自动重渲染：监听 LOCALE_EVENT 或刷新页面。 */
export function setLocale(locale: Locale): void {
  current = locale
  try {
    localStorage.setItem(STORAGE_KEY, locale)
  } catch {
    /* 存不下就只在本次会话生效 */
  }
  if (typeof document !== 'undefined') document.documentElement.lang = locale
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(LOCALE_EVENT, { detail: locale }))
}

// ------------------------------------------------------------------ 取文案
function lookup(dict: unknown, key: string): string | undefined {
  let node: unknown = dict
  for (const part of key.split('.')) {
    if (node == null || typeof node !== 'object') return undefined
    node = (node as Record<string, unknown>)[part]
  }
  return typeof node === 'string' ? node : undefined
}

export type Vars = Record<string, string | number>

/** t('plan.redeem.success', { date: '2026-12-31' })。缺键回落中文，中文也没有就返回键本身。 */
export function t(key: MessageKey, vars?: Vars): string {
  const text = lookup(DICTS[current], key) ?? lookup(zh, key) ?? key
  if (!vars) return text
  return text.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m))
}

// ------------------------------------------------------------------ 日期
function toDate(value: Date | string | number): Date {
  return value instanceof Date ? value : new Date(value)
}

/** 按当前语言格式化日期；options 不给就是年月日。 */
export function formatDate(value: Date | string | number, options?: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat(current, options ?? { year: 'numeric', month: '2-digit', day: '2-digit' }).format(toDate(value))
}

/** 按当前语言格式化时间；options 不给就是时:分。 */
export function formatTime(value: Date | string | number, options?: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat(current, options ?? { hour: '2-digit', minute: '2-digit' }).format(toDate(value))
}
