import type { OpsRequest } from './api'

/**
 * 自媒体账号（设置中心 → 出片引擎与模型 → 自媒体账号）用的接口，后端在 backend/app/api/accounts.py。
 * 请求方式和 api.ts 的 request() 一样：JSON、出错抛 Error(detail)、204 返回 undefined。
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
      const body = await res.json()
      const d = body?.detail
      // FastAPI 校验失败时 detail 是数组：取第一条的 msg。
      detail = typeof d === 'string' ? d : Array.isArray(d) && d[0]?.msg ? String(d[0].msg) : detail
    } catch {
      /* response had no JSON body; the status text will do */
    }
    throw new Error(detail || `请求失败（${res.status}）`)
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

export type AccountPlatform = 'douyin' | 'xiaohongshu' | 'kuaishou' | 'bilibili'

export type RouteMode = 'default' | 'ai'

export interface Account {
  id: number
  platform: string
  platform_label: string
  key: string
  name: string
  /** 定位 / 内容方向，AI 挑号时读它。 */
  note: string
  /** 收哪些内容类型（CreateHub 任务的 kind）；空 = 都收。 */
  kinds: string[]
  /** 自定义属性，键值对，比如 ['受众', '新手']。 */
  tags: [string, string][]
  /** 参与自动发布；关掉就只能在稿件台手动选。 */
  auto: boolean
  is_default: boolean
  /** 最近一次检查的登录状态；null = 没检查过。 */
  logged_in: boolean | null
  checked_at: string | null
  detail: string
  created_at: string | null
  /** 谁的号；null = 管理员的（老号）。 */
  owner_id: number | null
  /** 是不是看这一页的人自己的号（管理员看到成员的号时是 false）。 */
  is_mine?: boolean
  /** 服务器上有没有存着登录态。 */
  has_session: boolean
  session_at: string | null
  /** publish = 发布用（按人）；collect = 采集用（只有管理员能管，全站采集共用）。 */
  purpose?: AccountPurpose
  /** 登录状态：已连接 / 已过期 / 没查出来 / 没登录过。 */
  status?: AccountStatus
  last_checked_at?: string | null
  last_error?: string
  media?: PlatformMedia
  /** 仅登录：能登录、能检查，还不能自动发布（微博、视频号）。 */
  login_only?: boolean
}

export type AccountPurpose = 'publish' | 'collect'
export type AccountStatus = 'connected' | 'expired' | 'unknown' | 'never'
export type PlatformMedia = 'video' | 'article' | 'collect' | 'login'

export interface AccountsList {
  platforms: { id: string; label: string; media?: PlatformMedia }[]
  kinds: { id: string; label: string }[]
  route_mode: RouteMode
  accounts: Account[]
}

export interface AccountInput {
  platform?: string
  key?: string
  name?: string
  note?: string
  kinds?: string[]
  tags?: [string, string][]
  auto?: boolean
  is_default?: boolean
  /** 只在建号时有用；collect 只有管理员能建。 */
  purpose?: AccountPurpose
}

export type LoginStateName = 'idle' | 'queued' | 'starting' | 'waiting' | 'checking' | 'done' | 'failed' | 'cancelled'

/** 对登录画面的一次操作；x、y 是画面上的比例（0–1）。 */
export type LoginInput =
  | { type: 'click'; x: number; y: number }
  | { type: 'type'; text: string }
  | { type: 'key'; key: 'Enter' | 'Backspace' | 'Tab' | 'Escape' }
  | { type: 'scroll'; dx?: number; dy?: number }
  | { type: 'reload' }

export interface LoginState {
  state: LoginStateName
  message?: string
  started_at?: string
  updated_at?: string
  /** 服务器上有没有登录页截图。 */
  image: boolean
  /** 截图的修改时间（秒），拼进图片地址里刷新缓存。 */
  image_mtime: number | null
  /** 服务器上那个浏览器现在打开的页面。 */
  page?: { url: string; title: string } | null
  /** 有没有单独截出来的二维码（扫码优先）。 */
  qr?: boolean
  qr_mtime?: number | null
  /** 排队时排第几（state = queued）。 */
  position?: number | null
  account: Account
}

export interface CookieImportResult {
  account: Account
  imported: number
  skipped: number
  format: 'json' | 'netscape' | 'header' | 'x_token'
  check: OpsRequest
}

export interface RoutePick {
  id: number | null
  key: string
  name: string
  reason: string
}

export interface RouteResult {
  mode: RouteMode
  accounts: Record<string, RoutePick>
}

/** 账号标识：会成为服务器上登录文件名的一部分。 */
export const ACCOUNT_KEY_RE = /^[a-z0-9_-]{1,32}$/

export const accountsApi = {
  list: () => request<AccountsList>('/accounts'),

  /** 账号连接页用：平台里带上「仅登录」的（微博、视频号）。 */
  listWithLogin: () => request<AccountsList>('/accounts?with_login=true'),

  /** 采集用的号：X 采集号、各平台的搜索号（radar）。设置「信息渠道 → 社交媒体」用。 */
  listCollect: () => request<AccountsList>('/accounts?scope=collect'),

  /** key 不传就由服务器起名（a1、a2……）；name 不传就用 key。 */
  create: (body: AccountInput & { platform: string }) =>
    request<Account>('/accounts', { method: 'POST', body: JSON.stringify(body) }),

  update: (id: number, body: AccountInput) =>
    request<Account>(`/accounts/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),

  /** 只删网页上的记录；服务器上的登录文件留着。 */
  remove: (id: number) => request<void>(`/accounts/${id}`, { method: 'DELETE' }),

  /** 让宿主机助手开无头浏览器检查登录（30–60 秒）。做完重新拉列表。 */
  check: (id: number) => request<OpsRequest>(`/accounts/${id}/check`, { method: 'POST' }),

  /** 开始扫码登录：马上返回，进度用 loginState 轮询。 */
  startLogin: (id: number) => request<OpsRequest>(`/accounts/${id}/login`, { method: 'POST' }),

  loginState: (id: number) => request<LoginState>(`/accounts/${id}/login`),

  /** 点一下、输入、按键：照着做到服务器上那个登录页上。 */
  loginInput: (id: number, input: LoginInput) =>
    request<OpsRequest>(`/accounts/${id}/login/input`, { method: 'POST', body: JSON.stringify(input) }),

  cancelLogin: (id: number) => request<OpsRequest>(`/accounts/${id}/login/cancel`, { method: 'POST' }),

  /** 登录页截图（带二维码）。传 image_mtime 让浏览器换新图。 */
  loginImageUrl: (id: number, mtime?: number | null) =>
    `${BASE}/accounts/${id}/login.png${mtime != null ? `?t=${encodeURIComponent(String(mtime))}` : ''}`,

  /** 只有二维码那一块的截图。 */
  loginQrUrl: (id: number, mtime?: number | null) =>
    `${BASE}/accounts/${id}/login/qr.jpg${mtime != null ? `?t=${encodeURIComponent(String(mtime))}` : ''}`,

  /** 导入 Cookie：JSON 数组、cookies.txt、`a=b; c=d`；X 还可以只贴 auth_token。服务器存好后自动排一次检查。 */
  importCookies: (id: number, text: string, ct0?: string) =>
    request<CookieImportResult>(`/accounts/${id}/cookies`, { method: 'POST', body: JSON.stringify({ text, ct0: ct0 || undefined }) }),

  /** 退出：删掉服务器上存的登录态，账号资料留着。 */
  logout: (id: number) => request<Account>(`/accounts/${id}/logout`, { method: 'POST' }),

  route: (body: { title: string; summary?: string; kind?: string; platforms: string[]; mode?: RouteMode }) =>
    request<RouteResult>('/accounts/route', { method: 'POST', body: JSON.stringify(body) }),
}
