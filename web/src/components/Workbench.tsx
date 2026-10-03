import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  api,
  type CreateTaskStatus,
  type EngineInfo,
  type FileItem,
  type FileListing,
  type FileRoot,
  type FactoryBoard,
  type FactoryItem,
  type FactoryItemFull,
  type LibraryUnit,
  type OpsRequest,
  type UploadPack,
  type WorkbenchLibrary,
} from '../lib/api'
import PipelinesPage from './Pipelines'

/**
 * CreateHub 工作台（2026-10-03）：产线的素材、稿件和引擎都在这里看、在这里点。
 *
 * 原来这些散在服务器的几处目录里（同步树里的 内容工厂/、WorkBuddy教程素材/，tuoken 的看板），
 * 改一个稿件状态要去 Windows 上改 index.md 等同步。现在数据都在 InfoHub 的资产目录里，
 * 页面读接口；要在服务器上动手的（改状态、刷新索引、搜网络教程）由宿主机的工作台助手去做，
 * 所以按钮点下去是「已提交」，几秒后刷新才看到结果。
 */

export type WorkbenchPage = 'files' | 'pipelines' | 'uploads' | 'library' | 'factory' | 'engine'

const TASK_STATUS: Record<CreateTaskStatus, string> = {
  pending: '排队中',
  running: '生成中',
  ready: '已完成',
  failed: '失败',
}

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function timeLabel(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function sizeLabel(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function Page({ title, hint, actions, children }: { title: string; hint: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-y-auto">
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-5 py-3">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">{title}</h2>
          <div className="ml-auto flex items-center gap-2">{actions}</div>
        </div>
        <p className="mt-0.5 text-xs text-ink-soft">{hint}</p>
      </header>
      <div className="px-5 py-4">{children}</div>
    </section>
  )
}

const btn = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-2.5 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'

/** 给宿主机助手的请求：提交后轮询到做完，把结果说出来。 */
function useOps(onDone?: () => void) {
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const timer = useRef<number | null>(null)

  useEffect(() => () => {
    if (timer.current) window.clearTimeout(timer.current)
  }, [])

  const follow = useCallback(
    (req: OpsRequest, label: string) => {
      setBusy(label)
      setMsg({ ok: true, text: `${req.label}：已提交，等服务器上的助手接手…` })
      const poll = async (n: number) => {
        try {
          const all = await api.ops()
          const r = all.find((x) => x.id === req.id)
          if (r && (r.status === 'done' || r.status === 'failed')) {
            setBusy(null)
            setMsg({ ok: r.status === 'done', text: `${r.label}：${r.status === 'done' ? '完成' : '失败'}。${(r.result || '').slice(-300)}` })
            onDone?.()
            return
          }
          if (r?.status === 'running') setMsg({ ok: true, text: `${r.label}：服务器正在做…` })
        } catch {
          /* 下一轮再看 */
        }
        if (n > 400) {
          setBusy(null)
          setMsg({ ok: false, text: '等了很久还没做完：看「出片引擎」页最下面的助手记录，或者服务器上的 logs/ops.log' })
          return
        }
        timer.current = window.setTimeout(() => void poll(n + 1), n < 10 ? 1500 : 4000)
      }
      void poll(0)
    },
    [onDone],
  )

  const run = useCallback(
    async (label: string, start: () => Promise<OpsRequest>) => {
      setMsg(null)
      try {
        follow(await start(), label)
      } catch (err) {
        setBusy(null)
        setMsg({ ok: false, text: errText(err) })
      }
    },
    [follow],
  )

  return { busy, msg, run }
}

function Msg({ msg }: { msg: { ok: boolean; text: string } | null }) {
  if (!msg) return null
  return <p className={`mt-2 whitespace-pre-wrap text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>
}

/** 极简 Markdown：标题、图片、列表、引用、段落。只给预览用，不渲染 HTML。 */
function MiniMarkdown({ text, imageUrl }: { text: string; imageUrl: (src: string) => string | null }) {
  const blocks: ReactNode[] = []
  let para: string[] = []
  const flush = () => {
    if (para.length) blocks.push(<p key={blocks.length} className="my-2 leading-relaxed">{para.join(' ')}</p>)
    para = []
  }
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd()
    // 图片可能在行中间、列表项里（「- ![](…)」）；路径里可能有空格（「第一篇 使用手册…」），
    // 所以不能用 [^)\s]+；可选的 "标题" 单独剥掉。
    const imgs = [...line.matchAll(/!\[([^\]]*)\]\(([^)]+?)(?:\s+"[^"]*")?\)/g)]
    if (imgs.length) {
      flush()
      const rest = line.replace(/!\[[^\]]*\]\([^)]*\)/g, '').replace(/^\s*([-*>]|\d+\.)\s*/, '').trim()
      if (rest) blocks.push(<p key={blocks.length} className="my-1 leading-relaxed">{rest}</p>)
      for (const img of imgs) {
        const url = imageUrl(img[2])
        blocks.push(
          url ? (
            <figure key={blocks.length} className="my-3">
              <img src={url} alt={img[1]} loading="lazy" className="max-h-96 rounded-md border border-line" />
              {img[1] && <figcaption className="mt-1 text-[11px] text-ink-soft">{img[1]}</figcaption>}
            </figure>
          ) : (
            <p key={blocks.length} className="text-[11px] text-ink-soft">［图：{img[1] || img[2]}］</p>
          ),
        )
      }
      continue
    }
    const h = line.match(/^(#{1,4})\s+(.*)$/)
    if (h) {
      flush()
      blocks.push(
        <p key={blocks.length} className={`mt-4 mb-1 font-semibold ${h[1].length <= 2 ? 'text-base' : 'text-sm'}`}>
          {h[2]}
        </p>,
      )
      continue
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      flush()
      blocks.push(<p key={blocks.length} className="my-0.5 pl-4 -indent-3">• {line.replace(/^\s*([-*]|\d+\.)\s+/, '')}</p>)
      continue
    }
    if (/^\s*>/.test(line)) {
      flush()
      blocks.push(
        <p key={blocks.length} className="my-1 border-l-2 border-line pl-2 text-ink-soft">
          {line.replace(/^\s*>\s?/, '')}
        </p>,
      )
      continue
    }
    if (!line.trim()) {
      flush()
      continue
    }
    para.push(line.trim())
  }
  flush()
  return <div className="text-sm">{blocks}</div>
}

// ============================================================== 上传素材
function UploadsPage({ onQueued }: { onQueued: () => void }) {
  const [packs, setPacks] = useState<UploadPack[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [title, setTitle] = useState('')
  const [note, setNote] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [drag, setDrag] = useState(false)

  const load = useCallback(
    () =>
      api
        .uploads()
        .then((p) => {
          setPacks(p)
          setError(null)
        })
        .catch((err) => setError(errText(err))),
    [],
  )
  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 20_000)
    return () => window.clearInterval(t)
  }, [load])

  const addFiles = (list: FileList | null) => {
    if (!list) return
    setFiles((prev) => {
      const names = new Set(prev.map((f) => f.name))
      return [...prev, ...Array.from(list).filter((f) => !names.has(f.name))]
    })
  }

  const submit = async (andQueue: boolean) => {
    if (!title.trim() || files.length === 0) return
    setBusy(true)
    setMsg(null)
    try {
      const pack = await api.createUpload({ title: title.trim(), note })
      for (const [i, f] of files.entries()) {
        setProgress(`上传 ${i + 1}/${files.length}：${f.name}`)
        await api.putUploadFile(pack.id, f)
      }
      setProgress('')
      if (andQueue) {
        await api.uploadToVideo(pack.id)
        onQueued()
      }
      setMsg({ ok: true, text: andQueue ? '已上传并排进视频队列（beatreel 引擎出片）' : '已上传，随时可以在下面点「做成视频」' })
      setTitle('')
      setNote('')
      setFiles([])
      void load()
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setBusy(false)
      setProgress('')
    }
  }

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try {
      await fn()
      setMsg({ ok: true, text: ok })
      onQueued()
      void load()
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    }
  }

  return (
    <Page
      title="📥 上传素材"
      hint="把一份图文素材（Markdown / 文本 + 截图，可以是你自己写的教程、产品说明、操作记录）传上来，做成一条视频。素材包一律交给 beatreel 引擎：文字当正文，图片按说明配到讲它的那几句。出完进「稿件台 → 待确认」等你看。"
    >
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDrag(true)
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDrag(false)
          addFiles(e.dataTransfer.files)
        }}
        className={`space-y-2 rounded-lg border p-3 text-xs ${drag ? 'border-accent bg-accent/5' : 'border-line bg-surface-alt/40'}`}
      >
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="标题（视频讲什么，例如：用 WorkBuddy 三步整理周报）"
          className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
        />
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          rows={2}
          placeholder="给出片的要求（可选）：面向谁、重点讲哪几步、不要提什么……"
          className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
        />
        <div className="flex flex-wrap items-center gap-2">
          <label className={btn + ' cursor-pointer'}>
            选择文件…
            <input
              type="file"
              multiple
              accept=".md,.markdown,.txt,.png,.jpg,.jpeg,.webp,.mp4,.mov"
              className="hidden"
              onChange={(e) => {
                addFiles(e.target.files)
                e.target.value = ''
              }}
            />
          </label>
          <span className="text-ink-soft">或把文件拖到这个框里。Markdown 里用相对路径引用的图片，连图片一起选上。</span>
        </div>
        {files.length > 0 && (
          <ul className="space-y-0.5">
            {files.map((f) => (
              <li key={f.name} className="flex items-center gap-2">
                <span className="truncate">{f.name}</span>
                <span className="text-ink-soft">{sizeLabel(f.size)}</span>
                <button onClick={() => setFiles((p) => p.filter((x) => x !== f))} className="ml-auto text-ink-soft hover:text-accent">
                  移除
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap gap-2">
          <button disabled={busy || !title.trim() || !files.length} onClick={() => void submit(true)} className={btnPrimary}>
            {busy ? progress || '上传中…' : '上传并做成视频'}
          </button>
          <button disabled={busy || !title.trim() || !files.length} onClick={() => void submit(false)} className={btn}>
            只上传
          </button>
        </div>
        <Msg msg={msg} />
      </div>

      <h3 className="mt-6 mb-2 text-xs font-semibold text-ink-soft">已上传的素材包</h3>
      {error && <p className="text-xs text-accent">{error}</p>}
      {packs && packs.length === 0 && <p className="py-6 text-center text-xs text-ink-soft">还没有上传过</p>}
      <div className="space-y-2">
        {(packs || []).map((p) => (
          <article key={p.id} className="rounded-lg border border-line bg-surface p-3 text-xs">
            <div className="flex items-center gap-2">
              <h4 className="text-sm font-semibold">{p.title}</h4>
              <span className="text-ink-soft">{timeLabel(p.created_at)}</span>
              {p.task && (
                <span className={`ml-auto font-medium ${p.task.status === 'ready' ? 'text-ok' : p.task.status === 'failed' ? 'text-accent' : 'text-ink-soft'}`}>
                  {TASK_STATUS[p.task.status]}
                </span>
              )}
            </div>
            {p.note && <p className="mt-1 text-ink-soft">{p.note}</p>}
            <div className="mt-2 flex flex-wrap gap-1.5">
              {p.files.map((f) =>
                /\.(png|jpe?g|webp)$/i.test(f.name) ? (
                  <a key={f.name} href={api.uploadFileUrl(p.id, f.name)} target="_blank" rel="noreferrer" title={f.name}>
                    <img src={api.uploadFileUrl(p.id, f.name)} alt={f.name} className="h-14 rounded border border-line object-cover" />
                  </a>
                ) : (
                  <a key={f.name} href={api.uploadFileUrl(p.id, f.name)} target="_blank" rel="noreferrer" className="rounded bg-surface-alt px-1.5 py-1">
                    📄 {f.name} <span className="text-ink-soft">{sizeLabel(f.size)}</span>
                  </a>
                ),
              )}
            </div>
            {p.task?.status === 'failed' && p.task.error && <p className="mt-2 text-accent">{p.task.error}</p>}
            <div className="mt-2 flex gap-2">
              {(!p.task || p.task.status === 'failed') && (
                <button onClick={() => void act(() => api.uploadToVideo(p.id), '已排进视频队列')} className={btnPrimary}>
                  {p.task ? '重新做成视频' : '做成视频'}
                </button>
              )}
              {p.task?.status === 'ready' && (
                <a href={api.createVideoUrl(p.task.id)} target="_blank" rel="noreferrer" className={btnPrimary}>
                  ▶ 观看成片
                </a>
              )}
              {(!p.task || p.task.status === 'failed' || p.task.status === 'ready') && (
                <button
                  onClick={() => {
                    if (window.confirm(`删除素材包「${p.title}」和里面的 ${p.files.length} 个文件？删了找不回来。`))
                      void act(() => api.deleteUpload(p.id), '已删除')
                  }}
                  className="ml-auto rounded-md px-2 py-1 text-ink-soft hover:bg-surface-alt hover:text-accent"
                >
                  删除
                </button>
              )}
            </div>
          </article>
        ))}
      </div>
    </Page>
  )
}

// ============================================================== 素材库
function LibraryPage({ onQueued }: { onQueued: () => void }) {
  const [lib, setLib] = useState<WorkbenchLibrary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<'all' | 'todo' | 'done'>('todo')
  const [open, setOpen] = useState<string | null>(null)
  const [unit, setUnit] = useState<LibraryUnit | null>(null)
  const [unitErr, setUnitErr] = useState<string | null>(null)
  const [qmsg, setQmsg] = useState<{ ok: boolean; text: string } | null>(null)

  const load = useCallback(
    () =>
      api
        .library()
        .then((l) => {
          setLib(l)
          setError(null)
        })
        .catch((err) => setError(errText(err))),
    [],
  )
  const ops = useOps(() => void load())
  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    setUnit(null)
    setUnitErr(null)
    if (!open) return
    api.libraryUnit(open).then(setUnit).catch((err) => setUnitErr(errText(err)))
  }, [open])

  const items = useMemo(
    () => (lib?.items || []).filter((i) => (filter === 'all' ? true : filter === 'todo' ? !i.task : !!i.task)),
    [lib, filter],
  )

  const enqueue = async (key: string) => {
    setQmsg(null)
    try {
      const r = await api.enqueueCreate({ tutorial_key: key })
      setQmsg({ ok: true, text: r.created ? '已排进视频队列（按「出片引擎」页选的引擎出片）' : '这一条已经在队列里了' })
      onQueued()
      void load()
    } catch (err) {
      setQmsg({ ok: false, text: errText(err) })
    }
  }

  const lmap: Record<string, string> = { bluebook: '蓝皮书', cases: '社区案例', web: '网络教程' }

  return (
    <Page
      title="📚 素材库"
      hint={
        <>
          做教程片用的现成图文素材：WorkBuddy 实战蓝皮书、社区案例，加上每天从网上收来的教程。按小节切成一条条，
          带截图的才收。数据在服务器 ~/Project/Store/infohub/library/，不再放在同步树里。
          {lib?.updated_at && <> 索引更新于 {timeLabel(lib.updated_at)}。</>}
        </>
      }
      actions={
        <>
          <button
            disabled={!!ops.busy}
            onClick={() => void ops.run('refresh', () => api.runOps('library_refresh'))}
            className={btn}
            title="重新扫描素材目录，生成索引和逐条预览"
          >
            {ops.busy === 'refresh' ? '刷新中…' : '刷新素材库'}
          </button>
          <button
            disabled={!!ops.busy}
            onClick={() => void ops.run('web', () => api.runOps('web_tutorials'))}
            className={btn}
            title="现在就去 CSDN、Bing 等搜一轮 WorkBuddy 教程（平时每天 07:00 自动搜，定时器停着时用这个）"
          >
            {ops.busy === 'web' ? '搜索中（几分钟）…' : '🔎 搜一次网络教程'}
          </button>
        </>
      }
    >
      <Msg msg={ops.msg} />
      {error && <p className="text-xs text-accent">{error}</p>}
      {lib && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
          <span className="text-ink-soft">
            共 {lib.count} 条，{lib.remaining} 条没做过 · 网络教程收了 {lib.web.collected} 篇、跳过 {lib.web.skipped} 篇
          </span>
          <div className="ml-auto flex overflow-hidden rounded-md border border-line">
            {(['todo', 'done', 'all'] as const).map((f) => (
              <button key={f} onClick={() => setFilter(f)} className={`px-2 py-1 ${filter === f ? 'bg-accent/12 text-accent' : 'hover:bg-surface-alt'}`}>
                {f === 'todo' ? '没做过' : f === 'done' ? '做过的' : '全部'}
              </button>
            ))}
          </div>
        </div>
      )}
      <Msg msg={qmsg} />
      <div className="flex gap-4">
        <ul className="w-1/2 min-w-[18rem] space-y-1.5">
          {items.map((i) => (
            <li
              key={i.key}
              onClick={() => setOpen(i.key)}
              className={`cursor-pointer rounded-lg border p-2.5 text-xs ${open === i.key ? 'border-accent bg-accent/5' : 'border-line bg-surface hover:bg-surface-alt/60'}`}
            >
              <div className="flex items-center gap-2 text-[11px] text-ink-soft">
                <span>{lmap[i.lib] || i.lib}</span>
                <span>·</span>
                <span>{i.images} 图 · {i.chars} 字</span>
                {i.task && <span className="ml-auto">{TASK_STATUS[i.task.status]}</span>}
              </div>
              <p className="mt-0.5 font-medium leading-snug">{i.title}</p>
            </li>
          ))}
          {lib && items.length === 0 && <p className="py-6 text-center text-xs text-ink-soft">这一栏是空的</p>}
        </ul>
        <div className="sticky top-24 max-h-[calc(100vh-8rem)] min-w-0 flex-1 overflow-y-auto rounded-lg border border-line bg-surface p-4">
          {!open ? (
            <p className="text-xs text-ink-soft">点左边一条看正文和截图。</p>
          ) : unitErr ? (
            <p className="text-xs text-accent">{unitErr}</p>
          ) : !unit ? (
            <p className="text-xs text-ink-soft">加载中…</p>
          ) : (
            <>
              <div className="mb-2 flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <h3 className="text-sm font-semibold">{unit.title}</h3>
                  <p className="text-[11px] text-ink-soft">
                    {unit.source}
                    {unit.url && (
                      <>
                        {' · '}
                        <a href={unit.url} target="_blank" rel="noreferrer" className="hover:text-ink">
                          原文 ↗
                        </a>
                      </>
                    )}
                  </p>
                </div>
                {!lib?.items.find((x) => x.key === unit.key)?.task && (
                  <button onClick={() => void enqueue(unit.key)} className={btnPrimary}>
                    做成视频
                  </button>
                )}
              </div>
              <MiniMarkdown
                text={unit.markdown}
                imageUrl={(src) => (src.startsWith('library://') ? api.libraryFileUrl(src.slice('library://'.length)) : null)}
              />
            </>
          )}
        </div>
      </div>
      {lib && lib.web.recent.length > 0 && (
        <details className="mt-6 text-xs">
          <summary className="cursor-pointer font-semibold text-ink-soft">网络教程收录记录（最近 {lib.web.recent.length} 篇）</summary>
          <ul className="mt-2 space-y-1">
            {lib.web.recent.map((w) => (
              <li key={w.url} className="flex gap-2">
                <span className="shrink-0 text-ink-soft">{timeLabel(w.at)}</span>
                <a href={w.url} target="_blank" rel="noreferrer" className="truncate hover:text-accent">
                  {w.title}
                </a>
                <span className={`ml-auto shrink-0 ${w.skipped ? 'text-ink-soft' : 'text-ok'}`}>{w.skipped || '已收'}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </Page>
  )
}

// ============================================================== 稿件台
const STAGE_HINT: Record<string, string> = {
  '1-稿件': '写好的稿子。标「出片」后状态机会把它送去出片。',
  '2-出片中': '正在出片，或者出片失败等你重试。',
  '3-待确认': '出好的片子，看过点「通过」才会去发布。',
  '4-待发布': '已交给分发器，按节奏发到各平台。',
  '5-已发布': '发完的归档。',
}
const ACTION_LABEL: Record<string, string> = {
  done: '出片',
  draft: '撤回出片',
  rendering: '重试出片',
  approved: '✓ 通过，去发布',
  review: '撤回通过',
}
const STATUS_LABEL: Record<string, string> = {
  draft: '草稿',
  done: '待出片',
  rendering: '出片中',
  failed: '出片失败',
  review: '待确认',
  approved: '已通过',
  publishing: '发布中',
  published: '已发布',
}

function FactoryPage() {
  const [board, setBoard] = useState<FactoryBoard | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [stage, setStage] = useState<string>('3-待确认')
  const [open, setOpen] = useState<FactoryItem | null>(null)
  const [full, setFull] = useState<FactoryItemFull | null>(null)
  const [editing, setEditing] = useState<string | null>(null)

  const load = useCallback(
    () =>
      api
        .factory()
        .then((b) => {
          setBoard(b)
          setError(null)
        })
        .catch((err) => setError(errText(err))),
    [],
  )
  const loadFull = useCallback((it: FactoryItem | null) => {
    setFull(null)
    setEditing(null)
    if (!it) return
    api.factoryItem(it.stage, it.slug).then(setFull).catch((err) => setError(errText(err)))
  }, [])
  const ops = useOps(() => {
    void load()
    loadFull(open)
  })

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 30_000)
    return () => window.clearInterval(t)
  }, [load])
  useEffect(() => loadFull(open), [open, loadFull])

  const current = board?.stages.find((s) => s.stage === stage)
  const sm = board?.state_machine

  return (
    <Page
      title="🗂️ 稿件台"
      hint="内容工厂的五个阶段：写好的稿子、出片中、待确认、待发布、已发布。原来要在 Windows 上改 index.md 里的 status，现在在这里点。数据在服务器 ~/Project/Store/infohub/factory/。"
      actions={
        <button onClick={() => void load()} className={btn}>
          刷新
        </button>
      }
    >
      {sm && sm.state !== 'ok' && (
        <p className="mb-3 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs">
          内容工厂的状态机现在{sm.state === 'off' ? '停着' : '不正常'}（{sm.text}）。这里点的「出片 / 通过」会先记在稿件上，
          状态机开着时才会真的把它搬去下一步。开关在「系统总览 → 内容工厂」。
        </p>
      )}
      {error && <p className="text-xs text-accent">{error}</p>}
      {board && !board.mounted && <p className="text-xs text-accent">服务容器里看不到内容工厂目录：检查 compose 里 factory 的只读挂载。</p>}
      <Msg msg={ops.msg} />
      <div className="mb-3 flex flex-wrap gap-1.5 text-xs">
        {(board?.stages || []).map((s) => (
          <button
            key={s.stage}
            onClick={() => {
              setStage(s.stage)
              setOpen(null)
            }}
            className={`rounded-md border px-2.5 py-1 ${stage === s.stage ? 'border-accent bg-accent/12 text-accent' : 'border-line hover:bg-surface-alt'}`}
          >
            {s.stage.slice(2)} <span className="text-ink-soft">{s.total}</span>
          </button>
        ))}
      </div>
      <p className="mb-2 text-[11px] text-ink-soft">{STAGE_HINT[stage]}</p>
      <div className="flex gap-4">
        <ul className="w-2/5 min-w-[16rem] space-y-1.5">
          {(current?.items || []).map((it) => (
            <li
              key={it.slug}
              onClick={() => setOpen(it)}
              className={`cursor-pointer rounded-lg border p-2.5 text-xs ${open?.slug === it.slug ? 'border-accent bg-accent/5' : 'border-line bg-surface hover:bg-surface-alt/60'}`}
            >
              <div className="flex items-center gap-1.5 text-[11px] text-ink-soft">
                <span>{it.kind || '稿件'}</span>
                {it.engine === 'beatreel' && <span className="rounded bg-surface-alt px-1">beatreel</span>}
                {it.video && <span>🎬</span>}
                <span className={`ml-auto ${it.status === 'failed' ? 'text-accent' : ''}`}>
                  {it.pending_op ? '处理中…' : STATUS_LABEL[it.status] || it.status}
                </span>
              </div>
              <p className="mt-0.5 font-medium leading-snug">{it.title}</p>
              <p className="text-[11px] text-ink-soft">
                {it.created} · <span className="font-mono">{it.slug}</span>
              </p>
            </li>
          ))}
          {current && current.items.length === 0 && <p className="py-6 text-center text-xs text-ink-soft">这一栏是空的</p>}
        </ul>
        <div className="sticky top-24 max-h-[calc(100vh-8rem)] min-w-0 flex-1 overflow-y-auto rounded-lg border border-line bg-surface p-4 text-xs">
          {!open ? (
            <p className="text-ink-soft">点左边一条看详情。</p>
          ) : !full ? (
            <p className="text-ink-soft">加载中…</p>
          ) : (
            <>
              <h3 className="text-sm font-semibold">{full.title}</h3>
              <p className="mt-0.5 text-[11px] text-ink-soft">
                {STATUS_LABEL[full.status] || full.status} · {full.kind} · 引擎 {full.engine}
                {full.url && (
                  <>
                    {' · '}
                    <a href={full.url} target="_blank" rel="noreferrer" className="hover:text-ink">
                      原文 ↗
                    </a>
                  </>
                )}
              </p>
              {full.video && (
                <video controls preload="metadata" src={api.factoryVideoUrl(full.stage, full.slug)} className="mt-3 max-h-[28rem] w-full rounded-md bg-black" />
              )}
              <div className="mt-3 flex flex-wrap gap-2">
                {full.actions.map((a) => (
                  <button
                    key={a}
                    disabled={!!ops.busy || !!full.pending_op}
                    onClick={() => void ops.run(a, () => api.factorySetStatus(full.stage, full.slug, a))}
                    className={a === 'approved' || a === 'done' ? btnPrimary : btn}
                  >
                    {ACTION_LABEL[a] || a}
                  </button>
                ))}
                {full.editable && editing === null && (
                  <button onClick={() => setEditing(full.text)} className={btn}>
                    编辑正文
                  </button>
                )}
              </div>
              {full.failed_tail && (
                <pre className="mt-3 max-h-48 overflow-auto rounded bg-surface-alt p-2 text-[11px] whitespace-pre-wrap">{full.failed_tail}</pre>
              )}
              {editing !== null ? (
                <div className="mt-3 space-y-2">
                  <textarea value={editing} onChange={(e) => setEditing(e.target.value)} rows={24} className="w-full rounded-md border border-line bg-surface px-2 py-1.5 font-mono text-[12px]" />
                  <div className="flex gap-2">
                    <button
                      disabled={!!ops.busy}
                      onClick={() => void ops.run('save', () => api.factorySetText(full.stage, full.slug, editing)).then(() => setEditing(null))}
                      className={btnPrimary}
                    >
                      保存
                    </button>
                    <button onClick={() => setEditing(null)} className={btn}>
                      取消
                    </button>
                    <span className="self-center text-ink-soft">改状态请用上面的按钮；旧版会留在稿件的 _历史/ 里。</span>
                  </div>
                </div>
              ) : (
                <div className="mt-3 max-h-[36rem] overflow-auto border-t border-line pt-2">
                  <MiniMarkdown
                    text={full.text.replace(/^---[\s\S]*?\n---\n?/, '')}
                    imageUrl={(src) => (/^https?:/.test(src) ? src : api.factoryFileUrl(full.stage, full.slug, src))}
                  />
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </Page>
  )
}

// ============================================================== 出片引擎
function EnginePage() {
  const [info, setInfo] = useState<EngineInfo | null>(null)
  const [log, setLog] = useState<OpsRequest[]>([])
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [tplFilter, setTplFilter] = useState('')

  const load = useCallback(() => {
    api.engine().then(setInfo).catch((err) => setError(errText(err)))
    api.ops().then(setLog).catch(() => undefined)
  }, [])
  const ops = useOps(load)
  useEffect(() => {
    load()
  }, [load])

  const save = async (patch: Record<string, string>) => {
    setMsg(null)
    try {
      await api.saveSettings(patch)
      setMsg({ ok: true, text: '已保存：之后才认领的任务按新设置出片' })
      load()
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    }
  }

  const b = info?.beatreel
  const templates = (b?.templates || []).filter(
    (t) => !tplFilter || `${t.id}${t.name}${t.tagline}${t.category}`.toLowerCase().includes(tplFilter.toLowerCase()),
  )

  return (
    <Page
      title="🛠️ 出片引擎"
      hint="CreateHub 有两个出片引擎，出来的片子都进稿件台的「待确认」，后面的确认和发布不分引擎。上传的素材包只有 beatreel 会做。"
      actions={
        <button disabled={!!ops.busy} onClick={() => void ops.run('st', () => api.runOps('beatreel_status'))} className={btn}>
          {ops.busy ? '检查中…' : '检查 beatreel'}
        </button>
      }
    >
      {error && <p className="text-xs text-accent">{error}</p>}
      <Msg msg={ops.msg} />
      {info && (
        <div className="grid gap-3 text-xs md:grid-cols-2">
          {(['legacy', 'beatreel'] as const).map((e) => (
            <button
              key={e}
              onClick={() => info.engine !== e && void save({ createhub_engine: e })}
              className={`rounded-lg border p-3 text-left ${info.engine === e ? 'border-accent bg-accent/5' : 'border-line bg-surface hover:bg-surface-alt/60'}`}
            >
              <p className="text-sm font-semibold">
                {info.engine === e ? '● ' : '○ '}
                {e === 'legacy' ? '老引擎：pi 写稿 + tuoken 出片' : 'beatreel'}
              </p>
              <p className="mt-1 leading-relaxed text-ink-soft">
                {e === 'legacy'
                  ? 'pi 按口播写作规范写稿，外行复述两轮改稿，tuoken 截原网页、生讲解图、阿里云复刻音色配音。一条约 1 小时，最稳。'
                  : '独立的开源引擎（TangQi001/beatreel）。素材正文和教程截图交给它，AI 选模板写分镜、配音、渲染。快、模板多（101 个）；没有外行复述，口播质量要多看几条再放开自动发布。'}
              </p>
            </button>
          ))}
        </div>
      )}
      <Msg msg={msg} />

      <h3 className="mt-6 mb-2 text-xs font-semibold text-ink-soft">beatreel</h3>
      {!b ? (
        <p className="text-xs text-ink-soft">还没有状态：点右上角「检查 beatreel」。</p>
      ) : (
        <div className="space-y-3 text-xs">
          <p className={b.error ? 'text-accent' : 'text-ok'}>
            {b.error || `运行中 · 版本 ${b.health?.version} · ${b.templates?.length ?? 0} 个模板`}
            <span className="text-ink-soft"> · 检查于 {timeLabel(b.checked_at)}</span>
          </p>
          {info && (
            <div className="flex flex-wrap items-center gap-2">
              <span>模板</span>
              <select
                value={info.template}
                onChange={(e) => void save({ createhub_beatreel_template: e.target.value })}
                className="max-w-[24rem] rounded-md border border-line bg-surface px-2 py-1"
              >
                <option value="auto">auto（AI 按素材挑）</option>
                {(b.templates || []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.category} · {t.name}（{t.aspect}）
                  </option>
                ))}
              </select>
              <span className="ml-3">画面方向</span>
              <select
                value={info.aspect}
                onChange={(e) => void save({ createhub_beatreel_aspect: e.target.value })}
                className="rounded-md border border-line bg-surface px-2 py-1"
              >
                <option value="">模板 / AI 决定</option>
                <option value="9:16">竖屏 9:16</option>
                <option value="16:9">横屏 16:9</option>
              </select>
            </div>
          )}
          {(b.jobs || []).length > 0 && (
            <div>
              <p className="mb-1 font-medium text-ink-soft">最近的 beatreel 任务</p>
              <ul className="space-y-0.5">
                {(b.jobs || []).map((j) => (
                  <li key={j.id} className="flex gap-2">
                    <span className="font-mono text-ink-soft">{j.id}</span>
                    <span className="truncate">{j.title || j.topic}</span>
                    <span className="ml-auto">{j.state}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <details>
            <summary className="cursor-pointer text-ink-soft">浏览全部模板</summary>
            <input
              value={tplFilter}
              onChange={(e) => setTplFilter(e.target.value)}
              placeholder="搜模板：读书、科技、教程……"
              className="mt-2 w-full rounded-md border border-line bg-surface px-2 py-1"
            />
            <ul className="mt-2 grid gap-1.5 md:grid-cols-2">
              {templates.map((t) => (
                <li key={t.id} className="rounded border border-line p-2">
                  <p className="font-medium">
                    {t.name} <span className="font-mono text-[10px] text-ink-soft">{t.id}</span>
                  </p>
                  <p className="text-ink-soft">
                    {t.category} · {t.aspect} · {t.tagline}
                  </p>
                </li>
              ))}
            </ul>
          </details>
        </div>
      )}

      <h3 className="mt-6 mb-2 text-xs font-semibold text-ink-soft">工作台助手最近做的事</h3>
      <ul className="space-y-1 text-xs">
        {log.map((r) => (
          <li key={r.id} className="flex gap-2">
            <span className="shrink-0 text-ink-soft">{timeLabel(r.created_at)}</span>
            <span className="shrink-0">{r.label}</span>
            <span className="truncate text-ink-soft" title={r.result || ''}>
              {r.result || ''}
            </span>
            <span className={`ml-auto shrink-0 ${r.status === 'failed' ? 'text-accent' : r.status === 'done' ? 'text-ok' : 'text-ink-soft'}`}>
              {r.status === 'pending' ? '排队' : r.status === 'running' ? '在做' : r.status === 'done' ? '完成' : '失败'}
            </span>
          </li>
        ))}
        {log.length === 0 && <li className="text-ink-soft">还没有记录</li>}
      </ul>
    </Page>
  )
}

// ============================================================== 文件
// 产线的素材和稿件原来散在服务器好几个目录里（有的还在同步树），网页上一个都看不到。
// 这一页像网盘一样一层层翻：点文件夹进去，点文件右边预览，挑一个文件或文件夹「做成视频」。

const PREVIEW_TEXT = /\.(md|markdown|txt|json|ya?ml|csv|log)$/i
const PREVIEW_IMAGE = /\.(png|jpe?g|webp|gif|svg)$/i
const PREVIEW_VIDEO = /\.(mp4|webm|mov)$/i
const VIDEO_OK = /\.(md|markdown|txt|png|jpe?g|webp|gif)$/i

/** 相对路径拼接，处理 ./ 和 ../（Markdown 里的图片地址都是相对那篇文章的）。 */
function joinRel(dir: string, rel: string): string | null {
  if (/^[a-z]+:/i.test(rel) || rel.startsWith('/')) return null
  const parts = dir ? dir.split('/') : []
  for (const seg of decodeURIComponent(rel).split('/')) {
    if (!seg || seg === '.') continue
    if (seg === '..') {
      if (!parts.length) return null
      parts.pop()
    } else parts.push(seg)
  }
  return parts.join('/')
}

function fileIcon(item: FileItem): string {
  if (item.type === 'dir') return '📁'
  if (PREVIEW_VIDEO.test(item.name)) return '🎞️'
  if (PREVIEW_IMAGE.test(item.name)) return '🖼️'
  if (/\.(md|markdown|txt)$/i.test(item.name)) return '📝'
  if (/\.pdf$/i.test(item.name)) return '📕'
  return '📄'
}

function FilePreview({ root, path, onClose }: { root: string; path: string; onClose: () => void }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const name = path.split('/').pop() || path
  const dir = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''
  const url = api.fileRawUrl(root, path)

  useEffect(() => {
    setText(null)
    setError(null)
    if (!PREVIEW_TEXT.test(name)) return
    fetch(url)
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((t) => setText(t.length > 200_000 ? `${t.slice(0, 200_000)}\n\n……（太长，只显示前 20 万字，完整的请下载）` : t))
      .catch((err) => setError(errText(err)))
  }, [url, name])

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5 text-xs">
        <span className="min-w-0 flex-1 truncate font-medium" title={path}>
          {name}
        </span>
        <a href={api.fileRawUrl(root, path, true)} className={btn}>
          下载
        </a>
        <a href={url} target="_blank" rel="noreferrer" className={btn}>
          新窗口
        </a>
        <button onClick={onClose} className="rounded px-1.5 text-base leading-none text-ink-soft hover:bg-surface-alt">
          ×
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-4 py-3 text-sm">
        {error && <p className="text-xs text-accent">{error}</p>}
        {PREVIEW_IMAGE.test(name) && <img src={url} alt={name} className="max-w-full rounded border border-line" />}
        {PREVIEW_VIDEO.test(name) && <video src={url} controls className="w-full rounded bg-black" />}
        {/\.pdf$/i.test(name) && <iframe src={url} title={name} className="h-full min-h-[60vh] w-full rounded border border-line" />}
        {PREVIEW_TEXT.test(name) &&
          (text === null ? (
            !error && <p className="text-xs text-ink-soft">读取中…</p>
          ) : /\.(md|markdown)$/i.test(name) ? (
            <MiniMarkdown
              text={text}
              imageUrl={(src) => {
                const rel = joinRel(dir, src)
                return rel === null ? (/^https?:/i.test(src) ? src : null) : api.fileRawUrl(root, rel)
              }}
            />
          ) : (
            <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed">{text}</pre>
          ))}
        {!PREVIEW_TEXT.test(name) && !PREVIEW_IMAGE.test(name) && !PREVIEW_VIDEO.test(name) && !/\.pdf$/i.test(name) && (
          <p className="text-xs text-ink-soft">这种文件不能在网页上预览，点上面「下载」。</p>
        )}
      </div>
    </div>
  )
}

function FilesPage({ onQueued }: { onQueued: () => void }) {
  const [roots, setRoots] = useState<FileRoot[] | null>(null)
  const [root, setRoot] = useState<string>(() => {
    try {
      return window.localStorage.getItem('infohub.files.root') || 'wb'
    } catch {
      return 'wb'
    }
  })
  const [path, setPath] = useState('')
  const [listing, setListing] = useState<FileListing | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [preview, setPreview] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  // 「做成视频」的小表单：对哪个路径、标题、要求。
  const [making, setMaking] = useState<{ path: string; title: string; brief: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  useEffect(() => {
    api.fileRoots().then(setRoots).catch((err) => setError(errText(err)))
  }, [])

  const load = useCallback(() => {
    setLoading(true)
    api
      .files(root, path)
      .then((l) => {
        setListing(l)
        setError(null)
      })
      .catch((err) => {
        setListing(null)
        setError(errText(err))
      })
      .finally(() => setLoading(false))
  }, [root, path])

  useEffect(() => {
    load()
  }, [load])

  const openRoot = (id: string) => {
    setRoot(id)
    setPath('')
    setPreview(null)
    setFilter('')
    try {
      window.localStorage.setItem('infohub.files.root', id)
    } catch {
      /* 记不住就算了 */
    }
  }
  const go = (p: string) => {
    setPath(p)
    setPreview(null)
    setFilter('')
  }
  const childPath = (name: string) => (path ? `${path}/${name}` : name)

  const submit = async () => {
    if (!making) return
    setBusy(true)
    setMsg(null)
    try {
      const r = await api.fileToVideo({ root, path: making.path, title: making.title, brief: making.brief })
      setMsg({
        ok: true,
        text: r.created ? `已排进视频队列：「${making.title}」（beatreel 引擎，在「视频 → 文件做的」里看进度）` : '这个已经在队列里了（或做过了）',
      })
      setMaking(null)
      onQueued()
      load()
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setBusy(false)
    }
  }

  const crumbs = path ? path.split('/') : []
  const items = (listing?.items ?? []).filter((i) => !filter || i.name.toLowerCase().includes(filter.toLowerCase()))
  const rootMeta = roots?.find((r) => r.id === root)

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-hidden">
      <header className="border-b border-line bg-surface px-5 py-3">
        <h2 className="text-sm font-semibold">📁 文件</h2>
        <p className="mt-0.5 text-xs text-ink-soft">
          产线用到的素材和稿件都在这里：一层层点进去，点文件在右边预览；挑一个文件或整个文件夹「做成视频」（beatreel 引擎，文字和图一起交给它）。同步树和 tuoken 两处只读。
        </p>
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {(roots ?? []).map((r) => (
            <button
              key={r.id}
              onClick={() => openRoot(r.id)}
              title={r.desc}
              className={`rounded-full border px-3 py-1 text-xs ${
                r.id === root ? 'border-accent bg-accent/10 font-medium text-accent' : 'border-line hover:bg-surface-alt'
              } ${r.mounted ? '' : 'opacity-50'}`}
            >
              {r.label}
            </button>
          ))}
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-wrap items-center gap-1 border-b border-line px-5 py-2 text-xs">
            <button onClick={() => go('')} className="rounded px-1.5 py-0.5 font-medium hover:bg-surface-alt">
              {rootMeta?.label ?? root}
            </button>
            {crumbs.map((c, i) => (
              <span key={i} className="flex items-center gap-1">
                <span className="text-ink-soft">/</span>
                <button
                  onClick={() => go(crumbs.slice(0, i + 1).join('/'))}
                  className="max-w-[14rem] truncate rounded px-1.5 py-0.5 hover:bg-surface-alt"
                >
                  {c}
                </button>
              </span>
            ))}
            <div className="ml-auto flex items-center gap-2">
              <input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="在这一层里筛"
                className="w-36 rounded-md border border-line bg-surface px-2 py-1 outline-none focus:border-accent"
              />
              {path && (
                <button
                  onClick={() => setMaking({ path, title: crumbs[crumbs.length - 1], brief: '' })}
                  className={btnPrimary}
                  title="把这个文件夹里的文字和图片一起做成一条视频"
                >
                  🎬 这个文件夹做成视频
                </button>
              )}
            </div>
          </div>

          {(making || msg) && (
            <div className="space-y-2 border-b border-line bg-surface-alt/40 px-5 py-3 text-xs">
              {making && (
                <>
                  <p className="font-medium">
                    做成视频：<span className="font-mono">{making.path}</span>
                  </p>
                  <input
                    value={making.title}
                    onChange={(e) => setMaking({ ...making, title: e.target.value })}
                    placeholder="片子的标题"
                    className="w-full rounded-md border border-line bg-surface px-2 py-1.5 outline-none focus:border-accent"
                  />
                  <textarea
                    value={making.brief}
                    onChange={(e) => setMaking({ ...making, brief: e.target.value })}
                    rows={2}
                    placeholder="要求（可选）：面向谁、重点讲哪几步、不要提什么……"
                    className="w-full rounded-md border border-line bg-surface px-2 py-1.5 outline-none focus:border-accent"
                  />
                  <div className="flex gap-2">
                    <button disabled={busy || !making.title.trim()} onClick={() => void submit()} className={btnPrimary}>
                      {busy ? '排队中…' : '排进视频队列'}
                    </button>
                    <button onClick={() => setMaking(null)} className={btn}>
                      取消
                    </button>
                  </div>
                </>
              )}
              <Msg msg={msg} />
            </div>
          )}

          <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
            {error && <p className="px-2 py-3 text-xs text-accent">{error}</p>}
            {loading && !listing && <p className="px-2 py-6 text-center text-xs text-ink-soft">加载中…</p>}
            {listing && items.length === 0 && (
              <p className="px-2 py-6 text-center text-xs text-ink-soft">{filter ? '这一层没有匹配的' : '空文件夹'}</p>
            )}
            <ul className="text-xs">
              {path && (
                <li>
                  <button
                    onClick={() => go(crumbs.slice(0, -1).join('/'))}
                    className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-ink-soft hover:bg-surface-alt"
                  >
                    ↩ 上一层
                  </button>
                </li>
              )}
              {items.map((it) => {
                const p = childPath(it.name)
                const active = preview === p
                return (
                  <li
                    key={it.name}
                    className={`group flex items-center gap-2 rounded px-2 py-1.5 ${active ? 'bg-accent/10' : 'hover:bg-surface-alt'}`}
                  >
                    <button
                      onClick={() => (it.type === 'dir' ? go(p) : setPreview(p))}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left"
                      title={it.name}
                    >
                      <span>{fileIcon(it)}</span>
                      <span className="min-w-0 flex-1 truncate">{it.name}</span>
                    </button>
                    {it.task && (
                      <span className={`shrink-0 ${it.task.status === 'failed' ? 'text-accent' : 'text-ok'}`}>
                        🎬 {TASK_STATUS[it.task.status]}
                      </span>
                    )}
                    <span className="w-16 shrink-0 text-right text-ink-soft">
                      {it.type === 'dir' ? (it.count != null ? `${it.count} 项` : '') : sizeLabel(it.size ?? 0)}
                    </span>
                    <span className="hidden w-20 shrink-0 text-right text-ink-soft md:inline">{timeLabel(it.mtime)}</span>
                    {(it.type === 'dir' || VIDEO_OK.test(it.name)) && (
                      <button
                        onClick={() =>
                          setMaking({ path: p, title: it.type === 'dir' ? it.name : it.name.replace(/\.[^.]+$/, ''), brief: '' })
                        }
                        className="shrink-0 rounded border border-line px-1.5 py-0.5 opacity-0 hover:bg-surface group-hover:opacity-100"
                      >
                        做成视频
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
            {listing?.truncated && <p className="px-2 py-2 text-xs text-ink-soft">这一层太多了，只列了前 2000 项，用上面的筛选找。</p>}
          </div>
        </div>

        {preview && (
          <aside className="w-[min(32rem,45%)] shrink-0 border-l border-line bg-surface">
            <FilePreview root={root} path={preview} onClose={() => setPreview(null)} />
          </aside>
        )}
      </div>
    </section>
  )
}

export default function Workbench({ page, onQueued }: { page: WorkbenchPage; onQueued: () => void }) {
  if (page === 'files') return <FilesPage onQueued={onQueued} />
  if (page === 'pipelines') return <PipelinesPage onQueued={onQueued} />
  if (page === 'uploads') return <UploadsPage onQueued={onQueued} />
  if (page === 'library') return <LibraryPage onQueued={onQueued} />
  if (page === 'factory') return <FactoryPage />
  return <EnginePage />
}
