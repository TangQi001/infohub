import { useCallback, useEffect, useState } from 'react'
import { waitOps } from '../../lib/api'
import { accountsApi, type Account, type AccountsList } from '../../lib/accountsApi'
import { isAdmin, isCreator } from '../../lib/authApi'
import { useAuth } from '../Auth'
import Icon from '../Icon'
import ConnectionCard from './ConnectionCard'
import CookieImportDialog from './CookieImportDialog'
import RemoteLoginModal from './RemoteLoginModal'

/**
 * 账号连接（2026-12-05）：所有平台登录放在一处。
 *
 * - 用于采集：X 采集号、抖音 / 小红书 / 快手搜索号。登录态全站共用（X 的还会写进采集令牌），只有管理员能管；
 *   别人看到的是说明。
 * - 用于发布：每个创作者自己的号。没有号的平台点「登录」时先建一个 main 号再开登录。
 *   账号定位、内容类型、默认号这些资料在「自媒体账号」页里改，这里只管连接。
 * 免费用户看到锁和「开通创作者」。
 */

interface Slot {
  platform: string
  key: string
  name: string
  label: string
  usage: string
}

const COLLECT_SLOTS: Slot[] = [
  { platform: 'x', key: 'main', name: 'X 采集号', label: 'X（推特）', usage: '订阅推特账号、X 关键词搜索都用它抓取' },
  { platform: 'douyin', key: 'radar', name: '搜索号', label: '抖音', usage: '需求雷达、站内关键词搜索（网页版）' },
  { platform: 'xiaohongshu', key: 'radar', name: '搜索号', label: '小红书', usage: '小红书搜索、求助帖采集' },
  { platform: 'kuaishou', key: 'radar', name: '搜索号', label: '快手', usage: '快手站内关键词搜索' },
]

const USAGE: Record<string, string> = {
  video: '发布短视频',
  article: '发布图文文章',
  login: '保持登录、定时检查，暂不能自动发布',
}

type Note = { ok: boolean; text: string }
const errText = (err: unknown) => (err instanceof Error ? err.message : String(err))

/** only：只显示一块。社交媒体设置页里的「登录账号」只放采集号（2026-12-06，用户反馈：在添加关键词的地方就能登录）。 */
export default function ConnectionsPage({ onOpenDetails, hideTitle = false, only }: { onOpenDetails?: () => void; hideTitle?: boolean; only?: 'collect' | 'publish' } = {}) {
  const { me, openPlan } = useAuth()
  const admin = isAdmin(me)
  const creator = isCreator(me)
  const [publish, setPublish] = useState<AccountsList | null>(null)
  const [collect, setCollect] = useState<Account[] | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<Record<string, string>>({})
  const [notes, setNotes] = useState<Record<string, Note>>({})
  const [loginFor, setLoginFor] = useState<Account | null>(null)
  const [importFor, setImportFor] = useState<{ slot: string; platform: string; label: string; ensure: () => Promise<Account> } | null>(null)
  const [confirmOut, setConfirmOut] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!creator) return
    try {
      const [p, c] = await Promise.all([accountsApi.listWithLogin(), admin ? accountsApi.listCollect() : Promise.resolve(null)])
      setPublish(p)
      setCollect(c ? c.accounts : null)
      setLoadErr(null)
    } catch (err) {
      setLoadErr(errText(err))
    }
  }, [admin, creator])
  useEffect(() => { void load() }, [load])

  const note = (slot: string, n: Note | null) =>
    setNotes((prev) => {
      const next = { ...prev }
      if (n) next[slot] = n
      else delete next[slot]
      return next
    })
  const mark = (slot: string, what: string | null) =>
    setBusy((prev) => {
      const next = { ...prev }
      if (what) next[slot] = what
      else delete next[slot]
      return next
    })

  const act = async (slot: string, what: string, fn: () => Promise<void>) => {
    mark(slot, what)
    note(slot, null)
    try {
      await fn()
    } catch (err) {
      note(slot, { ok: false, text: errText(err) })
    } finally {
      mark(slot, null)
    }
  }

  const check = (slot: string, a: Account) =>
    act(slot, 'check', async () => {
      const r = await waitOps(await accountsApi.check(a.id), 180_000)
      await load()
      if (r.status === 'failed') note(slot, { ok: false, text: r.result || '检查没做成' })
    })

  const logout = (slot: string, a: Account) => {
    if (confirmOut !== slot) {
      setConfirmOut(slot)
      window.setTimeout(() => setConfirmOut((cur) => (cur === slot ? null : cur)), 4000)
      return
    }
    setConfirmOut(null)
    void act(slot, 'logout', async () => {
      await accountsApi.logout(a.id)
      await load()
      note(slot, { ok: true, text: '已退出，服务器上的登录态删掉了' })
    })
  }

  const login = (slot: string, ensure: () => Promise<Account>) =>
    act(slot, 'login', async () => {
      const a = await ensure()
      setLoginFor(a)
    })

  const cookieSubmit = async (text: string, ct0?: string) => {
    if (!importFor) return
    const { slot, ensure } = importFor
    const a = await ensure()
    const r = await accountsApi.importCookies(a.id, text, ct0)
    setImportFor(null)
    note(slot, { ok: true, text: `导入了 ${r.imported} 个 Cookie${r.skipped ? `（丢掉 ${r.skipped} 个别的网站的）` : ''}，正在检查…` })
    mark(slot, 'check')
    await load()
    try {
      const done = await waitOps(r.check, 180_000)
      await load()
      note(slot, done.status === 'failed' ? { ok: false, text: done.result || '检查没做成' } : null)
    } catch (err) {
      note(slot, { ok: false, text: errText(err) })
    } finally {
      mark(slot, null)
    }
  }

  // 采集号：找已有的，没有就（管理员）建一个。
  const collectAccount = (s: Slot) =>
    collect?.find((a) => a.platform === s.platform && a.key === s.key) ??
    collect?.find((a) => a.platform === s.platform && a.purpose === 'collect')
  const ensureCollect = (s: Slot) => async () =>
    collectAccount(s) ?? (await accountsApi.create({ platform: s.platform, key: s.key, name: s.name, auto: false, purpose: 'collect' }))

  const mine = (publish?.accounts ?? []).filter((a) => a.is_mine !== false && a.purpose !== 'collect')
  const ensurePublish = (platform: string) => async () =>
    mine.find((a) => a.platform === platform) ?? (await accountsApi.create({ platform, key: 'main', name: '主账号' }))

  const card = (slot: string, props: { platform: string; label: string; usage: string; account?: Account | null; loginOnly?: boolean },
    ensure: () => Promise<Account>) => (
    <ConnectionCard
      key={slot}
      {...props}
      busy={busy[slot] ?? null}
      note={notes[slot] ?? null}
      disabled={loginFor !== null}
      confirmingLogout={confirmOut === slot}
      onLogin={() => void login(slot, ensure)}
      onImport={() => setImportFor({ slot, platform: props.platform, label: props.label, ensure })}
      onCheck={() => props.account && void check(slot, props.account)}
      onLogout={() => props.account && logout(slot, props.account)}
    />
  )

  const grid = 'grid grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] gap-3'

  return (
    <div className="mx-auto w-full max-w-4xl space-y-6 px-4 pb-10 pt-3 text-sm">
      <header>
        {!hideTitle && <h2 className="text-base font-semibold">账号连接</h2>}
        <p className="mt-1 text-xs leading-relaxed text-ink-soft">
          扫码登录在服务器上的浏览器里完成，也可以从自己的浏览器导入 Cookie。登录态加密保存，密码不保存；已登录的账号会定时检查是否过期。
        </p>
      </header>

      {loadErr && <p role="alert" className="text-sm text-accent">账号列表没拉到：{loadErr}</p>}

      {only !== 'publish' && <section className="space-y-2.5">
        <div>
          <h3 className="text-sm font-semibold">用于采集（订阅 X、站内搜索）</h3>
          <p className="mt-0.5 text-xs text-ink-soft">
            {admin ? '全站共用：X 登录后令牌自动保存给推特订阅和 X 搜索；国内平台登录的是网页版，只拿来搜，不拿来发。'
              : '由管理员统一登录、全站共用，你不需要也不能在这里登录。'}
          </p>
        </div>
        {admin ? (
          <div className={grid}>
            {COLLECT_SLOTS.map((s) => card(`c:${s.platform}`, { platform: s.platform, label: s.label, usage: s.usage, account: collectAccount(s) }, ensureCollect(s)))}
          </div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {COLLECT_SLOTS.map((s) => (
              <span key={s.platform} className="rounded-full border border-line bg-surface-alt px-2.5 py-1 text-xs text-ink-soft" title={s.usage}>{s.label}</span>
            ))}
          </div>
        )}
      </section>}

      {only !== 'collect' && <section className="space-y-2.5">
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-semibold">用于发布（创作者）</h3>
            <p className="mt-0.5 text-xs text-ink-soft">你自己的平台账号，只用来发你自己的内容。</p>
          </div>
          {creator && onOpenDetails && (
            <button className="text-xs text-accent hover:underline" onClick={onOpenDetails}>编辑账号定位、默认号 →</button>
          )}
        </div>
        {!creator ? (
          <div className="flex flex-col items-start gap-3 rounded-xl border border-dashed border-line bg-surface-alt/50 p-5 sm:flex-row sm:items-center">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-surface text-ink-soft"><Icon name="lock" size={18} /></span>
            <div className="min-w-0 flex-1">
              <p className="font-medium">连接发布账号是创作者功能</p>
              <p className="mt-0.5 text-xs leading-relaxed text-ink-soft">开通后可以登录抖音、小红书、快手、B 站、知乎等账号，出片后自动发布。</p>
            </div>
            <button className="channel-primary" onClick={() => openPlan('连接发布账号需要创作者会员')}>开通创作者</button>
          </div>
        ) : publish === null ? (
          !loadErr && <p className="text-xs text-ink-soft">加载中…</p>
        ) : (
          <div className={grid}>
            {publish.platforms.flatMap((p) => {
              const list = mine.filter((a) => a.platform === p.id)
              const base = { platform: p.id, label: p.label, usage: USAGE[p.media ?? 'video'] ?? '', loginOnly: p.media === 'login' }
              if (!list.length) return [card(`p:${p.id}`, base, ensurePublish(p.id))]
              return list.map((a) => card(`a:${a.id}`, { ...base, account: a }, async () => a))
            })}
          </div>
        )}
      </section>}

      {loginFor && (
        <RemoteLoginModal
          account={loginFor}
          onClose={() => { setLoginFor(null); void load() }}
          onDone={async () => { setLoginFor(null); await load() }}
        />
      )}
      {importFor && (
        <CookieImportDialog
          platform={importFor.platform}
          label={importFor.label}
          onClose={() => setImportFor(null)}
          onSubmit={cookieSubmit}
        />
      )}
    </div>
  )
}
