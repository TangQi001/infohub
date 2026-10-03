import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { api, type CreateTaskStatus, type FileListing, type FileRoot } from '../lib/api'
import { pipelinesApi, type Pipeline, type PipelineInput, type PipelineItem } from '../lib/pipelinesApi'
import { Toggle } from './Settings'

/**
 * 视频管线（2026-10-03）：指向自己的一个素材文件夹，每天按顺序把里面的东西做成视频。
 *
 * 文件夹里每个子文件夹、每个 md/txt 文件就是一条视频，按名字排。排片在 worker 里每五分钟看一次：
 * 到日报的钟点之后，把这条管线今天的片子补够「每天几条」。新建的管线一律关着——
 * 开了就每天花钱，所以要人看过进度、自己打开。
 */

const TASK_STATUS: Record<CreateTaskStatus, string> = {
  pending: '排队中',
  running: '生成中',
  ready: '已完成',
  failed: '失败',
}

// 和管线的规则一致：单个文件只认文字。
const ITEM_EXTS = ['.md', '.markdown', '.txt']

const btn = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-2.5 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'
const field = 'w-full rounded-md border border-line bg-surface px-2 py-1 text-sm outline-none focus:border-accent'

type Msg = { ok: boolean; text: string } | null

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function MsgLine({ msg }: { msg: Msg }) {
  if (!msg) return null
  return <p className={`mt-2 whitespace-pre-wrap text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>
}

function where(p: { root_label?: string; root: string; path: string }): string {
  return `${p.root_label ?? p.root} / ${p.path || '（根目录）'}`
}

function isItem(i: { type: 'dir' | 'file'; name: string }): boolean {
  if (i.name.startsWith('.')) return false
  if (i.type === 'dir') return true
  const n = i.name.toLowerCase()
  return ITEM_EXTS.some((ext) => n.endsWith(ext))
}

export default function PipelinesPage({ onQueued }: { onQueued: () => void }) {
  const [list, setList] = useState<Pipeline[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<Msg>(null)
  const [busy, setBusy] = useState<number | null>(null)
  // 正在编辑的：id 为 null 是新建。
  const [editing, setEditing] = useState<{ id: number | null; initial: PipelineInput } | null>(null)
  const [roots, setRoots] = useState<FileRoot[]>([])

  const load = useCallback(() => {
    pipelinesApi
      .list()
      .then((l) => {
        setList(l)
        setError(null)
      })
      .catch((err) => setError(errText(err)))
  }, [])

  useEffect(() => {
    load()
    api.fileRoots().then(setRoots).catch(() => setRoots([]))
  }, [load])

  const replace = (p: Pipeline) => setList((l) => (l ? l.map((x) => (x.id === p.id ? p : x)) : l))

  const toggle = async (p: Pipeline, on: boolean) => {
    if (
      on &&
      !window.confirm(
        `打开「${p.name}」后，只要出片总开关开着，每天到日报的钟点就会从「${where(p)}」里按顺序排 ${p.per_day} 条视频进队列，每条都要花钱。\n\n确定打开？`,
      )
    )
      return
    setBusy(p.id)
    setMsg(null)
    try {
      replace(await pipelinesApi.update(p.id, { enabled: on }))
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setBusy(null)
    }
  }

  const runOne = async (p: Pipeline) => {
    setBusy(p.id)
    setMsg(null)
    try {
      const r = await pipelinesApi.run(p.id)
      setMsg({
        ok: true,
        text: r.created
          ? `已排进视频队列：「${r.task.title}」（算在「${p.name}」今天的额度里）`
          : `「${r.task.title}」已经在队列里了`,
      })
      onQueued()
      load()
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setBusy(null)
    }
  }

  const remove = async (p: Pipeline) => {
    if (!window.confirm(`删除管线「${p.name}」？\n\n只删管线本身；它已经排进队列、做好了的视频都还在。`)) return
    setBusy(p.id)
    setMsg(null)
    try {
      await pipelinesApi.remove(p.id)
      setList((l) => (l ? l.filter((x) => x.id !== p.id) : l))
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setBusy(null)
    }
  }

  const saved = (p: Pipeline, created: boolean) => {
    setEditing(null)
    setMsg({
      ok: true,
      text: created
        ? `已建好「${p.name}」。新管线默认关着，看过下面的进度和接下来几条没问题，再把开关打开。`
        : `已保存「${p.name}」`,
    })
    load()
  }

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-y-auto">
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-5 py-3">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">🧪 视频管线</h2>
          <div className="ml-auto flex items-center gap-2">
            <button className={btn} onClick={load}>
              刷新
            </button>
            <button
              className={btnPrimary}
              disabled={editing?.id === null}
              onClick={() => setEditing({ id: null, initial: { name: '', root: roots.find((r) => r.mounted)?.id ?? 'uploads', path: '', per_day: 1, brief: '' } })}
            >
              ＋ 新建管线
            </button>
          </div>
        </div>
        <p className="mt-0.5 text-xs text-ink-soft">
          指向你的一个素材文件夹，每天按顺序把里面的东西做成视频：一个子文件夹或一篇 md / txt 就是一条，做过的不会再做。
        </p>
      </header>

      <div className="space-y-3 px-5 py-4">
        {error && <p className="text-xs text-accent">{error}</p>}
        <MsgLine msg={msg} />

        {editing && editing.id === null && (
          <Editor roots={roots} initial={editing.initial} onCancel={() => setEditing(null)} onSaved={(p) => saved(p, true)} />
        )}

        {list && list.length === 0 && !editing && (
          <p className="rounded-lg border border-dashed border-line p-6 text-center text-xs text-ink-soft">
            还没有管线。点右上角「＋ 新建管线」，用一句话说想做什么样的视频线，AI 帮你挑文件夹、写要求。
          </p>
        )}

        {(list ?? []).map((p) =>
          editing && editing.id === p.id ? (
            <Editor
              key={p.id}
              id={p.id}
              roots={roots}
              initial={editing.initial}
              onCancel={() => setEditing(null)}
              onSaved={(np) => saved(np, false)}
            />
          ) : (
            <Card
              key={p.id}
              p={p}
              busy={busy === p.id}
              onToggle={(on) => void toggle(p, on)}
              onRun={() => void runOne(p)}
              onEdit={() =>
                setEditing({ id: p.id, initial: { name: p.name, root: p.root, path: p.path, per_day: p.per_day, brief: p.brief } })
              }
              onRemove={() => void remove(p)}
            />
          ),
        )}
      </div>
    </section>
  )
}

function Card({
  p, busy, onToggle, onRun, onEdit, onRemove,
}: {
  p: Pipeline
  busy: boolean
  onToggle: (on: boolean) => void
  onRun: () => void
  onEdit: () => void
  onRemove: () => void
}) {
  const [open, setOpen] = useState(false)
  const { total, done, today, next } = p.progress
  const left = total - done
  return (
    <article className="rounded-lg border border-line bg-surface p-3 text-xs">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="truncate text-sm font-semibold">{p.name}</h3>
            <span className={`rounded-full px-2 py-0.5 ${p.enabled ? 'bg-accent/10 text-accent' : 'bg-surface-alt text-ink-soft'}`}>
              {p.enabled ? '开着' : '关着'}
            </span>
          </div>
          <p className="mt-0.5 truncate text-ink-soft" title={where(p)}>
            📁 {where(p)} · 每天 {p.per_day} 条
          </p>
        </div>
        <Toggle on={p.enabled} onChange={(v) => !busy && onToggle(v)} />
      </div>

      {p.problem && <p className="mt-2 text-accent">⚠ {p.problem}</p>}

      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
        <span>
          做过 <b>{done}</b> / {total} 条{total > 0 && left === 0 ? '（全做完了，往文件夹里放新的会接着做）' : ''}
        </span>
        <span>今天排了 {today} / {p.per_day} 条</span>
      </div>
      {next.length > 0 && (
        <p className="mt-1 truncate text-ink-soft" title={next.join('、')}>
          接下来：{next.join('、')}
          {left > next.length ? ` 等 ${left} 条` : ''}
        </p>
      )}
      {p.brief && (
        <p className="mt-1 line-clamp-2 text-ink-soft" title={p.brief}>
          要求：{p.brief}
        </p>
      )}

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        <button className={btn} disabled={busy || left === 0 || !!p.problem} onClick={onRun} title="不等钟点，马上把下一条排进队列（占今天的额度）">
          现在做一条
        </button>
        <button className={btn} disabled={busy} onClick={onEdit}>
          编辑
        </button>
        <button className={btn} disabled={busy} onClick={onRemove}>
          删除
        </button>
        <button className={`${btn} ml-auto`} onClick={() => setOpen((o) => !o)}>
          {open ? '收起清单' : `看全部 ${total} 条`}
        </button>
      </div>
      {/* key 带上进度：点了「现在做一条」后清单跟着重读，不然展开着的清单还显示旧状态。 */}
      {open && <ItemList key={`${p.id}-${done}-${today}`} id={p.id} />}
    </article>
  )
}

function ItemList({ id }: { id: number }) {
  const [items, setItems] = useState<PipelineItem[] | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    pipelinesApi
      .items(id)
      .then((r) => {
        setItems(r.items)
        setProblem(r.problem)
      })
      .catch((err) => setError(errText(err)))
  }, [id])

  if (error) return <p className="mt-2 text-accent">{error}</p>
  if (!items) return <p className="mt-2 text-ink-soft">读取中…</p>
  if (problem) return <p className="mt-2 text-accent">⚠ {problem}</p>
  if (items.length === 0) return <p className="mt-2 text-ink-soft">文件夹里没有能做的东西（要子文件夹或 md / txt 文件）。</p>
  return (
    <ol className="mt-2 max-h-80 overflow-y-auto rounded-md border border-line">
      {items.map((i, n) => (
        <li key={i.path} className="flex items-center gap-2 border-b border-line px-2.5 py-1.5 last:border-b-0">
          <span className="w-6 shrink-0 text-right text-ink-soft">{n + 1}</span>
          <span className="shrink-0">{i.type === 'dir' ? '📁' : '📄'}</span>
          <span className={`min-w-0 flex-1 truncate ${i.done ? 'text-ink-soft' : ''}`} title={i.path}>
            {i.name}
          </span>
          {i.task ? (
            <span className={`shrink-0 ${i.task.status === 'failed' ? 'text-accent' : i.task.status === 'ready' ? 'text-ok' : ''}`}>
              {TASK_STATUS[i.task.status]}
              {i.task.origin && !i.task.origin.startsWith('pipe:') ? '（手动排的）' : ''}
            </span>
          ) : (
            <span className="shrink-0 text-ink-soft">还没做</span>
          )}
        </li>
      ))}
    </ol>
  )
}

function Editor({
  id, roots, initial, onCancel, onSaved,
}: {
  id?: number
  roots: FileRoot[]
  initial: PipelineInput
  onCancel: () => void
  onSaved: (p: Pipeline) => void
}) {
  const isNew = id === undefined
  const [form, setForm] = useState<PipelineInput>(initial)
  const [desc, setDesc] = useState('')
  const [drafting, setDrafting] = useState(false)
  const [aiNote, setAiNote] = useState<{ reason: string; problem: string | null } | null>(null)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState<Msg>(null)

  const set = <K extends keyof PipelineInput>(k: K, v: PipelineInput[K]) => setForm((f) => ({ ...f, [k]: v }))

  const draft = async () => {
    setDrafting(true)
    setMsg(null)
    setAiNote(null)
    try {
      const d = await pipelinesApi.draft(desc.trim())
      setForm((f) => ({
        name: d.name || f.name,
        root: d.root || f.root,
        path: d.root ? d.path : f.path,
        per_day: d.per_day || f.per_day,
        brief: d.brief || f.brief,
      }))
      setAiNote({ reason: d.reason, problem: d.problem })
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setDrafting(false)
    }
  }

  const save = async () => {
    setSaving(true)
    setMsg(null)
    try {
      const body = { ...form, name: form.name.trim(), brief: form.brief.trim() }
      onSaved(id === undefined ? await pipelinesApi.create(body) : await pipelinesApi.update(id, body))
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setSaving(false)
    }
  }

  return (
    <article className="rounded-lg border border-accent/50 bg-surface p-3 text-xs">
      <h3 className="text-sm font-semibold">{isNew ? '新建管线' : `编辑「${initial.name}」`}</h3>

      {isNew && (
        <div className="mt-2 rounded-md bg-surface-alt p-2.5">
          <label className="block text-ink-soft">用一句话说想做什么样的视频线</label>
          <textarea
            className={`${field} mt-1 h-16 resize-y`}
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
            placeholder="例如：把我上传的那些产品笔记，每天做一条一分钟的讲解，口气轻松点"
          />
          <div className="mt-1.5 flex items-center gap-2">
            <button className={btnPrimary} disabled={drafting || !desc.trim()} onClick={() => void draft()}>
              {drafting ? 'AI 正在挑文件夹…' : '让 AI 配'}
            </button>
            <span className="text-ink-soft">也可以跳过，直接填下面的表。</span>
          </div>
          {aiNote && (
            <div className="mt-2 space-y-1">
              {aiNote.reason && <p>🤖 {aiNote.reason}</p>}
              {aiNote.problem && <p className="text-accent">⚠ {aiNote.problem}</p>}
              <p className="text-ink-soft">AI 填好了下面的表，看一眼、改一改再保存。</p>
            </div>
          )}
        </div>
      )}

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <Labeled label="名字">
          <input className={field} maxLength={60} value={form.name} onChange={(e) => set('name', e.target.value)} />
        </Labeled>
        <Labeled label="每天几条（1–10）">
          <input
            type="number"
            min={1}
            max={10}
            className={field}
            value={form.per_day}
            onChange={(e) => set('per_day', Math.min(10, Math.max(1, Number(e.target.value) || 1)))}
          />
        </Labeled>
        <Labeled label="从哪儿取">
          <select
            className={field}
            value={form.root}
            onChange={(e) => setForm((f) => ({ ...f, root: e.target.value, path: '' }))}
          >
            {!roots.some((r) => r.id === form.root) && <option value={form.root}>{form.root || '（选一个）'}</option>}
            {roots.map((r) => (
              <option key={r.id} value={r.id} disabled={!r.mounted}>
                {r.label}
                {r.mounted ? '' : '（没挂进来）'}
              </option>
            ))}
          </select>
        </Labeled>
        <Labeled label="文件夹（根目录下的路径，留空就是根目录本身）">
          <input className={field} value={form.path} onChange={(e) => set('path', e.target.value)} placeholder="例如 教程稿/第一季" />
        </Labeled>
      </div>

      {form.root && <FolderPicker key={form.root} root={form.root} start={form.path} onPick={(p) => set('path', p)} />}

      <Labeled label="每条视频的要求（受众、口吻、时长、重点……会原样交给出片引擎）" className="mt-3">
        <textarea className={`${field} h-24 resize-y`} maxLength={4000} value={form.brief} onChange={(e) => set('brief', e.target.value)} />
      </Labeled>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button className={btnPrimary} disabled={saving || !form.name.trim() || !form.root} onClick={() => void save()}>
          {saving ? '保存中…' : isNew ? '建好（先关着）' : '保存'}
        </button>
        <button className={btn} onClick={onCancel}>
          取消
        </button>
        {isNew && <span className="text-ink-soft">新管线默认关着，建好后在列表里看过再打开。</span>}
      </div>
      <MsgLine msg={msg} />
    </article>
  )
}

function Labeled({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    <label className={`block ${className ?? ''}`}>
      <span className="mb-1 block text-ink-soft">{label}</span>
      {children}
    </label>
  )
}

/** 一层一层点进子文件夹，点「选这个文件夹」把当前所在的文件夹填进表单。 */
function FolderPicker({ root, start, onPick }: { root: string; start: string; onPick: (path: string) => void }) {
  const [open, setOpen] = useState(false)
  const [cur, setCur] = useState(start)
  const [listing, setListing] = useState<FileListing | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    let alive = true
    api
      .files(root, cur)
      .then((l) => {
        if (!alive) return
        setListing(l)
        setError(null)
      })
      .catch((err) => {
        if (!alive) return
        setListing(null)
        setError(errText(err))
      })
    return () => {
      alive = false
    }
  }, [open, root, cur])

  if (!open) {
    return (
      <button
        className={`${btn} mt-2`}
        onClick={() => {
          setCur(start)
          setOpen(true)
        }}
      >
        📂 点着选文件夹
      </button>
    )
  }

  const crumbs = cur ? cur.split('/') : []
  const dirs = (listing?.items ?? []).filter((i) => i.type === 'dir')
  const count = (listing?.items ?? []).filter(isItem).length

  return (
    <div className="mt-2 rounded-md border border-line">
      <div className="flex flex-wrap items-center gap-1 border-b border-line px-2.5 py-1.5">
        <button className="rounded px-1.5 py-0.5 font-medium hover:bg-surface-alt" onClick={() => setCur('')}>
          {listing?.label ?? root}
        </button>
        {crumbs.map((c, i) => (
          <span key={i} className="flex items-center gap-1">
            <span className="text-ink-soft">/</span>
            <button
              className="max-w-[12rem] truncate rounded px-1.5 py-0.5 hover:bg-surface-alt"
              onClick={() => setCur(crumbs.slice(0, i + 1).join('/'))}
            >
              {c}
            </button>
          </span>
        ))}
        <button className="ml-auto rounded px-1.5 py-0.5 text-ink-soft hover:bg-surface-alt" onClick={() => setOpen(false)}>
          收起
        </button>
      </div>
      {error ? (
        <p className="px-2.5 py-2 text-accent">{error}</p>
      ) : !listing ? (
        <p className="px-2.5 py-2 text-ink-soft">读取中…</p>
      ) : (
        <>
          <ul className="max-h-56 overflow-y-auto">
            {dirs.length === 0 && <li className="px-2.5 py-1.5 text-ink-soft">这里没有子文件夹了</li>}
            {dirs.map((d) => (
              <li key={d.name}>
                <button
                  className="flex w-full items-center gap-2 px-2.5 py-1 text-left hover:bg-surface-alt"
                  onClick={() => setCur(cur ? `${cur}/${d.name}` : d.name)}
                >
                  <span>📁</span>
                  <span className="min-w-0 flex-1 truncate">{d.name}</span>
                  {d.count != null && <span className="text-ink-soft">{d.count} 项</span>}
                </button>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-2 border-t border-line px-2.5 py-1.5">
            <span className="text-ink-soft">
              当前文件夹能做 <b className="text-ink">{count}</b> 条（子文件夹 + md/txt）
            </span>
            <button
              className={`${btnPrimary} ml-auto`}
              onClick={() => {
                onPick(listing.path)
                setOpen(false)
              }}
            >
              选这个文件夹
            </button>
          </div>
        </>
      )}
    </div>
  )
}
