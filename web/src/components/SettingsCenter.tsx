import { Fragment, useEffect, useMemo, useState } from 'react'
import { api, CHANNEL_KINDS, GROUP_LABEL, KIND_LABEL, type ChannelKindGroup, type ClientConfig, type Feed, type FeedKind, type Folder, type SettingField, type SourceModule } from '../lib/api'
import type { Mode, Prefs, Theme } from '../lib/prefs'
import { useContextMenu } from './ContextMenu'
import { feedMenuItems } from '../lib/menus'
import { FieldControl, Row, Section, Toggle } from './Settings'
import FeedIcon from './FeedIcon'
import Icon, { SymbolIcon } from './Icon'
import AIProviders from './AIProviders'
import Personal, { type PersonalSection } from './Personal'
import { BeatreelModels, EngineSettings, hasPublishHub } from '../lib/extensions'
import AccountsPage from './Accounts'
import ModulesPage from './Modules'
import IntegrationSettings from './IntegrationSettings'
import IntelligenceLibrary from './IntelligenceLibrary'
import TelegramSummaryApi from './TelegramSummaryApi'
import CollectModules from './CollectModules'
import { ApiDocs, McpSettings } from './DeveloperSettings'
import FeedCatalog from './FeedCatalog'
import AgentPanel from './AgentPanel'
import HotkeyRecorder from './HotkeyRecorder'
import { formatHotkey } from '../lib/hotkey'
import { HOME_CARDS } from './Home'
import { GroupEditor, ModuleEditor, NewGroup, NewModule, sidebarModules } from './Sidebar'
import { AddFeed } from './AddFeed'
import ConnectionsPage from './connections/ConnectionsPage'
import AIPageSources from './AIPageSources'
import { UserAdmin, useAuth } from './Auth'
import ExternalAgentPanel from './ExternalAgentPanel'
import PluginsPage from './PluginsPage'
import { usePlugins } from '../lib/plugins'
import BillingAdmin from './BillingAdmin'
import SetupChecklist from './SetupChecklist'
import { planLabel } from './PlanPage'
import { isAdmin } from '../lib/authApi'

/**
 * 设置中心：左边一列模块，每个模块顶上一排标签页切换。
 *
 * 按工作区分开（2026-12-03）：InfoHub 只看信息渠道、分组和阅读处理；CreateHub 只看视频生成、日报分镜、选材；
 * PublishHub 只看发布和账号。「账户与系统」三边共用。左上角可以切到别的工作区的设置。
 * 「信息渠道」下面除了内置的 RSS 订阅、社交媒体，还有用户自建的模块（一组网站，审美网站是第一个）。
 *
 * 服务端的设置项（runtime_settings.EDITABLE）由后端定义，这里只决定它们排在哪一页。
 * 一页没认领的字段会自动落进「其他」模块——后端新加一个设置，网页上不会凭空消失。
 * 所有服务端设置共用一份草稿，顶上一个保存按钮把改过的键一次存掉。
 */

type Render =
  | 'intelligence-library' | 'telegram-summary-api'
  | 'fields' | 'feeds' | 'groups' | 'homecards' | 'sidebar' | 'look' | 'beatreel' | 'engine' | 'accounts' | 'aiproviders'
  | 'modules' | 'personal' | 'integrations' | 'connections' | 'modfeeds' | 'modsettings' | 'mcp' | 'apidocs' | 'plan'
  | 'setup' | 'users' | 'billingadmin' | 'extagent' | 'plugins' | 'collect-modules'

interface TabDef {
  id: string
  label: string
  render?: Render
  /** 显式列出的键，按这个顺序排。 */
  keys?: string[]
  /** 整组放进来（减掉被别的页显式认领的键）。 */
  group?: string
  hint?: string
  channel?: ChannelKindGroup
  personal?: PersonalSection
  /** render 'connections' 时只显示采集号或发布号。 */
  connections?: 'collect' | 'publish'
}

interface ModuleDef {
  id: string
  icon: string
  label: string
  desc: string
  tabs: TabDef[]
  /** 自建模块的页面（id 是 mod:<模块 id>）。 */
  source?: SourceModule
}

const MODULES: ModuleDef[] = [
  {
    id: 'intelligence-library', icon: '🗄️', label: '存储库', desc: '查看本机情报、群组筛选参考和资源占用，不混入订阅。',
    tabs: [
      { id: 'intelligence', label: '信息收集', render: 'intelligence-library' },
      { id: 'summary-api', label: '汇总接口', render: 'telegram-summary-api' },
    ],
  },
  {
    id: 'sources',
    icon: '🗂️',
    label: '订阅源与分组',
    desc: '',
    tabs: [
      { id: 'feeds', label: '订阅源', render: 'feeds' },
      { id: 'groups', label: '分组', render: 'groups' },
    ],
  },
  {
    id: 'rss', icon: '📡', label: 'RSS 订阅', desc: '',
    tabs: [
      { id: 'feeds', label: '订阅', render: 'feeds', channel: 'rss' },
      { id: 'settings', label: '采集设置', keys: ['rss_interval_minutes'] },
    ],
  },
  {
    // 社交媒体（2026-12-03）：推特、抖音、小红书……先登录账号才抓得到，登录工具就放在第一页。
    id: 'social', icon: '💬', label: '社交媒体', desc: '推特（X）、抖音、小红书、快手等平台：先登录采集账号，再添加要关注的账号和关键词。',
    tabs: [
      // 登录放第一页（2026-12-06 反馈）：进来先扫码登录，紧接着加关键词就能看到效果。成员没有这一页（采集号全站共用、管理员管）。
      { id: 'login', label: '登录账号', render: 'connections', connections: 'collect' },
      { id: 'feeds', label: '账号与关键词', render: 'feeds', channel: 'social' },
      {
        id: 'settings', label: '采集设置',
        keys: ['twitter_interval_minutes', 'x_search_interval_minutes', 'x_search_per_query', 'x_search_auth_token', 'twitter_bridge'],
        hint: 'X 的令牌一般不用手填：在「登录账号」页登录 X 后会自动保存。',
      },
    ],
  },
  {
    id: 'collect',
    icon: '📡',
    label: '抓取与提取',
    desc: '抓取频率、网页正文提取、来源保留时间和国内平台搜索采集。',
    tabs: [
      // 抓取间隔按采集模块列（后端 collectors/schedule.py 登记表）；其余抓取相关的设置在「抓取与保留」。
      { id: 'schedule', label: '抓取频率', render: 'collect-modules', group: 'schedule' },
      { id: 'collection', label: '抓取与保留', group: 'collection' },
      { id: 'radar', label: '搜索采集', group: 'radar' },
      // 审美站点的采集设置平时在「审美网站」模块页里；那个模块删了，就落到这里。
      { id: 'design', label: '审美站点', group: 'design' },
    ],
  },
  {
    id: 'select', icon: '🎯', label: '选材', desc: '从信息源里挑选做视频的素材时用的模型。',
    tabs: [{ id: 'personal', label: '我的选材模型', render: 'personal', personal: 'source' }],
  },
  {
    id: 'process',
    icon: '🧠',
    label: '阅读处理',
    desc: '翻译、摘要、AI 页面转写与痛点打分，为每个环节选择渠道、模型和思考强度。',
    tabs: [
      { id: 'translation', label: '翻译', group: 'translation' },
      { id: 'ai', label: 'AI 摘要', group: 'ai', keys: ['ai_enabled', 'ai_model', 'ai_reasoning_effort'], hint: '摘要模型可在「AI 供应商」中登记。' },
      { id: 'ai_page', label: 'AI 页面', group: 'ai_page', hint: '将来源内容整理为完整的中文阅读页；下方可为每个信息源单独开启自动转写并补充展示要求。' },
      { id: 'pain', label: '痛点雷达', group: 'pain' },
    ],
  },
  {
    id: 'models',
    icon: '🛠️',
    label: '视频生成',
    desc: '配置出片引擎、视频模板和自动出片规则。',
    tabs: [
      {
        id: 'engine',
        label: '出片引擎',
        // 默认模板和画面方向使用设置中心统一草稿与保存按钮。
        // keys 只是认领这三个键，免得它们掉进「其他」。
        // 引擎设置页是可选模块：没装就按普通设置项显示这两个键。
        render: EngineSettings ? 'engine' : 'fields',
        keys: ['createhub_beatreel_template', 'createhub_beatreel_aspect'],
        hint: '出片引擎是 beatreel：这里选默认模板和画面方向，模型在「beatreel 引擎」那一页配。',
      },
      ...(BeatreelModels ? [{ id: 'beatreel', label: 'beatreel 引擎', render: 'beatreel' as const }] : []),
      {
        id: 'auto', label: '自动出片',
        keys: ['createhub_line_material', 'createhub_daily_auto', 'createhub_autoselect_enabled',
          'createhub_autoselect_per_day', 'createhub_autoselect_exclude', 'createhub_material_on_star', 'createhub_auto_upload'],
      },
      { id: 'personal', label: '我的视频默认值', render: 'personal', personal: 'video' },
    ],
  },
  {
    id: 'github',
    icon: '🐙',
    label: '快捷创建 Issue',
    desc: '在网页任意位置按快捷键，页面会定格成一张截图：点一下有问题的位置，就地写几句，截图（带红圈）、文字和位置一起发布成 GitHub Issue。',
    tabs: [
      {
        id: 'issue',
        label: 'GitHub Issue',
        group: 'github',
        hint: '填写 Access Token 和目标仓库后，按下面的快捷键即可发布。Token 加密保存在服务端，不会回传浏览器。',
      },
    ],
  },
  {
    id: 'creative', icon: '📝', label: '内容创作', desc: '配置日报和个人分镜模型。',
    tabs: [
      { id: 'report', label: '日报', group: 'report' },
      { id: 'info', label: '日报模型', keys: ['model_infohub_report'] },
      { id: 'storyboard', label: '分镜模型', keys: ['model_createhub_storyboard'] },
      { id: 'personal', label: '我的分镜模型', render: 'personal', personal: 'creative' },
    ],
  },
  {
    id: 'providers', icon: '⚙️', label: 'AI 供应商', desc: '',
    tabs: [
      { id: 'aiproviders', label: '模型与供应商', render: 'aiproviders' },
      // 外部 Agent（2026-12-06）：自己电脑上的 Codex / Claude Code 接 AI 任务。人人可用。
      { id: 'agent', label: '外部 Agent', render: 'extagent' },
    ],
  },
  {
    // 发布模块（M7，2026-10-10，app/modules/publish）：队列、账号、图文、记录都在这一处。
    id: 'publish',
    icon: '🚀',
    label: '发布',
    desc: '配置发布开关、时间窗口、间隔与平台账号。发布队列和结果在「发布记录」查看。',
    tabs: [
      {
        id: 'queue',
        label: '发布队列',
        group: 'publish',
        hint: '发布模块（browser 容器）每分钟看一次队列。第一次打开建议保留「测试模式」，看一条发出去没问题再关。',
      },
      // 自媒体账号（2026-10-05）：每个平台几个号、扫码登录、自动发布怎么挑号。挑号方式的设置在页面里改。
      { id: 'accounts', label: '自媒体账号', render: 'accounts', keys: ['createhub_account_route'] },
      {
        id: 'articles',
        label: '图文发布',
        group: 'articles',
        hint: '知乎、CSDN 等图文平台。账号在「自媒体账号」这一页添加、扫码登录。',
      },
      { id: 'personal', label: '我的发布节奏', render: 'personal', personal: 'publish' },
    ],
  },
  {
    // 账号连接（2026-12-05）：采集号（管理员）和发布号（创作者）的登录、导入 Cookie、检查都在这一页。
    id: 'setup', icon: '🚀', label: '开始使用', desc: '新站点要配的几样东西，配好一项亮一项。',
    tabs: [{ id: 'setup', label: '配置清单', render: 'setup' }],
  },
  {
    // 插件（2026-12-06，app/plugins）：信息工具的启用 / 对外开放、数据插件；插件自己的设置也放这里。
    id: 'plugins', icon: '🔌', label: '插件', desc: '',
    tabs: [
      { id: 'list', label: '插件', render: 'plugins' },
      { id: 'demand_radar', label: '需求雷达', group: 'demand_radar' },
    ],
  },
  {
    id: 'users', icon: '👥', label: '用户与会员', desc: '账号、注册方式、套餐额度和兑换码。',
    tabs: [
      { id: 'users', label: '用户', render: 'users' },
      { id: 'signup', label: '注册与套餐', group: 'billing' },
      { id: 'codes', label: '兑换码与流水', render: 'billingadmin' },
    ],
  },
  {
    id: 'connections', icon: '🔑', label: '账号连接', desc: '',
    tabs: [{ id: 'connections', label: '账号连接', render: 'connections' }],
  },
  {
    id: 'plan', icon: '👑', label: '会员', desc: '套餐、到期时间、今天的用量；输兑换码开通或续费创作者。',
    tabs: [{ id: 'plan', label: '我的会员', render: 'plan' }],
  },
  {
    id: 'profile', icon: '👤', label: '个人设置', desc: '',
    tabs: [
      { id: 'personal', label: '个人与用量', render: 'personal', personal: 'profile' },
    ],
  },
  {
    // 2026-12-03：InfoHub 的全部功能都是接口；外部 Agent 走 MCP 或直接调 HTTP，网页里有右侧的 AI 助手。
    id: 'developer', icon: '🔌', label: '接口与 MCP',
    desc: 'InfoHub 的每个功能都是接口：发令牌给外部 Agent，或用 MCP 直接接入；网页右侧的 AI 助手也在这里配模型。',
    tabs: [
      { id: 'tokens', label: 'API 令牌', render: 'integrations' },
      { id: 'mcp', label: 'MCP 接入', render: 'mcp' },
      { id: 'apidocs', label: '接口目录', render: 'apidocs' },
      { id: 'agent', label: 'AI 助手', group: 'agent', hint: 'AI 助手（网页右侧）用 InfoHub 的工具直接操作：找源、订阅、分组、读文章、调接口。模型必须支持工具调用。' },
    ],
  },
  {
    id: 'platform',
    icon: '🧱',
    label: '平台',
    desc: 'CreateHub 由哪些模块拼成、每个跑在哪、现在好不好。',
    tabs: [{ id: 'modules', label: '模块状态', render: 'modules' }],
  },
  {
    id: 'ui',
    icon: '🧩',
    label: '界面模块',
    desc: '首页显示哪些卡片、侧栏显示哪些模块，以及外观和阅读习惯。只存在这个浏览器里。',
    tabs: [
      { id: 'home', label: '首页卡片', render: 'homecards' },
      { id: 'sidebar', label: '侧栏模块', render: 'sidebar' },
      { id: 'look', label: '外观与阅读', render: 'look' },
    ],
  },
]

const THEMES: { value: Theme; label: string }[] = [
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
  { value: 'system', label: '跟随系统' },
]

interface SectionDef {
  label: string
  modules: string[]
  /** 「信息渠道」：后面接自建模块，标题旁有「＋ 新建模块」。 */
  channels?: boolean
}

const WORKSPACE_SECTIONS: Record<Mode, SectionDef[]> = {
  infohub: [
    { label: '订阅', modules: ['sources', 'rss', 'social'], channels: true },
    { label: '阅读与 AI', modules: ['providers', 'process', 'collect', 'intelligence-library'] },
  ],
  createhub: [
    { label: '创作', modules: ['models', 'creative', 'select'] },
    // 没装 PublishHub 时没有发布工作区，发布设置归到 CreateHub。
    ...(hasPublishHub ? [] : [{ label: '发布', modules: ['publish'] }]),
  ],
  publishhub: [
    { label: '发布', modules: ['publish'] },
  ],
}
/** 最上面：开始使用（只有管理员看得到，成员被 memberTabAllowed 滤掉）。 */
const START_SECTION: SectionDef = { label: '开始', modules: ['setup'] }
const SHARED_SECTIONS: SectionDef[] = [
  { label: '账户', modules: ['connections', 'plan', 'profile', 'ui'] },
  { label: '系统', modules: ['users', 'plugins', 'developer', 'github', 'platform', 'other'] },
]
/** 迁移标记之类的内部键：不出现在任何页面，也不掉进「其他」。 */
const INTERNAL_KEYS = ['ai_settings_migrated', 'createhub_desk_migrated', 'createhub_flows_migrated']
const WORKSPACE_LABEL: Record<Mode, string> = { infohub: 'InfoHub', createhub: 'CreateHub', publishhub: 'PublishHub' }

/**
 * 非管理员能看到的设置页：自己的订阅 / 分组 / 自建模块、界面、个人、会员，
 * 以及「接口与 MCP」（网页端和 App 端都可自助发令牌，后端严格限制在本人权限范围内）。服务端的全站设置一概不给。
 */
function memberTabAllowed(moduleId: string, tabId: string): boolean {
  if (moduleId.startsWith('mod:')) return tabId === 'feeds' || tabId === 'manage'
  const allowed: Record<string, string[]> = {
    sources: ['feeds', 'groups'], rss: ['feeds'], social: ['feeds'], profile: ['personal'], plan: ['plan'],
    connections: ['connections'],
    providers: ['agent'],
    ui: ['home', 'sidebar', 'look'],
    developer: ['tokens', 'mcp', 'apidocs'],
  }
  return (allowed[moduleId] ?? []).includes(tabId)
}

/** 这个设置模块属于哪个工作区；共用的（账户与系统）返回 null。 */
function workspaceOf(moduleId: string): Mode | null {
  if (moduleId.startsWith('mod:') || moduleId === 'add-module') return 'infohub'
  for (const ws of Object.keys(WORKSPACE_SECTIONS) as Mode[]) {
    if (WORKSPACE_SECTIONS[ws].some((sec) => sec.modules.includes(moduleId))) return ws
  }
  return null
}

/** 老链接 / 老按钮里的模块 id：twitter、design 拆进了社交媒体和自建模块。 */
function legacyModule(id: string | undefined, modules: SourceModule[], feeds: Feed[]): string | undefined {
  if (id === 'twitter') return 'social'
  if (id === 'tokens' || id === 'integrations') return 'developer'
  if (id === 'design') {
    const designModule = feeds.find((f) => f.kind === 'design' && f.module_id)?.module_id
    return designModule && modules.some((m) => m.id === designModule) ? `mod:${designModule}` : 'collect'
  }
  return id
}

interface Props {
  initialModule?: string
  /** 打开时直接落在这个模块的哪一页（例如 models 模块的 accounts）。 */
  initialTab?: string
  /** 每次从侧栏点进来都是一个新对象：同一个模块再点一次，也要跳回那个模块。 */
  openRequest?: unknown
  feeds: Feed[]
  folders: Folder[]
  /** 「信息渠道」里自建的模块。 */
  modules: SourceModule[]
  /** 当前工作区：设置中心只列这一块的设置（加上共用的）。 */
  workspace: Mode
  config: ClientConfig | null
  prefs: Prefs
  onPrefChange: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void
  /** 渠道 / 分组改了：让侧栏重新拉一遍。 */
  onFeedsChanged: () => void
  /** 服务端设置存了：/config 里的开关可能变了。 */
  onSaved: () => void
  /** 「现在挑一次」往视频队列里加了东西。 */
  onCreateChanged: () => void
}

export default function SettingsCenter({
  initialModule: requestedModule, initialTab, openRequest, feeds, folders, modules: sourceModules, workspace, config, prefs, onPrefChange,
  onFeedsChanged, onSaved, onCreateChanged,
}: Props) {
  const { me, openPlan } = useAuth()
  const admin = isAdmin(me)
  const plugins = usePlugins()
  // 非管理员只有 InfoHub 这一块的设置（加上共用的）。
  if (!admin) workspace = 'infohub'
  const initialModule = legacyModule(requestedModule, sourceModules, feeds)
  const firstOf = (ws: Mode) => WORKSPACE_SECTIONS[ws][0].modules[0]
  const [fields, setFields] = useState<SettingField[] | null>(null)
  const [draft, setDraft] = useState<Record<string, unknown>>({})
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [ws, setWs] = useState<Mode>(() => (initialModule && workspaceOf(initialModule)) || workspace)
  const [moduleId, setModuleId] = useState(() =>
    initialModule && initialModule !== 'add-module' ? initialModule : firstOf((initialModule && workspaceOf(initialModule)) || workspace))
  const [addingModule, setAddingModule] = useState(initialModule === 'add-module')
  const [channelGroups, setChannelGroups] = useState<Record<string, string>>({})
  const [tabByModule, setTabByModule] = useState<Record<string, string>>({})

  useEffect(() => {
    const target = legacyModule(requestedModule, sourceModules, feeds)
    if (target === 'add-module') {
      setWs('infohub')
      setAddingModule(true)
      return
    }
    if (target) {
      setModuleId(target)
      const owner = workspaceOf(target)
      if (owner) setWs(owner)
    } else {
      setWs(workspace)
      setModuleId(firstOf(workspace))
    }
    if (target && initialTab) setTabByModule((prev) => ({ ...prev, [target]: initialTab }))
    // sourceModules / feeds 只用来翻译老 id，变了不该把人拽回去。
  }, [requestedModule, initialTab, openRequest, workspace])

  const switchWs = (next: Mode) => {
    setWs(next)
    setModuleId(firstOf(next))
  }

  useEffect(() => {
    if (!admin) {
      // 全站设置只有管理员能看能改；普通用户这里没有服务端字段。
      setFields([])
      return
    }
    api
      .settings()
      .then((f) => {
        setFields(f)
        setDraft(Object.fromEntries(f.map((x) => [x.key, x.value])))
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
  }, [])

  const byKey = useMemo(() => new Map((fields ?? []).map((f) => [f.key, f])), [fields])

  // 后端新加的组 / 字段没人认领时，归到「其他」，按组分页。
  const modules = useMemo<ModuleDef[]>(() => {
    const claimed = new Set<string>()
    const groups = new Set<string>()
    for (const m of MODULES) {
      for (const t of m.tabs) {
        t.keys?.forEach((k) => claimed.add(k))
        if (t.group) groups.add(t.group)
      }
    }
    INTERNAL_KEYS.forEach((k) => claimed.add(k))
    // 自建模块：网站 + 模块设置；里面有审美站点的，审美的采集设置也放进来（「抓取与提取」里就不再重复）。
    const designHome = sourceModules.find((m) => feeds.some((f) => f.module_id === m.id && f.kind === 'design'))
    const own: ModuleDef[] = sourceModules.map((m) => ({
      id: `mod:${m.id}`,
      icon: m.icon || '🧩',
      label: m.name,
      desc: `${m.feed_count} 个网站。侧栏「模块 → ${m.name}」只看这些网站的内容。`,
      source: m,
      tabs: [
        { id: 'feeds', label: '网站', render: 'modfeeds' },
        ...(designHome?.id === m.id ? [{ id: 'design', label: '采集设置', group: 'design' }] : []),
        { id: 'manage', label: '模块设置', render: 'modsettings' },
      ],
    }))
    const base = MODULES.map((m) => (m.id === 'collect' && designHome ? { ...m, tabs: m.tabs.filter((t) => t.id !== 'design') } : m))
    if (!admin) {
      return [...base, ...own]
        .map((m) => ({ ...m, tabs: m.tabs.filter((t) => memberTabAllowed(m.id, t.id)) }))
        .filter((m) => m.tabs.length > 0)
    }
    const leftover = (fields ?? []).filter((f) => !claimed.has(f.key) && !groups.has(f.group))
    if (!leftover.length) return [...base, ...own]
    const extraGroups = [...new Set(leftover.map((f) => f.group))]
    return [
      ...base,
      ...own,
      {
        id: 'other',
        icon: '🗃️',
        label: '其他',
        desc: '后端有、但还没排进上面任何一页的设置。',
        tabs: extraGroups.map((g) => ({ id: g, label: GROUP_LABEL[g] ?? g, group: g })),
      },
    ]
  }, [fields, sourceModules, feeds, admin])

  const claimedKeys = useMemo(() => {
    const s = new Set<string>()
    modules.forEach((m) => m.tabs.forEach((t) => t.keys?.forEach((k) => s.add(k))))
    return s
  }, [modules])

  const tabFields = (tab: TabDef): SettingField[] => {
    if (!fields) return []
    if (tab.keys) return tab.keys.map((k) => byKey.get(k)).filter((f): f is SettingField => Boolean(f))
    if (tab.group) return fields.filter((f) => f.group === tab.group && !claimedKeys.has(f.key))
    return []
  }

  const isDirty = (f: SettingField) =>
    f.kind === 'secret' ? String(draft[f.key] ?? '').trim() !== '' : draft[f.key] !== f.value
  const dirtyKeys = (fields ?? []).filter(isDirty).map((f) => f.key)
  const tabDirty = (tab: TabDef) => tabFields(tab).some(isDirty)

  const module = modules.find((m) => m.id === moduleId) ?? modules.find((m) => m.id === firstOf(ws)) ?? modules[0]
  const tab = module.tabs.find((t) => t.id === tabByModule[module.id]) ?? module.tabs[0]
  const setTab = (id: string) => setTabByModule((prev) => ({ ...prev, [module.id]: id }))

  const save = async () => {
    // 发布是这里唯一收不回的动作：打开发布队列、关掉测试模式，都要人再点一次头。
    const turningOn = (key: string) =>
      dirtyKeys.includes(key) && Boolean(draft[key]) && !byKey.get(key)?.value
    const turningOff = (key: string) =>
      dirtyKeys.includes(key) && !draft[key] && Boolean(byKey.get(key)?.value)
    if (
      turningOn('publish_enabled') &&
      !window.confirm(
        `打开发布队列后，审核与成片里排进队列的片子会按节奏真的发到平台上${draft.publish_private ? '（测试模式：仅自己可见）' : '，公开可见'}。确定打开？`,
      )
    ) {
      return
    }
    if (
      turningOff('publish_private') &&
      !window.confirm('关掉测试模式后，发出去的视频所有人都看得到，发出去就收不回。确定关掉？')
    ) {
      return
    }
    setSaving(true)
    setError(null)
    try {
      const fresh = await api.saveSettings(Object.fromEntries(dirtyKeys.map((k) => [k, draft[k]])))
      setFields(fresh)
      setDraft(Object.fromEntries(fresh.map((x) => [x.key, x.value])))
      setSaved(true)
      window.setTimeout(() => setSaved(false), 2000)
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  // 右侧 AI 助手（2026-12-03）：渠道相关的页面都有；开关记在这个浏览器里，宽屏默认打开。
  // AI 助手用的是站点的模型额度：只给管理员。
  const agentHere = admin && (['rss', 'sources', 'social'].includes(module.id) || module.id.startsWith('mod:'))
  const [agentOpen, setAgentOpen] = useState(() => {
    try {
      const saved = window.localStorage.getItem('infohub.agentPanel')
      return saved ? saved === '1' : window.innerWidth >= 1280
    } catch {
      return window.innerWidth >= 1280
    }
  })
  const toggleAgent = (open: boolean) => {
    setAgentOpen(open)
    try { window.localStorage.setItem('infohub.agentPanel', open ? '1' : '0') } catch { /* 隐私模式 */ }
  }

  const serverModule = (m: ModuleDef) => m.tabs.some((t) => !t.render || t.render === 'fields')
  const render = tab.render ?? 'fields'

  return (
    <section className="settings-page flex min-w-0 flex-1 overflow-hidden">
      {/* ---- 侧栏：模块 ---- */}
      <aside className="settings-navigation flex w-52 shrink-0 flex-col overflow-y-auto border-r border-line bg-surface-alt/30 py-3">
        <p className="px-4 pb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">设置中心</p>
        {admin && <div className="settings-workspaces" role="tablist" aria-label="哪个工作区的设置">
          {(Object.keys(WORKSPACE_LABEL) as Mode[]).filter((w) => w !== 'publishhub' || (hasPublishHub && (plugins === null || plugins.some((p) => p.id === 'publishhub')))).map((w) => (
            <button key={w} role="tab" aria-selected={w === ws} onClick={() => switchWs(w)} className={w === ws ? 'is-active' : ''}
              title={`${WORKSPACE_LABEL[w]} 的设置`}>
              {WORKSPACE_LABEL[w].replace('Hub', '')}
            </button>
          ))}
        </div>}
        {[START_SECTION, ...WORKSPACE_SECTIONS[ws], ...SHARED_SECTIONS].map(({ label, modules: ids, channels }) => <Fragment key={label}>
          <div className="settings-section-label flex items-center">
            <span className="flex-1">{label}</span>
            {channels && (
              <button className="settings-section-add" onClick={() => setAddingModule(true)} title="新建模块：一组网站，例如审美网站" aria-label="新建模块">
                <Icon name="plus" size={14} />
              </button>
            )}
          </div>
          {[...ids, ...(channels ? sourceModules.map((m) => `mod:${m.id}`) : [])]
            .map((id) => modules.find((m) => m.id === id)).filter((m): m is ModuleDef => Boolean(m)).map((m) => {
          const dirty = serverModule(m) && m.tabs.some(tabDirty)
          return (
            <button
              key={m.id}
              onClick={() => setModuleId(m.id)}
              aria-current={m.id === module.id ? 'page' : undefined}
              className={`mx-2 flex shrink-0 items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm transition-colors ${
                m.id === module.id ? 'bg-accent/12 font-medium text-accent' : 'hover:bg-surface-alt'
              }`}
            >
              <SymbolIcon symbol={m.icon} size={16} />
              <span className="flex-1">{m.label}</span>
              {dirty && <span className="h-1.5 w-1.5 rounded-full bg-accent" title="有没保存的改动" />}
            </button>
          )
          })}
          {channels && (
            <button onClick={() => setAddingModule(true)} className="settings-add-module">
              <Icon name="plus" size={14} />添加模块
            </button>
          )}
        </Fragment>)}
      </aside>
      {addingModule && <NewModule onCancel={() => setAddingModule(false)} onDone={(m) => {
        setAddingModule(false)
        onFeedsChanged()
        setModuleId(`mod:${m.id}`)
        setTabByModule((prev) => ({ ...prev, [`mod:${m.id}`]: 'feeds' }))
      }} />}

      {/* ---- 右边：顶栏标签 + 内容 ---- */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="border-b border-line bg-surface px-6 pt-3.5">
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold">
                <span className="inline-flex items-center gap-2"><SymbolIcon symbol={module.icon} size={17} />{module.label}</span>
              </h2>
              {module.desc && <p className="mt-0.5 truncate text-xs text-ink-soft">{module.desc}</p>}
            </div>
            {agentHere && !agentOpen && (
              <button onClick={() => toggleAgent(true)} className="agent-open-btn" title="打开 AI 助手：自动找源、订阅、分组">
                <Icon name="sparkles" size={14} />AI 助手
              </button>
            )}
            {saved && <span className="text-xs text-ok">已保存</span>}
            {dirtyKeys.length > 0 && !saved && (
              <span className="text-xs text-ink-soft">{dirtyKeys.length} 项未保存</span>
            )}
            {(render === 'fields' || render === 'engine' || dirtyKeys.length > 0) && <button
              onClick={() => void save()}
              disabled={saving || dirtyKeys.length === 0}
              className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
            >
              {saving ? '保存中…' : '保存'}
            </button>}
          </div>
          <nav className="mt-2.5 flex gap-1 overflow-x-auto">
            {module.tabs.map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-3 pb-2 text-sm transition-colors ${
                  t.id === tab.id ? 'border-accent font-medium text-ink' : 'border-transparent text-ink-soft hover:text-ink'
                }`}
              >
                {t.label}
                {(!t.render || t.render === 'fields') && tabDirty(t) && (
                  <span className="h-1.5 w-1.5 rounded-full bg-accent" />
                )}
              </button>
            ))}
          </nav>
        </header>

        <div className="flex min-h-0 flex-1">
        <div className="min-w-0 flex-1 overflow-y-auto">
          {error && <p className="px-6 py-3 text-sm text-accent">{error}</p>}

          {render === 'fields' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              {!fields && !error && <p className="px-5 py-6 text-sm text-ink-soft">加载中…</p>}
              {fields && (
                <Section title={tab.label}>
                  {tab.hint && <p className="-mt-1 text-xs leading-snug text-ink-soft">{tab.hint}</p>}
                  {tabFields(tab).length === 0 && <p className="text-sm text-ink-soft">这一页没有设置项。</p>}
                  {tabFields(tab).map((f) => (
                    <div key={f.key}>
                      <Row
                        label={f.label}
                        stacked={f.kind !== 'bool' && f.kind !== 'int'}
                        help={f.kind === 'secret' && f.is_set ? `${f.help} （已保存密钥，留空则不改动）` : f.help}
                      >
                        <FieldControl
                          field={f}
                          value={draft[f.key]}
                          onChange={(v) => setDraft((d) => ({ ...d, [f.key]: v }))}
                        />
                      </Row>
                    </div>
                  ))}
                  {tab.id === 'auto' && <PickNow onChanged={onCreateChanged} />}
                  {tab.id === 'queue' && Boolean(draft.publish_enabled) && !draft.publish_private && (
                    <p className="rounded-md border border-accent/40 bg-accent/5 p-2.5 text-xs text-accent">
                      发布队列开着、测试模式关着：排进队列的片子会公开发出去，发出去就收不回。
                    </p>
                  )}
                  {tab.group === 'github' && (
                    <>
                      <Row label="快捷键" stacked help={`在网页里按 ${formatHotkey(prefs.issueHotkey)} 弹出新建窗口。只保存在当前浏览器；Backspace 可关闭。`}>
                        <HotkeyRecorder value={prefs.issueHotkey} onChange={(v) => onPrefChange('issueHotkey', v)} />
                      </Row>
                      <p className="text-xs leading-relaxed text-ink-soft">
                        生成 Fine-grained token：GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens，仓库只选上面那个，权限 Issues 选 Read and write；要附截图再加 Contents 的 Read and write（截图存到仓库的 issue-assets 分支，没有这个权限时 Issue 照发，只是不带图）。
                      </p>
                    </>
                  )}
                  {tab.group === 'radar' && (
                    <p className="text-xs leading-relaxed text-ink-soft">
                      小红书、抖音、快手搜索用的是「搜索号」：在「信息渠道 → 社交媒体 → 登录与账号」里登录（登录的是网页版，专门拿来搜、不拿来发）。B 站不登录也能搜。
                    </p>
                  )}
                </Section>
              )}
              {tab.id === 'ai_page' && <AIPageSources feeds={feeds} onChanged={onFeedsChanged} />}
            </div>
          )}

          {render === 'engine' && EngineSettings && (
            <div className="flex min-h-full">
              <EngineSettings template={String(draft.createhub_beatreel_template ?? 'auto')}
                aspect={String(draft.createhub_beatreel_aspect ?? '')}
                onChange={(key: string, value: string) => setDraft((d) => ({ ...d, [key]: value }))} />
            </div>
          )}

          {render === 'accounts' && <AccountsPage />}
          {render === 'connections' && <ConnectionsPage hideTitle only={tab.connections} onOpenDetails={admin ? () => {
            setWs('publishhub')
            setModuleId('publish')
            setTabByModule((prev) => ({ ...prev, publish: 'accounts' }))
          } : undefined} />}
          {render === 'modfeeds' && module.source && <FeedTable key={module.id} sourceModule={module.source} modules={sourceModules}
            feeds={feeds} folders={folders} config={config}
            group={channelGroups[module.id] ?? '*'} onGroup={(name) => setChannelGroups((groups) => ({ ...groups, [module.id]: name }))}
            onChanged={onFeedsChanged} />}
          {render === 'modsettings' && module.source && <ModuleEditor module={module.source} onChanged={onFeedsChanged}
            onDeleted={() => { onFeedsChanged(); setModuleId('sources') }} />}
          {render === 'integrations' && <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-2"><IntegrationSettings /></div>}
          {render === 'mcp' && <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-2"><McpSettings onGoTokens={() => setTab('tokens')} /></div>}
          {render === 'apidocs' && <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-2"><ApiDocs /></div>}

          {render === 'modules' && (
            <ModulesPage
              onOpenSettings={(m, t) => {
                setModuleId(m)
                setTabByModule((prev) => ({ ...prev, [m]: t }))
              }}
            />
          )}

          {render === 'aiproviders' && <AIProviders />}
          {render === 'collect-modules' && fields && (
            <CollectModules fields={fields.filter((f) => f.group === 'schedule')} draft={draft}
              onChange={(k, v) => setDraft((d) => ({ ...d, [k]: v }))} />
          )}
          {render === 'intelligence-library' && <IntelligenceLibrary />}
          {render === 'telegram-summary-api' && admin && <TelegramSummaryApi />}
          {render === 'extagent' && <ExternalAgentPanel admin={admin} />}
          {render === 'plugins' && <PluginsPage onGo={(m, t) => {
            const owner = workspaceOf(m)
            if (owner) setWs(owner)
            setModuleId(m)
            if (t) setTabByModule((prev) => ({ ...prev, [m]: t }))
          }} />}
          {render === 'setup' && <SetupChecklist onGo={(m, t) => {
            const owner = workspaceOf(m)
            if (owner) setWs(owner)
            setModuleId(m)
            if (t) setTabByModule((prev) => ({ ...prev, [m]: t }))
          }} />}
          {render === 'users' && <div className="mx-auto w-full max-w-4xl px-4 pb-10 pt-4"><UserAdmin /></div>}
          {render === 'billingadmin' && <div className="mx-auto w-full max-w-4xl px-4 pb-10 pt-4"><BillingAdmin /></div>}
          {render === 'personal' && <Personal key={tab.personal} section={tab.personal ?? 'profile'} />}
          {render === 'plan' && (
            <div className="mx-auto w-full max-w-3xl space-y-3 px-4 pb-10 pt-2 text-sm">
              <p>当前套餐：<b>{planLabel(me)}</b>
                {me.creator && me.role !== 'admin' && me.plan_expires_at && <span className="text-ink-soft">，到期 {me.plan_expires_at.slice(0, 10)}</span>}
              </p>
              {me.role !== 'admin' && me.limits && (
                <p className="text-xs text-ink-soft">订阅上限 {me.limits.max_feeds ?? '不限'} 个源 · 每天手动 AI {me.limits.ai_daily ?? '不限'} 次</p>
              )}
              <button className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90" onClick={() => openPlan()}>
                {me.role === 'admin' ? '查看会员页' : me.creator ? '续费 / 输入兑换码' : '升级创作者 / 输入兑换码'}
              </button>
            </div>
          )}

          {render === 'beatreel' && BeatreelModels && (
            <div className="mx-auto w-full max-w-2xl px-5 py-4 pb-10">
              <p className="mb-3 text-xs leading-relaxed text-ink-soft">
                以下模型按环节保存；默认模板和画面方向使用设置中心顶部的保存按钮。改动从下一条任务开始生效。
              </p>
              <BeatreelModels />
            </div>
          )}

          {render === 'feeds' && <FeedTable key={module.id} module={tab.channel} modules={sourceModules} feeds={feeds} folders={folders} config={config}
            group={channelGroups[module.id] ?? '*'} onGroup={(name) => setChannelGroups((groups) => ({ ...groups, [module.id]: name }))}
            onChanged={onFeedsChanged} />}
          {render === 'groups' && <GroupManager feeds={feeds} folders={folders} onChanged={onFeedsChanged} onBrowse={(name) => {
            setChannelGroups((groups) => ({ ...groups, sources: name }))
            setTab('feeds')
          }} />}

          {render === 'homecards' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              <Section title="首页显示的卡片">
                {HOME_CARDS.map((c) => (
                  <Row key={c.id} label={c.label} help={c.hint}>
                    <Toggle
                      on={!prefs.homeHidden.includes(c.id)}
                      onChange={(on) =>
                        onPrefChange(
                          'homeHidden',
                          on ? prefs.homeHidden.filter((x) => x !== c.id) : [...prefs.homeHidden, c.id],
                        )
                      }
                    />
                  </Row>
                ))}
              </Section>
            </div>
          )}

          {render === 'sidebar' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              <Section title="InfoHub 侧栏显示的模块">
                {sidebarModules(plugins, admin).map((c) => (
                  <Row key={c.id} label={`${c.icon} ${c.label}`} help={c.hint}>
                    <Toggle
                      on={!prefs.sidebarHidden.includes(c.id)}
                      onChange={(on) =>
                        onPrefChange(
                          'sidebarHidden',
                          on ? prefs.sidebarHidden.filter((x) => x !== c.id) : [...prefs.sidebarHidden, c.id],
                        )
                      }
                    />
                  </Row>
                ))}
                <p className="text-xs text-ink-soft">顺序和侧栏一致。首页、全部和分组列表一直显示；日报、雷达、自动化这些是插件，在「系统 → 插件」里启用后才会出现在这里。</p>
              </Section>
            </div>
          )}

          {render === 'look' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              <Section title="外观">
                <Row label="主题">
                  <div className="flex rounded-md border border-line p-0.5">
                    {THEMES.map((t) => (
                      <button
                        key={t.value}
                        onClick={() => onPrefChange('theme', t.value)}
                        className={`rounded px-2.5 py-1 text-xs ${
                          prefs.theme === t.value ? 'bg-accent text-white' : 'text-ink-soft hover:text-ink'
                        }`}
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>
                </Row>
                <Row label="正文字号" help={`${Math.round(prefs.articleScale * 100)}%`}>
                  <input
                    type="range"
                    min={0.85}
                    max={1.4}
                    step={0.05}
                    value={prefs.articleScale}
                    onChange={(e) => onPrefChange('articleScale', Number(e.target.value))}
                    className="w-40 accent-accent"
                  />
                </Row>
              </Section>
              <Section title="阅读">
                <Row label="打开后自动标为已读">
                  <Toggle on={prefs.markReadOnOpen} onChange={(v) => onPrefChange('markReadOnOpen', v)} />
                </Row>
                <Row label="滚动列表时自动标为已读" help="在文章列表里向下滚动，滑出列表上沿的未读文章会自动标为已读。默认关闭，只对当前浏览器生效。">
                  <Toggle on={prefs.markReadOnScroll} onChange={(v) => onPrefChange('markReadOnScroll', v)} />
                </Row>
                <Row label="自动翻译" help="每打开一篇文章就自动翻译一次。">
                  <Toggle on={prefs.autoTranslate} onChange={(v) => onPrefChange('autoTranslate', v)} />
                </Row>
                <Row label="自动生成摘要" help="每打开一篇都会消耗一次 AI 调用。">
                  <Toggle on={prefs.autoSummarise} onChange={(v) => onPrefChange('autoSummarise', v)} />
                </Row>
              </Section>
            </div>
          )}
        </div>
        {agentHere && agentOpen && (
          <AgentPanel page={module.id.startsWith('mod:') ? 'sources' : module.id} onMutated={onFeedsChanged} onClose={() => toggleAgent(false)} />
        )}
        </div>
      </div>
    </section>
  )
}

/** 按最新一份日报、用已保存的设置现在就挑一次选题。 */
function PickNow({ onChanged }: { onChanged: () => void }) {
  const [picking, setPicking] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const pick = async () => {
    setPicking(true)
    setMsg(null)
    try {
      const res = await api.autoselect()
      setMsg(
        res.picked.length
          ? { ok: true, text: `按 ${res.report_date} 的日报挑了 ${res.picked.length} 条：${res.picked.map((t) => t.title).join('；')}` }
          : {
              ok: true,
              text: `${res.report_date} 的日报没有可再挑的了：这份日报的额度是 ${res.limit} 条，已经挑满，或者剩下的都被排除了。`,
            },
      )
      onChanged()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setPicking(false)
    }
  }

  return (
    <div className="rounded-md border border-line bg-surface-alt/40 p-3 text-xs">
      <div className="flex items-center gap-3">
        <p className="flex-1 text-ink-soft">不想等明天：按最新一份日报、用已保存的设置现在就挑一次，不会超过上面的条数。</p>
        <button
          onClick={() => void pick()}
          disabled={picking}
          className="shrink-0 rounded-md border border-line px-2.5 py-1.5 hover:bg-surface-alt disabled:opacity-40"
        >
          {picking ? '挑选中…' : '现在挑一次'}
        </button>
      </div>
      {msg && <p className={`mt-2 ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
    </div>
  )
}

// ---------------------------------------------------------------- 渠道表 ----
const SELECT = 'channel-select'

function FeedTable({ feeds, folders, config, group, onGroup, onChanged, module, sourceModule, modules }: {
  feeds: Feed[]; folders: Folder[]; config: ClientConfig | null
  group: string; onGroup: (name: string) => void; onChanged: () => void
  module?: ChannelKindGroup
  /** 自建模块的「网站」页：只列这个模块的，添加的网站归进它。 */
  sourceModule?: SourceModule
  modules: SourceModule[]
}) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<'' | FeedKind>('')
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [adding, setAdding] = useState(false)
  // RSS 页：「已订阅」和「发现订阅源」两种模式（2026-12-03）。
  const [discover, setDiscover] = useState(false)
  const ctx = useContextMenu()

  const visible = useMemo(() => feeds.filter((f) => f.external_id !== '__seeded__' &&
    (!module || CHANNEL_KINDS[module].includes(f.kind)) && (!sourceModule || f.module_id === sourceModule.id)), [feeds, module, sourceModule])
  const allDesign = visible.length > 0 && visible.every((f) => f.kind === 'design')
  const addLabel = sourceModule ? '添加网站' : module === 'rss' ? '添加 RSS 订阅' : module === 'social' ? '添加账号或关键词' : module === 'design' ? '添加审美网站' : '添加渠道'
  const kinds = useMemo(() => [...new Set(visible.map((f) => f.kind))], [visible])
  const sortedFolders = useMemo(
    () => [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id),
    [folders],
  )
  const folderRank = useMemo(() => new Map(sortedFolders.map((f, i) => [f.name, i])), [sortedFolders])
  useEffect(() => {
    if (group !== '*' && group && !folderRank.has(group)) onGroup('*')
  }, [group, folderRank, onGroup])

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return visible
      .filter((f) => !kind || f.kind === kind)
      .filter((f) => group === '*' || (group === '' ? !f.folder : f.folder === group))
      .filter((f) => !q || f.title.toLowerCase().includes(q) || f.external_id.toLowerCase().includes(q))
      .sort(
        (a, b) =>
          (folderRank.get(a.folder ?? '') ?? 999) - (folderRank.get(b.folder ?? '') ?? 999) ||
          a.sort_order - b.sort_order ||
          a.title.localeCompare(b.title),
      )
  }, [visible, kind, group, query, folderRank])

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    try {
      await fn()
    } catch (err) {
      window.alert(`操作失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  const patch = (feed: Feed, body: Parameters<typeof api.updateFeed>[1]) => run(() => api.updateFeed(feed.id, body))

  const bulkMove = (folder: string) => {
    const ids = [...selected]
    if (!ids.length) return
    // 逐个 PATCH：后端按目标分组排在末尾，和侧栏拖进去的效果一样。
    void run(async () => {
      for (const id of ids) await api.updateFeed(id, { folder })
    }).then(() => setSelected(new Set()))
  }
  const bulkModule = (moduleId: number) => {
    const ids = [...selected]
    if (!ids.length) return
    void run(async () => {
      for (const id of ids) await api.updateFeed(id, { module_id: moduleId })
    }).then(() => setSelected(new Set()))
  }

  const allChecked = rows.length > 0 && rows.every((r) => selected.has(r.id))

  return (
    <div className="channel-manager">
      {module === 'rss' && (
        <div className="feed-mode-switch" role="tablist" aria-label="已订阅或发现新的订阅源">
          <button role="tab" aria-selected={!discover} className={!discover ? 'is-active' : ''} onClick={() => setDiscover(false)}>
            <Icon name="rss" size={14} />已订阅<span>{visible.length}</span>
          </button>
          <button role="tab" aria-selected={discover} className={discover ? 'is-active' : ''} onClick={() => setDiscover(true)}>
            <Icon name="compass" size={14} />发现订阅源<span>8000+</span>
          </button>
        </div>
      )}
      {discover ? (
        <FeedCatalog initialQuery={query} folders={folders} defaultFolder={group === '*' ? '' : group} onChanged={onChanged} />
      ) : <>
      <div className="channel-manager-toolbar">
        <label className="channel-search"><Icon name="search" size={15} />
          <input
            type="search"
            aria-label="搜索渠道"
            value={query}
            onChange={(e) => { setQuery(e.target.value); setSelected(new Set()) }}
            placeholder={module === 'rss' ? '搜索已添加的 RSS（想找新的源，点上面「发现订阅源」）' : sourceModule ? '搜索这个模块的网站' : '搜索渠道'}
          />
        </label>
        {module !== 'rss' && module !== 'design' && !allDesign && <select aria-label="渠道类型" value={kind} onChange={(e) => { setKind(e.target.value as '' | FeedKind); setSelected(new Set()) }} className={SELECT}>
          <option value="">全部类型</option>
          {kinds.map((k) => (
            <option key={k} value={k}>
              {KIND_LABEL[k]}
            </option>
          ))}
        </select>}
        <select aria-label="筛选分组" value={group} onChange={(e) => { onGroup(e.target.value); setSelected(new Set()) }} className={SELECT}>
          <option value="*">全部分组</option>
          <option value="">未分组</option>
          {sortedFolders.map((f) => (
            <option key={f.id} value={f.name}>
              {f.icon} {f.name}
            </option>
          ))}
        </select>
        <button className="channel-primary ml-auto" onClick={() => setAdding(true)}><Icon name="plus" size={15} />{addLabel}</button>
      </div>
      {adding && <AddFeed
        module={module}
        sourceModule={sourceModule}
        designFirst={Boolean(sourceModule) && allDesign}
        folders={folders}
        initialFolder={group === '*' ? '' : group}
        telegramEnabled={config?.telegram_enabled ?? false}
        xSearchEnabled={config?.x_search_enabled ?? false}
        searchPlatforms={config?.search_platforms ?? {}}
        onCancel={() => setAdding(false)}
        onDone={() => { setAdding(false); onChanged() }}
      />}
      {module === 'rss' && query.trim() && (
        <button className="feed-discover-hint" onClick={() => setDiscover(true)}>
          <Icon name="compass" size={14} />
          {rows.length ? '没找到想要的？' : '已订阅里没有。'}在 8000+ 个订阅源里搜「{query.trim()}」<Icon name="arrow" size={13} />
        </button>
      )}
      <div className="channel-manager-count">
        <span>{rows.length} {sourceModule ? '个网站' : '个渠道'}</span>
        {selected.size > 0 && (
          <span className="ml-auto flex items-center gap-2 rounded-md bg-accent/10 px-2 py-1 text-xs">
            已选 {selected.size} 个，移到
            <select
              value="__"
              aria-label="将所选渠道移到分组"
              disabled={busy}
              onChange={(e) => {
                const v = e.target.value
                if (v === '__new') {
                  const name = window.prompt('新分组的名字')?.trim()
                  if (name) bulkMove(name)
                } else if (v !== '__') bulkMove(v)
              }}
              className={SELECT}
            >
              <option value="__">选择分组…</option>
              <option value="">未分组</option>
              {sortedFolders.map((f) => (
                <option key={f.id} value={f.name}>
                  {f.icon} {f.name}
                </option>
              ))}
              <option value="__new">＋ 新建分组…</option>
            </select>
            {sourceModule ? (
              <button className="text-ink-soft hover:text-ink" disabled={busy} onClick={() => bulkModule(0)}>移出模块</button>
            ) : modules.length > 0 && (
              <select value="__" aria-label="将所选渠道加入模块" disabled={busy} className={SELECT}
                onChange={(e) => { if (e.target.value !== '__') bulkModule(Number(e.target.value)) }}>
                <option value="__">加入模块…</option>
                {modules.map((m) => <option key={m.id} value={m.id}>{m.icon} {m.name}</option>)}
                <option value="0">移出模块</option>
              </select>
            )}
            <button className="text-ink-soft hover:text-ink" onClick={() => setSelected(new Set())}>
              取消
            </button>
          </span>
        )}
      </div>

      <div className="channel-table-wrap">
        <table className="channel-table">
          <thead className="bg-surface-alt/60 text-left text-[11px] text-ink-soft">
            <tr>
              <th className="w-8 px-2 py-2">
                <input
                  type="checkbox"
                  aria-label="选择当前渠道"
                  checked={allChecked}
                  onChange={(e) => setSelected(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())}
                />
              </th>
              <th className="py-2 font-normal">渠道</th>
              <th className="py-2 font-normal">分组</th>
              <th className="channel-wide-col py-2 font-normal">状态</th>
              <th className="w-8 py-2" />
            </tr>
          </thead>
          <tbody>
            {rows.map((feed) => (
              <tr
                key={feed.id}
                onContextMenu={(ev) => ctx.open(ev, feedMenuItems(feed, { folders, onChanged }), feed.title)}
                className={`border-t border-line/60 ${selected.has(feed.id) ? 'bg-accent/5' : 'hover:bg-surface-alt/50'}`}
              >
                <td className="px-2 py-1.5">
                  <input
                    type="checkbox"
                    aria-label={`选择${feed.title}`}
                    checked={selected.has(feed.id)}
                    onChange={(e) =>
                      setSelected((prev) => {
                        const next = new Set(prev)
                        if (e.target.checked) next.add(feed.id)
                        else next.delete(feed.id)
                        return next
                      })
                    }
                  />
                </td>
                <td className="max-w-[18rem] py-1.5 pr-3">
                  <span className="flex items-center gap-2">
                    <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={feed.icon} size={14} />
                    <span className="min-w-0">
                      <span className={`block truncate ${feed.is_active ? '' : 'text-ink-soft line-through'}`}>
                        {feed.title}
                      </span>
                      <span className="block truncate text-[11px] text-ink-soft">
                        {KIND_LABEL[feed.kind]}
                      </span>
                    </span>
                  </span>
                </td>
                <td className="py-1.5 pr-3">
                  <select
                    value={feed.folder ?? ''}
                    aria-label={`${feed.title}的分组`}
                    disabled={busy}
                    onChange={(e) => {
                      const v = e.target.value
                      if (v === '__new') {
                        const name = window.prompt('新分组的名字')?.trim()
                        if (name) void patch(feed, { folder: name })
                      } else void patch(feed, { folder: v })
                    }}
                    className={SELECT}
                  >
                    <option value="">未分组</option>
                    {sortedFolders.map((f) => (
                      <option key={f.id} value={f.name}>
                        {f.icon} {f.name}
                      </option>
                    ))}
                    <option value="__new">＋ 新建分组…</option>
                  </select>
                </td>
                <td className="channel-wide-col max-w-[12rem] py-1.5 pr-2 text-xs">
                  {feed.last_error ? (
                    <span className="block truncate text-accent" title={feed.last_error}>
                      抓取异常
                    </span>
                  ) : !feed.is_active ? (
                    <span className="text-ink-soft">已暂停</span>
                  ) : (
                    <span className="channel-status">正常</span>
                  )}
                </td>
                <td className="py-1.5 pr-2">
                  <button
                    onClick={(ev) => ctx.open(ev, feedMenuItems(feed, { folders, onChanged }), feed.title)}
                    className="quiet-icon-button"
                    data-action-id={feed.id}
                    aria-label={`${feed.title}的渠道操作`}
                    aria-haspopup="dialog"
                    aria-expanded={ctx.anchor?.dataset.actionId === String(feed.id)}
                    title="渠道操作"
                  >
                    <Icon name="more" size={16} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <p className="px-4 py-8 text-center text-sm text-ink-soft">
          {sourceModule && !visible.length ? '这个模块还没有网站：点右上角「添加网站」，或在「全部渠道与分组」里勾选已有的渠道，选「加入模块」。' : '没有符合条件的渠道。'}
        </p>}
      </div>
      {ctx.menu}
      </>}
    </div>
  )
}

// -------------------------------------------------------------- 分组管理 ----
function GroupManager({ feeds, folders, onChanged, onBrowse }: {
  feeds: Feed[]; folders: Folder[]; onChanged: () => void; onBrowse: (name: string) => void
}) {
  const sorted = useMemo(() => [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id), [folders])
  const counts = useMemo(() => {
    const result = new Map<string, number>()
    for (const feed of feeds) {
      if (feed.external_id === '__seeded__') continue
      const key = feed.folder ?? ''
      result.set(key, (result.get(key) ?? 0) + 1)
    }
    return result
  }, [feeds])
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const current = folders.find((folder) => folder.id === editing)

  const move = async (index: number, delta: number) => {
    const next = sorted.map((folder) => folder.id)
    const [id] = next.splice(index, 1)
    next.splice(index + delta, 0, id)
    setBusy(true)
    setError('')
    try {
      await api.reorderFolders(next)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="channel-manager">
      <div className="channel-manager-toolbar">
        <span className="text-sm text-ink-soft">{sorted.length} 个分组</span>
        <button className="channel-primary ml-auto" onClick={() => setAdding(true)}><Icon name="plus" size={15} />新建分组</button>
      </div>
      {adding && <NewGroup onCancel={() => setAdding(false)} onDone={() => { setAdding(false); onChanged() }} />}
      {current && <GroupEditor folder={current} feedCount={counts.get(current.name) ?? 0} onClose={() => setEditing(null)}
        onChanged={() => { setEditing(null); onChanged() }} />}
      {error && <p role="alert" className="mb-2 text-sm text-accent">{error}</p>}
      <div className="managed-groups">
        {sorted.map((folder, index) => (
          <div className="managed-group" key={folder.id}>
            <button className="managed-group-link" onClick={() => onBrowse(folder.name)}>
              <span className="managed-group-icon"><SymbolIcon symbol={folder.icon || '📁'} size={17} /></span>
              <span className="min-w-0 flex-1 truncate">{folder.name}</span>
              <small>{counts.get(folder.name) ?? 0} 个渠道</small>
              <Icon name="right" size={14} />
            </button>
            <div className="managed-group-actions">
              <button className="quiet-icon-button" disabled={busy || index === 0} onClick={() => void move(index, -1)}
                title="上移" aria-label={`上移${folder.name}`}><Icon name="down" size={15} className="rotate-180" /></button>
              <button className="quiet-icon-button" disabled={busy || index === sorted.length - 1} onClick={() => void move(index, 1)}
                title="下移" aria-label={`下移${folder.name}`}><Icon name="down" size={15} /></button>
              <button className="quiet-icon-button" onClick={() => setEditing(folder.id)}
                title="编辑分组" aria-label={`编辑${folder.name}`}><Icon name="settings" size={15} /></button>
            </div>
          </div>
        ))}
        <div className="managed-group">
          <button className="managed-group-link" onClick={() => onBrowse('')}>
            <span className="managed-group-icon"><Icon name="inbox" size={17} /></span>
            <span className="min-w-0 flex-1 truncate">未分组</span>
            <small>{counts.get('') ?? 0} 个渠道</small>
            <Icon name="right" size={14} />
          </button>
        </div>
      </div>
    </div>
  )
}
