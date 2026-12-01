import { useEffect, useMemo, useRef } from 'react'
import type { Entry, Feed } from '../lib/api'
import FeedIcon from './FeedIcon'
import Icon from './Icon'

/**
 * 审美专栏：设计灵感站点（Behance / Dribbble / Awwwards）按天排成图片墙。
 * 条目还是普通条目，图取 content_html 里第一张 <img>，译文来自后台翻译；
 * 点开是大图 + 中英对照，←/→ 或 j/k 切换，Esc 关闭。
 */
interface Props {
  entries: Entry[]
  feeds: Feed[]
  /** 当前选中的单个源；null 表示整个分组 / 类型。 */
  activeFeedId: number | null
  active: Entry | null
  loading: boolean
  loadingMore: boolean
  hasMore: boolean
  error: string | null
  unreadOnly: boolean
  stats: { total: number; unread: number } | null
  onToggleUnreadOnly: () => void
  onRefresh: () => void
  onLoadMore: () => void
  onSelectFeed: (feedId: number | null) => void
  onOpen: (e: Entry) => void
  onClose: () => void
  onToggleStar: (e: Entry) => void
  onEntryMenu?: (ev: React.MouseEvent, e: Entry) => void
}

const IMG = /<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["']/i

export function entryImage(e: Entry): string | null {
  const m = IMG.exec(e.content_html || '')
  if (!m) return null
  const el = document.createElement('textarea')
  el.innerHTML = m[1]
  const src = el.value
  // Awwwards 防盗链：浏览器跨站直连作品图一律 403，改由服务器转发（/api/design/image）。
  try {
    const host = new URL(src).hostname
    if (host === 'awwwards.com' || host.endsWith('.awwwards.com')) {
      return `${import.meta.env.VITE_API_BASE ?? '/api'}/design/image?url=${encodeURIComponent(src)}`
    }
  } catch {
    /* 不是合法地址就原样用 */
  }
  return src
}

function dayLabel(iso: string): string {
  const d = new Date(iso)
  const today = new Date()
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const diff = Math.round((start(today) - start(d)) / 86400000)
  if (diff === 0) return '今天'
  if (diff === 1) return '昨天'
  return d.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' })
}

function dayKey(iso: string): string {
  const d = new Date(iso)
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

/** 原文和译文一样（本来就是中文）时只显示一份。 */
function zh(e: Entry): { title: string; original: string | null; text: string | null; originalText: string | null } {
  const title = e.title_translated || e.title
  const original = e.title_translated && e.title_translated !== e.title ? e.title : null
  const originalText = e.content_text?.trim() || null
  const translated = e.translation?.trim() || null
  const text = translated || originalText
  return { title, original, text, originalText: translated && translated !== originalText ? originalText : null }
}

export default function DesignGallery({
  entries, feeds, activeFeedId, active, loading, loadingMore, hasMore, error, unreadOnly, stats,
  onToggleUnreadOnly, onRefresh, onLoadMore, onSelectFeed, onOpen, onClose, onToggleStar, onEntryMenu,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const feedById = useMemo(() => new Map(feeds.map((f) => [f.id, f])), [feeds])

  const groups = useMemo(() => {
    const out: { key: string; label: string; items: Entry[] }[] = []
    for (const e of entries) {
      const key = dayKey(e.published_at)
      const last = out[out.length - 1]
      if (last && last.key === key) last.items.push(e)
      else out.push({ key, label: dayLabel(e.published_at), items: [e] })
    }
    return out
  }, [entries])

  const loadMoreRef = useRef(onLoadMore)
  loadMoreRef.current = onLoadMore
  useEffect(() => {
    const el = scrollRef.current
    if (!el || !hasMore || loading || loadingMore || error) return
    const onScroll = () => {
      if (el.scrollHeight - el.scrollTop - el.clientHeight < 800) loadMoreRef.current()
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    onScroll()
    return () => el.removeEventListener('scroll', onScroll)
  }, [hasMore, entries.length, loading, loadingMore, error])

  // 大图里的 ←/→ 和 Esc。j/k 由 App 的全局快捷键处理（移动 activeId），这里不重复绑。
  const index = active ? entries.findIndex((e) => e.id === active.id) : -1
  useEffect(() => {
    if (!active) return
    const onKey = (ev: KeyboardEvent) => {
      if (ev.target instanceof HTMLInputElement || ev.target instanceof HTMLTextAreaElement) return
      if (ev.key === 'Escape') { ev.preventDefault(); onClose() }
      else if (ev.key === 'ArrowRight' && index >= 0 && index < entries.length - 1) { ev.preventDefault(); onOpen(entries[index + 1]) }
      else if (ev.key === 'ArrowLeft' && index > 0) { ev.preventDefault(); onOpen(entries[index - 1]) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, index, entries, onOpen, onClose])

  // 翻到快到底时顺手加载下一页，大图里一路往后翻不会卡在最后一张。
  useEffect(() => {
    if (index >= 0 && index >= entries.length - 3 && hasMore && !loadingMore) loadMoreRef.current()
  }, [index, entries.length, hasMore, loadingMore])

  const designFeeds = feeds.filter((f) => f.kind === 'design')

  return (
    <section className="design-gallery flex min-h-0 min-w-0 flex-1 flex-col" aria-label="审美专栏" aria-busy={loading}>
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <header className="design-head">
          <div className="min-w-0">
            <h1>审美专栏</h1>
            <p>每天早上自动收集 Behance、Dribbble、Awwwards 当天的新作品。看图、读译文，再点开原作学细节。</p>
          </div>
          <div className="design-tools">
            <div className="inbox-tabs" role="group" aria-label="阅读筛选">
              <button onClick={() => { if (unreadOnly) onToggleUnreadOnly() }} aria-pressed={!unreadOnly}>全部<span>{stats?.total.toLocaleString() ?? '…'}</span></button>
              <button onClick={() => { if (!unreadOnly) onToggleUnreadOnly() }} aria-pressed={unreadOnly}>未看<span>{stats?.unread.toLocaleString() ?? '…'}</span></button>
            </div>
            <button onClick={onRefresh} className="tool-button" title="刷新（r）" aria-label="刷新"><Icon name="refresh" size={15} className={loading ? 'animate-spin' : ''} /></button>
          </div>
        </header>
        {designFeeds.length > 1 && (
          <nav className="design-sites" aria-label="站点">
            <button aria-pressed={activeFeedId == null} onClick={() => onSelectFeed(null)}>全部站点</button>
            {designFeeds.map((f) => (
              <button key={f.id} aria-pressed={activeFeedId === f.id} onClick={() => onSelectFeed(f.id)} title={f.last_error || undefined}>
                <FeedIcon kind={f.kind} siteUrl={f.site_url} icon={f.icon ?? null} size={14} />
                {f.title}
                {f.unread > 0 && <span>{f.unread}</span>}
                {f.last_error && <span className="design-site-error" aria-label="上次抓取出错">!</span>}
              </button>
            ))}
          </nav>
        )}

        {error && <div role="alert" className="mx-6 my-3 rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm text-accent">{error}<button onClick={entries.length ? onLoadMore : onRefresh} className="ml-2 underline">重试</button></div>}
        {!error && loading && entries.length === 0 && <p className="px-6 py-10 text-sm text-ink-soft">加载中…</p>}
        {!error && !loading && entries.length === 0 && (
          <p className="px-6 py-16 text-center text-sm text-ink-soft">
            {unreadOnly ? '新作品都看过了' : '还没有作品'}
            <br />
            <span className="text-xs">{unreadOnly ? '切到「全部」可以回看' : '每天到设定的钟点后自动抓取，新加的站点几分钟内会出现第一批'}</span>
          </p>
        )}

        {groups.map((g) => (
          <section key={g.key} className="design-day">
            <h2>{g.label}<span>{g.items.length} 件</span></h2>
            <div className="design-grid">
              {g.items.map((e) => {
                const img = entryImage(e)
                const t = zh(e)
                const feed = feedById.get(e.feed_id)
                return (
                  <article
                    key={e.id}
                    data-entry={e.id}
                    tabIndex={0}
                    className={`design-card ${e.is_read ? 'is-read' : ''}`}
                    onClick={() => onOpen(e)}
                    onKeyDown={(ev) => { if (ev.target === ev.currentTarget && ev.key === 'Enter') onOpen(e) }}
                    onContextMenu={onEntryMenu ? (ev) => onEntryMenu(ev, e) : undefined}
                    aria-label={t.title}
                  >
                    <div className="design-thumb">
                      {img ? <img src={img} alt={t.title} loading="lazy" referrerPolicy="no-referrer" /> : <div className="design-noimg">无图</div>}
                      <button
                        className={`design-star ${e.is_starred ? 'is-on' : ''}`}
                        onClick={(ev) => { ev.stopPropagation(); onToggleStar(e) }}
                        aria-label={e.is_starred ? '取消收藏' : '收藏'}
                        aria-pressed={e.is_starred}
                        title="收藏（s）"
                      ><Icon name="star" size={14} className={e.is_starred ? 'fill-current' : ''} /></button>
                      {!e.is_read && <span className="design-new">新</span>}
                    </div>
                    <div className="design-meta">
                      <h3>{t.title}</h3>
                      {t.original && <p className="design-original">{t.original}</p>}
                      {t.text && <p className="design-text">{t.text}</p>}
                      <p className="design-source">
                        <FeedIcon kind={e.feed_kind} siteUrl={feed?.site_url} icon={feed?.icon ?? null} size={12} />
                        {e.feed_title}{e.author ? ` · ${e.author}` : ''}
                      </p>
                    </div>
                  </article>
                )
              })}
            </div>
          </section>
        ))}

        <div className="py-6 text-center text-xs text-ink-soft">
          {loadingMore ? '加载中…' : hasMore && entries.length > 0 ? <button onClick={onLoadMore} className="rounded-md border border-line px-4 py-2 hover:bg-surface-alt">加载更多</button> : entries.length > 0 ? `已显示全部 ${entries.length} 件作品` : ''}
        </div>
      </div>

      {active && (() => {
        const img = entryImage(active)
        const t = zh(active)
        return (
          <div className="design-lightbox" role="dialog" aria-modal="true" aria-label={t.title} onClick={onClose}>
            <div className="design-lightbox-panel" onClick={(ev) => ev.stopPropagation()}>
              <div className="design-lightbox-img">
                {img ? <img src={img} alt={t.title} referrerPolicy="no-referrer" /> : <div className="design-noimg">无图</div>}
              </div>
              <aside className="design-lightbox-side">
                <div className="design-lightbox-bar">
                  <span>{index + 1} / {entries.length}{hasMore ? '+' : ''}</span>
                  <button className="tool-button" disabled={index <= 0} onClick={() => onOpen(entries[index - 1])} aria-label="上一件（←）" title="上一件（←）"><Icon name="back" size={16} /></button>
                  <button className="tool-button" disabled={index < 0 || index >= entries.length - 1} onClick={() => onOpen(entries[index + 1])} aria-label="下一件（→）" title="下一件（→）"><Icon name="arrow" size={16} /></button>
                  <button className="tool-button ml-auto" onClick={onClose} aria-label="关闭（Esc）" title="关闭（Esc）"><Icon name="close" size={16} /></button>
                </div>
                <p className="design-source">
                  <FeedIcon kind={active.feed_kind} siteUrl={feedById.get(active.feed_id)?.site_url} size={13} />
                  {active.feed_title} · {new Date(active.published_at).toLocaleDateString('zh-CN')}
                </p>
                <h2>{t.title}</h2>
                {t.original && <p className="design-original">{t.original}</p>}
                {active.author && !t.text?.includes(active.author) && <p className="design-author">作者：{active.author}</p>}
                {t.text && <div className="design-lightbox-text">{t.text}</div>}
                {t.originalText && (
                  <details className="design-lightbox-orig">
                    <summary>英文原文</summary>
                    <div>{t.originalText}</div>
                  </details>
                )}
                <div className="design-lightbox-actions">
                  {active.url && <a href={active.url} target="_blank" rel="noreferrer" className="design-primary"><Icon name="external" size={14} />打开原作</a>}
                  <button onClick={() => onToggleStar(active)} aria-pressed={active.is_starred}>
                    <Icon name="star" size={14} className={active.is_starred ? 'fill-current text-accent' : ''} />{active.is_starred ? '已收藏' : '收藏'}
                  </button>
                </div>
              </aside>
            </div>
          </div>
        )
      })()}
    </section>
  )
}
