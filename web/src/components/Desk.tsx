import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, waitOps, type DeskItem, type DeskItemFull, type DeskList, type DeskView, type PublishResult } from '../lib/api'
import { useAuth } from './Auth'

/**
 * 审核与成片（M6，2026-10-09）：一条内容从出片、成稿、审核到发布都在这一页。
 * 数据在 InfoHub 数据库里（create_tasks 的审核和发布字段），网页直接改，不再经宿主机改 index.md。
 * 成员也用这一页，只看得到自己的；通过时选的发布账号只会是内容主人自己的号（发布队列按主人选号，2026-10-10）。
 */

const btn = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-2.5 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'
const input = 'w-full rounded-md border border-line bg-surface px-2 py-1.5 text-xs'

const VIEW_HINT: Record<DeskView, string> = {
  making: '排队中、出片中和出片失败的。失败的可以重试；排队中的可以移除。',
  review: '出好的片子等你看：满意就通过（选好发到哪），不满意就退回或重做。',
  approved: '通过了、等着发布的，和发布失败的。发布队列关着时，排进队列的片子会停在这里。',
  published: '已经发出去的。',
  rejected: '退回的。可以重做，或者改成通过。',
  all: '全部稿件，按时间倒序。',
}

const KIND: Record<string, string> = { material: '资讯', daily: '日报', tutorial: '教程', upload: '素材包', file: '资料' }
const PLATFORM: Record<string, string> = { douyin: '抖音', bilibili: 'B站', kuaishou: '快手', xiaohongshu: '小红书' }

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function stateLabel(it: DeskItem): { text: string; tone: 'ok' | 'bad' | 'soft' } {
  if (it.status === 'pending') return { text: '排队中', tone: 'soft' }
  if (it.status === 'running') return { text: '出片中', tone: 'soft' }
  if (it.status === 'failed') return { text: '出片失败', tone: 'bad' }
  if (it.publish_status === 'done') return { text: '已发布', tone: 'ok' }
  if (it.publish_status === 'publishing') return { text: '发布中', tone: 'soft' }
  if (it.publish_status === 'queued') return { text: '已通过 · 排队发布', tone: 'ok' }
  if (it.publish_status === 'partial') return { text: '只发出去一部分', tone: 'bad' }
  if (it.publish_status === 'failed') return { text: '发布失败', tone: 'bad' }
  if (it.review_status === 'approved') return { text: '已通过', tone: 'ok' }
  if (it.review_status === 'rejected') return { text: '已退回', tone: 'bad' }
  if (it.review_status === 'archived') return { text: '历史成片', tone: 'soft' }
  return { text: '待审核', tone: 'soft' }
}

export default function DeskPage({ initialTaskId }: { initialTaskId?: number } = {}) {
  const { me } = useAuth()
  const admin = me.role === 'admin'
  const [view, setView] = useState<DeskView>(initialTaskId ? 'all' : 'review')
  const [list, setList] = useState<DeskList | null>(null)
  const [openId, setOpenId] = useState<number | null>(initialTaskId ?? null)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [feedback, setFeedback] = useState<string | null>(null)
  const detailPane = useRef<HTMLDivElement>(null)
  useEffect(() => { if (detailPane.current) detailPane.current.scrollTop = 0 }, [openId])

  const load = useCallback(
    () =>
      api
        .desk(view)
        .then((l) => {
          setList(l)
          setError(null)
        })
        .catch((err) => setError(errText(err))),
    [view],
  )
  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 30_000)
    return () => window.clearInterval(t)
  }, [load])

  const visible = useMemo(() => (list?.items ?? []).filter((item) =>
    !query.trim() || [item.title, item.source_title, item.owner].filter(Boolean).join(' ').toLowerCase().includes(query.trim().toLowerCase())
  ), [list, query])
  useEffect(() => {
    if (!list) return
    setOpenId((current) => visible.some((item) => item.id === current) || (!query && current === initialTaskId) ? current : visible[0]?.id ?? null)
  }, [visible, list, initialTaskId, query])
  const labels: Record<DeskView, string> = { making: '制作进度', review: '待审核', approved: '已通过', published: '已发布', rejected: '已退回', all: '全部成片' }

  return (
    <section className="flex min-w-0 flex-1 flex-col overflow-y-auto">
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-5 py-3">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">🗂️ 审核与成片</h2>
          <button onClick={() => void load()} className={`${btn} ml-auto`}>
            刷新
          </button>
        </div>
        <p className="mt-0.5 text-xs text-ink-soft">
          先看片和核对文案，再通过或退回；重做要求只影响这一条稿件。{admin ? '' : '你只看得到自己的稿件。'}
        </p>
        <nav className="mt-2 flex flex-wrap gap-1.5 text-xs">
          {(list?.views || []).map((v) => (
            <button
              key={v.id}
              onClick={() => {
                setView(v.id)
                setOpenId(null)
              }}
              className={`rounded-md border px-2.5 py-1 ${view === v.id ? 'border-accent bg-accent/12 text-accent' : 'border-line hover:bg-surface-alt'}`}
            >
              {labels[v.id]} <span className="text-ink-soft">{v.count}</span>
            </button>
          ))}
        </nav>
      </header>
      <div className="px-5 py-3">
        <p className="mb-2 text-[11px] text-ink-soft">{VIEW_HINT[view]}</p>
        {error && <p className="mb-2 text-xs text-accent">{error}</p>}
        {feedback && <p role="status" className="mb-3 rounded-md bg-ok/10 px-3 py-2 text-sm text-ok">{feedback}</p>}
        <label className="mb-4 flex items-center gap-3 text-xs text-ink-soft">
          <span className="shrink-0">查找稿件</span><input value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索标题、素材或作者" className="w-full max-w-md rounded-md border border-line bg-surface px-3 py-2 text-sm" />
        </label>
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(15rem,0.85fr)_minmax(0,1.6fr)]">
          <ul className="min-w-0 space-y-2">
            {visible.map((it) => {
              const st = stateLabel(it)
              return (
                <li
                  key={it.id}
                  className={`cursor-pointer rounded-lg border p-2.5 text-xs ${openId === it.id ? 'border-accent bg-accent/5' : 'border-line bg-surface hover:bg-surface-alt/60'}`}
                >
                  <button type="button" aria-pressed={openId === it.id} onClick={() => setOpenId(it.id)} className="w-full text-left outline-none focus-visible:ring-2 focus-visible:ring-accent">
                  <div className="flex items-center gap-1.5 text-[11px] text-ink-soft">
                    <span>{KIND[it.kind] ?? it.kind}</span>
                    {it.has_video && <span>🎬</span>}
                    {admin && it.owner && <span className="rounded bg-surface-alt px-1">{it.owner}</span>}
                    <span className={`ml-auto ${st.tone === 'bad' ? 'text-accent' : st.tone === 'ok' ? 'text-ok' : ''}`}>{st.text}</span>
                  </div>
                  <p className="mt-0.5 font-medium leading-snug">{it.title}</p>
                  <p className="text-[11px] text-ink-soft">{when(it.finished_at || it.requested_at)}</p>
                  </button>
                </li>
              )
            })}
            {list && visible.length === 0 && <p className="py-6 text-center text-xs text-ink-soft">{query ? '没有找到匹配的稿件' : '暂无这一状态的稿件'}</p>}
          </ul>
          <div ref={detailPane} className="min-w-0 rounded-lg border border-line bg-surface p-5 text-sm lg:sticky lg:top-36 lg:max-h-[calc(100dvh-12rem)] lg:overflow-y-auto">
            {openId === null ? (
              <p className="text-ink-soft">选择稿件后，在这里预览视频、核对文案和审核。</p>
            ) : (
              <DeskDetail key={openId} id={openId} admin={admin} onFeedback={setFeedback} onChanged={() => void load()} />
            )}
          </div>
        </div>
      </div>
    </section>
  )
}

function DeskDetail({ id, admin, onChanged, onFeedback }: { id: number; admin: boolean; onChanged: () => void; onFeedback: (message: string) => void }) {
  const [it, setIt] = useState<DeskItemFull | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [approving, setApproving] = useState(false)
  const [editing, setEditing] = useState(false)
  const [redoNote, setRedoNote] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    const load = () => api.deskItem(id).then((item) => { if (alive) setIt(item) })
      .catch((err) => { if (alive) setMsg({ ok: false, text: errText(err) }) })
    void load()
    const timer = window.setInterval(() => void load(), 30_000)
    return () => { alive = false; window.clearInterval(timer) }
  }, [id])

  const act = async (fn: () => Promise<DeskItemFull | void>, ok: string) => {
    setBusy(true)
    setMsg(null)
    try {
      const next = await fn()
      if (next) setIt(next)
      setMsg({ ok: true, text: ok })
      onFeedback(ok)
      onChanged()
      return true
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
      return false
    } finally {
      setBusy(false)
    }
  }

  if (!it) return <p className="text-ink-soft">{msg ? msg.text : '加载中…'}</p>
  const st = stateLabel(it)
  const published = it.publish_status === 'done' || it.publish_status === 'publishing' || it.publish_status === 'partial'
  const ready = it.status === 'ready'
  const targets = Object.entries(it.publish_targets)

  return (
    <>
      <h3 className="text-sm font-semibold">{it.title}</h3>
      <p className="mt-0.5 text-[11px] text-ink-soft">
        {st.text} · {KIND[it.kind] ?? it.kind}
        {admin && it.owner ? ` · ${it.owner}排的` : ''}
        {it.duration_seconds ? ` · ${it.duration_seconds} 秒` : ''}
        {it.url && (
          <>
            {' · '}
            <a href={it.url} target="_blank" rel="noreferrer" className="hover:text-ink">
              原文 ↗
            </a>
          </>
        )}
      </p>
      {it.source_title && it.source_title !== it.title && <p className="mt-1 text-[11px] text-ink-soft">素材：{it.source_title}</p>}

      {it.has_video && <div className="mt-3 flex items-center justify-between text-xs">
        <span className="font-medium text-ink-soft">成片预览</span>
        <a href={api.createVideoUrl(it.id)} target="_blank" rel="noreferrer" className="text-accent hover:underline">在新窗口观看 ↗</a>
      </div>}
      {it.has_video && <video controls preload="metadata" src={api.createVideoUrl(it.id)} className="mt-3 max-h-[32rem] w-full rounded-md bg-black" />}
      {it.status === 'failed' && it.error && <p className="mt-3 rounded bg-surface-alt p-2 text-accent">{it.error}</p>}
      {it.unsourced.length > 0 && (
        <p className="mt-3 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2">
          发布前核对：第 {it.unsourced.join('、')} 句说了素材里没有的事实。
        </p>
      )}

      {targets.length > 0 && (
        <div className="mt-3 space-y-1">
          <p>
            发布到：{targets.map(([p, a]) => `${PLATFORM[p] ?? p}（${a === 'default' ? '默认号' : a === 'ai' ? 'AI 挑号' : a}）`).join('、')}
            {it.publish_status === 'queued' && <span className="text-ink-soft"> · 排在发布队列里</span>}
          </p>
          {targets.map(([p]) => (
            <div key={p} className="flex flex-wrap items-center gap-2">
              <PublishLine platform={PLATFORM[p] ?? p} r={it.publish_results[p]} />
              {admin && it.review_status === 'approved' && it.publish_results[p]?.status !== 'ok' && it.publish_status !== 'publishing' && (
                <button
                  disabled={busy}
                  className={btn}
                  title="不等发布队列、不看时间窗：现在就发这一条（测试模式开着时按「仅自己可见」发）"
                  onClick={() => {
                    if (!window.confirm(`现在就把这一条发到${PLATFORM[p] ?? p}？发出去就收不回。`)) return
                    void act(async () => {
                      const r = await waitOps(await api.deskPublishNow(it.id, p), 40 * 60_000)
                      if (r.status === 'failed') throw new Error(r.result || '没发出去')
                      return api.deskItem(it.id)
                    }, `${PLATFORM[p] ?? p}：发完了`)
                  }}
                >
                  立即发
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {it.publish_results._note?.error && <p className="mt-2 text-ink-soft">{it.publish_results._note.error}</p>}

      <div className="mt-3 flex flex-wrap gap-2">
        {ready && !published && it.review_status !== 'approved' && (
          <button
            disabled={busy}
            onClick={() => setApproving(true)}
            className={btnPrimary}
          >
            通过审核
          </button>
        )}
        {ready && !published && it.review_status === 'approved' && (
          <button disabled={busy} onClick={() => void act(() => api.deskUnapprove(it.id), '已撤回到待审核')} className={btn}>
            撤回到待审核
          </button>
        )}
        {(it.publish_status === 'failed' || it.publish_status === 'partial') && (
          <button disabled={busy} onClick={() => void act(() => api.deskRepublish(it.id), '没发出去的平台重新排进队列了')} className={btnPrimary}>
            重新发布没发出去的平台
          </button>
        )}
        {ready && !published && it.review_status !== 'rejected' && (
          <button disabled={busy} onClick={() => void act(() => api.deskReject(it.id), '已退回')} className={btn}>
            退回
          </button>
        )}
        {(ready || it.status === 'failed') && !published && redoNote === null && (
          <button disabled={busy} onClick={() => setRedoNote('')} className={btn}>
            重做
          </button>
        )}
        {it.status === 'failed' && (
          <button disabled={busy} onClick={() => void act(() => api.retryCreate(it.id).then(() => api.deskItem(it.id)), '已放回队列')} className={btn}>
            原样重试
          </button>
        )}
        {it.status === 'pending' && (
          <button disabled={busy} onClick={() => void act(() => api.cancelCreate(it.id), '已从队列移除').then((ok) => ok && setIt(null))} className={btn}>
            移出队列
          </button>
        )}
        {ready && !published && !editing && (
          <button disabled={busy} onClick={() => setEditing(true)} className={btn}>
            改标题和话题
          </button>
        )}
      </div>
      {msg && <p className={`mt-2 ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}

      {redoNote !== null && (
        <div className="mt-3 space-y-2 rounded-lg border border-line p-3">
          <p className="font-semibold">重新出这一条</p>
          <textarea
            value={redoNote}
            onChange={(e) => setRedoNote(e.target.value)}
            rows={3}
            placeholder="本次重做要求（可选）：比如「开头更直接」「别提价格」"
            className={input}
          />
          <p className="text-[11px] text-ink-soft">重做是再出一次片，要再花一次钱{admin ? '' : '，占你今天的出片额度'}。</p>
          <div className="flex gap-2">
            <button disabled={busy} onClick={() => void act(() => api.deskRedo(it.id, redoNote), '已重新排队').then((ok) => ok && setRedoNote(null))} className={btnPrimary}>
              重新出片
            </button>
            <button onClick={() => setRedoNote(null)} className={btn}>
              取消
            </button>
          </div>
        </div>
      )}

      {approving && (
        <ApproveDialog
          item={it}
          admin={admin}
          busy={busy}
          onCancel={() => setApproving(false)}
          onConfirm={(targets, publish) => {
            void act(() => api.deskApprove(it.id, { targets, publish }), publish && Object.keys(targets).length ? '已通过，排进发布队列' : '已通过').then(
              (ok) => ok && setApproving(false),
            )
          }}
        />
      )}

      {editing ? (
        <MetaEditor
          item={it}
          busy={busy}
          onCancel={() => setEditing(false)}
          onSave={(patch) => void act(() => api.deskUpdate(it.id, patch), '已保存').then((ok) => ok && setEditing(false))}
        />
      ) : (
        <div className="mt-3 space-y-1 border-t border-line pt-2">
          {it.desc && it.desc !== it.title && <p>简介：{it.desc}</p>}
          {it.tags.length > 0 && <p className="text-ink-soft">话题：{it.tags.map((t) => `#${t}`).join(' ')}</p>}
        </div>
      )}

      {it.script && (
        <div className="mt-3 border-t border-line pt-2">
          <p className="mb-1 font-semibold text-ink-soft">口播文案</p>
          <ol className="list-decimal space-y-0.5 pl-5">
            {it.script.split('\n').filter(Boolean).map((line, i) => (
              <li key={i} className={it.unsourced.includes(i + 1) ? 'text-accent' : ''}>
                {line}
              </li>
            ))}
          </ol>
        </div>
      )}
      {it.brief && <p className="mt-3 whitespace-pre-wrap text-ink-soft">出片要求：{it.brief}</p>}
    </>
  )
}

function MetaEditor({
  item, busy, onCancel, onSave,
}: {
  item: DeskItemFull
  busy: boolean
  onCancel: () => void
  onSave: (patch: { title: string; title_short: string; desc: string; tags: string[] }) => void
}) {
  const [title, setTitle] = useState(item.title)
  const [short, setShort] = useState(item.title_short)
  const [desc, setDesc] = useState(item.desc)
  const [tags, setTags] = useState(item.tags.join(' '))
  return (
    <div className="mt-3 space-y-2 rounded-lg border border-line p-3">
      <input aria-label="发布标题" className={input} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="发布标题" />
      <input aria-label="封面短标题" className={input} value={short} onChange={(e) => setShort(e.target.value)} placeholder="短标题（封面上的字，可选）" />
      <textarea aria-label="发布简介" className={input} rows={3} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="简介" />
      <input aria-label="发布话题" className={input} value={tags} onChange={(e) => setTags(e.target.value)} placeholder="话题，空格隔开（不用写 #）" />
      <p className="text-[11px] text-ink-soft">只改发布时用的文字，不重新出片。</p>
      <div className="flex gap-2">
        <button
          disabled={busy || !title.trim()}
          onClick={() => onSave({ title: title.trim(), title_short: short.trim(), desc: desc.trim(), tags: tags.split(/[\s,，#]+/).filter(Boolean) })}
          className={btnPrimary}
        >
          保存
        </button>
        <button onClick={onCancel} className={btn}>
          取消
        </button>
      </div>
    </div>
  )
}

type PubAccount = Awaited<ReturnType<typeof api.publishAccounts>>['accounts'][number]

/**
 * 管理员点「通过」时弹出来：这条片子发哪几个平台、每个平台发哪个号，要不要现在就排进发布队列。
 * 打开时按稿件上已有的发布目标（管线带来的）勾好；没有就按设置里的上传平台、「默认号 / 内容类型」规则先填一遍。
 */
function ApproveDialog({
  item, admin, busy, onCancel, onConfirm,
}: {
  item: DeskItemFull
  admin: boolean
  busy: boolean
  onCancel: () => void
  onConfirm: (targets: Record<string, string>, publish: boolean) => void
}) {
  const [platforms, setPlatforms] = useState<{ id: string; label: string }[]>([])
  const [accounts, setAccounts] = useState<PubAccount[]>([])
  const [on, setOn] = useState<Set<string>>(new Set())
  const [pick, setPick] = useState<Record<string, string>>({})
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [publish, setPublish] = useState(true)
  const [loading, setLoading] = useState(true)
  const [aiBusy, setAiBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    ;(async () => {
      try {
        // 管理员带上稿件 id：成员的片子只列成员自己的号。成员读不了设置，默认平台按「有号的平台」勾。
        const [acc, fields] = await Promise.all([
          api.publishAccounts(admin ? item.id : undefined),
          admin ? api.settings() : Promise.resolve([]),
        ])
        if (!alive) return
        const videoPlatforms = acc.platforms.filter((p) => p.media !== 'article')
        setPlatforms(videoPlatforms)
        setAccounts(acc.accounts)
        const preset = Object.entries(item.publish_targets)
        if (preset.length) {
          setOn(new Set(preset.map(([p]) => p)))
          setPick(Object.fromEntries(preset))
        } else {
          const byKey = new Map(fields.map((f) => [f.key, f.value]))
          const hasAccount = new Set(acc.accounts.map((a) => a.platform))
          setOn(
            new Set(
              videoPlatforms
                .map((p) => p.id)
                .filter((p) => hasAccount.has(p) && (admin ? byKey.get(`createhub_upload_${p}`) !== false : true)),
            ),
          )
          const r = await api.routeAccounts({ title: item.title, kind: item.kind, platforms: videoPlatforms.map((p) => p.id), mode: 'default', task_id: item.id })
          if (!alive) return
          setPick(Object.fromEntries(Object.entries(r.accounts).map(([p, a]) => [p, a.key])))
        }
      } catch (err) {
        if (alive) setError(errText(err))
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [item.id, item.title, item.kind, item.publish_targets, admin])

  const askAi = async () => {
    setAiBusy(true)
    setError(null)
    try {
      const r = await api.routeAccounts({ title: item.title, summary: item.script.slice(0, 3000), kind: item.kind, platforms: [...on], mode: 'ai', task_id: item.id })
      setPick((prev) => ({ ...prev, ...Object.fromEntries(Object.entries(r.accounts).map(([p, a]) => [p, a.key])) }))
      setReasons(Object.fromEntries(Object.entries(r.accounts).map(([p, a]) => [p, a.reason])))
    } catch (err) {
      setError(errText(err))
    } finally {
      setAiBusy(false)
    }
  }

  const chosen = [...on]
  const targets = Object.fromEntries(chosen.map((p) => [p, pick[p] ?? 'default']))
  return (
    <div className="mt-3 space-y-2.5 rounded-lg border border-accent/40 bg-accent/5 p-3">
      <p className="font-semibold">通过，发到这些地方：</p>
      {admin && item.owner && (
        <p className="text-[11px] text-ink-soft">这是 {item.owner} 排的片子，只能发到 {item.owner} 自己登录的号上，下面列的就是这些号。</p>
      )}
      {loading ? (
        <p className="text-ink-soft">读账号…</p>
      ) : (
        <div className="space-y-1.5">
          {platforms.map((p) => {
            const mine = accounts.filter((a) => a.platform === p.id)
            const checked = on.has(p.id)
            const cur = mine.find((a) => a.key === pick[p.id])
            return (
              <div key={p.id} className="flex flex-wrap items-center gap-2">
                <label className="flex w-20 items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() =>
                      setOn((prev) => {
                        const next = new Set(prev)
                        if (next.has(p.id)) next.delete(p.id)
                        else next.add(p.id)
                        return next
                      })
                    }
                  />
                  {p.label}
                </label>
                <select
                  disabled={!checked}
                  value={pick[p.id] ?? 'default'}
                  onChange={(e) => setPick((prev) => ({ ...prev, [p.id]: e.target.value }))}
                  className="min-w-[10rem] rounded-md border border-line bg-surface px-2 py-1 disabled:opacity-40"
                >
                  {!mine.some((a) => a.key === (pick[p.id] ?? 'default')) && (
                    <option value={pick[p.id] ?? 'default'}>{pick[p.id] === 'ai' ? 'AI 挑号' : pick[p.id] ?? 'default'}</option>
                  )}
                  {mine.map((a) => (
                    <option key={a.id} value={a.key}>
                      {a.name}
                      {a.is_default ? '（默认）' : ''}
                      {a.logged_in === false ? ' · 掉线了' : ''}
                    </option>
                  ))}
                </select>
                {checked && cur?.logged_in === false && <span className="text-accent">这个号掉线了，先去账号页扫码</span>}
                {checked && mine.length === 0 && <span className="text-accent">这个平台还没有号，先去账号页添加、扫码</span>}
                {checked && reasons[p.id] && <span className="text-ink-soft">🤖 {reasons[p.id]}</span>}
              </div>
            )
          })}
        </div>
      )}
      <label className="flex items-center gap-1.5">
        <input type="checkbox" checked={publish} onChange={(e) => setPublish(e.target.checked)} />
        现在就排进发布队列（不勾 = 只标通过，过后再发）
      </label>
      {error && <p className="text-accent">{error}</p>}
      <p className="text-[11px] leading-relaxed text-ink-soft">
        一条视频在一个平台上只发一个号。发布队列开着时按节奏发出去（发出去就收不回）；关着就停在「已通过」里排着。
      </p>
      <div className="flex flex-wrap gap-2">
        <button disabled={busy || loading} onClick={() => onConfirm(targets, publish)} className={btnPrimary}>
          {busy ? '提交中…' : chosen.length ? `通过（${chosen.length} 个平台）` : '只标通过'}
        </button>
        <button disabled={aiBusy || loading || chosen.length === 0} onClick={() => void askAi()} className={btn}>
          {aiBusy ? 'AI 在挑…' : '🤖 AI 推荐账号'}
        </button>
        <button onClick={onCancel} className={btn}>
          取消
        </button>
      </div>
    </div>
  )
}

/** 稿件详情里一个平台的发布结果。 */
function PublishLine({ platform, r }: { platform: string; r: PublishResult | undefined }) {
  if (!r) return <p className="text-ink-soft">· {platform}：还没发</p>
  if (r.status === 'ok') {
    return (
      <p className="text-ok">
        · {platform}：发出了{r.account ? `（${r.account}）` : ''}
        {r.private ? ' · 仅自己可见' : ''}
        {r.at ? ` · ${when(r.at)}` : ''}
        {r.url && (
          <a href={r.url} target="_blank" rel="noreferrer" className="ml-1.5 hover:underline">
            看 ↗
          </a>
        )}
      </p>
    )
  }
  if (r.status === 'failed') {
    return (
      <p className="text-accent">
        · {platform}：没发出去（试了 {r.tries ?? 1} 次{(r.tries ?? 0) >= 3 ? '，不再自动试' : '，过会儿再试'}）：{r.error || r.detail || '没写原因'}
      </p>
    )
  }
  return <p className="text-ink-soft">· {platform}：等着发</p>
}
