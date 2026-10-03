import { useEffect, useMemo, useState } from 'react'
import { api, type CreateTask, type CreateTaskKind, type CreateTaskStatus, type TutorialLibrary } from '../lib/api'
import type { WorkbenchPage } from './Workbench'

/**
 * CreateHub 的「视频」页。原来素材视频、每日日报、教程视频是侧栏上三个入口，
 * 2026-10-03 起并成一页、顶上横向切换：所有视频共用一个队列，分开放只会让人找不到。
 * 每个标签页上面是这一类的「手动排一条」，下面是这一类的任务。
 * 哪条线自动出、出不出，看产线流程图上的开关。
 */
export type VideoTab = 'all' | CreateTaskKind

const TABS: { id: VideoTab; label: string; hint: string }[] = [
  { id: 'all', label: '全部', hint: '所有视频任务，按时间排。' },
  {
    id: 'material',
    label: '🎬 素材视频',
    hint: '一篇文章、一个帖子做成一条片子。来源：日报里自动挑的（🤖）、阅读器里点 ★ 收藏的、看帖子时点「🎬 做成视频」（快捷键 v）的，或者在下面搜一篇。',
  },
  {
    id: 'daily',
    label: '📰 日报视频',
    hint: '每天日报生成完自动排一部「今天发生了什么」；也可以在下面给指定日期补一部。',
  },
  {
    id: 'tutorial',
    label: '📘 教程视频',
    hint: '教程素材库（WorkBuddy 实战蓝皮书、社区案例、每天搜来的网络教程）里带截图的小节，一节一条，每天按顺序自动排几条。',
  },
  { id: 'upload', label: '📥 上传素材包', hint: '自己上传的文字和截图做成视频，一律走 beatreel 引擎。' },
  {
    id: 'file',
    label: '📁 文件做的',
    hint: '在「文件」里挑一个文件或文件夹（教程稿、资料、旧素材……）点「做成视频」，走 beatreel 引擎。',
  },
]

const KIND_SHORT: Record<CreateTaskKind, string> = {
  material: '素材',
  daily: '日报',
  tutorial: '教程',
  upload: '上传',
  file: '文件',
}

interface Props {
  tab: VideoTab
  onTab: (tab: VideoTab) => void
  /** 全部任务；按标签页在这里筛。 */
  tasks: CreateTask[]
  onOpenPage: (page: WorkbenchPage) => void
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
  if (task.origin?.startsWith('pipe:')) return '🧪 管线'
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
      return task.kind === 'material'
        ? '🎬 素材'
        : task.kind === 'tutorial'
          ? '📘 教程'
          : task.kind === 'upload'
            ? '📥 上传'
            : task.kind === 'file'
              ? '📁 文件'
              : '📰 日报'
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

export default function CreateHub({ tab, onTab, tasks: allTasks, onOpenPage, loading, error, onChanged, onOpenEntry }: Props) {
  const tasks = tab === 'all' ? allTasks : allTasks.filter((t) => t.kind === tab)
  const meta = TABS.find((t) => t.id === tab) ?? TABS[0]
  const count = (id: VideoTab) =>
    (id === 'all' ? allTasks : allTasks.filter((t) => t.kind === id)).filter(
      (t) => t.status === 'pending' || t.status === 'running',
    ).length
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
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-5 pt-3">
        <h2 className="text-sm font-semibold">🎬 视频</h2>
        <p className="mt-0.5 text-xs text-ink-soft">{meta.hint}</p>
        <nav className="mt-2.5 flex gap-1 overflow-x-auto">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => onTab(t.id)}
              className={`-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-3 pb-2 text-sm transition-colors ${
                t.id === tab ? 'border-accent font-medium text-ink' : 'border-transparent text-ink-soft hover:text-ink'
              }`}
            >
              {t.label}
              {count(t.id) > 0 && (
                <span className="rounded-full bg-accent/12 px-1.5 text-[11px] text-accent">{count(t.id)}</span>
              )}
            </button>
          ))}
        </nav>
      </header>

      <div className="px-5 py-3">
        {tab === 'daily' ? (
          <EnqueueDaily onChanged={onChanged} />
        ) : tab === 'tutorial' ? (
          <EnqueueTutorial onChanged={onChanged} />
        ) : tab === 'material' ? (
          <EnqueueMaterial onChanged={onChanged} />
        ) : tab === 'upload' ? (
          <GoTo
            text="素材包在「上传素材」页传：文字和截图一起传上去，写一句要求，就能做成视频。"
            button="去上传素材"
            onClick={() => onOpenPage('uploads')}
          />
        ) : tab === 'file' ? (
          <GoTo
            text="在「文件」页里找到教程稿、资料、旧素材，选一个文件或文件夹点「做成视频」。"
            button="去文件"
            onClick={() => onOpenPage('files')}
          />
        ) : (
          <p className="text-xs leading-relaxed text-ink-soft">
            哪条线自动出片、出片总开关开没开，在「产线流程图」上看和改。看帖子时想到一条，直接点文章右上角的「🎬 做成视频」。
          </p>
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
              {tab === 'material'
                ? '看帖子时点右上角「🎬 做成视频」，或者在上面搜一篇'
                : tab === 'tutorial'
                  ? '在产线流程图上打开教程视频这条线，或用上面的按钮先排一条'
                  : tab === 'daily'
                    ? '等今天的日报生成完，或用上面的按钮手动排一部'
                    : '用上面的入口排一条'}
            </span>
          </p>
        )}
        {tasks.map((task) => (
          <article key={task.id} className="rounded-lg border border-line bg-surface p-3.5">
            <div className="mb-1 flex items-center gap-2 text-[11px] text-ink-soft">
              {tab === 'all' && <span className="rounded bg-surface-alt px-1.5">{KIND_SHORT[task.kind] ?? task.kind}</span>}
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

function GoTo({ text, button, onClick }: { text: string; button: string; onClick: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface-alt/40 p-3 text-xs">
      <p className="min-w-0 flex-1 leading-relaxed text-ink-soft">{text}</p>
      <button onClick={onClick} className="rounded-md bg-accent px-2.5 py-1.5 font-medium text-white hover:opacity-90">
        {button} →
      </button>
    </div>
  )
}

/**
 * 手动排一篇素材：在全部内容里搜（标题、正文），没输入时列最近的收藏。
 * 原来只能从收藏里挑——想做哪篇先得去收藏一下，绕。
 */
function EnqueueMaterial({ onChanged }: { onChanged: () => void }) {
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<{ id: number; title: string; feed: string }[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState<number | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  useEffect(() => {
    const q = query.trim()
    setLoading(true)
    const timer = window.setTimeout(
      () => {
        api
          .entries(q ? { search: q, limit: 30 } : { starredOnly: true, limit: 30 })
          .then((entries) =>
            setRows(
              entries.map((e) => ({
                id: e.id,
                title: e.title_translated || e.title || '(无标题)',
                feed: e.feed_title,
              })),
            ),
          )
          .catch(() => setRows([]))
          .finally(() => setLoading(false))
      },
      q ? 300 : 0,
    )
    return () => window.clearTimeout(timer)
  }, [query])

  const submit = async (id: number) => {
    setBusy(id)
    setMsg(null)
    try {
      const r = await api.enqueueCreate({ entry_id: id })
      setMsg({ ok: true, text: r.created ? '已加入视频队列' : '这一篇已经在队列里（或做过了）' })
      onChanged()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface-alt/40 p-3 text-xs">
      <input
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="搜一篇做成视频：标题或正文里的词。不输入就列最近的收藏"
        className="w-full rounded-md border border-line bg-surface px-2 py-1.5 outline-none focus:border-accent"
      />
      {loading ? (
        <p className="text-ink-soft">搜索中…</p>
      ) : rows.length === 0 ? (
        <p className="text-ink-soft">{query.trim() ? '没搜到' : '还没有收藏'}</p>
      ) : (
        <ul className="max-h-60 space-y-0.5 overflow-y-auto">
          {rows.map((r) => (
            <li key={r.id} className="flex items-center gap-2 rounded px-1 py-1 hover:bg-surface">
              <span className="min-w-0 flex-1 truncate" title={r.title}>
                {r.title}
              </span>
              <span className="max-w-[8rem] shrink-0 truncate text-ink-soft">{r.feed}</span>
              <button
                disabled={busy !== null}
                onClick={() => void submit(r.id)}
                className="shrink-0 rounded-md border border-line px-2 py-0.5 hover:bg-surface-alt disabled:opacity-40"
              >
                {busy === r.id ? '…' : '做成视频'}
              </button>
            </li>
          ))}
        </ul>
      )}
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}
    </div>
  )
}
