/**
 * 文章存档的接口（/api/archive）。单独一个文件，不并进 api.ts：
 * 写法照抄 pipelinesApi.ts 的 request——同源、不带鉴权头，出错时把后端的 detail 当错误消息抛出来。
 */

const BASE = import.meta.env.VITE_API_BASE ?? '/api'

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
      /* 没有 JSON 正文，就用状态文字 */
    }
    // FastAPI 的校验错误 detail 是数组，拼成一句给人看。
    if (Array.isArray(detail)) {
      detail = detail.map((d: { msg?: string }) => d?.msg ?? String(d)).join('；')
    }
    throw new Error(String(detail))
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

/** entry = InfoHub 条目，web = 网络教程。 */
export type ArchiveKind = 'entry' | 'web'

export interface ArchiveKindStats {
  count: number
  /** 原文字节数（压缩前）。 */
  raw_bytes: number
  /** 压缩后的正文字节数（不含字典）。 */
  stored_bytes: number
  /** 这一类所有字典的字节数。 */
  dict_bytes: number
  /** raw / (stored + dict)，字典体积算在里面；还没有文章时是 null。 */
  ratio: number | null
  oldest: string | null
  newest: string | null
  /** 没用字典压的篇数（字典训出来之前存的、或者不用字典反而更小的）。 */
  without_dict: number
  dict: { id: number; size: number; samples: number; created_at: string | null } | null
  /** 字典的计划：多大、攒够几篇才训。 */
  dict_plan: { size: number; min_docs: number }
}

export interface ArchiveSizes {
  count: number
  raw_bytes: number
  stored_bytes: number
}

export interface ArchiveStats {
  kinds: Record<ArchiveKind, ArchiveKindStats>
  blobs: ArchiveSizes & { ratio: number | null; by_mime: Record<string, ArchiveSizes> }
  total: { raw_bytes: number; stored_bytes: number }
  /** 三张表在 Postgres 里实际占的磁盘（含索引和行头）。 */
  table_bytes: Record<string, number> | null
}

export interface ArchiveItem {
  id: number
  kind: ArchiveKind
  ref: string
  title: string
  url: string | null
  source: string | null
  author: string | null
  published_at: string | null
  archived_at: string | null
  /** html / text：条目存的是哪一份正文；md：网络教程。 */
  fmt: 'html' | 'text' | 'md'
  raw_size: number
  stored_size: number
  image_count: number
}

export interface ArchiveList {
  items: ArchiveItem[]
  /** 下一页的游标；null = 没有了。 */
  next_before: string | null
  next_before_id: number | null
}

export interface ArchiveDocument extends ArchiveItem {
  body: string
  dict_id: number | null
  /** Markdown 里原样写的图片路径 → 存档里的图。 */
  images: Record<string, { sha256: string; url: string }>
}

export interface ArchiveRunResult {
  /** 另一轮正在跑（worker 的定时轮），这次没动。 */
  busy: boolean
  entries: number
  entries_left: number
  web_new: number
  web_updated: number
  web_left: number
  blobs_new: number
  trained: ArchiveKind[]
  errors: string[]
  seconds: number
}

export interface ArchiveQuery {
  kind?: ArchiveKind
  q?: string
  before?: string
  beforeId?: number
  limit?: number
}

export const archiveApi = {
  stats: () => request<ArchiveStats>('/archive/stats'),

  list: (query: ArchiveQuery = {}) => {
    const p = new URLSearchParams()
    if (query.kind) p.set('kind', query.kind)
    if (query.q) p.set('q', query.q)
    if (query.before) p.set('before', query.before)
    if (query.beforeId != null) p.set('before_id', String(query.beforeId))
    if (query.limit) p.set('limit', String(query.limit))
    const qs = p.toString()
    return request<ArchiveList>(`/archive${qs ? `?${qs}` : ''}`)
  },

  get: (id: number) => request<ArchiveDocument>(`/archive/${id}`),

  run: () => request<ArchiveRunResult>('/archive/run', { method: 'POST' }),

  retrain: (kind: ArchiveKind) =>
    request<{ busy: boolean; trained?: boolean; reason?: string; recompressed?: number }>(
      `/archive/retrain?kind=${kind}`,
      { method: 'POST' },
    ),

  /** 图的地址按 sha256 自己拼，跟着 BASE 走（开发时 BASE 可能不是 /api）。 */
  blobUrl: (sha256: string) => `${BASE}/archive/blob/${sha256}`,
}
