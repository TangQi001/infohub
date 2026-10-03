import { useCallback, useEffect, useMemo, useRef } from 'react'
import { KIND_LABEL, type Entry, type Feed } from '../lib/api'
import FeedIcon from './FeedIcon'
import { PainBadge } from './PainCard'

interface Props {
  entries: Entry[]
  feeds: Feed[]
  activeId: number | null
  loading: boolean
  loadingMore: boolean
  hasMore: boolean
  error: string | null
  unreadOnly: boolean
  search: string
  onSearch: (v: string) => void
  onToggleUnreadOnly: () => void
  onRefresh: () => void
  onMarkAllRead: () => void
  onOpen: (e: Entry) => void
  onToggleStar: (e: Entry) => void
  onLoadMore: () => void
  /** 右键一条：收藏、已读、打开原文、给它的来源换分组。 */
  onEntryMenu?: (ev: React.MouseEvent, e: Entry) => void
}

function relativeTime(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (mins < 1) return '刚刚'
  if (mins < 60) return `${mins} 分钟前`
  if (mins < 60 * 24) return `${Math.round(mins / 60)} 小时前`
  const days = Math.round(mins / 1440)
  if (days < 30) return `${days} 天前`
  return new Date(iso).toLocaleDateString('zh-CN')
}

export default function EntryList({
  entries, feeds, activeId, loading, loadingMore, hasMore, error, unreadOnly, search,
  onSearch, onToggleUnreadOnly, onRefresh, onMarkAllRead, onOpen, onToggleStar, onLoadMore, onEntryMenu,
}: Props) {
  const siteUrls = useMemo(() => new Map(feeds.map((f) => [f.id, f.site_url])), [feeds])
  const scrollRef = useRef<HTMLDivElement>(null)

  // Keep the selected row visible when the keyboard moves the selection.
  useEffect(() => {
    if (activeId == null) return
    scrollRef.current
      ?.querySelector(`[data-entry="${activeId}"]`)
      ?.scrollIntoView({ block: 'nearest' })
  }, [activeId])

  const onLoadMoreRef = useRef(onLoadMore)
  onLoadMoreRef.current = onLoadMore

  // A plain scroll listener rather than IntersectionObserver. IO delivers its
  // callbacks during the rendering steps, so it goes completely silent whenever
  // the page is not being painted (backgrounded or occluded window) -- and it
  // never reports a zero-area target either. A scroll handler has neither
  // failure mode and needs no sentinel geometry to be correct.
  useEffect(() => {
    const el = scrollRef.current
    if (!el || !hasMore) return
    const onScroll = () => {
      if (el.scrollHeight - el.scrollTop - el.clientHeight < 400) onLoadMoreRef.current()
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    // The first page may not fill the viewport, leaving nothing to scroll.
    onScroll()
    return () => el.removeEventListener('scroll', onScroll)
  }, [hasMore, entries.length])

  const iconButton = 'rounded-md px-1.5 py-1.5 text-ink-soft hover:bg-surface-alt'
  const star = useCallback(
    (ev: React.MouseEvent, entry: Entry) => {
      ev.stopPropagation()
      onToggleStar(entry)
    },
    [onToggleStar],
  )

  return (
    <section className="flex w-[26rem] shrink-0 flex-col border-r border-line">
      <header className="flex items-center gap-2 border-b border-line px-3 py-2.5">
        <input
          value={search}
          onChange={(e) => onSearch(e.target.value)}
          placeholder="搜索…"
          className="min-w-0 flex-1 rounded-md border border-line bg-surface-alt/60 px-2.5 py-1.5 text-sm outline-none focus:border-accent"
        />
        <button
          onClick={onToggleUnreadOnly}
          className={`rounded-md px-2 py-1.5 text-xs font-medium ${
            unreadOnly ? 'bg-accent text-white' : 'text-ink-soft hover:bg-surface-alt'
          }`}
          title="只看未读（u）"
        >
          未读
        </button>
        <button onClick={onRefresh} className={iconButton} title="刷新（r）">
          ↻
        </button>
        <button onClick={onMarkAllRead} className={iconButton} title="全部标为已读">
          ✓
        </button>
      </header>

      <div ref={scrollRef} className="flex-1 overflow-y-auto">
        {error && <p className="px-4 py-6 text-sm text-accent">{error}</p>}
        {!error && loading && entries.length === 0 && (
          <p className="px-4 py-6 text-sm text-ink-soft">加载中…</p>
        )}
        {!error && !loading && entries.length === 0 && (
          <p className="px-4 py-10 text-center text-sm text-ink-soft">
            这里还没有内容
            <br />
            <span className="text-xs">抓取任务按计划运行，新加的订阅源过几分钟就会有内容进来</span>
          </p>
        )}

        {entries.map((entry) => (
          <article
            key={entry.id}
            data-entry={entry.id}
            onClick={() => onOpen(entry)}
            onContextMenu={onEntryMenu ? (ev) => onEntryMenu(ev, entry) : undefined}
            className={`cursor-pointer border-b border-line/60 px-3.5 py-3 transition-colors ${
              entry.id === activeId ? 'bg-accent/10' : 'hover:bg-surface-alt/70'
            }`}
          >
            <div className="mb-1 flex items-center gap-1.5 text-[11px] text-ink-soft">
              {!entry.is_read && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />}
              <FeedIcon kind={entry.feed_kind} siteUrl={siteUrls.get(entry.feed_id)} size={13} />
              <span className="truncate font-medium">{entry.feed_title}</span>
              <span className="shrink-0 opacity-60">{KIND_LABEL[entry.feed_kind]}</span>
              {entry.pain_score != null && entry.pain_score > 0 && (
                <PainBadge score={entry.pain_score} />
              )}
              <span className="ml-auto shrink-0">{relativeTime(entry.published_at)}</span>
              <button
                onClick={(ev) => star(ev, entry)}
                className="shrink-0 opacity-70 hover:opacity-100"
                title="收藏（s）"
              >
                {entry.is_starred ? '★' : '☆'}
              </button>
            </div>
            {/* Bilingual: the translation leads, the original stays underneath
                so a bad translation never hides what was actually published. */}
            <h3
              className={`line-clamp-2 text-sm leading-snug ${
                entry.is_read ? 'text-ink-soft' : 'font-semibold'
              }`}
            >
              {entry.title_translated || entry.title}
            </h3>
            {entry.title_translated && (
              <p className="mt-0.5 line-clamp-1 text-xs text-ink-soft">{entry.title}</p>
            )}
          </article>
        ))}

        <div className="py-5 text-center text-xs text-ink-soft">
          {loadingMore ? '加载中…' : !hasMore && entries.length > 0 ? '—— 到底了 ——' : ''}
        </div>
      </div>
    </section>
  )
}
