const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export function designCoverUrl(src: string | null | undefined): string | null {
  return src && /^\/api\/design\/assets\/[a-f0-9]{64}\.webp$/.test(src) ? `${BASE}${src.slice(4)}` : null
}

export type FeedKind =
  | 'rss'
  | 'website'
  | 'telegram'
  | 'github_trending'
  | 'hackernews'
  | 'twitter'
  | 'reddit'
  | 'mediacrawler'
  | 'douyin_hot'
  | 'xhs_hot_60s'
  | 'push'
  | 'x_search'
  | 'xhs_search'
  | 'social_search'
  | 'v2ex'
  | 'epwk'
  | 'design'

export interface Feed {
  id: number
  kind: FeedKind
  external_id: string
  title: string
  site_url: string | null
  folder: string | null
  is_active: boolean
  sort_order: number
  /** Whether the pain-point scorer reads this feed's entries. */
  pain_scan: boolean
  ai_page_enabled: boolean
  ai_page_prompt: string | null
  /** 「常用源」：右键收藏的源，侧栏钉在分组上面。 */
  is_favorite: boolean
  /** 自己设的图标：emoji 或图片地址；null 用默认（网站 favicon / 来源类型的图标）。 */
  icon?: string | null
  /** 属于哪个「信息渠道」自建模块（SourceModule.id）；null = 不在模块里。 */
  module_id?: number | null
  unread: number
  last_fetched_at: string | null
  last_error: string | null
}

/** 内置的几类渠道：设置中心「信息渠道」下 RSS 订阅、社交媒体两页按来源类型筛。 */
export type ChannelKindGroup = 'rss' | 'social' | 'design'
export const CHANNEL_KINDS: Record<ChannelKindGroup, FeedKind[]> = {
  rss: ['rss'],
  social: ['twitter', 'x_search', 'xhs_search', 'social_search', 'mediacrawler', 'douyin_hot', 'xhs_hot_60s', 'telegram', 'reddit'],
  design: ['design'],
}

/** 「信息渠道」里自建的模块：一组网站的集合（审美网站是内置的第一个）。 */
export interface SourceModule {
  id: number
  name: string
  icon: string
  sort_order: number
  feed_count: number
}

export interface Folder {
  id: number
  name: string
  icon: string
  sort_order: number
  feed_count: number
  daily_digest_enabled?: boolean
  daily_digest_hour?: number
}

export type NoteColor = 'yellow' | 'green' | 'blue' | 'pink' | 'purple'

export interface EntryNote {
  id: number
  entry_id: number
  quote: string
  note: string
  color: NoteColor
  reading_mode: 'translation' | 'original' | 'both' | 'ai'
  context_prefix: string
  context_suffix: string
  created_at: string
  updated_at: string
  entry_title: string
  entry_title_translated: string | null
  entry_url: string | null
  feed_id: number | null
  feed_title: string
  feed_kind: FeedKind | null
  folder: string | null
}

export interface FolderDigestHighlight {
  entry_id: number | null
  title: string
  source: string
  url: string | null
  summary: string
}

export interface FolderDigestPayload {
  folder: string
  date: string
  window?: string
  headline: string
  overview: string
  highlights: FolderDigestHighlight[]
  trends: string[]
  takeaways: string[]
}

export interface FolderDigest {
  id: number
  folder_id: number
  folder_name: string
  digest_date: string
  status: 'pending' | 'running' | 'ready' | 'failed'
  headline: string | null
  summary: string | null
  payload: FolderDigestPayload | null
  entry_count: number
  model: string | null
  error: string | null
  created_at: string
  generated_at: string | null
}

export interface AgentContext {
  workspace?: string
  view?: string
  folder_id?: number
  folder_name?: string
  feed_id?: number
  feed_title?: string
  entry_id?: number
  entry_title?: string
  digest_id?: number
  digest_date?: string
  selected_quote?: string
}

/** The scorer's verdict on one post. Every field is best-effort: it comes from
 *  a model, and an older row may predate a field the UI now shows. */
export interface PainVerdict {
  is_pain?: boolean
  who?: string
  one_liner?: string
  severity?: number
  frequency?: number
  paying?: number
  paying_evidence?: string
  existing?: string[]
  buildable?: number
  buildable_why?: string
  opportunity?: string
  score?: number
}

export interface AIReadingPage {
  html?: string | null
  title: string
  lead: string
  facts: { label: string; value: string }[]
  sections: { heading: string; paragraphs: string[]; bullets: string[] }[]
  links: { label: string; url: string }[]
  limitations: string[]
}

export interface Entry {
  id: number
  feed_id: number
  feed_title: string
  feed_kind: FeedKind
  title: string
  /** Auto-translated title; null until the translator has processed the entry. */
  title_translated: string | null
  url: string | null
  author: string | null
  content_html: string | null
  content_text: string | null
  page_status?: 'pending' | 'running' | 'ready' | 'failed' | null
  page_error?: string | null
  page_fetched_at?: string | null
  page_final_url?: string | null
  page_method?: string | null
  translation_is_partial: boolean
  translation_target_lang: string | null
  summary: string | null
  ai_page?: AIReadingPage | null
  ai_page_enabled?: boolean
  ai_page_status?: 'pending' | 'running' | 'ready' | 'failed' | 'stale' | null
  ai_page_error?: string | null
  ai_page_model?: string | null
  ai_page_generated_at?: string | null
  ai_page_prompt?: string | null
  ai_page_feed_prompt?: string | null
  source_text_chars?: number
  source_image_count?: number
  source_excerpt?: string | null
  translation: string | null
  published_at: string
  is_read: boolean
  is_starred: boolean
  pain_score: number | null
  pain: PainVerdict | null
  /** Set on a PATCH that just starred the entry: the CreateHub task it queued. */
  create_task?: { id: number; status: string } | null
}

// 推送源里按「报告」显示的作者（运营日报一类）。
const REPORT_AUTHORS = new Set(['PublishHub'])
REPORT_AUTHORS.add('WorkBuddy Creator')

export function isDailyReport(entry: Pick<Entry, 'feed_kind' | 'author'> | null): boolean {
  return entry?.feed_kind === 'push' && REPORT_AUTHORS.has(String(entry.author))
}

export type ReportStatus = 'pending' | 'running' | 'ready' | 'failed'

export interface ReportOutlineRow {
  title: string
  hint: string
}

export interface ReportItem {
  entry_id: number | null
  title: string
  source: string
  url: string | null
  note: string
}

export interface ReportSection {
  category: string
  summary: string
  items: ReportItem[]
}

export interface ReportPayload {
  date: string
  headline: string
  overview: string
  outline: ReportOutlineRow[]
  sections: ReportSection[]
  watchlist: string[]
}

export interface Report {
  date: string
  status: ReportStatus
  headline: string | null
  entry_count: number
  model: string | null
  error: string | null
  generated_at: string | null
  payload: ReportPayload | null
}

export interface ClientConfig {
  ai_page_enabled?: boolean
  ai_page_default_view?: boolean
  webpage_fetch_enabled?: boolean
  ai_enabled: boolean
  translate_enabled: boolean
  translate_ai_fallback?: boolean
  translate_target_lang: string
  telegram_enabled: boolean
  report_enabled: boolean
  pain_enabled: boolean
  pain_min_score: number
  x_search_enabled: boolean
  /** 小红书 / 抖音 / B 站 / 快手：有没有能拿来搜的号（B 站总是 true）。 */
  search_platforms: Record<string, boolean>
}

export interface Preset {
  name: string
  title: string
  description: string
  count: number
  /** 卡片上的 emoji、订上后进哪个分组、前几个源的名字。 */
  icon?: string
  folder?: string
  sample?: string[]
}

/** POST /feeds/preview：网址识别出的一个候选订阅源，带最近几条。 */
export interface PreviewCandidate {
  kind: FeedKind
  external_id: string
  title: string
  site_url: string
  icon?: string | null
  items: { title: string; url: string | null; published_at: string | null }[]
  subscribed: boolean
}

export interface OpmlImportResult {
  added: number
  existing: number
  skipped: { url: string; reason: string }[]
  failed: number
  limit_reached: boolean
  total: number
}

// ---------------------------------------------------------------- CreateHub --
// The video queue. Tasks are created by starring an entry (material), by a daily
// report finishing (daily), by uploads and files, or by video pipelines, and
// produced on the host by the CreateHub runner (beatreel). 'tutorial' only
// remains for tasks made before the tutorial line was removed (2026-10-09).

export type CreateTaskKind = 'material' | 'daily' | 'tutorial' | 'upload' | 'file'

export type CreateTaskStatus = 'pending' | 'running' | 'ready' | 'failed'

/** How a task got into the queue. Null for tasks queued before the field existed. */
/** pipe:<id> = 视频管线排的。 */
export type CreateTaskOrigin = 'star' | 'auto' | 'report' | 'manual' | `pipe:${number}`

export interface CreateTask {
  id: number
  kind: CreateTaskKind
  status: CreateTaskStatus
  origin: CreateTaskOrigin | null
  slug: string
  title: string
  source: string | null
  url: string | null
  entry_id: number | null
  report_date: string | null
  video_path: string | null
  final_phase: string | null
  duration_seconds: number | null
  model: string | null
  error: string | null
  requested_at: string
  started_at: string | null
  finished_at: string | null
}

export interface UploadPack {
  id: string
  title: string
  note: string
  created_at: string | null
  /** 谁传的（users.id）；没有 = 管理员的老素材包。 */
  owner_id?: number | null
  files: { name: string; size: number }[]
  task: { id: number; status: CreateTaskStatus; error: string | null } | null
}

// ---------------------------------------------------------------- 稿件台 --
// M6（2026-10-09）：一条内容 = create_tasks 的一行，从出片到审核到发布都在这里（api/desk.py）。

export type ReviewStatus = 'review' | 'approved' | 'rejected' | 'archived'
export type PublishStatus = 'queued' | 'publishing' | 'done' | 'partial' | 'failed'

/** 一个平台的发布结果（发布模块写的 create_tasks.publish_results[平台]）。 */
export interface PublishResult {
  /** ok 发出了 / failed 这次没成（tries 到 3 次就不再自动试）/ queued 等着发 */
    status?: 'ok' | 'failed' | 'queued' | string
  tries?: number
  account?: string
  url?: string
  at?: string
  error?: string
  detail?: string
  private?: boolean
}

export interface PublishLogRow {
  id: number
  task_id: number
  title: string
  platform: string
  platform_label: string
  account: string
  ok: boolean
  url: string
  detail: string
  seconds: number
  at: string
}

export interface PublishOverview {
  enabled: boolean
  private: boolean
  window: string
  queue: { id: number; title: string; status: PublishStatus; reviewed_at: string | null }[]
  log: PublishLogRow[]
}

export type PlatformModuleState = 'ok' | 'warn' | 'off' | 'down'

export interface PlatformModule {
  id: string
  name: string
  stage: string
  stage_label: string
  desc: string
  runs_in: string[]
  code: string[]
  replaces: string
  settings: [string, string] | null
  tables: string[]
  state: PlatformModuleState
  status: string
}

/** 一个采集模块：抓取间隔 + 它的源的概况（后端 collectors/schedule.py 登记表）。 */
export interface CollectModule {
  id: string
  kind: string
  label: string
  /** 间隔所在的设置项 */
  key: string
  default: number
  interval: number
  runs_in: 'worker' | 'browser'
  help: string
  feeds: number
  active: number
  failing: number
  last_fetched_at: string | null
}

export interface ModuleList {
  stages: { id: string; label: string }[]
  modules: PlatformModule[]
  processes: Record<string, { at: string; age: number } | null>
}
export type DeskView = 'making' | 'review' | 'approved' | 'published' | 'rejected' | 'all'

export interface DeskItem {
  id: number
  kind: CreateTaskKind
  status: CreateTaskStatus
  /** 发布用的标题（引擎给的，人可以改）；没有就是素材标题。 */
  title: string
  source_title: string
  source: string | null
  url: string | null
  origin: string | null
  owner_id: number | null
  owner: string | null
  review_status: ReviewStatus | null
  publish_status: PublishStatus | null
  /** {平台: 账号key} */
  publish_targets: Record<string, string>
  publish_results: Record<string, PublishResult>
  has_video: boolean
  duration_seconds: number | null
  error: string | null
  requested_at: string
  finished_at: string | null
  reviewed_at: string | null
  published_at: string | null
  tags: string[]
  desc: string
  /** 第几句说了素材里没有的事实（引擎自查的结果），发布前要核对。 */
  unsourced: number[]
  model?: string | null
}

export interface DeskItemFull extends DeskItem {
  script: string
  title_short: string
  brief: string
  pipeline_id: number | null
}

export interface DeskList {
  view: DeskView
  views: { id: DeskView; label: string; count: number }[]
  items: DeskItem[]
}

export interface OpsRequest {
  id: number
  action: string
  label: string
  payload: Record<string, unknown>
  status: 'pending' | 'running' | 'done' | 'failed'
  result: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface EngineInfo {
  engine: 'beatreel'
  template: string
  aspect: '' | '9:16' | '16:9'
  beatreel: {
    checked_at: string
    error?: string
    health?: { ok: boolean; version: string }
    templates?: { id: string; name: string; tagline: string; category: string; aspect: string }[]
    jobs?: { id: string; state: string; title?: string; topic?: string; template?: string; createdAt?: number; endedAt?: number }[]
    /** beatreel 现在用的模型（宿主机助手读 GET /config 写进来）。密钥只有 env: 引用。 */
    config?: BeatreelModelConfig
    presets?: BeatreelPresets
    /** beatreel 的 keys.env 里配了哪些密钥变量（只有名字）。 */
    key_envs?: string[]
    config_error?: string
  } | null
}

/** 工作台「文件」页的一个根目录（我的素材包、教程素材库、老稿件存档……，见 services/file_roots.py）。 */
export interface FileRoot {
  id: string
  label: string
  desc: string
  mounted: boolean
}

export interface FileItem {
  name: string
  type: 'dir' | 'file'
  size?: number
  count?: number | null
  mtime: string
  /** 这个文件 / 文件夹做过视频没有。 */
  task: { id: number; status: CreateTaskStatus } | null
}

export interface FileListing {
  root: string
  label: string
  path: string
  items: FileItem[]
  truncated: boolean
  task: { id: number; status: CreateTaskStatus } | null
}

/** 「文件」页的素材分组：一张收藏夹，带自由的键值标签。 */
export interface AssetGroup {
  id: number
  name: string
  tags: [string, string][]
  note: string
  count: number
  created_at: string | null
}

export interface GroupItem {
  id: number
  root: string
  root_label: string
  path: string
  name: string
  type: 'dir' | 'file' | 'missing'
  size?: number
  count?: number | null
  task?: { id: number; status: CreateTaskStatus } | null
}

export interface AssetRef {
  root: string
  path: string
}

/** AI 规划出来的一条视频（还没排队，人改完再确认）。 */
export interface PlannedVideo {
  title: string
  brief: string
  items: (AssetRef & { name: string })[]
}

export type BeatreelSection = 'llm' | 'image' | 'tts' | 'video'

export interface BeatreelSectionConfig {
  provider?: string
  baseUrl?: string
  model?: string
  apiKey?: string
  size?: string
  voice?: string
  rate?: number
  resolution?: string
}

export type BeatreelModelConfig = Partial<Record<BeatreelSection, BeatreelSectionConfig>>

export interface BeatreelPresets {
  llm?: Record<string, { name: string; baseUrl: string; model: string; keyEnv: string; native?: boolean }>
  tts?: Record<string, { name: string; fields: string[]; models?: string[]; voices?: string[] }>
  image?: Record<string, string>
  imageDefaults?: Record<string, { baseUrl: string; model: string }>
  video?: Record<string, string>
}

export type SettingKind = 'str' | 'int' | 'bool' | 'secret' | 'choice'

export interface SettingField {
  key: string
  kind: SettingKind
  group: string
  label: string
  choices: string[]
  help: string
  value: string | number | boolean
  /** For secrets: whether one is stored. The value itself is never sent back. */
  is_set: boolean | null
}

export const GROUP_LABEL: Record<string, string> = {
  translation: '翻译',
  ai: 'AI 摘要',
  pain: '痛点雷达',
  report: '每日日报',
  createhub: 'CreateHub 视频',
  models: '模型',
  collection: '抓取',
  schedule: '抓取频率',
  radar: '搜索采集',
  publish: '发布',
  articles: '图文发布',
  design: '审美专栏',
  github: '快捷创建 Issue',
  agent: 'AI 助手',
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* response had no JSON body; the status text will do */
    }
    throw new Error(detail)
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

export interface EntryQuery {
  feedId?: number
  folder?: string
  kind?: FeedKind
  moduleId?: number
  unreadOnly?: boolean
  starredOnly?: boolean
  painOnly?: boolean
  painMin?: number
  search?: string
  before?: string
  beforeId?: number
  beforeScore?: number
  limit?: number
}

function entryParams(q: EntryQuery): URLSearchParams {
  const p = new URLSearchParams()
  const fields = {
    feed_id: q.feedId, folder: q.folder, kind: q.kind, module_id: q.moduleId,
    unread_only: q.unreadOnly, starred_only: q.starredOnly,
    pain_only: q.painOnly, pain_min: q.painMin, search: q.search,
    before: q.before, before_id: q.beforeId, before_score: q.beforeScore, limit: q.limit,
  }
  for (const [key, value] of Object.entries(fields)) {
    if (value != null && value !== false && value !== '') p.set(key, String(value))
  }
  return p
}

export interface DemandRadarState {
  model: string
  status: 'idle' | 'pending' | 'running' | 'done' | 'failed'
  generated_at: string | null
  error: string | null
  report: {
    source_count: number
    items: {
      title: string
      audience: string
      demand: string
      opportunity: string
      validation: string
      sources: { title: string; url: string; published_at: string }[]
    }[]
  } | null
}

export interface Automation {
  id: string
  name: string
  description: string
  kind: 'timer' | 'infohub'
  enabled: boolean
  active?: boolean
  enabled_at_boot?: boolean
  controllable?: boolean
  pending: boolean
  error: string | null
}

export interface AutomationState {
  host_online: boolean
  updated_at: string | null
  items: Automation[]
}

export interface IntegrationToken {
  id: number
  name: string
  scopes: string[]
  created_at: string
  expires_at: string
}

export interface IntegrationCatalog {
  auth: string
  openapi: string
  mcp?: string
  scopes: { id: string; label: string; description: string }[]
  endpoints: { method: string; path: string; scopes: string[]; summary?: string; tag?: string }[]
}

export interface HubTool {
  name: string
  title: string
  description: string
  inputSchema: { properties: Record<string, { type?: string; description?: string; enum?: string[] }>; required: string[] }
  scopes: string[]
  destructive: boolean
  readOnly: boolean
}

/** 订阅源目录里的一条（backend/app/services/feed_catalog.py）。 */
export interface CatalogEntry {
  id: string
  type: 'feed' | 'rsshub'
  title: string
  description?: string
  site?: string
  url?: string
  route?: string
  example?: string
  example_url?: string
  params?: Record<string, string>
  required?: string[]
  tags: string[]
  lang?: string
  source: string
  needs_config?: boolean
  anti_crawler?: boolean
  featured?: boolean
  feed_url: string | null
  subscribed: boolean
}

export type AgentEvent =
  | { type: 'start'; model: string }
  | { type: 'note'; content: string }
  | { type: 'tool_call'; id: string; name: string; title: string; args: Record<string, unknown> }
  | { type: 'tool_result'; id: string; name: string; ok: boolean; preview: string }
  | { type: 'text'; content: string }
  | { type: 'error'; message: string }
  | { type: 'done'; mutated: boolean }

/** 和 AI 助手对话：服务端回 NDJSON，一行一个事件，边收边回调。 */
export async function agentChat(
  body: { messages: { role: 'user' | 'assistant'; content: string }[]; page?: string; context?: AgentContext },
  onEvent: (ev: AgentEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${BASE}/agent/chat`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  })
  if (!res.ok || !res.body) {
    let detail = res.statusText
    try { detail = (await res.json()).detail ?? detail } catch { /* not JSON */ }
    throw new Error(detail)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let nl: number
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim()
      buf = buf.slice(nl + 1)
      if (line) onEvent(JSON.parse(line) as AgentEvent)
    }
  }
  if (buf.trim()) onEvent(JSON.parse(buf) as AgentEvent)
}

export interface SetupItem {
  id: string
  label: string
  status: 'ok' | 'todo' | 'warn' | 'info'
  detail: string
  target: { module: string; tab: string | null } | null
}
export interface SetupStatus { items: SetupItem[]; done: number; total: number; todo: number }

export interface IntelligenceRepository {
  id: string
  title: string
  entries: number
  messages: number
  disk_bytes: number
  ram_bytes: number | null
  ram_at: string | null
  latest: string | null
  sources: { source: string; messages: number; selected: number }[]
}

export interface IntelligenceItem {
  id: number
  category: 'relay' | 'news' | 'deal' | 'report'
  title: string
  body: string
  at: string
  evidence: { url: string; source: string }[]
}

export const api = {
  intelligenceRepositories: () => request<IntelligenceRepository[]>('/archive/repositories'),
  intelligenceItems: (id: string, params: { q?: string; category?: string; source?: string; days?: number; before?: number }) => {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => { if (value) query.set(key, String(value)) })
    return request<{ items: IntelligenceItem[]; next_before: number | null }>(`/archive/repositories/${encodeURIComponent(id)}/items?${query}`)
  },
  setupStatus: () => request<SetupStatus>('/setup/status'),
  automations: () => request<AutomationState>('/automations'),
  toggleAutomation: (id: string, enabled: boolean) =>
    request<{ status: string }>(`/automations/${encodeURIComponent(id)}`, {
      method: 'PUT', body: JSON.stringify({ enabled }),
    }),
  integrationCatalog: () => request<IntegrationCatalog>('/integrations/api/catalog'),
  mcpTools: () => request<{ endpoint: string; tools: HubTool[] }>('/integrations/api/mcp-tools'),
  agentStatus: () => request<{ model: string; available: boolean; tools: HubTool[] }>('/agent/status'),
  catalogSearch: (p: { q?: string; tag?: string; lang?: string; type?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams()
    Object.entries(p).forEach(([k, v]) => { if (v !== undefined && v !== '') qs.set(k, String(v)) })
    return request<{ total: number; items: CatalogEntry[]; rsshub_base_url: string }>(`/catalog/feeds?${qs}`)
  },
  catalogTags: () => request<{ tags: { tag: string; count: number }[]; total: number; sources: Record<string, number> }>('/catalog/feeds/tags'),
  catalogSubscribe: (id: string, body: { folder?: string; title?: string; params?: Record<string, string> }) =>
    request<{ feed: Feed; feed_url: string }>(`/catalog/feeds/${encodeURIComponent(id)}/subscribe`, { method: 'POST', body: JSON.stringify(body) }),
  integrationTokens: () => request<{ tokens: IntegrationToken[] }>('/integrations/api/tokens'),
  createIntegrationToken: (body: { name: string; scopes: string[]; days: number }) =>
    request<IntegrationToken & { token: string }>('/integrations/api/tokens', { method: 'POST', body: JSON.stringify(body) }),
  revokeIntegrationToken: (id: number) =>
    request<void>(`/integrations/api/tokens/${id}`, { method: 'DELETE' }),
  demandRadar: () => request<DemandRadarState>('/demand-radar'),
  generateDemandRadar: () =>
    request<{ status: DemandRadarState['status'] }>('/demand-radar/generate', { method: 'POST' }),
  config: () => request<ClientConfig>('/config'),

  feeds: () => request<Feed[]>('/feeds'),

  addFeed: (body: { kind: FeedKind; external_id: string; title?: string; folder?: string; is_active?: boolean; pain_scan?: boolean; ai_page_enabled?: boolean; module_id?: number }) =>
    request<Feed>('/feeds', { method: 'POST', body: JSON.stringify(body) }),

  designChannelOptions: () => request<{ id: string; title: string; site_url: string }[]>('/channels/design-sites'),

  discoverFeed: (url: string) => request<{ candidates: { kind: FeedKind; external_id: string; title: string; site_url: string }[]; message: string }>('/feeds/discover', {
    method: 'POST', body: JSON.stringify({ url }),
  }),

  presets: () => request<Preset[]>('/presets'),

  applyPreset: (name: string) =>
    request<{ added: number; skipped: number; limit_reached?: boolean }>(`/presets/${encodeURIComponent(name)}`, { method: 'POST' }),

  previewFeed: (url: string) => request<{ candidates: PreviewCandidate[]; message: string }>('/feeds/preview', {
    method: 'POST', body: JSON.stringify({ url }),
  }),

  importOpml: (xml: string) => request<OpmlImportResult>('/feeds/import/opml', { method: 'POST', body: JSON.stringify({ xml }) }),

  /** 导出的 OPML 文件（带登录 cookie 取，再交给浏览器下载）。 */
  exportOpml: async (): Promise<Blob> => {
    const res = await fetch(`${BASE}/feeds/export.opml`)
    if (!res.ok) throw new Error(`导出失败（HTTP ${res.status}）`)
    return res.blob()
  },

  updateFeed: (
    id: number,
    body: {
      title?: string
      /** 空字符串 = 恢复默认图标。 */
      icon?: string
      folder?: string | null
      is_active?: boolean
      pain_scan?: boolean
      ai_page_enabled?: boolean
      ai_page_prompt?: string
      is_favorite?: boolean
      /** 0 = 移出模块。 */
      module_id?: number
    },
  ) => request<Feed>(`/feeds/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteFeed: (id: number) => request<void>(`/feeds/${id}`, { method: 'DELETE' }),

  reorderFeeds: (folder: string | null, feedIds: number[]) =>
    request<{ moved: number }>('/feeds/reorder', {
      method: 'POST',
      body: JSON.stringify({ folder, feed_ids: feedIds }),
    }),

  sourceModules: () => request<SourceModule[]>('/channel-modules'),

  addSourceModule: (body: { name: string; icon?: string }) =>
    request<SourceModule>('/channel-modules', { method: 'POST', body: JSON.stringify(body) }),

  updateSourceModule: (id: number, body: { name?: string; icon?: string; sort_order?: number }) =>
    request<SourceModule>(`/channel-modules/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteSourceModule: (id: number) => request<void>(`/channel-modules/${id}`, { method: 'DELETE' }),

  folders: () => request<Folder[]>('/folders'),

  addFolder: (body: { name: string; icon?: string; daily_digest_enabled?: boolean; daily_digest_hour?: number }) =>
    request<Folder>('/folders', { method: 'POST', body: JSON.stringify(body) }),

  updateFolder: (id: number, body: { name?: string; icon?: string; daily_digest_enabled?: boolean; daily_digest_hour?: number }) =>
    request<Folder>(`/folders/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteFolder: (id: number, deleteFeeds = false) =>
    request<void>(`/folders/${id}?delete_feeds=${deleteFeeds}`, { method: 'DELETE' }),

  reorderFolders: (folderIds: number[]) =>
    request<{ moved: number }>('/folders/reorder', {
      method: 'POST',
      body: JSON.stringify({ folder_ids: folderIds }),
    }),

  // ---- 划线高亮与笔记 -------------------------------------------------------
  notes: (params?: { entry_id?: number; color?: NoteColor; search?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams()
    if (params?.entry_id) qs.set('entry_id', String(params.entry_id))
    if (params?.color) qs.set('color', params.color)
    if (params?.search) qs.set('search', params.search)
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.offset) qs.set('offset', String(params.offset))
    const q = qs.toString()
    return request<EntryNote[]>(`/notes${q ? `?${q}` : ''}`)
  },

  entryNotes: (entryId: number) => request<EntryNote[]>(`/entries/${entryId}/notes`),

  createNote: (
    entryId: number,
    body: {
      quote: string
      note?: string
      color?: NoteColor
      reading_mode?: 'translation' | 'original' | 'both' | 'ai'
      context_prefix?: string
      context_suffix?: string
    },
  ) => request<EntryNote>(`/entries/${entryId}/notes`, { method: 'POST', body: JSON.stringify(body) }),

  updateNote: (noteId: number, body: { note?: string; color?: NoteColor; quote?: string }) =>
    request<EntryNote>(`/notes/${noteId}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteNote: (noteId: number) => request<void>(`/notes/${noteId}`, { method: 'DELETE' }),

  // ---- 文件夹 AI 每日日报 ----------------------------------------------------
  folderDigests: (params?: { folder_id?: number; folder?: string; limit?: number }) => {
    const qs = new URLSearchParams()
    if (params?.folder_id) qs.set('folder_id', String(params.folder_id))
    if (params?.folder) qs.set('folder', params.folder)
    if (params?.limit) qs.set('limit', String(params.limit))
    const q = qs.toString()
    return request<FolderDigest[]>(`/folder-digests${q ? `?${q}` : ''}`)
  },

  folderDigest: (digestId: number) => request<FolderDigest>(`/folder-digests/${digestId}`),

  generateFolderDigest: (folderId: number, digestDate?: string) =>
    request<FolderDigest>(`/folders/${folderId}/digests/generate`, {
      method: 'POST',
      body: JSON.stringify(digestDate ? { digest_date: digestDate } : {}),
    }),

  deleteFolderDigest: (digestId: number) => request<void>(`/folder-digests/${digestId}`, { method: 'DELETE' }),

  entries: (q: EntryQuery = {}) => request<Entry[]>(`/entries?${entryParams(q)}`),

  entryStats: (q: EntryQuery = {}) =>
    request<{ total: number; unread: number }>(`/entries/stats?${entryParams(q)}`),

  markQueryRead: (q: EntryQuery) => request<{ updated: number }>('/entries/mark-all-read', {
    method: 'POST', body: JSON.stringify(Object.fromEntries(entryParams({ ...q, limit: undefined }))),
  }),

  entry: (id: number) => request<Entry>(`/entries/${id}`),

  fetchContent: (id: number, force = false) => request<Entry>(`/entries/${id}/fetch-content${force ? '?force=true' : ''}`, { method: 'POST' }),

  update: (id: number, body: { is_read?: boolean; is_starred?: boolean }) =>
    request<Entry>(`/entries/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  /** Only the explicitly selected articles. */
  markRead: (ids: number[], read = true) =>
    request<{ updated: number }>('/entries/mark-read', { method: 'POST', body: JSON.stringify({ ids, read }) }),

  markAllRead: (body: { feed_id?: number; folder?: string; kind?: FeedKind }) =>
    request<{ updated: number }>('/entries/mark-all-read', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  summarize: (id: number) =>
    request<{ summary: string }>(`/entries/${id}/summarize`, { method: 'POST' }),

  aiPage: (id: number, force = false, prompt?: string) =>
    request<Entry>(`/entries/${id}/ai-page${force ? '?force=true' : ''}`, { method: 'POST', ...(prompt !== undefined ? {body: JSON.stringify({prompt})} : {}) }),

  translate: (id: number, target?: string) =>
    request<Pick<Entry, 'translation' | 'title_translated' | 'translation_is_partial' | 'translation_target_lang'>>(
      `/entries/${id}/translate${target ? `?target=${encodeURIComponent(target)}` : ''}`,
      { method: 'POST' },
    ),

  reports: () => request<Report[]>('/reports'),

  report: (day: string) => request<Report>(`/reports/${day}`),

  generateReport: (day: string) =>
    request<Report>(`/reports/${day}/generate`, { method: 'POST' }),

  /** The PDF is a download, not JSON -- hand the browser the URL. */
  reportPdfUrl: (day: string) => `${BASE}/reports/${day}/pdf`,

  settings: () => request<SettingField[]>('/settings'),

  saveSettings: (body: Record<string, unknown>) =>
    request<SettingField[]>('/settings', { method: 'PUT', body: JSON.stringify(body) }),

  githubIssueStatus: () => request<{ configured: boolean; repo: string }>('/github-issues/status'),

  createGithubIssue: (body: { title: string; body: string; screenshot?: string }) =>
    request<{ number: number; url: string; title: string; screenshot_error?: string }>('/github-issues', { method: 'POST', body: JSON.stringify(body) }),

  /** 后台创建：马上返回任务，结果用 githubIssueJob 轮询。 */
  createGithubIssueAsync: (body: { title: string; body: string; screenshot?: string }) =>
    request<{ id: string; status: string }>('/github-issues/async', { method: 'POST', body: JSON.stringify(body) }),
  githubIssueJob: (id: string) => request<{ id: string; status: string }>(`/github-issues/jobs/${id}`),

  // ---- CreateHub ----------------------------------------------------------
  createTasks: (kind?: CreateTaskKind) =>
    request<CreateTask[]>(`/createhub/tasks${kind ? `?kind=${kind}` : ''}`),

  enqueueCreate: (body: { entry_id?: number; report_date?: string }) =>
    request<{ task: CreateTask; created: boolean }>('/createhub/tasks', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  retryCreate: (id: number) =>
    request<CreateTask>(`/createhub/tasks/${id}/retry`, { method: 'POST' }),

  cancelCreate: (id: number) =>
    request<void>(`/createhub/tasks/${id}`, { method: 'DELETE' }),

  /** The produced mp4 is streamed by the API from the store; a plain link so
   *  the browser's own player handles it (and "save as" comes for free). */
  createVideoUrl: (id: number) => `${BASE}/createhub/tasks/${id}/video`,

  /** 教程库：带图教程的小节，按出片顺序，带每条在队列里的状态。 */

  /** 按一份日报（默认最新）现在就自动挑一次选题。额度和日报生成后自动触发的是同一份。 */
  autoselect: (reportDate?: string) =>
    request<{ report_date: string; limit: number; picked: CreateTask[] }>('/createhub/autoselect', {
      method: 'POST',
      body: JSON.stringify(reportDate ? { report_date: reportDate } : {}),
    }),

  // ---- CreateHub 工作台 ------------------------------------------------------

  uploads: () => request<UploadPack[]>('/workbench/uploads'),
  createUpload: (body: { title: string; note: string }) =>
    request<UploadPack>('/workbench/uploads', { method: 'POST', body: JSON.stringify(body) }),
  updateUpload: (id: string, body: { title: string; note: string }) =>
    request<UploadPack>(`/workbench/uploads/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  /** 文件本身就是请求体（后端不走 multipart）。 */
  putUploadFile: async (id: string, file: File): Promise<{ name: string; size: number }> => {
    const res = await fetch(`${BASE}/workbench/uploads/${id}/files/${encodeURIComponent(file.name)}`, {
      method: 'PUT',
      body: file,
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail ?? detail
      } catch {
        /* no JSON body */
      }
      throw new Error(`${file.name}：${detail}`)
    }
    return res.json()
  },
  uploadFileUrl: (id: string, name: string) => `${BASE}/workbench/uploads/${id}/files/${encodeURIComponent(name)}`,
  deleteUploadFile: (id: string, name: string) =>
    request<void>(`/workbench/uploads/${id}/files/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  deleteUpload: (id: string) => request<void>(`/workbench/uploads/${id}`, { method: 'DELETE' }),
  uploadToVideo: (id: string) =>
    request<{ task_id: number; status: CreateTaskStatus; created: boolean }>(`/workbench/uploads/${id}/video`, {
      method: 'POST',
    }),

  /** 自媒体账号（只取稿件台选号要用的那点）。完整的管理在设置里。 */
  /** forTask：只列这条稿件能发的号（管理员给成员的稿件点「通过」时）。 */
  publishAccounts: (forTask?: number) =>
    request<{
      platforms: { id: string; label: string; media?: 'video' | 'article' }[]
      accounts: { id: number; platform: string; key: string; name: string; is_default: boolean; logged_in: boolean | null; note: string }[]
    }>(forTask ? `/accounts?for_task=${forTask}` : '/accounts'),
  publishLog: (limit = 100) => request<PublishOverview>(`/publish/log?limit=${limit}`),
  modules: () => request<ModuleList>('/modules'),
  collectModules: () => request<{ modules: CollectModule[] }>('/modules/collect'),
  routeAccounts: (body: { title: string; summary?: string; kind?: string; platforms: string[]; mode?: 'default' | 'ai'; task_id?: number }) =>
    request<{ mode: string; accounts: Record<string, { id: number | null; key: string; name: string; reason: string }> }>(
      '/accounts/route',
      { method: 'POST', body: JSON.stringify(body) },
    ),
  // ---- 稿件台（M6） ----------------------------------------------------------
  desk: (view: DeskView = 'review') => request<DeskList>(`/desk?view=${view}`),
  deskItem: (id: number) => request<DeskItemFull>(`/desk/${id}`),
  deskApprove: (id: number, body: { targets?: Record<string, string>; publish?: boolean }) =>
    request<DeskItemFull>(`/desk/${id}/approve`, { method: 'POST', body: JSON.stringify(body) }),
  deskReject: (id: number) => request<DeskItemFull>(`/desk/${id}/reject`, { method: 'POST' }),
  deskUnapprove: (id: number) => request<DeskItemFull>(`/desk/${id}/unapprove`, { method: 'POST' }),
  deskRepublish: (id: number) => request<DeskItemFull>(`/desk/${id}/republish`, { method: 'POST' }),
  /** 管理员：这一条现在就发到这个平台（不等队列）。返回 ops 请求，用 waitOps 等结果。 */
  deskPublishNow: (id: number, platform: string) =>
    request<OpsRequest>(`/desk/${id}/publish-now`, { method: 'POST', body: JSON.stringify({ platform }) }),
  deskRedo: (id: number, note: string) =>
    request<DeskItemFull>(`/desk/${id}/redo`, { method: 'POST', body: JSON.stringify({ note }) }),
  deskUpdate: (id: number, body: { title?: string; title_short?: string; desc?: string; tags?: string[] }) =>
    request<DeskItemFull>(`/desk/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  ops: () => request<OpsRequest[]>('/workbench/ops'),
  runOps: (action: 'beatreel_status') =>
    request<OpsRequest>('/workbench/ops', { method: 'POST', body: JSON.stringify({ action }) }),
  engine: () => request<EngineInfo>('/workbench/engine'),

  /** 开关一个定时器（enable --now / disable --now），宿主机助手去做。 */
  setUnit: (unit: string, on: boolean) =>
    request<OpsRequest>('/workbench/units', { method: 'POST', body: JSON.stringify({ unit, on }) }),

  groups: () => request<AssetGroup[]>('/workbench/groups'),
  createGroup: (body: { name: string; tags?: [string, string][]; note?: string }) =>
    request<AssetGroup>('/workbench/groups', { method: 'POST', body: JSON.stringify(body) }),
  updateGroup: (id: number, body: { name?: string; tags?: [string, string][]; note?: string }) =>
    request<AssetGroup>(`/workbench/groups/${id}`, { method: 'PATCH', body: JSON.stringify({ name: '', ...body }) }),
  deleteGroup: (id: number) => request<void>(`/workbench/groups/${id}`, { method: 'DELETE' }),
  groupItems: (id: number) => request<{ group: AssetGroup; items: GroupItem[] }>(`/workbench/groups/${id}/items`),
  addGroupItems: (id: number, items: AssetRef[]) =>
    request<{ added: number }>(`/workbench/groups/${id}/items`, { method: 'POST', body: JSON.stringify({ items }) }),
  removeGroupItem: (gid: number, itemId: number) =>
    request<void>(`/workbench/groups/${gid}/items/${itemId}`, { method: 'DELETE' }),
  /** 往分组里传一个文件；relPath 带着文件夹结构（传整个文件夹时）。请求体就是文件本身。 */
  uploadToGroup: async (gid: number, relPath: string, file: File): Promise<{ path: string; size: number }> => {
    const res = await fetch(`${BASE}/workbench/groups/${gid}/upload?path=${encodeURIComponent(relPath)}`, {
      method: 'PUT',
      body: file,
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail ?? detail
      } catch {
        /* no JSON body */
      }
      throw new Error(`${relPath}：${detail}`)
    }
    return res.json()
  },
  /** 往「我的素材包」里传一个文件；relPath 是相对 uploads 的完整路径（带文件夹结构）。 */
  uploadFile: async (relPath: string, file: File): Promise<{ path: string; size: number }> => {
    const res = await fetch(`${BASE}/workbench/files/upload?path=${encodeURIComponent(relPath)}`, {
      method: 'PUT',
      body: file,
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        detail = (await res.json()).detail ?? detail
      } catch {
        /* no JSON body */
      }
      throw new Error(`${relPath}：${detail}`)
    }
    return res.json()
  },
  makeDir: (path: string) =>
    request<{ path: string }>('/workbench/files/mkdir', { method: 'POST', body: JSON.stringify({ path }) }),
  deletePath: (path: string) =>
    request<void>(`/workbench/files?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),
  assetsVideo: (body: { items: AssetRef[]; title?: string; prompt?: string }) =>
    request<{ task: { id: number; status: CreateTaskStatus; slug: string; title: string }; created: boolean }>(
      '/workbench/assets/video',
      { method: 'POST', body: JSON.stringify(body) },
    ),
  planAssets: (body: { items: AssetRef[]; instruction: string; max_videos: number }) =>
    request<{ videos: PlannedVideo[]; note: string; units: number }>('/workbench/assets/plan', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  commitPlan: (videos: { title: string; brief: string; items: AssetRef[] }[]) =>
    request<{ tasks: { id: number; title: string; created: boolean; status: CreateTaskStatus }[] }>(
      '/workbench/assets/plan/commit',
      { method: 'POST', body: JSON.stringify({ videos }) },
    ),

  fileRoots: () => request<FileRoot[]>('/workbench/files/roots'),
  files: (root: string, path: string) =>
    request<FileListing>(`/workbench/files?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}`),
  fileRawUrl: (root: string, path: string, download = false) =>
    `${BASE}/workbench/files/raw?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}${download ? '&download=true' : ''}`,
  fileToVideo: (body: { root: string; path: string; title?: string; brief?: string }) =>
    request<{ task: { id: number; status: CreateTaskStatus; slug: string }; created: boolean }>('/workbench/files/video', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** 改 beatreel 用的模型。只传改了的键；宿主机助手转交，几秒后生效。 */
  beatreelConfig: (patch: BeatreelModelConfig) =>
    request<OpsRequest>('/workbench/engine/beatreel/config', { method: 'POST', body: JSON.stringify(patch) }),
  /** 按页面上的服务商、地址、密钥列可选模型。结果在 OpsRequest.result 里，是 JSON 文本。 */
  beatreelModels: (section: 'llm' | 'image', config: BeatreelSectionConfig) =>
    request<OpsRequest>('/workbench/engine/beatreel/models', {
      method: 'POST',
      body: JSON.stringify({ section, config }),
    }),

  // ---- 首页 -----------------------------------------------------------------
  home: () => request<HomeStats>('/home'),

  // ---- 系统总览 -------------------------------------------------------------
  system: () => request<SystemOverview>('/system'),
}

// -------------------------------------------------------------------- 首页 --
// 后端 /home 一次算好：今天进了多少、处理了多少、渠道能不能用、雷达挑了什么。

/** 首页卡片里引用的一条内容，只带列表需要的字段。 */
export interface EntryBrief {
  id: number
  feed_id: number
  feed_title: string
  feed_kind: FeedKind
  title: string
  title_translated: string | null
  url: string | null
  published_at: string | null
  is_read: boolean
  is_starred: boolean
}

export interface PainPick extends EntryBrief {
  score: number
  one_liner: string | null
  who: string | null
  opportunity: string | null
}

export interface KindStat {
  kind: FeedKind
  feeds: number
  active: number
  healthy: number
  erroring: number
  today: number
}

export interface HomeStats {
  generated_at: string
  today: string
  pain_min_score: number
  pain_enabled: boolean
  entries: {
    today: number
    last_24h: number
    translated_today: number
    pain_scored_today: number
    pain_hits_today: number
    unread: number
    starred: number
  }
  /** 过去 24 小时每小时新增条数，最后一格是当前这一小时。 */
  hourly: number[]
  feeds: {
    total: number
    active: number
    healthy: number
    erroring: number
    paused: number
    silent_today: number
    by_kind: KindStat[]
    top_today: { id: number; title: string; kind: FeedKind; count: number }[]
    problems: { id: number; title: string; kind: FeedKind; error: string; error_count: number }[]
  }
  pain_picks: PainPick[]
  report: {
    date: string
    status: ReportStatus
    headline: string | null
    overview: string | null
    entry_count: number
    sections: { category: string; count: number }[]
  } | null
  create: {
    pending: number
    running: number
    ready: number
    failed: number
    ready_today: number
    running_title: string | null
    last_ready: { id: number; title: string; kind: CreateTaskKind } | null
  }
  lucky: EntryBrief | null
}

// ---------------------------------------------------------------- 系统总览 --
// 线、模块、连线来自宿主机采集器（tools/system/collect.py 按 modules.json 每分钟探测一次），
// 后端再补上数据库里的数字（live）和设置值（settings，不含密钥）。

export type ModuleState = 'ok' | 'warn' | 'error' | 'off' | 'unknown'

export interface SystemLine {
  id: string
  name: string
  desc: string
  /** 这条线上的模块是不是一条先后相接的流水线（画箭头）。基础设施这种就不是。 */
  flow?: boolean
  /** 流程图上画在这一行标题旁的总开关：一个设置键。 */
  switch?: string
  /** 总开关是一个定时器（出片调度）：开关它就是启停那个 systemd 定时器。 */
  switch_unit?: string
  /** 这一行是一条视频管线（数据库里的，不在 modules.json）：总开关就是管线的开关。 */
  pipeline?: { id: number; enabled: boolean }
}

export interface SystemModule {
  id: string
  line: string
  name: string
  kind: string
  desc?: string
  schedule?: string
  entry?: string
  /**
   * 这个模块调模型时用的渠道（models.yaml 里的渠道名）。设置键就是 `model_` 加上它、
   * 横杠换下划线 —— 流程图页按这个约定找出该模块的模型选项，不另外维护一张对照表。
   */
  model_channel?: string
  /** 点这个模块时，流程图右侧面板能直接改的设置键（设置中心里的同一批键）。 */
  settings?: string[]
  /** 右侧面板带上这个引擎自己的模型设置（现在只有 beatreel）。 */
  engine_config?: 'beatreel'
  /** 模块背后的定时器：现在开没开、开机会不会自己起来（采集器每分钟查一次）。 */
  timers?: { unit: string; active: boolean; enabled: boolean }[]
  /** 视频管线的方块：点开时面板给一个去「视频管线」页的入口。 */
  pipeline_id?: number
  /**
   * 没有自己开关的模块听谁的（modules.json 的 control）：follows = 跟着哪个模块跑，
   * always = 常驻、不用开关，manual = 你点了才动；setting (+invert) = 指定一个设置键当开关。
   * 有 enabled_setting 或定时器的模块不写，开关自动认。
   */
  control?: { follows?: string; always?: string; manual?: string; setting?: string; invert?: boolean; text?: string }
  enabled_setting?: string
  config?: { label: string; path?: string; setting_group?: string; note?: string }[]
  status?: {
    state: ModuleState
    text: string
    last_run?: string | null
    next_run?: string | null
    detail?: string | null
  }
}

export interface SystemEdge {
  from: string
  to: string
  label: string
  /** 控制这条连线的设置键；没有就是固定的数据流。 */
  setting?: string | null
  /** 设置为 true 时连线反而是断开的。 */
  invert?: boolean
}

/**
 * 流程图上的一个区（竖着的带子）：每条管线按节点类别（categories：trigger/source/filter/generate/review/publish）
 * 把节点放进对应的区；系统模块按 modules（点名）或 lines（整条线）归进来，排在区的下半截，是各条管线共用的。
 */
export interface SystemZone {
  id: string
  title: string
  desc?: string
  categories?: string[]
  lines?: string[]
  modules?: string[]
}

export interface SystemOverview {
  generated_at?: string
  age_seconds: number | null
  problem: string | null
  host?: {
    name?: string
    uptime?: string
    load?: number[]
    mem?: { used_gb: number; total_gb: number }
    disk?: { used_gb: number; total_gb: number }
  }
  lines?: SystemLine[]
  modules?: SystemModule[]
  edges?: SystemEdge[]
  /** 流程图页画哪几条线、哪些模块不画（modules.json 的 map 段，采集器原样带过来）。 */
  map?: { lines?: string[]; hide?: string[]; zones?: SystemZone[]; extras?: { title?: string; desc?: string } }
  live: Record<string, string[]>
  settings: Record<string, string | number | boolean>
}

export const KIND_LABEL: Record<FeedKind, string> = {
  website: '网站网页',
  rss: 'RSS',
  telegram: '电报',
  github_trending: 'GitHub',
  hackernews: 'HN',
  twitter: 'X',
  reddit: 'Reddit',
  mediacrawler: '国内社区',
  douyin_hot: '抖音热榜',
  xhs_hot_60s: '小红书热榜（第三方）',
  push: '外部推送',
  x_search: 'X 搜索',
  xhs_search: '小红书搜索',
  social_search: '国内平台搜索',
  v2ex: 'V2EX',
  epwk: '一品威客',
  design: '审美',
}

/**
 * 等宿主机助手做完一条请求（它每 5 秒来领一次活）。做完返回那条请求，status 是 done 或 failed；
 * 等太久就抛错。工作台页面的 useOps 是同一个思路，这个给只想要结果的地方用。
 */
export async function waitOps(req: OpsRequest, timeoutMs = 120_000): Promise<OpsRequest> {
  const deadline = Date.now() + timeoutMs
  for (let n = 0; Date.now() < deadline; n++) {
    await new Promise((r) => window.setTimeout(r, n < 8 ? 1500 : 3000))
    try {
      const r = await request<OpsRequest>(`/workbench/ops/${req.id}`)
      if (r && (r.status === 'done' || r.status === 'failed')) return r
    } catch {
      /* 下一轮再看 */
    }
  }
  throw new Error('一直没等到结果：平台登录、发图文由 browser 容器做，beatreel 和定时器由服务器上的工作台助手做；看「设置中心 → 模块」里它们的状态')
}
