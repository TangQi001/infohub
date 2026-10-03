import { useEffect, useMemo, useState } from 'react'
import { api, type CreateTask, type CreateTaskStatus, type TutorialLibrary } from '../lib/api'

export type CreateHubMode = 'material' | 'daily' | 'tutorial'

interface Props {
  mode: CreateHubMode
  tasks: CreateTask[]
  loading: boolean
  error: string | null
  onChanged: () => void
  onOpenEntry: (entryId: number) => void
}

const STATUS_LABEL: Record<CreateTaskStatus, string> = {
  pending: '排队中',
  running: '生成中',
  ready: '已完成',
  failed: '失败',
}

const STATUS_CLASS: Record<CreateTaskStatus, string> = {
  pending: 'text-ink-soft',
  running: 'text-accent',
  ready: 'text-ok',
  failed: 'text-accent',
}

/** 任务是怎么进队列的。老任务没有这个字段，按种类显示。 */
function originLabel(task: CreateTask): string {
  switch (task.origin) {
    case 'star':
      return '★ 收藏'
    case 'auto':
      return task.kind === 'tutorial' ? '📘 每日教程' : '🤖 自动挑选'
    case 'manual':
      return '✋ 手动排'
    case 'report':
      return '📰 日报'
    default:
      return task.kind === 'material' ? '🎬 素材' : task.kind === 'tutorial' ? '📘 教程' : '📰 日报'
  }
}

function timeLabel(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const month = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${month}-${day} ${hh}:${mm}`
}

/** Local yyyy-mm-dd, deliberately not toISOString() (UTC shift before 08:00). */
function localDate(offsetDays = 0): string {
  const now = new Date()
  now.setDate(now.getDate() - offsetDays)
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

export default function CreateHub({ mode, tasks, loading, error, onChanged, onOpenEntry }: Props) {
  const [actionBusy, setActionBusy] = useState<number | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const retry = async (id: number) => {
    setActionBusy(id)
    setActionError(null)
    try {
      await api.retryCreate(id)
      onChanged()
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setActionBusy(null)
    }
  }

  const cancel = async (id: number) => {
    setActionBusy(id)
    setActionError(null)
    try {
      await api.cancelCreate(id)
      onChanged()
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setActionBusy(null)
    }
  }

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-y-auto">
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-5 py-3">
        <h2 className="text-sm font-semibold">
          {mode === 'material' ? '🎬 素材视频' : mode === 'tutorial' ? '📘 教程视频' : '📰 每日日报 · 视频生成'}
        </h2>
        <p className="mt-0.5 text-xs text-ink-soft">
          {mode === 'material'
            ? '每天日报生成后会自动挑几条选题排进来（🤖），阅读器里点 ★ 收藏的也会进来；也可以在下面从收藏里手动补一条。开关在「设置中心 → 日报与出片」。'
            : mode === 'tutorial'
              ? '现成的带图 WorkBuddy 教程（实战蓝皮书、社区案例），一个小节做成一条教程片。每天到日报的钟点后按顺序自动排几条（📘），也可以在下面先手动排一条。开关和条数在「设置中心 → 日报与出片」。'
              : '每天日报生成完成后自动排进队列；也可以在下面为指定日期手动排一部。开关在「设置中心 → 日报与出片」。'}
        </p>
      </header>

      <div className="px-5 py-3">
        {mode === 'daily' ? (
          <EnqueueDaily onChanged={onChanged} />
        ) : mode === 'tutorial' ? (
          <EnqueueTutorial onChanged={onChanged} />
        ) : (
          <EnqueueMaterial onChanged={onChanged} />
        )}
      </div>

      {actionError && <p className="px-5 pb-2 text-xs text-accent">{actionError}</p>}

      <div className="space-y-2 px-5 pb-8">
        {error && <p className="text-sm text-accent">{error}</p>}
        {loading && tasks.length === 0 && <p className="py-8 text-center text-sm text-ink-soft">加载中…</p>}
        {!loading && tasks.length === 0 && (
          <p className="py-10 text-center text-sm text-ink-soft">
            队列还是空的
            <br />
            <span className="text-xs">
              {mode === 'material'
                ? '去阅读器点 ★ 收藏一篇试试'
                : mode === 'tutorial'
                  ? '在「设置中心 → 日报与出片」里打开每天自动出教程片，或用上面的按钮先排一条'
                  : '等今天的日报生成完，或用上面的按钮手动排一部'}
            </span>
          </p>
        )}
        {tasks.map((task) => (
          <article key={task.id} className="rounded-lg border border-line bg-surface p-3.5">
            <div className="mb-1 flex items-center gap-2 text-[11px] text-ink-soft">
              <span>{originLabel(task)}</span>
              <span>·</span>
              <span>{timeLabel(task.requested_at)}</span>
              <span className={`ml-auto font-medium ${STATUS_CLASS[task.status]}`}>
                {STATUS_LABEL[task.status]}
              </span>
            </div>
            <h3 className="text-sm font-semibold leading-snug">{task.title}</h3>
            <p className="mt-1 text-[11px] text-ink-soft">
              {task.source && <span>{task.source} · </span>}
              <span className="font-mono">{task.slug}</span>
              {task.duration_seconds != null && <span> · {task.duration_seconds}s</span>}
            </p>
            {task.status === 'ready' && (
              <div className="mt-2 flex items-center gap-3 text-xs">
                <a
                  href={api.createVideoUrl(task.id)}
                  target="_blank"
                  rel="noreferrer"
                  className="rounded-md bg-accent px-2.5 py-1.5 font-medium text-white hover:opacity-90"
                >
                  ▶ 观看成片
                </a>
                {task.url && (
                  <a href={task.url} target="_blank" rel="noreferrer" className="text-ink-soft hover:text-ink">
                    原文链接 ↗
                  </a>
                )}
              </div>
            )}
            {task.status === 'failed' && (
              <div className="mt-2 space-y-2">
                <p className="text-xs leading-relaxed text-ink-soft">{task.error}</p>
                <button
                  disabled={actionBusy === task.id}
                  onClick={() => void retry(task.id)}
                  className="rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40"
                >
                  {actionBusy === task.id ? '重试中…' : '重试'}
                </button>
              </div>
            )}
            {task.status === 'pending' && (
              <button
                disabled={actionBusy === task.id}
                onClick={() => void cancel(task.id)}
                className="mt-2 rounded-md px-2 py-1 text-xs text-ink-soft hover:bg-surface-alt hover:text-ink disabled:opacity-40"
              >
                移除
              </button>
            )}
            {task.status === 'running' && (
              <p className="mt-2 text-xs text-ink-soft">
                视频由服务器上的 agent 流水线逐段生成，通常需要 30~90 分钟，完成后这里会出现播放按钮。
              </p>
            )}
            {task.entry_id != null && (
              <button
                onClick={() => onOpenEntry(task.entry_id as number)}
                className="mt-1 block text-[11px] text-ink-soft hover:text-ink"
              >
                查看来源条目 →
              </button>
            )}
          </article>
        ))}
      </div>
    </section>
  )
}

/** 教程库：一共几条、还剩几条没排，也可以不等明天先手动排一条（不占每天的额度）。 */
function EnqueueTutorial({ onChanged }: { onChanged: () => void }) {
  const [lib, setLib] = useState<TutorialLibrary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const load = () =>
    api
      .tutorials()
      .then((l) => {
        setLib(l)
        setError(null)
        const next = l.items.find((i) => !i.task)
        setPicked((p) => (p && l.items.some((i) => i.key === p && !i.task) ? p : next?.key ?? ''))
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))

  useEffect(() => {
    void load()
  }, [])

  const unused = useMemo(() => (lib?.items ?? []).filter((i) => !i.task), [lib])

  const submit = async () => {
    if (!picked) return
    setBusy(true)
    setMsg(null)
    try {
      const res = await api.enqueueCreate({ tutorial_key: picked })
      setMsg({ ok: true, text: res.created ? '已加入视频队列' : '这一条已经在队列里了' })
      onChanged()
      void load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface-alt/40 p-3 text-xs">
      {error ? (
        <p className="text-accent">{error}</p>
      ) : !lib ? (
        <p className="text-ink-soft">加载教程库…</p>
      ) : lib.count === 0 ? (
        <p className="text-ink-soft">教程库还是空的：出片调度下一轮（2 分钟内）会写一份索引。</p>
      ) : (
        <>
          <p className="font-medium text-ink-soft">
            教程库共 {lib.count} 条，还剩 {lib.remaining} 条没排{lib.remaining > 0 ? '，按下拉框里的顺序每天自动排' : ''}
          </p>
          {unused.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={picked}
                onChange={(e) => setPicked(e.target.value)}
                className="min-w-0 flex-1 rounded-md border border-line bg-surface px-2 py-1.5"
              >
                {unused.map((i) => (
                  <option key={i.key} value={i.key}>
                    {i.title}（{i.images} 张图）
                  </option>
                ))}
              </select>
              <button
                disabled={busy || !picked}
                onClick={() => void submit()}
                className="rounded-md bg-accent px-2.5 py-1.5 font-medium text-white disabled:opacity-40"
              >
                {busy ? '排队中…' : '现在先排这一条'}
              </button>
            </div>
          )}
        </>
      )}
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}
    </div>
  )
}

/** Manual daily enqueue: quick buttons for yesterday/today plus a date picker. */
function EnqueueDaily({ onChanged }: { onChanged: () => void }) {
  const [day, setDay] = useState(localDate(0))
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const submit = async (d: string) => {
    setBusy(true)
    setMsg(null)
    try {
      await api.enqueueCreate({ report_date: d })
      setMsg({ ok: true, text: `已把 ${d} 的日报排进视频队列` })
      onChanged()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface-alt/40 p-3 text-xs">
      <p className="font-medium text-ink-soft">手动排一部日报视频</p>
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="date"
          value={day}
          onChange={(e) => setDay(e.target.value)}
          className="rounded-md border border-line bg-surface px-2 py-1.5"
        />
        <button
          disabled={busy || !day}
          onClick={() => void submit(day)}
          className="rounded-md bg-accent px-2.5 py-1.5 font-medium text-white disabled:opacity-40"
        >
          {busy ? '排队中…' : '加入队列'}
        </button>
        <button
          disabled={busy}
          onClick={() => {
            setDay(localDate(1))
            void submit(localDate(1))
          }}
          className="rounded-md border border-line px-2.5 py-1.5 hover:bg-surface-alt disabled:opacity-40"
        >
          用昨天的日报
        </button>
      </div>
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}
    </div>
  )
}

/** Manual material enqueue from the user's starred entries. */
function EnqueueMaterial({ onChanged }: { onChanged: () => void }) {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<{ id: number; title: string }[]>([])
  const [loading, setLoading] = useState(false)
  const [picked, setPicked] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const openPanel = async () => {
    setOpen(true)
    setLoading(true)
    try {
      const entries = await api.entries({ starredOnly: true, limit: 100 })
      setRows(entries.map((e) => ({ id: e.id, title: e.title || e.title_translated || '(无标题)' })))
    } catch {
      setRows([])
    } finally {
      setLoading(false)
    }
  }

  const submit = async () => {
    if (picked == null) return
    setBusy(true)
    setMsg(null)
    try {
      await api.enqueueCreate({ entry_id: picked })
      setMsg({ ok: true, text: '已加入视频队列' })
      onChanged()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface-alt/40 p-3 text-xs">
      {!open ? (
        <button onClick={() => void openPanel()} className="font-medium text-ink-soft hover:text-ink">
          ＋ 从收藏里手动挑一篇入队
        </button>
      ) : (
        <>
          <p className="font-medium text-ink-soft">从收藏里手动挑一篇入队</p>
          {loading ? (
            <p className="text-ink-soft">加载收藏…</p>
          ) : rows.length === 0 ? (
            <p className="text-ink-soft">还没有收藏 —— 回 InfoHub 点 ★ 收藏一篇。</p>
          ) : (
            <select
              value={picked ?? ''}
              onChange={(e) => setPicked(e.target.value ? Number(e.target.value) : null)}
              className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
            >
              <option value="">选择一篇收藏…</option>
              {rows.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.title}
                </option>
              ))}
            </select>
          )}
          <div className="flex gap-2">
            <button
              disabled={busy || picked == null}
              onClick={() => void submit()}
              className="rounded-md bg-accent px-2.5 py-1.5 font-medium text-white disabled:opacity-40"
            >
              {busy ? '排队中…' : '加入队列'}
            </button>
            <button onClick={() => setOpen(false)} className="rounded-md px-2.5 py-1.5 hover:bg-surface-alt">
              收起
            </button>
          </div>
        </>
      )}
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}
    </div>
  )
}
