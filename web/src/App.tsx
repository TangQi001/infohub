import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type ClientConfig,
  type CreateTask,
  type Entry,
  type EntryQuery,
  type Feed,
  type Folder,
  type Report,
} from './lib/api'
import Sidebar, { type Selection } from './components/Sidebar'
import EntryList from './components/EntryList'
import Reader from './components/Reader'
import ReportList from './components/ReportList'
import ReportView from './components/ReportView'
import CreateHub from './components/CreateHub'
import ShortcutHelp from './components/ShortcutHelp'
import Settings from './components/Settings'
import { usePrefs } from './lib/prefs'

const PAGE = 50
const AUTO_REFRESH_MS = 5 * 60 * 1000
// A queued report is written by a host-side runner on a 2-minute timer, so the
// page has to poll to notice. Fast enough to feel live, slow enough to be free.
const REPORT_POLL_MS = 15 * 1000

export default function App() {
  const [feeds, setFeeds] = useState<Feed[]>([])
  const [folders, setFolders] = useState<Folder[]>([])
  const [config, setConfig] = useState<ClientConfig | null>(null)
  const [selection, setSelection] = useState<Selection>({ type: 'all' })
  const [entries, setEntries] = useState<Entry[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  // An entry opened from a daily report may not be in the loaded page at all.
  // Holding it here keeps the reader honest instead of blanking.
  const [pinned, setPinned] = useState<Entry | null>(null)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [showHelp, setShowHelp] = useState(false)
  const [showSettings, setShowSettings] = useState(false)

  const [reports, setReports] = useState<Report[]>([])
  const [reportsLoading, setReportsLoading] = useState(false)
  const [reportsError, setReportsError] = useState<string | null>(null)
  const [activeDate, setActiveDate] = useState<string | null>(null)
  const [activeReport, setActiveReport] = useState<Report | null>(null)
  const [reportLoading, setReportLoading] = useState(false)
  const [busyDate, setBusyDate] = useState<string | null>(null)

  const [createTasks, setCreateTasks] = useState<CreateTask[]>([])
  const [createLoading, setCreateLoading] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)

  const { prefs, update: updatePref } = usePrefs()

  const isReports = selection.type === 'report'
  const isPain = selection.type === 'pain'
  const isCreate = selection.type === 'create-material' || selection.type === 'create-daily'
  const createMode: 'material' | 'daily' =
    selection.type === 'create-daily' ? 'daily' : 'material'

  const active = useMemo(() => {
    const found = entries.find((e) => e.id === activeId)
    if (found) return found
    return pinned && pinned.id === activeId ? pinned : null
  }, [entries, activeId, pinned])

  const loadFeeds = useCallback(async () => {
    try {
      const [nextFeeds, nextFolders] = await Promise.all([api.feeds(), api.folders()])
      setFeeds(nextFeeds)
      setFolders(nextFolders)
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
    if (selection.type === 'pain') {
      q.painOnly = true
      q.painMin = config?.pain_min_score ?? 1
      // Unread-only is a timeline habit; the radar is a ranking and hiding read
      // rows from it would make the top of the list change as you read it.
      q.unreadOnly = false
    }
    return q
  }, [selection, unreadOnly, search, config])

  const loadEntries = useCallback(async () => {
    if (isReports || isCreate) return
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
  }, [query, isReports, isCreate])

  const entriesRef = useRef(entries)
  entriesRef.current = entries

  const loadMore = useCallback(async () => {
    const current = entriesRef.current
    if (loadingMore || !hasMore || current.length === 0 || isReports || isCreate) return
    setLoadingMore(true)
    try {
      const last = current[current.length - 1]
      const rows = await api.entries({
        ...query,
        before: last.published_at,
        // The radar is ordered by score, so its cursor has to be a score.
        beforeScore: isPain ? (last.pain_score ?? 0) : undefined,
      })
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
  }, [query, hasMore, loadingMore, isReports, isPain, isCreate])

  useEffect(() => {
    void loadFeeds()
    api.config().then(setConfig).catch(() => setConfig(null))
  }, [loadFeeds])

  useEffect(() => {
    void loadEntries()
  }, [loadEntries])

  // ---- reports -----------------------------------------------------------
  const loadReports = useCallback(async () => {
    setReportsLoading(true)
    setReportsError(null)
    try {
      const rows = await api.reports()
      setReports(rows)
      setActiveDate((current) => current ?? rows[0]?.date ?? null)
    } catch (err) {
      setReportsError(err instanceof Error ? err.message : String(err))
    } finally {
      setReportsLoading(false)
    }
  }, [])

  useEffect(() => {
    if (isReports) void loadReports()
  }, [isReports, loadReports])

  const loadReport = useCallback(async (day: string) => {
    setReportLoading(true)
    try {
      setActiveReport(await api.report(day))
    } catch {
      setActiveReport(null)
    } finally {
      setReportLoading(false)
    }
  }, [])

  useEffect(() => {
    if (isReports && activeDate) void loadReport(activeDate)
  }, [isReports, activeDate, loadReport])

  // Poll only while something is actually in flight, so an idle reports tab
  // costs nothing.
  const waiting = activeReport?.status === 'pending' || activeReport?.status === 'running'
  useEffect(() => {
    if (!isReports || !waiting || !activeDate) return
    const timer = window.setInterval(() => {
      void loadReport(activeDate)
      void loadReports()
    }, REPORT_POLL_MS)
    return () => window.clearInterval(timer)
  }, [isReports, waiting, activeDate, loadReport, loadReports])

  const generateReport = useCallback(
    async (day: string) => {
      setBusyDate(day)
      setReportsError(null)
      try {
        await api.generateReport(day)
        setActiveDate(day)
        await Promise.all([loadReports(), loadReport(day)])
      } catch (err) {
        setReportsError(err instanceof Error ? err.message : String(err))
      } finally {
        setBusyDate(null)
      }
    },
    [loadReports, loadReport],
  )

  const openEntryById = useCallback(async (entryId: number) => {
    try {
      const entry = await api.entry(entryId)
      setPinned(entry)
      setActiveId(entry.id)
      setSelection({ type: 'feed', feedId: entry.feed_id })
    } catch {
      /* The entry was pruned or deleted since the report named it. */
    }
  }, [])

  // ---- CreateHub ----------------------------------------------------------
  const loadCreateTasks = useCallback(async () => {
    setCreateLoading(true)
    setCreateError(null)
    try {
      setCreateTasks(await api.createTasks())
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : String(err))
    } finally {
      setCreateLoading(false)
    }
  }, [])

  useEffect(() => {
    if (isCreate) void loadCreateTasks()
  }, [isCreate, loadCreateTasks])

  // Poll while anything is queued or producing -- a video takes the runner
  // half an hour to two hours, and the list is how the user watches it happen.
  const creating = createTasks.some(
    (t) => t.status === 'pending' || t.status === 'running',
  )
  useEffect(() => {
    if (!isCreate || !creating) return
    const timer = window.setInterval(() => void loadCreateTasks(), REPORT_POLL_MS)
    return () => window.clearInterval(timer)
  }, [isCreate, creating, loadCreateTasks])

  const toggleMode = useCallback(() => {
    const next = prefs.mode === 'infohub' ? 'createhub' : 'infohub'
    updatePref('mode', next)
    // Land on something meaningful instead of whatever the other mode had open.
    setSelection(next === 'createhub' ? { type: 'create-material' } : { type: 'all' })
    setActiveId(null)
    setPinned(null)
  }, [prefs.mode, updatePref])

  const showToast = useCallback((msg: string) => {
    setToast(msg)
    window.setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 5000)
  }, [])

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
    setPinned((prev) => (prev && prev.id === id ? { ...prev, ...changes } : prev))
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
        const updated = await api.update(entry.id, { is_starred: next })
        // The server enqueues CreateHub material on this edge; surface it so
        // the star visibly did something beyond turning gold.
        if (updated.create_task) {
          showToast('已收藏，并加入 CreateHub 视频生成队列 🎬')
        }
      } catch {
        patch(entry.id, { is_starred: !next })
      }
    },
    [patch, showToast],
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

  const toggleCollapse = useCallback(
    (folder: string) => {
      const current = prefs.collapsedFolders
      updatePref(
        'collapsedFolders',
        current.includes(folder) ? current.filter((f) => f !== folder) : [...current, folder],
      )
    },
    [prefs.collapsedFolders, updatePref],
  )

  // ---- keyboard ----------------------------------------------------------
  const activeIdRef = useRef(activeId)
  activeIdRef.current = activeId
  const isReportsRef = useRef(isReports)
  isReportsRef.current = isReports
  const isCreateRef = useRef(isCreate)
  isCreateRef.current = isCreate

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const el = ev.target as HTMLElement | null
      if (el && ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) {
        if (ev.key === 'Escape') el.blur()
        return
      }
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return

      // The reports and CreateHub views have no entry list, so the navigation
      // keys would act on a list the user cannot see.
      const noList = isReportsRef.current || isCreateRef.current
      if (noList && !['?', 'Escape', ','].includes(ev.key)) return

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

  const createCounts = useMemo(
    () => ({
      material: createTasks.filter((t) => t.kind === 'material' && t.status !== 'failed').length,
      daily: createTasks.filter((t) => t.kind === 'daily' && t.status !== 'failed').length,
    }),
    [createTasks],
  )

  return (
    <div className="flex h-full text-[15px]">
      <Sidebar
        mode={prefs.mode}
        onToggleMode={toggleMode}
        feeds={feeds}
        folders={folders}
        selection={selection}
        config={config}
        collapsed={prefs.collapsedFolders}
        createCounts={createCounts}
        onToggleCollapse={toggleCollapse}
        onSelect={(s) => {
          setSelection(s)
          setActiveId(null)
          setPinned(null)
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

      {isCreate ? (
        <CreateHub
          mode={createMode}
          tasks={createTasks.filter((t) =>
            createMode === 'daily' ? t.kind === 'daily' : t.kind === 'material',
          )}
          loading={createLoading}
          error={createError}
          onChanged={() => void loadCreateTasks()}
          onOpenEntry={openEntryById}
        />
      ) : isReports ? (
        <>
          <ReportList
            reports={reports}
            activeDate={activeDate}
            loading={reportsLoading}
            error={reportsError}
            busyDate={busyDate}
            onSelect={setActiveDate}
            onGenerate={generateReport}
            onRefresh={() => void loadReports()}
          />
          <ReportView
            report={activeReport}
            loading={reportLoading}
            busy={busyDate === activeReport?.date}
            onRegenerate={generateReport}
            onOpenEntry={openEntryById}
          />
        </>
      ) : (
        <>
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
        </>
      )}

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
      {toast && (
        <div className="fixed bottom-6 left-1/2 z-50 -translate-x-1/2 rounded-full bg-accent px-4 py-2 text-sm text-white shadow-lg">
          {toast}
        </div>
      )}
    </div>
  )
}
