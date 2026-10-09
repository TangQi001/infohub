/**
 * 图文发布（知乎、CSDN…）的接口，后端在 backend/app/api/articles.py。
 * 请求方式和 accountsApi.ts 一样：JSON、出错抛 Error(detail)、204 返回 undefined。
 */

const BASE = import.meta.env.VITE_API_BASE ?? '/api'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      const d = body?.detail
      detail = typeof d === 'string' ? d : Array.isArray(d) && d[0]?.msg ? String(d[0].msg) : detail
    } catch {
      /* 没有 JSON 正文，用状态文字 */
    }
    throw new Error(detail || `请求失败（${res.status}）`)
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

export type ArticleMode = 'draft' | 'publish'
export type ArticleStatus = 'pending' | 'running' | 'done' | 'partial' | 'failed'

export interface ArticleTarget {
  platform: string
  account: string
  name?: string
}

export interface ArticleResult {
  platform: string
  account: string
  ok: boolean
  /** draft = 存成了草稿；published = 已公开发布 */
  status?: 'draft' | 'published'
  url?: string
  detail?: string
  warnings?: string[]
}

export interface ArticleRow {
  id: number
  title: string
  tags: string[]
  summary: string
  mode: ArticleMode
  targets: ArticleTarget[]
  status: ArticleStatus
  results: ArticleResult[]
  detail: string
  origin: string
  slug: string
  chars: number
  ai_generated: boolean
  created_at: string | null
  finished_at: string | null
}

export interface ArticlesList {
  /** 设置里的默认发布方式 */
  mode: ArticleMode
  default_tags: string[]
  platforms: { id: string; label: string }[]
  articles: ArticleRow[]
}

export interface ArticleInput {
  title: string
  markdown: string
  tags?: string[]
  /** 账号：具体 key、default、ai；不传 = default */
  targets: { platform: string; account?: string }[]
  /** 不传 = 按设置 */
  mode?: ArticleMode
  /** 文章有 AI 参与：知乎发布时带上「包含 AI 辅助创作」声明 */
  ai_generated?: boolean
}

export const articlesApi = {
  list: () => request<ArticlesList>('/articles'),
  create: (body: ArticleInput) => request<ArticleRow>('/articles', { method: 'POST', body: JSON.stringify(body) }),
  retry: (id: number, mode?: ArticleMode) =>
    request<ArticleRow>(`/articles/${id}/retry${mode ? `?mode=${mode}` : ''}`, { method: 'POST' }),
  remove: (id: number) => request<void>(`/articles/${id}`, { method: 'DELETE' }),
}
