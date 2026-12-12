// 修改验收看板的接口（后端 backend/app/api/change_reports.py）。
export type ReviewStatus = 'pending' | 'accepted' | 'rejected' | 'superseded'
export interface Review {
  id: number; release: string; issue: number; title: string; status: ReviewStatus; note: string
  summary: string; understanding: string; verify: string; verify_url: string; url: string; commit: string
  decided_at: string | null; synced_at: string | null; created_at: string | null
}
export interface ReviewBoard {
  release: string; releases: string[]; counts: Record<ReviewStatus, number>; items: Review[]; queue: Review[]; flow: string
}
const BASE = `${import.meta.env.VITE_API_BASE ?? '/api'}/change-reports`
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { credentials: 'include', headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = `请求失败（${res.status}）`
    try { detail = (await res.json()).detail || detail } catch { /* 没有 JSON 就用状态码 */ }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}
export const changeReviewsApi = {
  board: (q: { entryId?: number; release?: string }) =>
    request<ReviewBoard>(`?${new URLSearchParams(q.release ? { release: q.release } : { entry_id: String(q.entryId ?? '') })}`),
  act: (id: number, action: 'accept' | 'reject' | 'undo', note?: string) =>
    request<Review>(`/${id}/${action}`, { method: 'POST', body: JSON.stringify({ note: note ?? null }) }),
}
