const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export type FeedKind = 'rss' | 'telegram' | 'github_trending' | 'hackernews' | 'twitter'

export interface Feed {
  id: number
  kind: FeedKind
  external_id: string
  title: string
  site_url: string | null
  folder: string | null
  is_active: boolean
  unread: number
  last_fetched_at: string | null
  last_error: string | null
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
}

export interface ClientConfig {
  ai_enabled: boolean
  translate_enabled: boolean
  translate_target_lang: string
  telegram_enabled: boolean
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
  search?: string
  before?: string
  limit?: number
}

export const api = {
  config: () => request<ClientConfig>('/config'),

  feeds: () => request<Feed[]>('/feeds'),

  addFeed: (body: { kind: FeedKind; external_id: string; title?: string; folder?: string }) =>
    request<Feed>('/feeds', { method: 'POST', body: JSON.stringify(body) }),

  deleteFeed: (id: number) => request<void>(`/feeds/${id}`, { method: 'DELETE' }),

  entries: (q: EntryQuery = {}) => {
    const p = new URLSearchParams()
    if (q.feedId != null) p.set('feed_id', String(q.feedId))
    if (q.folder) p.set('folder', q.folder)
    if (q.kind) p.set('kind', q.kind)
    if (q.unreadOnly) p.set('unread_only', 'true')
    if (q.starredOnly) p.set('starred_only', 'true')
    if (q.search) p.set('search', q.search)
    if (q.before) p.set('before', q.before)
    p.set('limit', String(q.limit ?? 50))
    return request<Entry[]>(`/entries?${p.toString()}`)
  },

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

  settings: () => request<SettingField[]>('/settings'),

  saveSettings: (body: Record<string, unknown>) =>
    request<SettingField[]>('/settings', { method: 'PUT', body: JSON.stringify(body) }),
}

export const KIND_LABEL: Record<FeedKind, string> = {
  rss: 'RSS',
  telegram: '电报',
  github_trending: 'GitHub',
  hackernews: 'HN',
  twitter: 'X',
}
