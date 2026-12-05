import Icon, { HubMark } from './Icon'
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import {
  authApi, billingApi, HttpError, PAYMENT_REQUIRED_EVENT, UNAUTHORIZED_EVENT, watchUnauthorized,
  type Me, type Role, type SignupMode, type UserRow,
} from '../lib/authApi'
import PlanPage, { planLabel } from './PlanPage'
import BillingAdmin from './BillingAdmin'
import { t } from '../lib/i18n'

/**
 * 登录门（多用户，2026-10-09；对外注册与会员，2026-12-05）：先问 /auth/me，没登录就给登录 / 注册框。
 * 所有人都进同一套界面（App）；没有创作者会员的人点 CreateHub / 发布时弹会员页。
 * 权限真正在后端卡（services/auth.py），这里只决定给谁看哪些入口。
 */

interface AuthState {
  me: Me
  refresh: () => Promise<void>
  logout: () => Promise<void>
  openAccount: () => void
  /** 打开会员页（升级 / 兑换码）。reason 显示在顶上，比如「需要创作者会员」。 */
  openPlan: (reason?: string) => void
}

const AuthContext = createContext<AuthState | null>(null)

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth outside AuthGate')
  return ctx
}

const input = 'w-full rounded-md border border-line bg-surface px-2.5 py-2 text-sm'
const btn = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'

export function AuthGate({ app }: { app: () => ReactNode }) {
  const [me, setMe] = useState<Me | null | undefined>(undefined)
  const [account, setAccount] = useState(false)
  // null = 关着；字符串 = 开着，内容是弹出的原因（可以是空串）。
  const [plan, setPlan] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      setMe(await authApi.me())
    } catch (err) {
      if (err instanceof HttpError && err.status === 401) setMe(null)
      else setMe((prev) => prev ?? null)
    }
  }, [])

  useEffect(() => {
    watchUnauthorized()
    void refresh()
    const onLost = () => setMe(null)
    const onPay = (e: Event) => setPlan((e as CustomEvent<string>).detail || '')
    window.addEventListener(UNAUTHORIZED_EVENT, onLost)
    window.addEventListener(PAYMENT_REQUIRED_EVENT, onPay)
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onLost)
      window.removeEventListener(PAYMENT_REQUIRED_EVENT, onPay)
    }
  }, [refresh])

  const logout = useCallback(async () => {
    try {
      await authApi.logout()
    } finally {
      setAccount(false)
      setMe(null)
    }
  }, [])

  if (me === undefined) {
    return <div className="flex h-full items-center justify-center text-sm text-ink-soft">{t('common.loading')}</div>
  }
  if (me === null) return <LoginPage onLogin={setMe} />

  return (
    <AuthContext.Provider value={{ me, refresh, logout, openAccount: () => setAccount(true), openPlan: (r) => setPlan(r ?? '') }}>
      {app()}
      {account && <AccountDialog onClose={() => setAccount(false)} />}
      {plan !== null && <PlanPage reason={plan} onClose={() => setPlan(null)} onChanged={refresh} />}
    </AuthContext.Provider>
  )
}

function LoginPage({ onLogin }: { onLogin: (me: Me) => void }) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [signup, setSignup] = useState<SignupMode | null>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    authApi.signupInfo().then((r) => setSignup(r.mode), () => setSignup('closed'))
  }, [])
  const registering = mode === 'register'
  const needCode = signup === 'invite'

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!username.trim() || !password) return
    setBusy(true)
    setError(null)
    try {
      if (registering) {
        onLogin(await authApi.register({
          username: username.trim(), password, email: email.trim() || undefined, code: code.trim() || undefined,
        }))
      } else {
        onLogin(await authApi.login(username.trim(), password))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const switchTo = (m: 'login' | 'register') => {
    setMode(m)
    setError(null)
  }

  return (
    <div className="login-layout">
      <aside className="login-story">
        <div className="login-wordmark"><HubMark size={35} /><span>InfoHub</span></div>
        <div className="login-story-content"><p className="eyebrow">{t('auth.login.storyEyebrow')}</p><h2>{t('auth.login.storyTitle1')}<br />{t('auth.login.storyTitle2')}</h2><p>{t('auth.login.storyBody1')}<br />{t('auth.login.storyBody2')}</p><div className="login-reading-card"><Icon name="book" size={22} /><span>{t('auth.login.storyCard')}</span><Icon name="arrowUp" size={20} /></div></div>
        <p className="login-story-footer">{t('auth.login.storyFooter')}</p>
      </aside>
      <div className="login-form-area">
      <form onSubmit={submit} className="login-form w-full max-w-sm">
        <div>
          <HubMark size={34} />
          <p className="eyebrow mt-8">{registering ? t('auth.register.eyebrow') : t('auth.login.eyebrow')}</p>
          <h1 className="mt-3 text-2xl font-semibold tracking-tight">{registering ? t('auth.register.title') : t('auth.login.title')}</h1>
          <p className="mt-0.5 text-xs text-ink-soft">
            {registering ? t('auth.register.subtitle') : t('auth.login.subtitle')}
          </p>
        </div>
        <div className="login-field">
        <label className="login-field-label" htmlFor="login-username">{t('auth.login.username')}</label>
        <input
          id="login-username"
          autoFocus
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder={registering ? t('auth.register.usernamePlaceholder') : t('auth.login.usernamePlaceholder')}
          className={input}
        />
        </div>
        <div className="login-field">
        <label className="login-field-label" htmlFor="login-password">{t('auth.login.password')}</label>
        <input
          id="login-password"
          type="password"
          autoComplete={registering ? 'new-password' : 'current-password'}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder={registering ? t('auth.register.passwordPlaceholder') : t('auth.login.passwordPlaceholder')}
          className={input}
        />
        </div>
        {registering && (
          <>
            <div className="login-field">
              <label className="login-field-label" htmlFor="login-email">{t('auth.register.email')}</label>
              <input id="login-email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)}
                placeholder={t('auth.register.emailPlaceholder')} className={input} />
            </div>
            <div className="login-field">
              <label className="login-field-label" htmlFor="login-code">{needCode ? t('auth.register.inviteCode') : t('auth.register.redeemCode')}</label>
              <input id="login-code" value={code} onChange={(e) => setCode(e.target.value)}
                placeholder={needCode ? t('auth.register.invitePlaceholder') : t('auth.register.redeemPlaceholder')} className={input} />
            </div>
          </>
        )}
        {error && <p className="text-xs text-accent">{error}</p>}
        <button type="submit" disabled={busy || !username.trim() || !password || (registering && needCode && !code.trim())}
          className={btnPrimary + ' w-full py-2 text-sm'}>
          <span>{busy ? (registering ? t('auth.register.submitting') : t('auth.login.submitting')) : (registering ? t('auth.register.submit') : t('auth.login.submit'))}</span><Icon name="arrow" size={16} />
        </button>
        {signup && signup !== 'closed' ? (
          <p className="login-note">
            {registering ? (
              <>{t('auth.register.haveAccount')}<button type="button" className="underline hover:text-ink" onClick={() => switchTo('login')}>{t('auth.register.toLogin')}</button></>
            ) : (
              <>{t('auth.login.noAccount')}<button type="button" className="underline hover:text-ink" onClick={() => switchTo('register')}>{t('auth.login.toRegister')}</button></>
            )}
          </p>
        ) : (
          <p className="login-note">{t('auth.login.closed')}</p>
        )}
      </form>
      </div>
    </div>
  )
}

/** 侧栏 / 顶栏里的「👤 用户名」按钮。 */
export function AccountButton({ className = '' }: { className?: string }) {
  const { me, openAccount } = useAuth()
  return (
    <button
      onClick={openAccount}
      className={`rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink ${className}`}
      title={t('auth.account.buttonTitle', { name: me.display_name, plan: planLabel(me) })}
    >
      <span className="account-avatar">{(me.display_name || me.username || 'U').slice(0, 1).toUpperCase()}</span>
    </button>
  )
}

function AccountDialog({ onClose }: { onClose: () => void }) {
  const { me, logout, openPlan } = useAuth()
  const [tab, setTab] = useState<'me' | 'users' | 'billing'>('me')
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4" onClick={onClose}>
      <div
        className="max-h-[85vh] w-full max-w-3xl overflow-y-auto rounded-xl border border-line bg-surface shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="sticky top-0 flex items-center gap-2 border-b border-line bg-surface px-5 py-3">
          <h2 className="text-sm font-semibold">{t('auth.account.title')}</h2>
          {me.role === 'admin' && (
            <nav className="ml-3 flex gap-1 text-xs">
              {(['me', 'users', 'billing'] as const).map((id) => (
                <button
                  key={id}
                  onClick={() => setTab(id)}
                  className={`rounded-md px-2 py-1 ${tab === id ? 'bg-accent text-white' : 'text-ink-soft hover:bg-surface-alt'}`}
                >
                  {id === 'me' ? t('auth.account.tabMe') : id === 'users' ? t('auth.account.tabUsers') : t('auth.account.tabBilling')}
                </button>
              ))}
            </nav>
          )}
          <button onClick={onClose} className="ml-auto text-ink-soft hover:text-ink">✕</button>
        </header>
        <div className="px-5 py-4">
          {tab === 'me' ? (
            <div className="space-y-4 text-sm">
              <p>
                <b>{me.display_name}</b> <span className="text-ink-soft">@{me.username} · {planLabel(me)}</span>
              </p>
              {me.role !== 'admin' && (
                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line p-3 text-xs">
                  <span>
                    {me.creator
                      ? <>{t('auth.account.creatorUntil', { date: fmt(me.plan_expires_at ?? null) })}</>
                      : <>{t('auth.account.freeLimits', { feeds: me.limits?.max_feeds ?? '—', ai: me.limits?.ai_daily ?? '—' })}</>}
                  </span>
                  <button className={btnPrimary + ' ml-auto'} onClick={() => openPlan()}>{me.creator ? t('auth.account.renew') : t('auth.account.upgrade')}</button>
                </div>
              )}
              {me.role !== 'admin' && me.video_quota !== undefined && (
                <p className="text-xs text-ink-soft">{t('auth.account.videoQuota', { used: me.videos_today ?? 0, quota: me.video_quota })}</p>
              )}
              <PasswordForm />
              <button onClick={() => void logout()} className={btn}>{t('auth.account.logout')}</button>
            </div>
          ) : tab === 'users' ? (
            <UserAdmin />
          ) : (
            <BillingAdmin />
          )}
        </div>
      </div>
    </div>
  )
}

function PasswordForm() {
  const [oldPw, setOldPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [again, setAgain] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (newPw !== again) {
      setMsg({ ok: false, text: t('auth.password.mismatch') })
      return
    }
    setBusy(true)
    setMsg(null)
    try {
      await authApi.changePassword(oldPw, newPw)
      setMsg({ ok: true, text: t('auth.password.changed') })
      setOldPw('')
      setNewPw('')
      setAgain('')
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="max-w-sm space-y-2 rounded-lg border border-line p-3">
      <h3 className="text-xs font-semibold text-ink-soft">{t('auth.password.title')}</h3>
      <input type="password" autoComplete="current-password" value={oldPw} onChange={(e) => setOldPw(e.target.value)} placeholder={t('auth.password.old')} className={input} />
      <input type="password" autoComplete="new-password" value={newPw} onChange={(e) => setNewPw(e.target.value)} placeholder={t('auth.password.new')} className={input} />
      <input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} placeholder={t('auth.password.again')} className={input} />
      {msg && <p className={`text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
      <button type="submit" disabled={busy || !oldPw || !newPw || !again} className={btnPrimary}>
        {busy ? t('auth.password.saving') : t('auth.password.submit')}
      </button>
    </form>
  )
}

function fmt(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function UserAdmin() {
  const { me } = useAuth()
  const [rows, setRows] = useState<UserRow[] | null>(null)
  const [defaultQuota, setDefaultQuota] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [form, setForm] = useState({ username: '', display_name: '', password: '', role: 'member' as Role, quota: '' })

  const load = useCallback(async () => {
    try {
      const r = await authApi.users()
      setRows(r.users)
      setDefaultQuota(r.default_quota)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])
  useEffect(() => void load(), [load])

  const act = async (fn: () => Promise<unknown>, ok: string): Promise<boolean> => {
    setMsg(null)
    try {
      await fn()
      setMsg({ ok: true, text: ok })
      void load()
      return true
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
      return false
    }
  }

  const create = (e: React.FormEvent) => {
    e.preventDefault()
    const quota = form.quota.trim() === '' ? null : Number(form.quota)
    void act(
      () =>
        authApi.createUser({
          username: form.username.trim(),
          password: form.password,
          role: form.role,
          display_name: form.display_name.trim(),
          daily_video_quota: quota,
        }),
      `已创建 ${form.username.trim()}。把用户名和密码私下发给对方，让他登录后自己改密码。`,
    ).then((ok) => ok && setForm({ username: '', display_name: '', password: '', role: 'member', quota: '' }))
  }

  return (
    <div className="space-y-4 text-xs">
      <form onSubmit={create} className="space-y-2 rounded-lg border border-line p-3">
        <h3 className="font-semibold text-ink-soft">新建用户</h3>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          <input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} placeholder="用户名（字母数字）" className={input} />
          <input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} placeholder="显示名（可选）" className={input} />
          <input value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} placeholder="初始密码（≥8 位）" className={input} />
          <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })} className={input}>
            <option value="member">成员</option>
            <option value="admin">管理员</option>
          </select>
          <input
            value={form.quota}
            onChange={(e) => setForm({ ...form, quota: e.target.value.replace(/\D/g, '') })}
            placeholder={`每天出片（默认 ${defaultQuota}）`}
            className={input}
          />
        </div>
        <p className="text-ink-soft">
          成员可以用阅读器（自己的订阅和分组）；开通创作者会员后才能上传素材、出片、发布自己的内容。出片按条花钱，额度就是每人每天最多排几条。
        </p>
        <button type="submit" disabled={!form.username.trim() || form.password.length < 8} className={btnPrimary}>
          创建
        </button>
      </form>

      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}
      {error && <p className="text-accent">{error}</p>}

      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b border-line text-left text-ink-soft">
            <th className="py-1.5 pr-2">用户</th>
            <th className="pr-2">角色</th>
            <th className="pr-2">会员</th>
            <th className="pr-2">今天 / 额度</th>
            <th className="pr-2">累计</th>
            <th className="pr-2">最近登录</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {(rows || []).map((u) => (
            <tr key={u.id} className={`border-b border-line/60 ${u.is_active ? '' : 'opacity-50'}`}>
              <td className="py-2 pr-2">
                <b>{u.display_name || u.username}</b> <span className="text-ink-soft">@{u.username}</span>
                {!u.is_active && <span className="ml-1 text-accent">已停用</span>}
              </td>
              <td className="pr-2">{u.role === 'admin' ? '管理员' : '成员'}</td>
              <td className="pr-2">
                {u.role === 'admin' ? '—' : u.plan === 'creator' ? <>创作者 · 到 {fmt(u.plan_expires_at ?? null).slice(0, 10)}</> : '免费'}
                {u.role !== 'admin' && (
                  <button
                    className="ml-1 text-ink-soft underline hover:text-ink"
                    onClick={() => {
                      const v = window.prompt(`给「${u.username}」加几天创作者会员？填负数是扣减（例如 -30）。`, '30')
                      if (v === null) return
                      const days = Number(v.trim())
                      if (!Number.isInteger(days) || days === 0) return
                      void act(() => billingApi.grant(u.id, days), days > 0 ? `已加 ${days} 天` : `已扣 ${-days} 天`)
                    }}
                  >
                    调整
                  </button>
                )}
              </td>
              <td className="pr-2">
                {u.role === 'admin' ? (
                  '不限'
                ) : (
                  <>
                    {u.videos_today} / {u.effective_quota}
                    <button
                      className="ml-1 text-ink-soft underline hover:text-ink"
                      onClick={() => {
                        const v = window.prompt(`「${u.username}」每天最多出几条？留空 = 用默认（${defaultQuota}）`, u.daily_video_quota?.toString() ?? '')
                        if (v === null) return
                        const q = v.trim() === '' ? null : Number(v)
                        if (q !== null && (!Number.isInteger(q) || q < 0)) return
                        void act(() => authApi.updateUser(u.id, { daily_video_quota: q }), '额度已改')
                      }}
                    >
                      改
                    </button>
                  </>
                )}
              </td>
              <td className="pr-2">{u.videos_total}</td>
              <td className="pr-2 text-ink-soft">{fmt(u.last_login_at)}</td>
              <td className="space-x-1 whitespace-nowrap text-right">
                <button
                  className={btn}
                  onClick={() => {
                    const pw = window.prompt(`给「${u.username}」设一个新密码（≥8 位）。他已登录的地方会被踢下线。`)
                    if (pw) void act(() => authApi.updateUser(u.id, { password: pw }), '密码已重置')
                  }}
                >
                  重置密码
                </button>
                {u.id !== me.id && (
                  <>
                    <button className={btn} onClick={() => void act(() => authApi.updateUser(u.id, { is_active: !u.is_active }), u.is_active ? '已停用' : '已启用')}>
                      {u.is_active ? '停用' : '启用'}
                    </button>
                    <button
                      className={btn}
                      onClick={() => {
                        if (window.confirm(`删除用户「${u.username}」？他的素材包和成片会留着，只有管理员看得到。`))
                          void act(() => authApi.deleteUser(u.id), '已删除')
                      }}
                    >
                      删除
                    </button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
