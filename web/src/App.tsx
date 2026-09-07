import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, type ClientConfig, type Entry, type EntryQuery, type Feed } from './lib/api'
import Sidebar, { type Selection } from './components/Sidebar'
import EntryList from './components/EntryList'
import Reader from './components/Reader'
import ShortcutHelp from './components/ShortcutHelp'
import Settings from './components/Settings'
import { usePrefs } from './lib/prefs'

const PAGE = 50
const AUTO_REFRESH_MS = 5 * 60 * 1000

export default function App() {
  const [feeds, setFeeds] = useState<Feed[]>([])
  const [config, setConfig] = useState<ClientConfig | null>(null)
  const [selection, setSelection] = useState<Selection>({ type: 'all' })
  const [entries, setEntries] = useState<Entry[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [showHelp, setShowHelp] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const { prefs, update: updatePref } = usePrefs()

  const active = useMemo(() => entries.find((e) => e.id === activeId) ?? null, [entries, activeId])

  const loadFeeds = useCallback(async () => {
    try {
      setFeeds(await api.feeds())
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])

  const query = useMemo<EntryQuery>(() => {
    const q: EntryQuery = { unreadOnly, search: search.trim() || undefined, limit: PAGE }
    if (selection.type === 'feed') q.feedId = selection.feedId
    if (selection.type === 'folder') q.folder = selection.folder
    if (selection.type === 'kind') q.kind = selection.kind
    if (selection.type === 'starred') q.starredOnly = true
    return q
  }, [selection, unreadOnly, search])

  const loadEntries = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const rows = await api.entries(query)
      setEntries(rows)
      // A short page means we reached the end; no need for a separate count call.
      setHasMore(rows.length === PAGE)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }, [query])

  const entriesRef = useRef(entries)
  entriesRef.current = entries

  const loadMore = useCallback(async () => {
    const current = entriesRef.current
    if (loadingMore || !hasMore || current.length === 0) return
    setLoadingMore(true)
    try {
      const rows = await api.entries({ ...query, before: current[current.length - 1].published_at })
      setEntries((prev) => {
        // Entries sharing a timestamp with the cursor can come back again.
        const seen = new Set(prev.map((e) => e.id))
        return [...prev, ...rows.filter((r) => !seen.has(r.id))]
      })
      setHasMore(rows.length === PAGE)
    } catch {
      setHasMore(false)
    } finally {
      setLoadingMore(false)
    }
  }, [query, hasMore, loadingMore])

  useEffect(() => {
    void loadFeeds()
    api.config().then(setConfig).catch(() => setConfig(null))
  }, [loadFeeds])

  useEffect(() => {
    void loadEntries()
  }, [loadEntries])

  // The collector runs on its own schedule, so poll for what it found. Also
  // refresh when the tab regains focus -- that is when a stale list is obvious.
  useEffect(() => {
    const tick = () => {
      if (document.visibilityState === 'visible') {
        void loadFeeds()
        void loadEntries()
      }
    }
    const timer = window.setInterval(tick, AUTO_REFRESH_MS)
    window.addEventListener('focus', tick)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', tick)
    }
  }, [loadFeeds, loadEntries])

  const totalUnread = useMemo(
    () => feeds.reduce((n, f) => n + (f.external_id === '__seeded__' ? 0 : f.unread), 0),
    [feeds],
  )
  useEffect(() => {
    document.title = totalUnread > 0 ? `(${totalUnread}) InfoHub` : 'InfoHub'
  }, [totalUnread])

  // Patch one entry in place instead of refetching the list -- refetching while
  // "unread only" is on would yank the row out from under the reader.
  const patch = useCallback((id: number, changes: Partial<Entry>) => {
    setEntries((prev) => prev.map((e) => (e.id === id ? { ...e, ...changes } : e)))
  }, [])

  const markReadOnOpen = prefs.markReadOnOpen
  const open = useCallback(
    async (entry: Entry) => {
      setActiveId(entry.id)
      if (!markReadOnOpen || entry.is_read) return
      patch(entry.id, { is_read: true })
      try {
        await api.update(entry.id, { is_read: true })
        void loadFeeds()
      } catch {
        patch(entry.id, { is_read: false })
      }
    },
    [patch, loadFeeds, markReadOnOpen],
  )

  const toggleRead = useCallback(
    async (entry: Entry) => {
      const next = !entry.is_read
      patch(entry.id, { is_read: next })
      try {
        await api.update(entry.id, { is_read: next })
        void loadFeeds()
      } catch {
        patch(entry.id, { is_read: !next })
      }
    },
    [patch, loadFeeds],
  )

  const toggleStar = useCallback(
    async (entry: Entry) => {
      const next = !entry.is_starred
      patch(entry.id, { is_starred: next })
      try {
        await api.update(entry.id, { is_starred: next })
      } catch {
        patch(entry.id, { is_starred: !next })
      }
    },
    [patch],
  )

  const markAllRead = useCallback(async () => {
    const body =
      selection.type === 'feed'
        ? { feed_id: selection.feedId }
        : selection.type === 'folder'
          ? { folder: selection.folder }
          : {}
    await api.markAllRead(body)
    await Promise.all([loadEntries(), loadFeeds()])
  }, [selection, loadEntries, loadFeeds])

  // ---- keyboard ----------------------------------------------------------
  const activeIdRef = useRef(activeId)
  activeIdRef.current = activeId

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const el = ev.target as HTMLElement | null
      if (el && ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) {
        if (ev.key === 'Escape') el.blur()
        return
      }
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return

      const list = entriesRef.current
      const idx = list.findIndex((e) => e.id === activeIdRef.current)
      const current = idx >= 0 ? list[idx] : null

      switch (ev.key) {
        case 'j':
        case 'ArrowDown': {
          const next = list[Math.min(idx + 1, list.length - 1)]
          if (next) void open(next)
          // Reaching the end of a page should pull the next one in.
          if (idx >= list.length - 5) void loadMore()
          ev.preventDefault()
          break
        }
        case 'k':
        case 'ArrowUp': {
          const prev = list[Math.max(idx - 1, 0)]
          if (prev) void open(prev)
          ev.preventDefault()
          break
        }
        case 'o':
          if (current?.url) window.open(current.url, '_blank', 'noopener')
          break
        case 'm':
          if (current) void toggleRead(current)
          break
        case 's':
          if (current) void toggleStar(current)
          break
        case 'r':
          void loadEntries()
          void loadFeeds()
          break
        case 'u':
          setUnreadOnly((v) => !v)
          break
        case '?':
          setShowHelp((v) => !v)
          break
        case ',':
          setShowSettings(true)
          break
        case 'Escape':
          setShowHelp(false)
          break
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, toggleRead, toggleStar, loadEntries, loadFeeds, loadMore])

  return (
    <div className="flex h-full text-[15px]">
      <Sidebar
        feeds={feeds}
        selection={selection}
        onSelect={(s) => {
          setSelection(s)
          setActiveId(null)
        }}
        onChanged={() => {
          void loadFeeds()
          void loadEntries()
        }}
        telegramEnabled={config?.telegram_enabled ?? false}
        theme={prefs.theme}
        onCycleTheme={() =>
          updatePref('theme', prefs.theme === 'light' ? 'dark' : prefs.theme === 'dark' ? 'system' : 'light')
        }
        onOpenSettings={() => setShowSettings(true)}
      />

      <EntryList
        entries={entries}
        feeds={feeds}
        activeId={activeId}
        loading={loading}
        loadingMore={loadingMore}
        hasMore={hasMore}
        error={error}
        unreadOnly={unreadOnly}
        search={search}
        onSearch={setSearch}
        onToggleUnreadOnly={() => setUnreadOnly((v) => !v)}
        onRefresh={() => void loadEntries()}
        onMarkAllRead={markAllRead}
        onOpen={open}
        onToggleStar={toggleStar}
        onLoadMore={loadMore}
      />

      <Reader
        entry={active}
        config={config}
        prefs={prefs}
        onToggleRead={toggleRead}
        onToggleStar={toggleStar}
        onEnriched={patch}
        onShowHelp={() => setShowHelp(true)}
      />

      {showHelp && <ShortcutHelp onClose={() => setShowHelp(false)} />}
      {showSettings && (
        <Settings
          prefs={prefs}
          onPrefChange={updatePref}
          onClose={() => setShowSettings(false)}
          // Server-side changes can flip which buttons the reader shows.
          onSaved={() => void api.config().then(setConfig).catch(() => undefined)}
        />
      )}
    </div>
  )
}
