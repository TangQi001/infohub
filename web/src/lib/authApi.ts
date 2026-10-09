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
  /** 成员才有：每天能排几条出片、今天已经排了几条。 */
  video_quota?: number
  videos_today?: number
}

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

/** 会话过期时任何一个接口都会 401：广播出去，登录门把页面换回登录框。 */
export const UNAUTHORIZED_EVENT = 'infohub:unauthorized'

let installed = false
export function watchUnauthorized(): void {
  if (installed) return
  installed = true
  const orig = window.fetch.bind(window)
  window.fetch = async (input, init) => {
    const res = await orig(input, init)
    if (res.status === 401) {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      // 登录本身输错密码也是 401，那不算「掉线」。
      if (url.includes('/api/') && !url.includes('/auth/login')) {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
      }
    }
    return res
  }
}
