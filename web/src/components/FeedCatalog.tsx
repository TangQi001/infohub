import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, type CatalogEntry, type Folder } from '../lib/api'
import FeedIcon from './FeedIcon'
import Icon from './Icon'

/**
 * 「RSS 订阅 → 发现订阅源」（2026-12-03）：在内置目录里搜（RSSHub 路由、中文独立博客、AI/科技精选……），
 * 一键订阅进分组。RSSHub 路由带必填参数的，展开填参数再订。目录见 backend/app/services/feed_catalog.py。
 * 两处用：设置中心的 RSS 订阅页，和「添加订阅」对话框的「发现」页（compact：不显示来源说明，空结果提示可换）。
 */
const PAGE = 30

export default function FeedCatalog({ initialQuery = '', folders, defaultFolder, onChanged, compact = false, emptyHint }: {
  initialQuery?: string
  folders: Folder[]
  defaultFolder: string
  onChanged: () => void
  /** 嵌在对话框里：少一行来源说明。 */
  compact?: boolean
  /** 目录里没搜到时的提示；不给用默认那句。 */
  emptyHint?: ReactNode
}) {
  const [q, setQ] = useState(initialQuery)
  const [tag, setTag] = useState('')
  const [lang, setLang] = useState('')
  const [type, setType] = useState('')
  const [folder, setFolder] = useState(defaultFolder)
  const [items, setItems] = useState<CatalogEntry[]>([])
  const [total, setTotal] = useState(0)
  const [tags, setTags] = useState<{ tag: string; count: number }[]>([])
  const [catalogSize, setCatalogSize] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const seq = useRef(0)
  const sorted = useMemo(() => [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id), [folders])

  useEffect(() => {
    api.catalogTags().then((r) => { setTags(r.tags.slice(0, 16)); setCatalogSize(r.total) }).catch(() => undefined)
  }, [])

  const load = (offset: number) => {
    const mine = ++seq.current
    setLoading(true)
    setError('')
    api.catalogSearch({ q: q.trim(), tag, lang, type, limit: PAGE, offset })
      .then((r) => {
        if (mine !== seq.current) return
        setTotal(r.total)
        setItems((prev) => (offset ? [...prev, ...r.items] : r.items))
      })
      .catch((err) => mine === seq.current && setError(err instanceof Error ? err.message : String(err)))
      .finally(() => mine === seq.current && setLoading(false))
  }

  // 输入停 250ms 再搜。
  useEffect(() => {
    const t = window.setTimeout(() => load(0), 250)
    return () => window.clearTimeout(t)
  }, [q, tag, lang, type])

  const markSubscribed = (id: string) =>
    setItems((prev) => prev.map((e) => (e.id === id ? { ...e, subscribed: true } : e)))

  return (
    <div className="feed-catalog">
      <div className="feed-catalog-search">
        <label className="channel-search">
          <Icon name="search" size={15} />
          <input autoFocus type="search" aria-label="搜索订阅源目录" value={q} onChange={(e) => setQ(e.target.value)}
            placeholder={`在 ${catalogSize ? catalogSize.toLocaleString() : '8000+'} 个订阅源里搜：AI、少数派、GitHub、前端博客…`} />
        </label>
        <select aria-label="语言" className="channel-select" value={lang} onChange={(e) => setLang(e.target.value)}>
          <option value="">全部语言</option><option value="zh">中文</option><option value="en">英文</option>
        </select>
        <select aria-label="类型" className="channel-select" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">全部类型</option><option value="feed">直接 RSS</option><option value="rsshub">RSSHub 路由</option>
        </select>
        <label className="feed-catalog-folder">
          加入
          <select aria-label="订阅后放进哪个分组" className="channel-select" value={folder} onChange={(e) => setFolder(e.target.value)}>
            <option value="">未分组</option>
            {sorted.map((f) => <option key={f.id} value={f.name}>{f.icon} {f.name}</option>)}
          </select>
        </label>
      </div>
      <div className="feed-catalog-tags" role="group" aria-label="按标签筛选">
        <button className={!tag ? 'is-active' : ''} onClick={() => setTag('')}>全部</button>
        {tags.map((t) => (
          <button key={t.tag} className={tag === t.tag ? 'is-active' : ''} onClick={() => setTag(tag === t.tag ? '' : t.tag)}>
            {t.tag}<span>{t.count}</span>
          </button>
        ))}
      </div>
      <div className="channel-manager-count">
        <span>{loading && !items.length ? '搜索中…' : `找到 ${total.toLocaleString()} 个订阅源`}</span>
        {!compact && <span>来源：RSSHub（Folo 同款路由）· 中文独立博客 · awesome-rss-feeds · 工程博客 · 精选</span>}
      </div>
      {error && <p className="px-1 pb-2 text-sm text-accent">{error}</p>}
      <ul className="feed-catalog-list">
        {items.map((e) => (
          <CatalogRow key={e.id} entry={e} folder={folder} expanded={open === e.id}
            onToggle={() => setOpen(open === e.id ? null : e.id)}
            onSubscribed={() => { markSubscribed(e.id); setOpen(null); onChanged() }} />
        ))}
      </ul>
      {!loading && items.length === 0 && !error && (
        <p className="feed-catalog-empty">{emptyHint ?? '目录里没找到。可以换个说法，或者点右上角「添加 RSS 订阅」直接粘贴网址——会自动从网页里找 RSS。'}</p>
      )}
      {items.length < total && (
        <button className="feed-catalog-more" disabled={loading} onClick={() => load(items.length)}>
          {loading ? '加载中…' : `再看 ${Math.min(PAGE, total - items.length)} 个`}
        </button>
      )}
    </div>
  )
}

export function CatalogRow({ entry: e, folder, expanded, onToggle, onSubscribed }: {
  entry: CatalogEntry; folder: string; expanded: boolean; onToggle: () => void; onSubscribed: () => void
}) {
  const [params, setParams] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const needsParams = e.type === 'rsshub' && (e.required?.length ?? 0) > 0
  const paramNames = useMemo(() => {
    const fromRoute = [...(e.route ?? '').matchAll(/:(\w+)/g)].map((m) => m[1])
    return [...new Set([...fromRoute, ...Object.keys(e.params ?? {})])]
  }, [e])

  const subscribe = async () => {
    setBusy(true)
    setError('')
    try {
      const clean = Object.fromEntries(Object.entries(params).filter(([, v]) => v.trim()))
      await api.catalogSubscribe(e.id, { folder: folder || undefined, params: Object.keys(clean).length ? clean : undefined })
      onSubscribed()
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      if (msg.includes('已经添加')) onSubscribed()
      else setError(msg)
    } finally {
      setBusy(false)
    }
  }

  const missing = needsParams && (e.required ?? []).some((p) => !params[p]?.trim())
  return (
    <li className={`feed-catalog-row ${expanded ? 'is-open' : ''}`}>
      <div className="feed-catalog-main">
        <FeedIcon kind="rss" siteUrl={e.site} size={16} />
        <div className="min-w-0 flex-1">
          <p className="feed-catalog-title">
            <span className="truncate">{e.title}</span>
            {e.featured && <span className="feed-catalog-badge is-featured">精选</span>}
            {e.source !== '精选' && <span className="feed-catalog-badge">{e.type === 'rsshub' ? 'RSSHub' : e.source}</span>}
            {e.needs_config && <span className="feed-catalog-badge is-warn" title="这条 RSSHub 路由需要实例配置 cookie 或 key，公共实例多半用不了">需配置</span>}
          </p>
          {e.description && <p className="feed-catalog-desc">{e.description}</p>}
          <p className="feed-catalog-meta">
            {e.tags.slice(0, 4).map((t) => <span key={t}>{t}</span>)}
            <code title={e.feed_url ?? e.route}>{e.feed_url ?? `${e.route}（需填参数）`}</code>
          </p>
        </div>
        <div className="feed-catalog-actions">
          {e.site && <a href={e.site} target="_blank" rel="noreferrer" className="feed-catalog-link" title="打开网站" aria-label={`打开 ${e.title} 的网站`}><Icon name="external" size={14} /></a>}
          {e.subscribed ? (
            <span className="feed-catalog-done"><Icon name="check" size={14} />已订阅</span>
          ) : needsParams || expanded ? (
            <button className="channel-secondary" onClick={onToggle}>{expanded ? '收起' : '填参数'}</button>
          ) : (
            <button className="channel-primary" disabled={busy} onClick={() => void subscribe()}>
              <Icon name="plus" size={14} />{busy ? '订阅中…' : '订阅'}
            </button>
          )}
        </div>
      </div>
      {expanded && !e.subscribed && (
        <div className="feed-catalog-params">
          {paramNames.map((p) => (
            <label key={p}>
              <span>{p}{e.required?.includes(p) ? <b> *</b> : '（可选）'}</span>
              <input value={params[p] ?? ''} onChange={(ev) => setParams((cur) => ({ ...cur, [p]: ev.target.value }))}
                placeholder={exampleValue(e, p)} />
              {e.params?.[p] && <small>{e.params[p]}</small>}
            </label>
          ))}
          {e.needs_config && <p className="feed-catalog-warn">这条路由要 RSSHub 实例配置 cookie 或 key，公共实例多半抓不到；可以在设置里换成自建的 RSSHub。</p>}
          {e.example_url && <p className="feed-catalog-example">示例：<code>{e.example_url}</code></p>}
          <div className="flex items-center gap-2">
            <button className="channel-primary" disabled={busy || missing} onClick={() => void subscribe()}>
              <Icon name="plus" size={14} />{busy ? '订阅中…' : '订阅'}
            </button>
            {missing && <span className="text-xs text-ink-soft">先填带 * 的参数</span>}
          </div>
        </div>
      )}
      {error && <p className="feed-catalog-error">{error}</p>}
    </li>
  )
}

/** 从示例路径里取这个参数的示例值，当输入框的占位符。 */
function exampleValue(e: CatalogEntry, name: string): string {
  if (!e.route || !e.example) return ''
  const segs = e.route.split('/').filter(Boolean)
  const vals = e.example.split('/').filter(Boolean)
  // 路由里带了命名空间（/github/trending/…），示例同样带，按位置对齐。
  const i = segs.findIndex((s) => s.replace(/^:/, '').replace(/\{.*\}/, '').replace(/\?$/, '') === name && s.startsWith(':'))
  return i >= 0 && vals[i] ? `例如 ${decodeURIComponent(vals[i])}` : ''
}
