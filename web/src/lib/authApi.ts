/**
 * 登录与用户管理（多用户，2026-10-09）。会话在 HttpOnly cookie 里，页面拿不到也不用拿：
 * 同源请求浏览器自动带上。跑 Vite 开发服务器时跨源，所以这里显式 credentials: 'include'。
 */
const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export type Role = 'admin' | 'member'

export interface Me {
  id: number | null
  username: string
  display_name: string
  role: Role
  email?: string | null
  /** 多用户（2026-12-05）：管理员、创作者会员（管理员恒为真）、套餐。 */
  is_admin?: boolean
  creator?: boolean
  plan?: Plan
  plan_expires_at?: string | null
  limits?: PlanLimits
  /** 成员才有：每天能排几条出片、今天已经排了几条。 */
  video_quota?: number
  videos_today?: number
}

export type Plan = 'free' | 'creator' | 'admin'

export interface PlanLimits {
  /** null = 不限（管理员） */
  max_feeds?: number | null
  ai_daily?: number | null
  kinds?: string[] | null
}

export interface BillingMe {
  plan: Plan
  creator: boolean
  expires_at: string | null
  limits: PlanLimits
  usage: Record<string, number>
  feeds: number
  purchase_note: string
  perks: string[]
  free_limits: { max_feeds: number; ai_daily: number }
  creator_limits: { max_feeds: number; ai_daily: number }
}

export interface RedeemCodeRow {
  id: number
  hint: string
  plan: string
  days: number
  batch: string
  note: string
  used_by: number | null
  used_by_name: string | null
  used_at: string | null
  created_at: string
}

export interface BillingEventRow {
  id: number
  user_id: number
  username: string | null
  kind: string
  plan: string
  days: number
  note: string
  expires_after: string | null
  created_at: string
}

export type SignupMode = 'open' | 'invite' | 'closed'


export interface UserRow {
  id: number
  username: string
  display_name: string
  role: Role
  is_active: boolean
  /** null = 用全局默认 */
  daily_video_quota: number | null
  /** 实际生效的额度；管理员不限，是 null */
  effective_quota: number | null
  videos_today: number
  videos_total: number
  created_at: string
  last_login_at: string | null
  email?: string | null
  plan?: Plan
  plan_expires_at?: string | null
  feeds?: number
}

/** 有没有创作者权益（CreateHub / 发布）。老后端没这个字段时按角色判断。 */
export function isCreator(me: Me): boolean {
  return me.role === 'admin' || !!me.creator
}

export function isAdmin(me: Me): boolean {
  return me.role === 'admin'
}

export class HttpError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* no JSON body */
    }
    throw new HttpError(res.status, typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

export const authApi = {
  me: () => request<Me>('/auth/me'),
  login: (username: string, password: string) =>
    request<Me>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  logout: () => request<void>('/auth/logout', { method: 'POST' }),
  signupInfo: () => request<{ mode: SignupMode }>('/auth/signup-info'),
  register: (body: { username: string; password: string; email?: string; code?: string }) =>
    request<Me>('/auth/register', { method: 'POST', body: JSON.stringify(body) }),
  changePassword: (old_password: string, new_password: string) =>
    request<{ ok: boolean }>('/auth/password', { method: 'POST', body: JSON.stringify({ old_password, new_password }) }),
  users: () => request<{ default_quota: number; users: UserRow[] }>('/auth/users'),
  createUser: (body: { username: string; password: string; role: Role; display_name?: string; daily_video_quota?: number | null }) =>
    request<UserRow>('/auth/users', { method: 'POST', body: JSON.stringify(body) }),
  updateUser: (
    id: number,
    body: Partial<{ role: Role; display_name: string; is_active: boolean; daily_video_quota: number | null; password: string }>,
  ) => request<UserRow>(`/auth/users/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteUser: (id: number) => request<void>(`/auth/users/${id}`, { method: 'DELETE' }),
}

export const billingApi = {
  me: () => request<BillingMe>('/billing/me'),
  redeem: (code: string) => request<BillingMe>('/billing/redeem', { method: 'POST', body: JSON.stringify({ code }) }),
  codes: (params: { batch?: string; used?: boolean } = {}) => {
    const q = new URLSearchParams()
    if (params.batch) q.set('batch', params.batch)
    if (params.used !== undefined) q.set('used', String(params.used))
    const qs = q.toString()
    return request<{ codes: RedeemCodeRow[]; batches: { batch: string; total: number; used: number }[] }>(`/billing/codes${qs ? `?${qs}` : ''}`)
  },
  createCodes: (body: { count: number; days: number; batch?: string; note?: string }) =>
    request<{ batch: string; days: number; codes: string[] }>('/billing/codes', { method: 'POST', body: JSON.stringify(body) }),
  voidCode: (id: number) => request<void>(`/billing/codes/${id}`, { method: 'DELETE' }),
  grant: (user_id: number, days: number, note = '') =>
    request<{ user_id: number; plan: Plan; plan_expires_at: string | null }>('/billing/grant', {
      method: 'POST', body: JSON.stringify({ user_id, days, note }),
    }),
  events: (user_id?: number) => request<{ events: BillingEventRow[] }>(`/billing/events${user_id ? `?user_id=${user_id}` : ''}`),
}

/** 创作者接口返回 402：广播出去，页面弹出会员页（PlanPage）。detail 是后端给的那句话。 */
export const PAYMENT_REQUIRED_EVENT = 'infohub:payment-required'

export function openPlanPage(reason?: string): void {
  window.dispatchEvent(new CustomEvent(PAYMENT_REQUIRED_EVENT, { detail: reason ?? '' }))
}

/** 会话过期时任何一个接口都会 401：广播出去，登录门把页面换回登录框。 */
export const UNAUTHORIZED_EVENT = 'infohub:unauthorized'

let installed = false
export function watchUnauthorized(): void {
  if (installed) return
  installed = true
  const orig = window.fetch.bind(window)
  window.fetch = async (input, init) => {
    const res = await orig(input, init)
    if (res.status === 402) {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      if (url.includes('/api/')) {
        res.clone().json().then((b) => openPlanPage(typeof b?.detail === 'string' ? b.detail : ''), () => openPlanPage())
      }
    }
    if (res.status === 401) {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      // 登录本身输错密码也是 401，那不算「掉线」。
      if (url.includes('/api/') && !url.includes('/auth/login') && !url.includes('/auth/register')) {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
      }
    }
    return res
  }
}
