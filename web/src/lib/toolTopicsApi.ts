// 热点工具选题看板的接口（后端 backend/app/api/tool_topics.py）。
export type TopicStatus = 'proposed' | 'selected' | 'building' | 'published' | 'failed' | 'skipped'
export interface TopicPlan {
  slug: string
  title: string
  tagline?: string
  pitch?: string
  hot?: { source?: string; title?: string; url?: string; heat?: string }
  audience?: string
  pain?: string
  placement?: 'site' | 'both' | 'console'
  category?: string
  modules?: { name: string; desc?: string }[]
  showcase?: string
  sampleData?: string
  hooks?: string[]
  scores?: { heat?: number; appeal?: number; feasibility?: number }
  risk?: string
}
export interface Topic {
  id: number; day: string; slug: string; rank: number; title: string; status: TopicStatus; note: string
  plan: TopicPlan; result: { url?: string; webUrl?: string; consoleTitle?: string } | null; error: string
  selected_at: string | null; started_at: string | null; finished_at: string | null
}
export interface Board {
  day: string; days: string[]; counts: Record<TopicStatus, number>; topics: Topic[]; queue: Topic[]; schedule: string
}
const BASE = `${import.meta.env.VITE_API_BASE ?? '/api'}/tool-topics`
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { credentials: 'include', headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = `请求失败（${res.status}）`
    try { detail = (await res.json()).detail || detail } catch { /* 没有 JSON 就用状态码 */ }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}
export const toolTopicsApi = {
  board: (q: { entryId?: number; day?: string }) =>
    request<Board>(`?${new URLSearchParams(q.day ? { day: q.day } : { entry_id: String(q.entryId ?? '') })}`),
  act: (id: number, action: 'select' | 'unselect' | 'skip' | 'retry', note?: string) =>
    request<Topic>(`/${id}/${action}`, { method: 'POST', body: JSON.stringify({ note: note ?? null }) }),
}
