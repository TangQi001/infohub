import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  archiveApi,
  type ArchiveDocument,
  type ArchiveItem,
  type ArchiveKind,
  type ArchiveRunResult,
  type ArchiveStats,
} from '../lib/archiveApi'

/**
 * 文章存档（2026-10-03）：每天收进来的文章长期存一份，压得越小越好。
 *
 * 两批：InfoHub 的条目（到期会被清掉，存档里还留着）和每天搜来的网络教程（Markdown + 图）。
 * 正文用 zstd 加训练出来的字典压，图按内容去重、PNG 无损转 WebP。worker 每半小时自己存一轮，
 * 这里的「现在存一轮」只是不想等。
 *
 * 条目的 HTML 是别人网站的原始标记，放进一个关掉脚本的 iframe（sandbox 不带 allow-scripts）里显示，
 * 不直接塞进页面；网络教程的 Markdown 用下面这个极简渲染器，图从存档里取。
 */

const KIND_LABEL: Record<ArchiveKind, string> = { entry: 'InfoHub 条目', web: '网络教程' }
const TABS: { id: ArchiveKind | 'all'; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'entry', label: 'InfoHub 条目' },
  { id: 'web', label: '网络教程' },
]
const PAGE = 50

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

function bytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function dateLabel(iso: string | null | undefined, withYear = false): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (n: number) => String(n).padStart(2, '0')
  const md = `${p(d.getMonth() + 1)}-${p(d.getDate())}`
  return withYear ? `${d.getFullYear()}-${md} ${p(d.getHours())}:${p(d.getMinutes())}` : md
}

function runSummary(r: ArchiveRunResult): Msg {
  if (r.busy) return { ok: true, text: '后台正在存这一轮，等它跑完再刷新看看。' }
  const parts: string[] = []
  parts.push(r.entries ? `存了 ${r.entries} 条条目` : '没有新条目')
  if (r.web_new || r.web_updated) {
    parts.push(`网络教程新存 ${r.web_new} 篇${r.web_updated ? `、更新 ${r.web_updated} 篇` : ''}`)
  } else {
    parts.push('网络教程没有新的')
  }
  if (r.blobs_new) parts.push(`图 ${r.blobs_new} 张`)
  let text = `${parts.join('，')}（${r.seconds} 秒）。`
  if (r.trained.length) text += `\n第一次攒够了样本，训练了字典：${r.trained.map((k) => KIND_LABEL[k]).join('、')}。`
  const left = [
    r.entries_left ? `${r.entries_left} 条条目` : '',
    r.web_left ? `${r.web_left} 篇网络教程` : '',
  ].filter(Boolean)
  if (left.length) text += `\n还有 ${left.join('、')}没存完，下一轮接着存（后台每半小时一轮）。`
  if (r.errors.length) return { ok: false, text: `${text}\n出错：${r.errors.join('；')}` }
  return { ok: true, text }
}

export default function ArchivePage() {
  const [stats, setStats] = useState<ArchiveStats | null>(null)
  const [tab, setTab] = useState<ArchiveKind | 'all'>('all')
  const [query, setQuery] = useState('')
  const [q, setQ] = useState('')
  const [items, setItems] = useState<ArchiveItem[] | null>(null)
  const [cursor, setCursor] = useState<{ before: string; id: number } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<Msg>(null)
  const [running, setRunning] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [selected, setSelected] = useState<number | null>(null)

  // 搜索框停手 300 毫秒再查，不是每敲一个字查一次。
  useEffect(() => {
    const t = window.setTimeout(() => setQ(query.trim()), 300)
    return () => window.clearTimeout(t)
  }, [query])

  const loadStats = useCallback(() => {
    archiveApi
      .stats()
      .then(setStats)
      .catch((err) => setError(errText(err)))
  }, [])

  // 换了分类或搜索词时，旧请求晚回来不能盖掉新结果。
  const seq = useRef(0)
  const loadList = useCallback(() => {
    const my = ++seq.current
    setItems(null)
    setCursor(null)
    archiveApi
      .list({ kind: tab === 'all' ? undefined : tab, q: q || undefined, limit: PAGE })
      .then((res) => {
        if (my !== seq.current) return
        setItems(res.items)
        setCursor(res.next_before && res.next_before_id != null ? { before: res.next_before, id: res.next_before_id } : null)
        setError(null)
      })
      .catch((err) => my === seq.current && setError(errText(err)))
  }, [tab, q])

  useEffect(loadStats, [loadStats])
  useEffect(loadList, [loadList])

  const more = async () => {
    if (!cursor) return
    const my = seq.current
    setLoadingMore(true)
    try {
      const res = await archiveApi.list({
        kind: tab === 'all' ? undefined : tab,
        q: q || undefined,
        before: cursor.before,
        beforeId: cursor.id,
        limit: PAGE,
      })
      if (my !== seq.current) return
      setItems((old) => [...(old ?? []), ...res.items])
      setCursor(res.next_before && res.next_before_id != null ? { before: res.next_before, id: res.next_before_id } : null)
    } catch (err) {
      setError(errText(err))
    } finally {
      setLoadingMore(false)
    }
  }

  const runNow = async () => {
    setRunning(true)
    setMsg(null)
    try {
      setMsg(runSummary(await archiveApi.run()))
      loadStats()
      loadList()
    } catch (err) {
      setMsg({ ok: false, text: errText(err) })
    } finally {
      setRunning(false)
    }
  }

  return (
    <section className="flex min-h-0 min-w-[24rem] flex-1 flex-col overflow-hidden">
      <header className="border-b border-line bg-surface/95 px-5 py-3">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">🗄️ 文章存档</h2>
          <div className="ml-auto flex items-center gap-2">
            <button
              className={btn}
              onClick={() => {
                loadStats()
                loadList()
              }}
            >
              刷新
            </button>
            <button className={btnPrimary} disabled={running} onClick={() => void runNow()}>
              {running ? '正在存…' : '现在存一轮'}
            </button>
          </div>
        </div>
        <StatsLine stats={stats} />
        <MsgLine msg={msg} />
        {error && <p className="mt-2 text-xs text-accent">{error}</p>}
      </header>

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <div className="flex min-h-0 flex-col border-line md:w-[22rem] md:shrink-0 md:border-r max-md:max-h-[45vh] max-md:border-b">
          <div className="space-y-2 border-b border-line px-3 py-2">
            <div className="flex gap-1">
              {TABS.map((t) => (
                <button
                  key={t.id}
                  className={`rounded-md px-2 py-1 text-xs ${tab === t.id ? 'bg-accent text-white' : 'text-ink-soft hover:bg-surface-alt'}`}
                  onClick={() => setTab(t.id)}
                >
                  {t.label}
                  {t.id !== 'all' && stats ? <span className="ml-1 opacity-70">{stats.kinds[t.id].count}</span> : null}
                </button>
              ))}
            </div>
            <input
              className={field}
              placeholder="搜标题…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {items === null && !error && <p className="p-3 text-xs text-ink-soft">读取中…</p>}
            {items && items.length === 0 && (
              <p className="p-3 text-xs text-ink-soft">
                {q ? '没有标题对得上的文章。' : '存档里还没有东西：点右上角「现在存一轮」，或者等后台半小时一轮自己存。'}
              </p>
            )}
            <ul>
              {(items ?? []).map((it) => (
                <li key={it.id}>
                  <button
                    className={`block w-full border-b border-line px-3 py-2 text-left text-xs hover:bg-surface-alt ${selected === it.id ? 'bg-surface-alt' : ''}`}
                    onClick={() => setSelected(it.id)}
                  >
                    <div className="flex items-center gap-2 text-[11px] text-ink-soft">
                      <span className="shrink-0 tabular-nums">{dateLabel(it.published_at)}</span>
                      <span className="truncate">{it.source || KIND_LABEL[it.kind]}</span>
                      {it.kind === 'web' && <span className="ml-auto shrink-0">教程{it.image_count ? ` · ${it.image_count} 图` : ''}</span>}
                    </div>
                    <div className="mt-0.5 line-clamp-2 text-ink">{it.title || '（无标题）'}</div>
                  </button>
                </li>
              ))}
            </ul>
            {cursor && (
              <div className="p-3">
                <button className={`${btn} w-full`} disabled={loadingMore} onClick={() => void more()}>
                  {loadingMore ? '读取中…' : `再看 ${PAGE} 篇`}
                </button>
              </div>
            )}
          </div>
        </div>

        <div className="min-h-0 min-w-0 flex-1 overflow-y-auto">
          {selected === null ? (
            <p className="p-6 text-center text-xs text-ink-soft">在左边点一篇来看。</p>
          ) : (
            <ReaderPane id={selected} />
          )}
        </div>
      </div>
    </section>
  )
}

function StatsLine({ stats }: { stats: ArchiveStats | null }) {
  if (!stats) return <p className="mt-0.5 text-xs text-ink-soft">读取统计…</p>
  const e = stats.kinds.entry
  const w = stats.kinds.web
  const b = stats.blobs
  const { raw_bytes: raw, stored_bytes: stored } = stats.total
  const ratio = stored ? raw / stored : null
  const dictText = (k: ArchiveKind) => {
    const s = stats.kinds[k]
    if (s.dict) return `字典 ${bytes(s.dict.size)}（${s.dict.samples} 篇样本训练）`
    return `还没有字典（攒够 ${s.dict_plan.min_docs} 篇再训）`
  }
  return (
    <div className="mt-1 space-y-0.5 text-xs text-ink-soft">
      <p>
        共存了 <b className="text-ink">{e.count + w.count}</b> 篇（条目 {e.count}、网络教程 {w.count}），图 {b.count} 张。
        原文 {bytes(raw)} → 实际存下 <b className="text-ink">{bytes(stored)}</b>
        {ratio ? `，压缩到 ${((1 / ratio) * 100).toFixed(0)}%（${ratio.toFixed(2)} 倍）` : ''}。
      </p>
      <p className="text-[11px]">
        条目：{bytes(e.raw_bytes)} → {bytes(e.stored_bytes + e.dict_bytes)}
        {e.ratio ? `（${e.ratio} 倍）` : ''}，{dictText('entry')}
        {' · '}网络教程：{bytes(w.raw_bytes)} → {bytes(w.stored_bytes + w.dict_bytes)}
        {w.ratio ? `（${w.ratio} 倍）` : ''}，{dictText('web')}
        {' · '}图：{bytes(b.raw_bytes)} → {bytes(b.stored_bytes)}
        {b.ratio ? `（${b.ratio} 倍，PNG 无损转 WebP、同图只存一份）` : ''}
        {e.oldest ? ` · 最早一篇 ${dateLabel(e.oldest, true).slice(0, 10)}` : ''}
      </p>
    </div>
  )
}

function ReaderPane({ id }: { id: number }) {
  const [doc, setDoc] = useState<ArchiveDocument | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    setDoc(null)
    setError(null)
    archiveApi
      .get(id)
      .then((d) => alive && setDoc(d))
      .catch((err) => alive && setError(errText(err)))
    return () => {
      alive = false
    }
  }, [id])

  if (error) return <p className="p-5 text-xs text-accent">{error}</p>
  if (!doc) return <p className="p-5 text-xs text-ink-soft">读取中…</p>

  const meta = [doc.source, doc.author, dateLabel(doc.published_at, true)].filter(Boolean).join(' · ')
  return (
    <article className="px-5 py-4">
      <h3 className="text-base font-semibold leading-snug">{doc.title || '（无标题）'}</h3>
      <p className="mt-1 text-xs text-ink-soft">
        {KIND_LABEL[doc.kind]}
        {meta ? ` · ${meta}` : ''}
        {doc.url && (
          <>
            {' · '}
            <a className="text-accent hover:underline" href={doc.url} target="_blank" rel="noreferrer noopener">
              原文链接
            </a>
          </>
        )}
      </p>
      <p className="mt-0.5 text-[11px] text-ink-soft">
        原文 {bytes(doc.raw_size)}，存下 {bytes(doc.stored_size)}
        {doc.dict_id ? '（用了字典）' : '（没用字典）'}
        {doc.fmt === 'html' ? ' · 存的是 HTML' : doc.fmt === 'text' ? ' · 这条只有纯文本' : ''}
      </p>
      <div className="mt-3 border-t border-line pt-3">
        {doc.fmt === 'html' && <HtmlFrame html={doc.body} />}
        {doc.fmt === 'text' && <p className="whitespace-pre-wrap text-sm leading-relaxed">{doc.body}</p>}
        {doc.fmt === 'md' && (
          <MiniMarkdown
            text={stripFrontmatter(doc.body)}
            imageUrl={(src) => {
              const hit = doc.images[src] ?? doc.images[src.trim()]
              return hit ? archiveApi.blobUrl(hit.sha256) : null
            }}
          />
        )}
      </div>
    </article>
  )
}

/** 网络教程开头 --- 之间是出处信息，上面的标题行已经显示过了，正文里不再重复。 */
function stripFrontmatter(md: string): string {
  const m = md.match(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/)
  return m ? md.slice(m[0].length) : md
}

/**
 * 条目的原始 HTML：放进 sandbox iframe，不给 allow-scripts（脚本一律不跑）、不给 allow-same-origin
 * （碰不到本站的 cookie 和接口）。只给开新窗口的权限，配合 <base target="_blank">，文章里的链接才点得开。
 * 颜色从页面当前的主题变量里读出来写进去，深色模式下不会是一块白板。
 */
function HtmlFrame({ html }: { html: string }) {
  const srcDoc = useMemo(() => {
    const css = getComputedStyle(document.documentElement)
    const v = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback
    const ink = v('--ink', '#222')
    const soft = v('--ink-soft', '#666')
    const surface = v('--surface', '#fff')
    const line = v('--line', '#ddd')
    const accent = v('--accent', '#c33')
    const scheme = css.colorScheme || 'light'
    return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'; frame-src 'none'">
<base target="_blank">
<style>
:root{color-scheme:${scheme}}
body{margin:0;padding:2px 2px 16px;font:14px/1.7 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;color:${ink};background:${surface};word-break:break-word}
a{color:${accent}}
img,video{max-width:100%;height:auto;border-radius:6px}
pre,code{white-space:pre-wrap;font-size:13px}
blockquote{margin:8px 0;padding-left:10px;border-left:2px solid ${line};color:${soft}}
table{border-collapse:collapse}td,th{border:1px solid ${line};padding:2px 6px}
</style></head><body>${html}</body></html>`
  }, [html])
  return (
    <iframe
      title="存档正文"
      sandbox="allow-popups allow-popups-to-escape-sandbox"
      referrerPolicy="no-referrer"
      srcDoc={srcDoc}
      className="h-[70vh] w-full rounded-md border border-line bg-surface"
    />
  )
}

/** 极简 Markdown：标题、图片、列表、引用、段落。只给预览用，不渲染 HTML。（抄自 Workbench.tsx，两边各改各的。） */
function MiniMarkdown({ text, imageUrl }: { text: string; imageUrl: (src: string) => string | null }) {
  const blocks: ReactNode[] = []
  let para: string[] = []
  const flush = () => {
    if (para.length) blocks.push(<p key={blocks.length} className="my-2 leading-relaxed">{para.join(' ')}</p>)
    para = []
  }
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd()
    // 图片可能在行中间、列表项里（「- ![](…)」）、标题里（「## ![](…)」）；路径里可能有空格，
    // 所以不能用 [^)\s]+；可选的 "标题" 单独剥掉，<尖括号> 包起来的路径也认。
    const imgs = [...line.matchAll(/!\[([^\]]*)\]\(\s*<?([^)>]+?)>?(?:\s+"[^"]*")?\s*\)/g)]
    const htmlImgs = [...line.matchAll(/<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["'][^>]*>/gi)]
    if (imgs.length || htmlImgs.length) {
      flush()
      const rest = line
        .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
        .replace(/<img\b[^>]*>/gi, '')
        .replace(/^\s*(#{1,6}|[-*>]|\d+\.)\s*/, '')
        .trim()
      if (rest) blocks.push(<p key={blocks.length} className="my-1 leading-relaxed">{rest}</p>)
      const all: [string, string][] = [...imgs.map((m) => [m[1], m[2]] as [string, string]), ...htmlImgs.map((m) => ['', m[1]] as [string, string])]
      for (const [alt, src] of all) {
        const url = imageUrl(src)
        blocks.push(
          url ? (
            <figure key={blocks.length} className="my-3">
              <img src={url} alt={alt} loading="lazy" className="max-h-[32rem] max-w-full rounded-md border border-line" />
              {alt && <figcaption className="mt-1 text-[11px] text-ink-soft">{alt}</figcaption>}
            </figure>
          ) : (
            <p key={blocks.length} className="text-[11px] text-ink-soft">［图：{alt || src}（存档里没有这张）］</p>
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
