const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export type FeedKind =
  | 'rss'
  | 'telegram'
  | 'github_trending'
  | 'hackernews'
  | 'twitter'
  | 'reddit'
  | 'mediacrawler'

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
}

// ---------------------------------------------------------------- CreateHub --
// The video queue. Tasks are created by starring an entry (material) or by a
// daily report finishing (daily), and produced on the host by the CreateHub
// runner -- the UI only lists, manually enqueues and reads status.

export type CreateTaskKind = 'material' | 'daily'

export type CreateTaskStatus = 'pending' | 'running' | 'ready' | 'failed'

export interface CreateTask {
  id: number
  kind: CreateTaskKind
  status: CreateTaskStatus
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
  collection: '抓取',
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

  updateFeed: (
    id: number,
    body: { title?: string; folder?: string | null; is_active?: boolean; pain_scan?: boolean },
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

  markAllRead: (body: { feed_id?: number; folder?: string }) =>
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
}

export const KIND_LABEL: Record<FeedKind, string> = {
  rss: 'RSS',
  telegram: '电报',
  github_trending: 'GitHub',
  hackernews: 'HN',
  twitter: 'X',
  reddit: 'Reddit',
  mediacrawler: '国内社区',
}
