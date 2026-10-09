const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export type FeedKind =
  | 'rss'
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
  | 'v2ex'
  | 'epwk'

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
  /** 「常用源」：右键收藏的源，侧栏钉在分组上面。 */
  is_favorite: boolean
  /** 自己设的图标：emoji 或图片地址；null 用默认（网站 favicon / 来源类型的图标）。 */
  icon?: string | null
  unread: number
  last_fetched_at: string | null
  last_error: string | null
}

export interface Folder {
  id: number
  name: string
  icon: string
  sort_order: number
  feed_count: number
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
  summary: string | null
  translation: string | null
  published_at: string
  is_read: boolean
  is_starred: boolean
  pain_score: number | null
  pain: PainVerdict | null
  /** Set on a PATCH that just starred the entry: the CreateHub task it queued. */
  create_task?: { id: number; status: string } | null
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
  ai_enabled: boolean
  translate_enabled: boolean
  translate_target_lang: string
  telegram_enabled: boolean
  report_enabled: boolean
  pain_enabled: boolean
  pain_min_score: number
  mediacrawler_enabled: boolean
  x_search_enabled: boolean
  xhs_search_enabled: boolean
}

export interface Preset {
  name: string
  title: string
  description: string
  count: number
}

// ---------------------------------------------------------------- CreateHub --
// The video queue. Tasks are created by starring an entry (material), by a
// daily report finishing (daily), or by the daily tutorial pass picking sections
// from the illustrated tutorial library (tutorial), and produced on the host by
// the CreateHub runner -- the UI only lists, manually enqueues and reads status.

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

/** 教程库里的一个单元：现成带图教程的一个小节，做成一条教程片。 */
export interface TutorialItem {
  key: string
  order: number
  title: string
  lib: string
  source: string
  part: string | null
  chapter: string
  section: string
  images: number
  chars: number
  url: string | null
  task: { id: number; status: CreateTaskStatus } | null
}

export interface TutorialLibrary {
  updated_at: string | null
  count: number
  remaining: number
  items: TutorialItem[]
}

// ---- CreateHub 工作台 ------------------------------------------------------

export interface WorkbenchLibrary {
  updated_at: string | null
  count: number
  remaining: number
  items: (TutorialItem & { has_preview: boolean })[]
  web: {
    collected: number
    skipped: number
    recent: { url: string; title: string; at: string | null; skipped: string | null; dir: string | null }[]
  }
}

export interface LibraryUnit {
  key: string
  title: string
  source: string
  url: string | null
  /** 图片写成 library://<相对素材库的路径>。 */
  markdown: string
  images: string[]
}

export interface UploadPack {
  id: string
  title: string
  note: string
  created_at: string | null
  files: { name: string; size: number }[]
  task: { id: number; status: CreateTaskStatus; error: string | null } | null
}

export type FactoryStage = '1-稿件' | '2-出片中' | '3-待确认' | '4-待发布' | '5-已发布'

export interface FactoryItem {
  stage: FactoryStage
  slug: string
  title: string
  status: string
  kind: string
  engine: string
  source: string
  url: string
  created: string
  video: string | null
  failed_log: boolean
  mtime: string
  actions: string[]
  editable: boolean
  pending_op?: string | null
}

export interface FactoryItemFull extends FactoryItem {
  text: string
  files: string[]
  failed_tail?: string
}

export interface FactoryBoard {
  mounted: boolean
  stages: { stage: FactoryStage; total: number; items: FactoryItem[] }[]
  state_machine: { state: ModuleState | null; text: string | null } | null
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
  engine: 'legacy' | 'beatreel'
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

/** 工作台「文件」页的一个根目录（我的素材包、教程素材库、稿件、同步树里的 WorkBuddy 教程、tuoken）。 */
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
  ai: 'AI 通路',
  pain: '痛点雷达',
  report: '每日日报',
  createhub: 'CreateHub 视频',
  models: '模型',
  collection: '抓取',
  radar: '需求雷达',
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
  unreadOnly?: boolean
  starredOnly?: boolean
  painOnly?: boolean
  painMin?: number
  search?: string
  before?: string
  beforeScore?: number
  limit?: number
}

export const api = {
  config: () => request<ClientConfig>('/config'),

  feeds: () => request<Feed[]>('/feeds'),

  addFeed: (body: { kind: FeedKind; external_id: string; title?: string; folder?: string }) =>
    request<Feed>('/feeds', { method: 'POST', body: JSON.stringify(body) }),

  presets: () => request<Preset[]>('/presets'),

  xhsStatus: () => request<{ logged_in: boolean; username: string | null }>('/radar/xhs/status'),

  xhsQrcode: () =>
    request<{ logged_in: boolean; img: string | null; timeout: string | null }>('/radar/xhs/qrcode', {
      method: 'POST',
    }),

  applyPreset: (name: string) =>
    request<{ added: number; skipped: number }>(`/presets/${encodeURIComponent(name)}`, { method: 'POST' }),

  updateFeed: (
    id: number,
    body: {
      title?: string
      /** 空字符串 = 恢复默认图标。 */
      icon?: string
      folder?: string | null
      is_active?: boolean
      pain_scan?: boolean
      is_favorite?: boolean
    },
  ) => request<Feed>(`/feeds/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteFeed: (id: number) => request<void>(`/feeds/${id}`, { method: 'DELETE' }),

  reorderFeeds: (folder: string | null, feedIds: number[]) =>
    request<{ moved: number }>('/feeds/reorder', {
      method: 'POST',
      body: JSON.stringify({ folder, feed_ids: feedIds }),
    }),

  folders: () => request<Folder[]>('/folders'),

  addFolder: (body: { name: string; icon?: string }) =>
    request<Folder>('/folders', { method: 'POST', body: JSON.stringify(body) }),

  updateFolder: (id: number, body: { name?: string; icon?: string }) =>
    request<Folder>(`/folders/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  deleteFolder: (id: number, deleteFeeds = false) =>
    request<void>(`/folders/${id}?delete_feeds=${deleteFeeds}`, { method: 'DELETE' }),

  reorderFolders: (folderIds: number[]) =>
    request<{ moved: number }>('/folders/reorder', {
      method: 'POST',
      body: JSON.stringify({ folder_ids: folderIds }),
    }),

  entries: (q: EntryQuery = {}) => {
    const p = new URLSearchParams()
    if (q.feedId != null) p.set('feed_id', String(q.feedId))
    if (q.folder) p.set('folder', q.folder)
    if (q.kind) p.set('kind', q.kind)
    if (q.unreadOnly) p.set('unread_only', 'true')
    if (q.starredOnly) p.set('starred_only', 'true')
    if (q.painOnly) p.set('pain_only', 'true')
    if (q.painMin != null) p.set('pain_min', String(q.painMin))
    if (q.search) p.set('search', q.search)
    if (q.before) p.set('before', q.before)
    if (q.beforeScore != null) p.set('before_score', String(q.beforeScore))
    p.set('limit', String(q.limit ?? 50))
    return request<Entry[]>(`/entries?${p.toString()}`)
  },

  entry: (id: number) => request<Entry>(`/entries/${id}`),

  update: (id: number, body: { is_read?: boolean; is_starred?: boolean }) =>
    request<Entry>(`/entries/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  /** 把这几条标为已读（或未读）。列表头上的 ✓ 用它：只动勾选的 / 当前列表里显示的。 */
  markRead: (ids: number[], read = true) =>
    request<{ updated: number }>('/entries/mark-read', { method: 'POST', body: JSON.stringify({ ids, read }) }),

  markAllRead: (body: { feed_id?: number; folder?: string; kind?: FeedKind }) =>
    request<{ updated: number }>('/entries/mark-all-read', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  summarize: (id: number) =>
    request<{ summary: string }>(`/entries/${id}/summarize`, { method: 'POST' }),

  translate: (id: number, target?: string) =>
    request<{ translation: string }>(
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

  // ---- CreateHub ----------------------------------------------------------
  createTasks: (kind?: CreateTaskKind) =>
    request<CreateTask[]>(`/createhub/tasks${kind ? `?kind=${kind}` : ''}`),

  enqueueCreate: (body: { entry_id?: number; report_date?: string; tutorial_key?: string }) =>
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
  tutorials: () => request<TutorialLibrary>('/createhub/tutorials'),

  /** 按一份日报（默认最新）现在就自动挑一次选题。额度和日报生成后自动触发的是同一份。 */
  autoselect: (reportDate?: string) =>
    request<{ report_date: string; limit: number; picked: CreateTask[] }>('/createhub/autoselect', {
      method: 'POST',
      body: JSON.stringify(reportDate ? { report_date: reportDate } : {}),
    }),

  // ---- CreateHub 工作台 ------------------------------------------------------
  library: () => request<WorkbenchLibrary>('/workbench/library'),
  libraryUnit: (key: string) => request<LibraryUnit>(`/workbench/library/unit/${key}`),
  /** 预览里的图片写成 library://相对路径，换成 API 上的地址。 */
  libraryFileUrl: (rel: string) => `${BASE}/workbench/library/file?path=${encodeURIComponent(rel)}`,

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

  factory: () => request<FactoryBoard>('/workbench/factory'),
  factoryItem: (stage: string, slug: string) =>
    request<FactoryItemFull>(`/workbench/factory/${encodeURIComponent(stage)}/${encodeURIComponent(slug)}`),
  factoryVideoUrl: (stage: string, slug: string) =>
    `${BASE}/workbench/factory/${encodeURIComponent(stage)}/${encodeURIComponent(slug)}/video`,
  factoryFileUrl: (stage: string, slug: string, rel: string) =>
    `${BASE}/workbench/factory/${encodeURIComponent(stage)}/${encodeURIComponent(slug)}/file?path=${encodeURIComponent(rel)}`,
  /** 改稿件状态。「通过」时可以一起定发哪几个平台、每个平台发哪个号。 */
  factorySetStatus: (
    stage: string,
    slug: string,
    status: string,
    target?: { platforms: string[]; accounts: Record<string, string> },
  ) =>
    request<OpsRequest>(`/workbench/factory/${encodeURIComponent(stage)}/${encodeURIComponent(slug)}/status`, {
      method: 'POST',
      body: JSON.stringify({ status, ...(target ?? {}) }),
    }),
  /** 自媒体账号（只取稿件台选号要用的那点）。完整的管理在设置里。 */
  publishAccounts: () =>
    request<{
      platforms: { id: string; label: string; media?: 'video' | 'article' }[]
      accounts: { id: number; platform: string; key: string; name: string; is_default: boolean; logged_in: boolean | null; note: string }[]
    }>('/accounts'),
  routeAccounts: (body: { title: string; summary?: string; kind?: string; platforms: string[]; mode?: 'default' | 'ai' }) =>
    request<{ mode: string; accounts: Record<string, { id: number | null; key: string; name: string; reason: string }> }>(
      '/accounts/route',
      { method: 'POST', body: JSON.stringify(body) },
    ),
  factorySetText: (stage: string, slug: string, text: string) =>
    request<OpsRequest>(`/workbench/factory/${encodeURIComponent(stage)}/${encodeURIComponent(slug)}/text`, {
      method: 'PUT',
      body: JSON.stringify({ text }),
    }),

  ops: () => request<OpsRequest[]>('/workbench/ops'),
  runOps: (action: 'library_refresh' | 'web_tutorials' | 'beatreel_status') =>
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
  v2ex: 'V2EX',
  epwk: '一品威客',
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
      const r = (await api.ops()).find((x) => x.id === req.id)
      if (r && (r.status === 'done' || r.status === 'failed')) return r
    } catch {
      /* 下一轮再看 */
    }
  }
  throw new Error('服务器上的工作台助手一直没回话：看「设置中心 → 出片引擎与模型」最下面的助手记录，或者服务器上的 logs/ops.log')
}
