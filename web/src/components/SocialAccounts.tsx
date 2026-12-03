import { useCallback, useEffect, useState } from 'react'
import { waitOps } from '../lib/api'
import { accountsApi, type Account } from '../lib/accountsApi'
import { LoginBadge, LoginModal } from './Accounts'

/**
 * 设置中心 → 信息渠道 → 社交媒体 →「登录与账号」（2026-12-03）。
 *
 * 采集本身已经在系统里了，缺的是账号：X 要一个登录过的号拿 auth_token，抖音 / 小红书 / 快手搜索要一个
 * 在网页版登录过的「搜索号」（标识 radar）。这里一处管齐：点「登录」在服务器上开浏览器，画面搬到网页上操作，
 * 登录好了登录态加密存库；X 的 auth_token 还会自动写进采集设置（不用再手动粘贴）。
 * 这些号只拿来抓，不出现在发布中心的账号里。
 */

interface Slot {
  platform: string
  key: string
  name: string
  icon: string
  title: string
  desc: string
  action: string
}

const X_SLOT: Slot = {
  platform: 'x', key: 'main', name: 'X 采集号', icon: '𝕏', title: 'X（推特）',
  desc: '关注的推特账号、X 关键词搜索都用这个账号抓取。登录好后令牌自动保存，不用手动粘贴。',
  action: '登录 X 账号',
}

const SEARCH_SLOTS: Slot[] = [
  { platform: 'douyin', key: 'radar', name: '搜索号', icon: '🎵', title: '抖音', desc: '关键词搜索、需求雷达在抖音网页版搜。', action: '登录抖音' },
  { platform: 'xiaohongshu', key: 'radar', name: '搜索号', icon: '📕', title: '小红书', desc: '小红书搜索、求助帖采集用它。', action: '登录小红书' },
  { platform: 'kuaishou', key: 'radar', name: '搜索号', icon: '⚡', title: '快手', desc: '关键词搜索在快手网页版搜。', action: '登录快手' },
]

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err))

export default function SocialAccounts({ xTokenSet, onChanged }: { xTokenSet: boolean; onChanged?: () => void }) {
  const [accounts, setAccounts] = useState<Account[] | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notes, setNotes] = useState<Record<string, { ok: boolean; text: string }>>({})
  const [loginFor, setLoginFor] = useState<Account | null>(null)

  const load = useCallback(async () => {
    try {
      setAccounts((await accountsApi.listCollect()).accounts)
      setLoadErr(null)
    } catch (err) {
      setLoadErr(errText(err))
    }
  }, [])
  useEffect(() => { void load() }, [load])

  const find = (s: Slot) => accounts?.find((a) => a.platform === s.platform && a.key === s.key)
  const note = (s: Slot, n: { ok: boolean; text: string } | null) =>
    setNotes((prev) => {
      const next = { ...prev }
      if (n) next[s.platform] = n
      else delete next[s.platform]
      return next
    })

  const login = async (s: Slot) => {
    setBusy(s.platform)
    note(s, null)
    try {
      const a = find(s) ?? await accountsApi.create({ platform: s.platform, key: s.key, name: s.name, auto: false })
      setLoginFor(a)
      void load()
    } catch (err) {
      note(s, { ok: false, text: errText(err) })
    } finally {
      setBusy(null)
    }
  }

  const check = async (s: Slot, a: Account) => {
    setBusy(s.platform)
    note(s, { ok: true, text: '正在服务器上检查登录…' })
    try {
      const r = await waitOps(await accountsApi.check(a.id), 180_000)
      await load()
      note(s, r.status === 'failed' ? { ok: false, text: r.result || '检查没做成' } : null)
    } catch (err) {
      note(s, { ok: false, text: errText(err) })
    } finally {
      setBusy(null)
    }
  }

  const row = (s: Slot) => {
    const a = find(s)
    const n = notes[s.platform]
    const tokenOnly = s.platform === 'x' && !a?.has_session && xTokenSet
    return (
      <div key={s.platform} className="social-account">
        <span className="social-account-icon" aria-hidden="true">{s.icon}</span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
            {s.title}
            <span className="text-[11px] font-normal">
              {a && a.has_session ? <LoginBadge a={a} /> : tokenOnly
                ? <span className="rounded-full bg-ok/10 px-2 py-0.5 text-ok">已手动填写令牌</span>
                : <span className="rounded-full bg-surface-alt px-2 py-0.5 text-ink-soft">未登录</span>}
            </span>
          </div>
          <p className="mt-0.5 text-xs leading-relaxed text-ink-soft">{s.desc}</p>
          {n && <p className={`mt-1 text-xs ${n.ok ? 'text-ink-soft' : 'text-accent'}`}>{n.text}</p>}
        </div>
        <div className="flex shrink-0 flex-wrap justify-end gap-1.5">
          {a?.has_session && (
            <button className="channel-secondary" disabled={busy !== null} onClick={() => void check(s, a)}>检查</button>
          )}
          <button className="channel-primary" disabled={busy !== null || loginFor !== null} onClick={() => void login(s)}>
            {a?.has_session ? '重新登录' : s.action}
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="channel-manager">
      {loadErr && <p role="alert" className="mb-3 text-sm text-accent">账号列表没拉到：{loadErr}</p>}
      <section className="social-accounts">
        <h3>X 账号</h3>
        {row(X_SLOT)}
      </section>
      <section className="social-accounts">
        <h3>国内平台搜索号</h3>
        <p className="mb-2 text-xs text-ink-soft">专门拿来搜、不拿来发：登录的是网页版。B 站不登录也能搜。</p>
        {SEARCH_SLOTS.map(row)}
      </section>
      <p className="mt-3 text-xs leading-relaxed text-ink-soft">
        点「登录」后，服务器上会打开这个平台的登录页，画面实时显示在弹窗里：在画面上点、在下面输入，跟在自己电脑上登录一样。
        登录态加密保存在服务器上，密码不保存。
      </p>
      {loginFor && (
        <LoginModal
          account={loginFor}
          onClose={() => { setLoginFor(null); void load() }}
          onDone={async () => { setLoginFor(null); await load(); onChanged?.() }}
        />
      )}
    </div>
  )
}
