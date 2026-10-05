import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { api, waitOps } from '../lib/api'
import {
  ACCOUNT_KEY_RE,
  accountsApi,
  type Account,
  type AccountInput,
  type AccountsList,
  type LoginState,
  type RouteMode,
  type RouteResult,
} from '../lib/accountsApi'
import { Toggle } from './Settings'

/**
 * 设置中心 → 出片引擎与模型 →「自媒体账号」。
 *
 * 每个平台（抖音 / 小红书 / 快手 / B 站）可以有好几个号。这里管账号本身（名字、定位、收哪些内容、
 * 属性、参与不参与自动发布、默认号），在服务器上扫码登录 / 检查登录，以及自动发布时怎么挑号。
 *
 * 登录态（cookie）只在服务器上：扫码和检查都是记一条请求让宿主机助手开浏览器去做，
 * 扫码时助手把浏览器截图写出来，这里每 2.5 秒取一次。
 */

const ctrl =
  'w-full min-w-0 rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent disabled:opacity-50'
const btn = 'shrink-0 rounded-md border border-line px-2 py-1 text-xs hover:bg-surface-alt disabled:opacity-40'
const primary = 'shrink-0 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40'

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err))

function ago(iso: string | null): string {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, (Date.now() - t) / 1000)
  if (s < 60) return '刚刚'
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} 天前`
  return new Date(t).toLocaleDateString('zh-CN')
}

function fullTime(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

type Note = { ok: boolean; text: string }

// ------------------------------------------------------------------ 页面 --

export default function AccountsPage() {
  const [data, setData] = useState<AccountsList | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<Record<number, string>>({})
  const [notes, setNotes] = useState<Record<number, Note>>({})
  /** 正在编辑的：{platform, account}；account 为 null 是新增。 */
  const [editing, setEditing] = useState<{ platform: string; account: Account | null } | null>(null)
  const [loginFor, setLoginFor] = useState<Account | null>(null)
  const [mode, setMode] = useState<RouteMode>('default')
  const [modeBusy, setModeBusy] = useState(false)
  const [modeNote, setModeNote] = useState<Note | null>(null)

  const load = useCallback(async () => {
    try {
      const d = await accountsApi.list()
      setData(d)
      setMode(d.route_mode === 'ai' ? 'ai' : 'default')
      setLoadErr(null)
    } catch (err) {
      setLoadErr(errText(err))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const setBusyFor = (id: number, what: string | null) =>
    setBusy((prev) => {
      const next = { ...prev }
      if (what) next[id] = what
      else delete next[id]
      return next
    })
  const setNoteFor = (id: number, note: Note | null) =>
    setNotes((prev) => {
      const next = { ...prev }
      if (note) next[id] = note
      else delete next[id]
      return next
    })

  const saveMode = async (v: RouteMode) => {
    if (v === mode || modeBusy) return
    const old = mode
    setMode(v)
    setModeBusy(true)
    setModeNote(null)
    try {
      await api.saveSettings({ createhub_account_route: v })
      setModeNote({ ok: true, text: '已保存' })
    } catch (err) {
      setMode(old)
      setModeNote({ ok: false, text: `没保存上：${errText(err)}` })
    } finally {
      setModeBusy(false)
    }
  }

  const check = async (a: Account) => {
    setBusyFor(a.id, 'check')
    setNoteFor(a.id, { ok: true, text: '正在服务器上打开浏览器检查，大约要半分钟到一分钟…' })
    try {
      const r = await waitOps(await accountsApi.check(a.id), 180_000)
      await load()
      setNoteFor(a.id, r.status === 'failed' ? { ok: false, text: r.result || '检查没做成' } : null)
    } catch (err) {
      setNoteFor(a.id, { ok: false, text: errText(err) })
    } finally {
      setBusyFor(a.id, null)
    }
  }

  const makeDefault = async (a: Account) => {
    setBusyFor(a.id, 'default')
    setNoteFor(a.id, null)
    try {
      await accountsApi.update(a.id, { is_default: true })
      await load()
    } catch (err) {
      setNoteFor(a.id, { ok: false, text: errText(err) })
    } finally {
      setBusyFor(a.id, null)
    }
  }

  const remove = async (a: Account) => {
    const ok = window.confirm(
      `删掉「${a.platform_label} · ${a.name}」？\n\n只删这里的记录。服务器上的登录文件会留着，以后再建一个标识同样是「${a.key}」的号，还是登录好的。`,
    )
    if (!ok) return
    setBusyFor(a.id, 'delete')
    setNoteFor(a.id, null)
    try {
      await accountsApi.remove(a.id)
      if (editing?.account?.id === a.id) setEditing(null)
      await load()
    } catch (err) {
      setNoteFor(a.id, { ok: false, text: `没删掉：${errText(err)}` })
    } finally {
      setBusyFor(a.id, null)
    }
  }

  if (!data) {
    return (
      <div className="mx-auto w-full max-w-3xl px-5 py-4 text-xs">
        {loadErr ? (
          <div className="space-y-2">
            <p className="text-accent">账号列表没拿到：{loadErr}</p>
            <button onClick={() => void load()} className={btn}>
              重试
            </button>
          </div>
        ) : (
          <p className="text-ink-soft">加载中…</p>
        )}
      </div>
    )
  }

  const kindLabel = (id: string) => data.kinds.find((k) => k.id === id)?.label ?? id

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 px-5 py-4 text-xs">
      <div className="space-y-1 leading-relaxed">
        <p>
          每个平台可以登录好几个号。视频在稿件台点「通过」时可以选发哪个号；自动发布按下面的方式挑。
        </p>
        <p className="text-ink-soft">一条视频在一个平台上只发一个号。</p>
        {loadErr && <p className="text-accent">刷新失败：{loadErr}</p>}
      </div>

      {/* 自动发布怎么挑号 */}
      <section className="space-y-2 rounded-md border border-line bg-surface px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <p className="font-semibold">自动发布时怎么挑号</p>
          {modeBusy && <span className="text-ink-soft">保存中…</span>}
          {!modeBusy && modeNote && <span className={modeNote.ok ? 'text-ok' : 'text-accent'}>{modeNote.text}</span>}
        </div>
        <div className="inline-flex overflow-hidden rounded-md border border-line">
          {(
            [
              ['default', '用默认号'],
              ['ai', '让 AI 按账号定位挑'],
            ] as [RouteMode, string][]
          ).map(([v, label]) => (
            <button
              key={v}
              disabled={modeBusy}
              onClick={() => void saveMode(v)}
              className={`px-3 py-1 text-xs disabled:opacity-60 ${
                mode === v ? 'bg-accent font-medium text-white' : 'bg-surface hover:bg-surface-alt'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <ul className="space-y-0.5 leading-relaxed text-ink-soft">
          <li>
            <span className="text-ink">用默认号：</span>
            先按「收哪些内容」筛掉不收这类视频的号，剩下几个就发带 ⭐ 的默认号。
          </li>
          <li>
            <span className="text-ink">让 AI 按账号定位挑：</span>
            同样先筛；还剩好几个号时，AI 读每个号写的定位，挑最对得上的那个。只剩一个就直接用它。
          </li>
        </ul>
      </section>

      {/* 每个平台 */}
      {data.platforms.map((p) => {
        const list = data.accounts.filter((a) => a.platform === p.id)
        const adding = editing?.platform === p.id && editing.account === null
        return (
          <section key={p.id} className="space-y-2">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold">{p.label}</h3>
              <span className="text-ink-soft">{list.length} 个号</span>
              {!list.some((a) => a.is_default) && list.length > 0 && (
                <span className="text-amber-600">还没有默认号</span>
              )}
              <button
                disabled={adding}
                onClick={() => setEditing({ platform: p.id, account: null })}
                className={`${btn} ml-auto`}
              >
                ＋ 新增账号
              </button>
            </div>

            {list.length === 0 && !adding && (
              <p className="rounded-md border border-dashed border-line px-3 py-2 text-ink-soft">
                这个平台还没有号。自动发布会用服务器上的 main 登录文件。
              </p>
            )}

            {list.map((a) =>
              editing?.account?.id === a.id ? (
                <AccountForm
                  key={a.id}
                  platform={p.id}
                  platformLabel={p.label}
                  account={a}
                  kinds={data.kinds}
                  usedKeys={list.map((x) => x.key)}
                  onCancel={() => setEditing(null)}
                  onSaved={async () => {
                    setEditing(null)
                    await load()
                  }}
                />
              ) : (
                <AccountCard
                  key={a.id}
                  account={a}
                  kindLabel={kindLabel}
                  busy={busy[a.id] ?? null}
                  note={notes[a.id] ?? null}
                  onLogin={() => {
                    setNoteFor(a.id, null)
                    setLoginFor(a)
                  }}
                  onCheck={() => void check(a)}
                  onEdit={() => setEditing({ platform: p.id, account: a })}
                  onDefault={() => void makeDefault(a)}
                  onDelete={() => void remove(a)}
                />
              ),
            )}

            {adding && (
              <AccountForm
                platform={p.id}
                platformLabel={p.label}
                account={null}
                kinds={data.kinds}
                usedKeys={list.map((x) => x.key)}
                onCancel={() => setEditing(null)}
                onSaved={async () => {
                  setEditing(null)
                  await load()
                }}
              />
            )}
          </section>
        )
      })}

      <RouteTry platforms={data.platforms} kinds={data.kinds} mode={mode} />

      {loginFor && (
        <LoginModal
          account={loginFor}
          onClose={() => setLoginFor(null)}
          onDone={async () => {
            setLoginFor(null)
            await load()
          }}
        />
      )}
    </div>
  )
}

// ------------------------------------------------------------ 账号卡片 --

function LoginBadge({ a }: { a: Account }) {
  const when = a.checked_at ? ago(a.checked_at) : ''
  const title = [a.checked_at ? `检查于 ${fullTime(a.checked_at)}` : '', a.detail].filter(Boolean).join('\n')
  if (a.logged_in === true)
    return (
      <span title={title || undefined} className="rounded-full bg-ok/10 px-2 py-0.5 text-ok">
        已登录{when && <span className="opacity-70"> · {when}</span>}
      </span>
    )
  if (a.logged_in === false)
    return (
      <span title={title || undefined} className="rounded-full bg-red-500/10 px-2 py-0.5 text-red-600">
        掉线{when && <span className="opacity-70"> · {when}</span>}
      </span>
    )
  return (
    <span title={title || '还没检查过登录'} className="rounded-full bg-surface-alt px-2 py-0.5 text-ink-soft">
      没检查过
    </span>
  )
}

function AccountCard({
  account: a,
  kindLabel,
  busy,
  note,
  onLogin,
  onCheck,
  onEdit,
  onDefault,
  onDelete,
}: {
  account: Account
  kindLabel: (id: string) => string
  busy: string | null
  note: Note | null
  onLogin: () => void
  onCheck: () => void
  onEdit: () => void
  onDefault: () => void
  onDelete: () => void
}) {
  const dis = !!busy
  return (
    <div className="space-y-1.5 rounded-md border border-line bg-surface px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-semibold text-ink">{a.name}</span>
        <span className="font-mono text-[11px] text-ink-soft">{a.key}</span>
        {a.is_default && (
          <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-amber-700" title="自动发布在几个号都合适时用它">
            ⭐ 默认
          </span>
        )}
        <LoginBadge a={a} />
        {!a.auto && (
          <span
            className="rounded-full bg-surface-alt px-2 py-0.5 text-ink-soft"
            title="自动发布不会挑它，只能在稿件台手动选"
          >
            不参与自动发布
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1">
        {a.kinds.length === 0 ? (
          <span className="rounded-md bg-surface-alt px-1.5 py-0.5 text-ink-soft">什么内容都收</span>
        ) : (
          a.kinds.map((k) => (
            <span key={k} className="rounded-md bg-surface-alt px-1.5 py-0.5 text-ink">
              {kindLabel(k)}
            </span>
          ))
        )}
        {a.tags.map(([k, v], i) => (
          <span key={`${k}-${i}`} className="rounded-md border border-line px-1.5 py-0.5 text-ink-soft">
            {v ? `${k}=${v}` : k}
          </span>
        ))}
      </div>

      {a.note && <p className="line-clamp-2 leading-relaxed text-ink-soft" title={a.note}>{a.note}</p>}

      <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
        <button disabled={dis} onClick={onLogin} className={primary}>
          扫码登录
        </button>
        <button disabled={dis} onClick={onCheck} className={btn}>
          {busy === 'check' ? '检查中…' : '检查登录'}
        </button>
        <button disabled={dis} onClick={onEdit} className={btn}>
          编辑
        </button>
        {!a.is_default && (
          <button disabled={dis} onClick={onDefault} className={btn}>
            {busy === 'default' ? '设置中…' : '设为默认'}
          </button>
        )}
        <button disabled={dis} onClick={onDelete} className={`${btn} ml-auto text-ink-soft hover:text-red-600`}>
          {busy === 'delete' ? '删除中…' : '删除'}
        </button>
      </div>

      {note && <p className={`whitespace-pre-wrap ${note.ok ? 'text-ink-soft' : 'text-accent'}`}>{note.text}</p>}
    </div>
  )
}

// ------------------------------------------------------------ 新增 / 编辑 --

function AccountForm({
  platform,
  platformLabel,
  account,
  kinds,
  usedKeys,
  onCancel,
  onSaved,
}: {
  platform: string
  platformLabel: string
  account: Account | null
  kinds: { id: string; label: string }[]
  usedKeys: string[]
  onCancel: () => void
  onSaved: () => Promise<void>
}) {
  const creating = account === null
  const [name, setName] = useState(account?.name ?? '')
  const [key, setKey] = useState('')
  const [note, setNote] = useState(account?.note ?? '')
  const [picked, setPicked] = useState<string[]>(account?.kinds ?? [])
  const [tags, setTags] = useState<[string, string][]>(account?.tags ?? [])
  const [tagInput, setTagInput] = useState('')
  const [auto, setAuto] = useState(account?.auto ?? true)
  const [isDefault, setIsDefault] = useState(account?.is_default ?? false)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const keyTrim = key.trim()
  const keyErr = !creating
    ? null
    : keyTrim && !ACCOUNT_KEY_RE.test(keyTrim)
      ? '只能用小写字母、数字、- 和 _，最多 32 个字'
      : keyTrim && usedKeys.includes(keyTrim)
        ? '这个平台已经有这个标识了'
        : null

  const parseTag = (raw: string): [string, string] | null => {
    const s = raw.trim()
    if (!s) return null
    const m = s.match(/^([^=＝]+)[=＝](.*)$/)
    const k = (m ? m[1] : s).trim()
    const v = (m ? m[2] : '').trim()
    return k ? [k, v] : null
  }

  const addTag = () => {
    const t = parseTag(tagInput)
    if (!t) return
    setTags((prev) => [...prev.filter(([k]) => k !== t[0]), t])
    setTagInput('')
  }

  const onTagKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
      e.preventDefault()
      addTag()
    } else if (e.key === 'Backspace' && !tagInput && tags.length) {
      setTags((prev) => prev.slice(0, -1))
    }
  }

  const save = async () => {
    if (keyErr) return
    // 输入框里还没按回车的属性也算上。
    const pending = parseTag(tagInput)
    const allTags = pending ? [...tags.filter(([k]) => k !== pending[0]), pending] : tags
    setSaving(true)
    setErr(null)
    try {
      const body: AccountInput = {
        name: name.trim(),
        note: note.trim(),
        kinds: picked,
        tags: allTags,
        auto,
      }
      if (creating) {
        await accountsApi.create({
          ...body,
          platform,
          key: keyTrim || undefined,
          is_default: isDefault || undefined,
        })
      } else {
        if (isDefault !== account.is_default) body.is_default = isDefault
        await accountsApi.update(account.id, body)
      }
      setTagInput('')
      await onSaved()
    } catch (e) {
      setErr(errText(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-3 rounded-md border border-accent/50 bg-surface px-3 py-3">
      <p className="font-semibold">
        {creating ? `新增${platformLabel}账号` : `编辑「${account.name}」`}
        {!creating && <span className="ml-1.5 font-mono text-[11px] font-normal text-ink-soft">{account.key}</span>}
      </p>

      <label className="block space-y-1">
        <span className="text-ink-soft">名字</span>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="自己认得出就行，比如：教程号"
          maxLength={80}
          className={ctrl}
        />
      </label>

      {creating && (
        <label className="block space-y-1">
          <span className="text-ink-soft">账号标识</span>
          <input
            value={key}
            onChange={(e) => setKey(e.target.value.toLowerCase())}
            placeholder="留空自动起名，例如 a1"
            maxLength={32}
            className={`${ctrl} font-mono`}
          />
          {keyErr ? (
            <span className="block text-accent">{keyErr}</span>
          ) : (
            <span className="block text-[11px] text-ink-soft">
              服务器上的登录文件按它命名，建好后不能改。小写字母、数字、- 和 _。
            </span>
          )}
        </label>
      )}

      <label className="block space-y-1">
        <span className="text-ink-soft">定位 / 内容方向</span>
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          rows={3}
          maxLength={4000}
          placeholder="AI 挑号时读这段，比如：面向刚接触 AI 的上班族，讲 WorkBuddy 教程，口语"
          className={`${ctrl} resize-y leading-relaxed`}
        />
      </label>

      <div className="space-y-1">
        <span className="text-ink-soft">收哪些内容</span>
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          {kinds.map((k) => (
            <label key={k.id} className="inline-flex items-center gap-1">
              <input
                type="checkbox"
                checked={picked.includes(k.id)}
                onChange={(e) =>
                  setPicked((prev) => (e.target.checked ? [...prev, k.id] : prev.filter((x) => x !== k.id)))
                }
              />
              {k.label}
            </label>
          ))}
        </div>
        <span className="block text-[11px] text-ink-soft">
          {picked.length ? '自动发布只把勾上的这几类发给它。' : '一个都不勾 = 什么内容都收。'}
        </span>
      </div>

      <div className="space-y-1">
        <span className="text-ink-soft">自定义属性</span>
        <div className="flex flex-wrap items-center gap-1 rounded-md border border-line bg-surface px-1.5 py-1 focus-within:border-accent">
          {tags.map(([k, v], i) => (
            <span key={`${k}-${i}`} className="inline-flex items-center gap-1 rounded-md bg-surface-alt px-1.5 py-0.5">
              {v ? `${k}=${v}` : k}
              <button
                type="button"
                onClick={() => setTags((prev) => prev.filter((_, j) => j !== i))}
                className="text-ink-soft hover:text-accent"
                aria-label={`去掉 ${k}`}
              >
                ×
              </button>
            </span>
          ))}
          <input
            value={tagInput}
            onChange={(e) => setTagInput(e.target.value)}
            onKeyDown={onTagKey}
            placeholder={tags.length ? '' : '打「键=值」再按回车，比如 受众=新手'}
            className="min-w-32 flex-1 bg-transparent px-1 py-0.5 text-xs outline-none"
          />
        </div>
        <span className="block text-[11px] text-ink-soft">AI 挑号时也会读这些。</span>
      </div>

      <div className="flex items-center gap-3">
        <Toggle on={auto} onChange={setAuto} />
        <div>
          <p>参与自动发布</p>
          <p className="text-[11px] text-ink-soft">关掉后自动发布不会挑它，只能在稿件台手动选。</p>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <Toggle on={isDefault} onChange={setIsDefault} />
        <div>
          <p>设为默认</p>
          <p className="text-[11px] text-ink-soft">
            {!creating && account.is_default && !isDefault
              ? '关掉后这个平台就没有默认号了。'
              : '一个平台只有一个默认号，设了它，原来的默认号就不是了。'}
          </p>
        </div>
      </div>

      {err && <p className="whitespace-pre-wrap text-accent">{err}</p>}

      <div className="flex gap-2">
        <button disabled={saving || !!keyErr} onClick={() => void save()} className={primary}>
          {saving ? '保存中…' : creating ? '新增' : '保存'}
        </button>
        <button disabled={saving} onClick={onCancel} className={btn}>
          取消
        </button>
      </div>
    </div>
  )
}

// ------------------------------------------------------------ 扫码登录 --

const ACTIVE = new Set(['starting', 'waiting'])
const POLL_MS = 2500

function LoginModal({
  account,
  onClose,
  onDone,
}: {
  account: Account
  onClose: () => void
  onDone: () => Promise<void> | void
}) {
  const [st, setSt] = useState<LoginState | null>(null)
  /** 这次登录的状态到了没有（之前那次留下的 done/failed 不算）。 */
  const [fresh, setFresh] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [cancelling, setCancelling] = useState(false)
  const activeRef = useRef(false)
  const onDoneRef = useRef(onDone)
  onDoneRef.current = onDone

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    let closeTimer: number | undefined
    let seenFresh = false
    setSt(null)
    setFresh(false)
    setErr(null)
    setCancelling(false)
    activeRef.current = true

    const run = async () => {
      // 先记下上一次登录留下的状态，免得把旧的「已完成」当成这次的。
      let before: string | null = null
      try {
        const s0 = await accountsApi.loginState(account.id)
        before = s0.started_at ?? s0.updated_at ?? null
      } catch {
        /* 拿不到就算了 */
      }
      if (!alive) return

      try {
        const req = await accountsApi.startLogin(account.id)
        // 助手没领活 / 没起来浏览器时，这条请求会报失败；这时候状态文件不会动。
        waitOps(req, 90_000)
          .then((r) => {
            if (alive && r.status === 'failed' && !seenFresh) {
              activeRef.current = false
              setErr(r.result || '服务器上的助手没能打开登录页')
            }
          })
          .catch((e) => {
            if (alive && !seenFresh) {
              activeRef.current = false
              setErr(errText(e))
            }
          })
      } catch (e) {
        if (alive) {
          activeRef.current = false
          setErr(`没能开始：${errText(e)}`)
        }
        return
      }

      const poll = async () => {
        if (!alive) return
        try {
          const s = await accountsApi.loginState(account.id)
          if (!alive) return
          const stamp = s.started_at ?? s.updated_at ?? null
          if (!seenFresh && (ACTIVE.has(s.state) || (stamp !== null && stamp !== before))) {
            seenFresh = true
            setFresh(true)
            setErr(null)
          }
          setSt(s)
          if (seenFresh && !ACTIVE.has(s.state) && s.state !== 'idle') {
            activeRef.current = false
            if (s.state === 'done') closeTimer = window.setTimeout(() => void onDoneRef.current(), 2000)
            return // 到头了，不再轮询
          }
        } catch {
          /* 下一轮再看 */
        }
        timer = window.setTimeout(() => void poll(), POLL_MS)
      }
      void poll()
    }
    void run()

    return () => {
      alive = false
      window.clearTimeout(timer)
      window.clearTimeout(closeTimer)
    }
  }, [account.id, attempt])

  const cancel = async () => {
    setCancelling(true)
    try {
      // 状态会变成「已取消」，轮询那边接着看；助手那边取消失败才在这里报。
      const r = await waitOps(await accountsApi.cancelLogin(account.id), 60_000)
      if (r.status === 'failed') {
        setErr(`没取消成：${r.result || '服务器上的助手报错了'}`)
        setCancelling(false)
      }
    } catch (e) {
      setErr(`取消没发出去：${errText(e)}`)
      setCancelling(false)
    }
  }

  const close = () => {
    // 还在等扫码就顺手取消，别让服务器上的浏览器一直开着。
    if (activeRef.current) void accountsApi.cancelLogin(account.id).catch(() => undefined)
    onClose()
  }

  const state = fresh ? st?.state ?? 'starting' : 'starting'
  const ended = !!err || (fresh && (state === 'failed' || state === 'cancelled'))
  const plat = account.platform_label

  let headline: string
  let tone = 'text-ink'
  if (err) {
    headline = err
    tone = 'text-accent'
  } else if (state === 'done') {
    headline = `登录好了${st?.message ? `：${st.message}` : ''}。马上关掉这个窗口…`
    tone = 'text-ok'
  } else if (state === 'failed') {
    headline = `没登录上${st?.message ? `：${st.message}` : ''}`
    tone = 'text-accent'
  } else if (state === 'cancelled') {
    headline = `已取消${st?.message ? `：${st.message}` : ''}`
    tone = 'text-ink-soft'
  } else if (state === 'waiting') {
    headline = `用${plat} App 扫这个码`
  } else {
    headline = '正在打开登录页…'
  }

  const showImage = fresh && !!st?.image
  const imgUrl = showImage ? accountsApi.loginImageUrl(account.id, st?.image_mtime) : ''

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && close()}
    >
      <div className="flex max-h-[94vh] w-full max-w-md flex-col gap-3 overflow-y-auto rounded-xl border border-line bg-surface p-4 text-xs shadow-xl">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-semibold">
              扫码登录 · {plat} · {account.name}
              <span className="ml-1.5 font-mono text-[11px] font-normal text-ink-soft">{account.key}</span>
            </h3>
            <p className={`mt-1 whitespace-pre-wrap leading-relaxed ${tone}`}>{headline}</p>
            {!err && state === 'waiting' && st?.message && <p className="mt-0.5 text-ink-soft">{st.message}</p>}
          </div>
          <button onClick={close} className="text-base leading-none text-ink-soft hover:text-ink" aria-label="关闭">
            ×
          </button>
        </div>

        <div className="mx-auto w-full max-w-[400px]">
          {showImage ? (
            <a href={imgUrl} target="_blank" rel="noreferrer" title="点开看大图">
              <img
                src={imgUrl}
                alt={`${plat}登录页截图`}
                className="aspect-[4/5] w-full rounded-md border border-line bg-white object-contain"
              />
            </a>
          ) : (
            <div className="flex aspect-[4/5] w-full items-center justify-center rounded-md border border-dashed border-line bg-surface-alt text-ink-soft">
              {ended ? '没有截图' : '等服务器上的浏览器打开登录页，一般要十几秒…'}
            </div>
          )}
        </div>

        <p className="leading-relaxed text-[11px] text-ink-soft">
          这是服务器上那个浏览器的截图，几秒刷新一次。二维码大约 3 分钟就过期，过期了点「重试」。
          {plat}有时扫完还要在手机上点一下「确认登录」。
        </p>

        <div className="flex gap-2">
          {ended && (
            <button onClick={() => setAttempt((n) => n + 1)} className={primary}>
              重试
            </button>
          )}
          {!ended && state !== 'done' && (
            <button disabled={cancelling} onClick={() => void cancel()} className={btn}>
              {cancelling ? '取消中…' : '取消登录'}
            </button>
          )}
          <button onClick={close} className={`${btn} ml-auto`}>
            关闭
          </button>
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------ 试一下挑号 --

function RouteTry({
  platforms,
  kinds,
  mode,
}: {
  platforms: { id: string; label: string }[]
  kinds: { id: string; label: string }[]
  mode: RouteMode
}) {
  const [title, setTitle] = useState('')
  const [kind, setKind] = useState('')
  const [plats, setPlats] = useState<string[]>(platforms.map((p) => p.id))
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState<RouteResult | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const run = async () => {
    if (!title.trim() || !plats.length) return
    setBusy(true)
    setErr(null)
    setRes(null)
    try {
      setRes(await accountsApi.route({ title: title.trim(), kind, platforms: plats, mode }))
    } catch (e) {
      setErr(errText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-2 rounded-md border border-line bg-surface-alt/50 px-3 py-2.5">
      <div>
        <p className="font-semibold">试一下：给一个标题，看会挑哪个号</p>
        <p className="text-ink-soft">
          按上面选的方式（现在是「{mode === 'ai' ? '让 AI 按账号定位挑' : '用默认号'}」）算一遍，不会真的发。
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) void run()
          }}
          placeholder="视频标题，比如：WorkBuddy 三分钟做一份周报"
          className={`${ctrl} flex-1 basis-60`}
        />
        <select value={kind} onChange={(e) => setKind(e.target.value)} className={`${ctrl} w-auto`}>
          <option value="">内容类型：不指定</option>
          {kinds.map((k) => (
            <option key={k.id} value={k.id}>
              {k.label}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {platforms.map((p) => (
          <label key={p.id} className="inline-flex items-center gap-1">
            <input
              type="checkbox"
              checked={plats.includes(p.id)}
              onChange={(e) => setPlats((prev) => (e.target.checked ? [...prev, p.id] : prev.filter((x) => x !== p.id)))}
            />
            {p.label}
          </label>
        ))}
        <button disabled={busy || !title.trim() || !plats.length} onClick={() => void run()} className={`${btn} ml-auto`}>
          {busy ? (mode === 'ai' ? 'AI 在挑…' : '算一下…') : '试一下'}
        </button>
      </div>
      {err && <p className="text-accent">{err}</p>}
      {res && (
        <ul className="space-y-1">
          {platforms
            .filter((p) => res.accounts[p.id])
            .map((p) => {
              const r = res.accounts[p.id]
              return (
                <li key={p.id} className="flex flex-wrap items-baseline gap-x-2">
                  <span className="w-14 shrink-0 text-ink-soft">{p.label}</span>
                  <span className="font-medium">{r.name}</span>
                  <span className="font-mono text-[11px] text-ink-soft">{r.key}</span>
                  <span className="text-ink-soft">— {r.reason}</span>
                </li>
              )
            })}
        </ul>
      )}
    </section>
  )
}
