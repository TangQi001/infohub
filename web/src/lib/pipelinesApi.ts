import type { CreateTaskStatus } from './api'

/**
 * 视频管线的接口（/api/pipelines）。单独一个文件，不并进 api.ts：
 * 写法照抄 api.ts 的 request——同源、不带鉴权头，出错时把后端的 detail 当错误消息抛出来。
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

export interface PipelineProgress {
  /** 文件夹里一共几条（子文件夹 + md/txt）。 */
  total: number
  /** 做过的（排着、做完、失败都算）。 */
  done: number
  /** 今天由这条管线排进队列的。 */
  today: number
  /** 接下来的三条。 */
  next: string[]
}

export interface Pipeline {
  id: number
  name: string
  root: string
  root_label: string
  path: string
  per_day: number
  brief: string
  enabled: boolean
  created_at: string | null
  updated_at: string | null
  /** 文件夹不在、根目录没挂进来时的一句话；正常是 null。 */
  problem: string | null
  progress: PipelineProgress
}

export interface PipelineInput {
  name: string
  root: string
  path: string
  per_day: number
  brief: string
}

export interface PipelineItem {
  name: string
  path: string
  type: 'dir' | 'file'
  title: string
  done: boolean
  task: { id: number; status: CreateTaskStatus; origin: string | null } | null
}

export interface PipelineDraft extends PipelineInput {
  reason: string
  /** AI 选的根目录或文件夹用不了时的说明；这时 path 是空的，要人自己选。 */
  problem: string | null
}

export const pipelinesApi = {
  list: () => request<Pipeline[]>('/pipelines'),

  create: (body: PipelineInput) => request<Pipeline>('/pipelines', { method: 'POST', body: JSON.stringify(body) }),

  update: (id: number, body: Partial<PipelineInput> & { enabled?: boolean }) =>
    request<Pipeline>(`/pipelines/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  remove: (id: number) => request<void>(`/pipelines/${id}`, { method: 'DELETE' }),

  run: (id: number) =>
    request<{ task: { id: number; status: CreateTaskStatus; slug: string; title: string }; created: boolean }>(
      `/pipelines/${id}/run`,
      { method: 'POST' },
    ),

  items: (id: number) => request<{ problem: string | null; items: PipelineItem[] }>(`/pipelines/${id}/items`),

  draft: (description: string) =>
    request<PipelineDraft>('/pipelines/draft', { method: 'POST', body: JSON.stringify({ description }) }),
}
