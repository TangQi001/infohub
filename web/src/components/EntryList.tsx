import { useCallback, useEffect, useMemo, useRef } from 'react'
import { isDailyReport, KIND_LABEL, type Entry, type EntryQuery, type Feed, type Folder, type FolderDigest, type SourceModule } from '../lib/api'
import FeedIcon from './FeedIcon'
import Icon from './Icon'
import { PainBadge } from './PainCard'
import MobileChannelBar from './MobileChannelBar'
import type { Selection } from './Sidebar'
import Onboarding from './Onboarding'
import { t } from '../lib/i18n'

interface Props {
  onCollapse?: () => void
  /** 窄屏频道条：当前选中的频道、分组、切换和打开完整侧栏。 */
  channels?: { folders: Folder[]; modules?: SourceModule[]; selection: Selection; onSelect: (s: Selection) => void; onOpenNav: () => void }
  stats: { total: number; unread: number } | null
  query: EntryQuery
  markingRead: boolean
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
  /** Selected IDs, or every article matching the current filters. */
  onMarkRead: () => void
  /** 打开「滚动时自动标已读」后，传入滚出列表上沿的未读文章 id；没打开就不传。 */
  onScrollRead?: (ids: number[]) => void
  /** 勾选的条目（批量标已读用）。 */
  selected: Set<number>
  onToggleSelect: (e: Entry, range: boolean) => void
  onSelectAll: () => void
  onClearSelection: () => void
  onOpen: (e: Entry) => void
  onToggleStar: (e: Entry) => void
  onLoadMore: () => void
  /** 右键一条：收藏、已读、打开原文、给它的来源换分组。 */
  onEntryMenu?: (ev: React.MouseEvent, e: Entry) => void
  /** 在「收藏」视图里展示「收藏文章 / 我的笔记」切换。 */
  starredSwitch?: { notesCount: number; onSwitchToNotes: () => void }
  /** 当前分组的 AI 每日日报：高亮置顶在文章列表顶部。 */
  folderDigests?: {
    folder: Folder
    digests: FolderDigest[]
    activeDigestId: number | null
    generating: boolean
    onSelectDigest: (d: FolderDigest) => void
    onGenerate: () => void
  }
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
  stats, query, markingRead, entries, feeds, activeId, loading, loadingMore, hasMore, error, unreadOnly, search,
  onSearch, onToggleUnreadOnly, onRefresh, onMarkRead, onScrollRead, selected, onToggleSelect, onSelectAll, onClearSelection,
  onOpen, onToggleStar, onLoadMore, onEntryMenu, onCollapse, channels, starredSwitch, folderDigests,
}: Props) {
  const siteUrls = useMemo(() => new Map(feeds.map((f) => [f.id, f.site_url])), [feeds])
  const feedIcons = useMemo(() => new Map(feeds.map((f) => [f.id, f.icon ?? null])), [feeds])
  const unreadShown = entries.filter((e) => !e.is_read).length
  const selecting = selected.size > 0
  const scrollRef = useRef<HTMLDivElement>(null)

  // A new category or filter starts at the search field again.
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 })
  }, [query])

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
    if (!el || !hasMore || loading || loadingMore || error) return
    const onScroll = () => {
      if (el.scrollHeight - el.scrollTop - el.clientHeight < 400) onLoadMoreRef.current()
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    // The first page may not fill the viewport, leaving nothing to scroll.
    onScroll()
    return () => el.removeEventListener('scroll', onScroll)
  }, [hasMore, entries.length, loading, loadingMore, error])

  // 滚动时自动标已读：条目整张卡片滚出列表上沿（向下浏览过去了）才算读过。
  // 只在用户滚动时检查；停手 400ms 后一次性提交，避免滚动中途频繁请求。
  const onScrollReadRef = useRef(onScrollRead)
  onScrollReadRef.current = onScrollRead
  const scrollReadEnabled = Boolean(onScrollRead)
  useEffect(() => {
    const el = scrollRef.current
    if (!el || !scrollReadEnabled) return
    let timer: number | undefined
    const flush = () => {
      const top = el.getBoundingClientRect().top
      const ids: number[] = []
      el.querySelectorAll<HTMLElement>('.entry-card:not(.is-read)[data-entry]').forEach((card) => {
        if (card.getBoundingClientRect().bottom <= top) ids.push(Number(card.dataset.entry))
      })
      if (ids.length) onScrollReadRef.current?.(ids)
    }
    const onScroll = () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(flush, 400)
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      window.clearTimeout(timer)
      el.removeEventListener('scroll', onScroll)
    }
  }, [scrollReadEnabled])

  const star = useCallback(
    (ev: React.MouseEvent, entry: Entry) => {
      ev.stopPropagation()
      onToggleStar(entry)
    },
    [onToggleStar],
  )

  return (
    <section className="entry-list flex min-h-0 min-w-0 w-[24rem] shrink-0 flex-col" aria-label="文章列表" aria-busy={loading} data-selecting={selecting ? 'true' : undefined}>
      <div ref={scrollRef} className="inbox-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="inbox-search">
          <Icon name="search" size={16} />
          <input value={search} onChange={(e) => onSearch(e.target.value)} placeholder="搜索文章、关键词或译文" aria-label="搜索文章" type="search" />
        </div>
        {channels && <MobileChannelBar feeds={feeds} {...channels} />}
        {starredSwitch && (
          <div className="starred-view-switch" role="tablist" aria-label="收藏视图切换">
            <button role="tab" aria-selected={true} className="is-active">
              <Icon name="star" size={13} />
              <span>收藏文章</span>
              {stats?.total != null && <em>{stats.total}</em>}
            </button>
            <button role="tab" aria-selected={false} onClick={starredSwitch.onSwitchToNotes}>
              <Icon name="note" size={13} />
              <span>我的笔记</span>
              <em>{starredSwitch.notesCount}</em>
            </button>
          </div>
        )}
        <header className="inbox-toolbar">
          <div className="inbox-tabs" role="group" aria-label="阅读筛选">
            <button onClick={() => { if (unreadOnly) onToggleUnreadOnly() }} aria-pressed={!unreadOnly}>全部<span>{stats?.total.toLocaleString() ?? '…'}</span></button>
            <button onClick={() => { if (!unreadOnly) onToggleUnreadOnly() }} aria-pressed={unreadOnly} title="只看未读（u）">未读<span>{stats?.unread.toLocaleString() ?? unreadShown}</span></button>
          </div>
          <div className="ml-auto flex items-center gap-1">
            {onCollapse && <button onClick={onCollapse} className="panel-collapse-button articles-collapse-button" title="收起文章列表" aria-label="收起文章列表"><Icon name="back" size={14} /></button>}
            <button onClick={onRefresh} className="tool-button" title="刷新（r）" aria-label="刷新文章"><Icon name="refresh" size={15} className={loading ? 'animate-spin' : ''} /></button>
            <button onClick={onMarkRead} disabled={markingRead || loading || (!selecting && (stats?.unread ?? unreadShown) === 0)}
              className="inbox-read-button" aria-label={selecting ? '✓ 已读' : '✓ 全部已读'}
              title={selecting ? `把勾选的 ${selected.size} 条标为已读` : `将当前筛选的全部 ${stats?.unread ?? unreadShown} 篇未读文章标为已读，包含尚未加载的文章`}>
              <Icon name="checks" size={15} />{markingRead ? '处理中' : selecting ? '已读' : '全部已读'}
            </button>
          </div>
        </header>
        {selecting && (
          <div className="flex items-center gap-2 border-b border-line bg-accent/5 px-3 py-1.5 text-xs">
            <span className="font-medium">已勾选 {selected.size} 条</span>
            <button onClick={onMarkRead} disabled={markingRead} className="rounded-md disabled:opacity-40 bg-accent px-2 py-0.5 font-medium text-white hover:opacity-90">
              ✓ 标为已读
            </button>
            <button onClick={onSelectAll} className="rounded-md px-1.5 py-0.5 text-ink-soft hover:bg-surface-alt hover:text-ink">
              全选已加载文章
            </button>
            <button onClick={onClearSelection} className="ml-auto rounded-md px-1.5 py-0.5 text-ink-soft hover:bg-surface-alt hover:text-ink">
              取消勾选
            </button>
          </div>
        )}

        <div className="inbox-entries">
          {folderDigests && (folderDigests.folder.daily_digest_enabled || folderDigests.digests.length > 0) && (
            <div className="folder-digest-stack">
              <div className="folder-digest-stack-head">
                <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-accent">
                  <Icon name="sparkles" size={12} />
                  {folderDigests.folder.name} · AI 每日日报
                </span>
                <button
                  onClick={folderDigests.onGenerate}
                  disabled={folderDigests.generating}
                  className="folder-digest-gen-btn"
                  title="用 AI 总结本分组今日文章"
                >
                  <Icon name={folderDigests.generating ? 'spinner' : 'sparkles'} size={11} className={folderDigests.generating ? 'animate-spin' : ''} />
                  {folderDigests.generating ? '生成中…' : '生成今日日报'}
                </button>
              </div>
              {folderDigests.digests.slice(0, 3).map((d) => {
                const isRunning = d.status === 'pending' || d.status === 'running'
                const isFailed = d.status === 'failed'
                const isSelected = folderDigests.activeDigestId === d.id
                return (
                  <article
                    key={d.id}
                    tabIndex={0}
                    onClick={() => folderDigests.onSelectDigest(d)}
                    onKeyDown={(ev) => { if (ev.key === 'Enter') folderDigests.onSelectDigest(d) }}
                    className={`entry-card folder-digest-card ${isSelected ? 'is-active' : ''} ${isFailed ? 'is-failed' : ''} cursor-pointer transition-colors`}
                  >
                    <div className="mb-1.5 flex items-center gap-1.5 text-[10px]">
                      <span className="folder-digest-badge">
                        <Icon name={isRunning ? 'spinner' : 'sparkles'} size={11} className={isRunning ? 'animate-spin' : ''} />
                        {isRunning ? '正在生成日报' : isFailed ? '日报生成失败' : 'AI 每日日报'}
                      </span>
                      <span className="text-ink-soft">{d.digest_date}</span>
                      {d.entry_count > 0 && <span className="ml-auto text-ink-soft">{d.entry_count} 篇汇总</span>}
                    </div>
                    <h3 className="entry-title line-clamp-2 text-sm font-semibold leading-snug">
                      {d.headline || (isRunning ? `正在总结「${d.folder_name}」今日内容…` : `「${d.folder_name}」${d.digest_date} 日报`)}
                    </h3>
                    {(d.summary || d.error) && (
                      <p className="entry-preview mt-1.5 line-clamp-2 text-xs leading-relaxed text-ink-soft">
                        {isFailed ? d.error : d.summary}
                      </p>
                    )}
                  </article>
                )
              })}
            </div>
          )}
          {error && <div role="alert" className="m-3 rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm text-accent">{error}<button onClick={entries.length ? onLoadMore : onRefresh} className="ml-2 underline">{t('entries.retry')}</button></div>}
          {!error && loading && entries.length === 0 && (
            <p className="px-4 py-6 text-sm text-ink-soft">{t('common.loading')}</p>
          )}
          {!error && !loading && entries.length === 0 && !search.trim() && !feeds.some((f) => f.external_id !== '__seeded__') ? (
            <Onboarding compact />
          ) : !error && !loading && entries.length === 0 && (
            <p className="px-4 py-10 text-center text-sm text-ink-soft">
              {unreadOnly ? t('entries.emptyUnread') : search.trim() ? t('entries.emptySearch') : t('entries.emptyNone')}
              <br />
              <span className="text-xs">{search.trim() ? t('entries.hintSearch') : unreadOnly ? t('entries.hintUnread') : t('entries.hintNone')}</span>
            </p>
          )}

          {entries.map((entry) => {
            const dailyReport = isDailyReport(entry)
            const translatedTitle = dailyReport ? null : entry.title_translated
            const title = translatedTitle || entry.title
            const preview = dailyReport ? (entry.content_html ? null : entry.content_text) : entry.translation || entry.content_text
            return <article
              key={entry.id}
              data-entry={entry.id}
              tabIndex={0}
              aria-label={title}
              aria-current={entry.id === activeId ? 'true' : undefined}
              onKeyDown={(ev) => { if (ev.target === ev.currentTarget && ev.key === 'Enter') onOpen(entry) }}
              onClick={() => onOpen(entry)}
              onContextMenu={onEntryMenu ? (ev) => onEntryMenu(ev, entry) : undefined}
              className={`entry-card ${entry.id === activeId ? 'is-active' : ''} ${entry.is_read ? 'is-read' : ''} group/entry outline-offset-[-2px] focus-visible:outline-2 focus-visible:outline-accent cursor-pointer transition-colors ${
                selected.has(entry.id) ? 'bg-accent/[0.07]' : entry.id === activeId ? 'bg-accent/10' : 'hover:bg-surface-alt/70'
              }`}
            >
              <div className="entry-card-meta mb-2 flex items-center gap-1.5 text-[10px] text-ink-soft">
                <input
                  type="checkbox"
                  checked={selected.has(entry.id)}
                  onClick={(ev) => {
                    ev.stopPropagation()
                    onToggleSelect(entry, ev.shiftKey)
                  }}
                  onChange={() => undefined}
                  className={`h-3.5 w-3.5 shrink-0 cursor-pointer accent-[var(--accent)] ${
                    selecting || selected.has(entry.id) ? '' : 'opacity-50 sm:opacity-0 group-hover/entry:opacity-100 group-focus-within/entry:opacity-100'
                  }`}
                  aria-label={`勾选：${title}`}
                  title="勾选（按住 Shift 连选一段；快捷键 x）"
                />
                {!entry.is_read && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />}
                <FeedIcon kind={entry.feed_kind} siteUrl={siteUrls.get(entry.feed_id)} icon={feedIcons.get(entry.feed_id)} size={13} />
                <span className="truncate font-medium">{entry.feed_title}</span>

                {entry.pain_score != null && entry.pain_score > 0 && (
                  <PainBadge score={entry.pain_score} />
                )}
                <span className="ml-auto shrink-0">{relativeTime(entry.published_at)}</span>
                <button
                  onClick={(ev) => star(ev, entry)}
                  className="shrink-0 opacity-70 hover:opacity-100"
                  aria-label={entry.is_starred ? '取消收藏' : '收藏文章'}
                  aria-pressed={entry.is_starred}
                  title="收藏（s）"
                >
                  <Icon name="star" size={14} className={entry.is_starred ? 'fill-current text-accent' : ''} />
                </button>
              </div>
              {/* Bilingual: the translation leads, the original stays underneath
                  so a bad translation never hides what was actually published. */}
              <h3
                className={`entry-title line-clamp-2 text-sm leading-snug ${
                  entry.is_read ? 'text-ink-soft' : 'font-semibold'
                }`}
              >
                {title}
              </h3>
              {translatedTitle && translatedTitle !== entry.title && (
                <p className="entry-original-title mt-1 line-clamp-1 text-xs text-ink-soft">{entry.title}</p>
              )}
              {preview && (
                <p className="entry-preview mt-2 line-clamp-2 text-xs leading-relaxed text-ink-soft">{preview}</p>
              )}
              <div className="entry-card-bottom"><span className="entry-kind">{dailyReport ? '运营日报' : KIND_LABEL[entry.feed_kind]}</span>{!dailyReport && entry.translation && <span className="translation-badge"><Icon name="languages" size={11} />{entry.translation_is_partial ? '部分译文' : '双语'}</span>}{!entry.is_read && <span className="entry-unread-label">未读</span>}</div>
            </article>
          })}

          <div className="py-5 text-center text-xs text-ink-soft">
            {loadingMore ? '加载中…' : hasMore && entries.length > 0 ? <button onClick={onLoadMore} disabled={loading} className="rounded-md border border-line px-4 py-2 hover:bg-surface-alt">加载更多</button> : entries.length > 0 ? `已显示全部 ${entries.length} 篇文章` : ''}
          </div>
        </div>
      </div>
    </section>
  )
}
