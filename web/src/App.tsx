import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type ClientConfig,
  type CreateTask,
  type Entry,
  type EntryQuery,
  type Feed,
  type FeedKind,
  type Folder,
  type Report,
  KIND_LABEL,
} from './lib/api'
import Sidebar, { type Selection } from './components/Sidebar'
import EntryList from './components/EntryList'
import Reader from './components/Reader'
import ReportList from './components/ReportList'
import ReportView from './components/ReportView'
import CreateHub from './components/CreateHub'
import { FeedEditHost } from './components/FeedEditDialog'
import SystemOverview from './components/SystemOverview'
import PipelineMap from './components/PipelineMap'
import Workbench from './components/Workbench'
import ShortcutHelp from './components/ShortcutHelp'
import Home from './components/Home'
import SettingsCenter from './components/SettingsCenter'
import StageOverview from './components/StageOverview'
import FeedIcon from './components/FeedIcon'
import { useContextMenu } from './components/ContextMenu'
import { entryMenuItems } from './lib/menus'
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
  const { prefs, update: updatePref } = usePrefs()
  // InfoHub 打开先落在首页；上次停在 CreateHub 的就回到 CreateHub 总览（素材 → 处理 → 制作 → 发布）。
  const [selection, setSelection] = useState<Selection>(() =>
    prefs.mode === 'createhub' ? { type: 'stages' } : { type: 'home' },
  )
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

  const isHome = selection.type === 'home'
  const isReports = selection.type === 'report'
  const isPain = selection.type === 'pain'
  // 设置中心和系统总览也归在 CreateHub 这一侧：它们都没有条目列表，
  // 沿用 isCreate，加载条目、j/k 快捷键这些逻辑就会一起跳过。
  const isCreateSettings = selection.type === 'create-settings'
  const isSystem = selection.type === 'system'
  // 老的「视频管线」页（工作台 pipelines）并进了产线流程图：书签点进来也落到流程图上。
  const isPipeline = selection.type === 'pipeline' || (selection.type === 'workbench' && selection.page === 'pipelines')
  const isWorkbench = selection.type === 'workbench'
  const isVideos = selection.type === 'videos'
  const isStages = selection.type === 'stages'
  const isCreate =
    isStages ||
    isVideos ||
    isCreateSettings ||
    isPipeline ||
    isWorkbench ||
    isSystem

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
    if (isReports || isCreate || isHome) return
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
  }, [query, isReports, isCreate, isHome])

  const entriesRef = useRef(entries)
  entriesRef.current = entries

  const loadMore = useCallback(async () => {
    const current = entriesRef.current
    if (loadingMore || !hasMore || current.length === 0 || isReports || isCreate || isHome) return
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
  }, [query, hasMore, loadingMore, isReports, isPain, isCreate, isHome])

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

  /** 按 id 打开一条内容。where = 'pain' 时落在痛点雷达里（首页的雷达推荐），否则落在它自己的源里。 */
  const openEntryById = useCallback(async (entryId: number, where: 'pain' | 'feed' = 'feed') => {
    try {
      const entry = await api.entry(entryId)
      setPinned(entry)
      setActiveId(entry.id)
      setSelection(where === 'pain' ? { type: 'pain' } : { type: 'feed', feedId: entry.feed_id })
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
    setSelection(next === 'createhub' ? { type: 'stages' } : { type: 'home' })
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

  /** 看到一条想做成视频的内容：直接排进 CreateHub 队列（手动排，不看自动出片的开关）。 */
  const makeVideo = useCallback(
    async (entry: Entry) => {
      try {
        const { task, created } = await api.enqueueCreate({ entry_id: entry.id })
        showToast(
          created
            ? '已排进视频队列 🎬（在 CreateHub →「视频」里看进度）'
            : task.status === 'ready'
              ? '这条已经做过视频了，成片在 CreateHub →「视频」'
              : '这条已经在视频队列里了',
        )
        void loadCreateTasks()
      } catch (err) {
        showToast(`没排上：${err instanceof Error ? err.message : String(err)}`)
      }
    },
    [showToast, loadCreateTasks],
  )

  // 列表里勾选的条目。换了视图、搜索词就清掉：勾着别处看不见的条目去标已读，比全标还糟。
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const lastPick = useRef<number | null>(null)
  useEffect(() => {
    setPicked(new Set())
    lastPick.current = null
  }, [query])

  const togglePick = useCallback(
    (entry: Entry, range: boolean) => {
      setPicked((prev) => {
        const next = new Set(prev)
        const ids = entries.map((e) => e.id)
        const from = lastPick.current == null ? -1 : ids.indexOf(lastPick.current)
        const to = ids.indexOf(entry.id)
        if (range && from >= 0 && to >= 0) {
          // Shift 连选：把上一次点的和这一次之间的都勾上。
          const [a, b] = from < to ? [from, to] : [to, from]
          for (const id of ids.slice(a, b + 1)) next.add(id)
        } else if (next.has(entry.id)) next.delete(entry.id)
        else next.add(entry.id)
        return next
      })
      lastPick.current = entry.id
    },
    [entries],
  )

  /**
   * 列表头上的 ✓。原来在「全部」「收藏」「搜索结果」这些视图里会把**整个库**都标成已读；
   * 现在有勾选就只标勾选的，没勾选就只标当前列表里显示出来的未读。
   * 要把一个源、一个分组整个标掉，右键它选「全部标为已读」。
   */
  const markRead = useCallback(async () => {
    const ids = picked.size ? [...picked] : entries.filter((e) => !e.is_read).map((e) => e.id)
    if (!ids.length) return
    await api.markRead(ids)
    const done = new Set(ids)
    setEntries((list) => list.map((e) => (done.has(e.id) ? { ...e, is_read: true } : e)))
    setPicked(new Set())
    showToast(`已把 ${ids.length} 条标为已读`)
    await loadFeeds()
  }, [picked, entries, loadFeeds, showToast])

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
  const isCreateRef = useRef(isCreate || isHome)
  isCreateRef.current = isCreate || isHome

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
        case 'x':
          if (current) togglePick(current, false)
          break
        case 'v':
          if (current) void makeVideo(current)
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
          setSelection({ type: 'create-settings' })
          break
        case 'Escape':
          setShowHelp(false)
          break
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, toggleRead, toggleStar, makeVideo, togglePick, loadEntries, loadFeeds, loadMore])

  // 「来源类型」记住上次看的类型，下次从侧栏点进来接着看。
  useEffect(() => {
    if (selection.type === 'kind' && prefs.lastKind !== selection.kind) updatePref('lastKind', selection.kind)
  }, [selection, prefs.lastKind, updatePref])

  const select = useCallback((s: Selection) => {
    const next: Selection = s.type === 'workbench' && s.page === 'engine'
      ? { type: 'create-settings', module: 'models', tab: 'engine' }
      : s.type === 'create-settings' && s.module === 'publish' && s.tab === 'log'
        ? { type: 'workbench', page: 'publish-log' }
        : s
    setSelection(next)
    setActiveId(null)
    setPinned(null)
  }, [])

  const openSettings = useCallback((module?: string, tab?: string) => select({ type: 'create-settings', module, tab }), [select])

  /** 从首页去 CreateHub：模式一起切过去，侧栏才对得上。 */
  const openCreate = useCallback(() => {
    if (prefs.mode !== 'createhub') updatePref('mode', 'createhub')
    select({ type: 'stages' })
  }, [prefs.mode, updatePref, select])

  // 来源类型的顶栏：有哪些类型、各有多少未读。
  const kindTabs = useMemo(() => {
    const m = new Map<FeedKind, number>()
    for (const f of feeds) {
      if (f.external_id === '__seeded__') continue
      m.set(f.kind, (m.get(f.kind) ?? 0) + f.unread)
    }
    return [...m.entries()].map(([kind, unread]) => ({ kind, unread }))
  }, [feeds])

  const entryCtx = useContextMenu()
  const feedById = useMemo(() => new Map(feeds.map((f) => [f.id, f])), [feeds])
  const onEntryMenu = useCallback(
    (ev: React.MouseEvent, entry: Entry) =>
      entryCtx.open(
        ev,
        entryMenuItems(entry, {
          feed: feedById.get(entry.feed_id),
          folders,
          onToggleStar: (e) => void toggleStar(e),
          onToggleRead: (e) => void toggleRead(e),
          onMakeVideo: (e) => void makeVideo(e),
          onFeedsChanged: () => {
            void loadFeeds()
            void loadEntries()
          },
          onShowFeed: (feedId) => select({ type: 'feed', feedId }),
        }),
        entry.title_translated || entry.title,
      ),
    [entryCtx, feedById, folders, toggleStar, toggleRead, loadFeeds, loadEntries, select],
  )

  const createCounts = useMemo(
    () => ({
      active: createTasks.filter((t) => t.status === 'pending' || t.status === 'running').length,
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
        onSelect={select}
        onChanged={() => {
          void loadFeeds()
          void loadEntries()
        }}
        telegramEnabled={config?.telegram_enabled ?? false}
        theme={prefs.theme}
        onCycleTheme={() =>
          updatePref('theme', prefs.theme === 'light' ? 'dark' : prefs.theme === 'dark' ? 'system' : 'light')
        }
        onOpenSettings={() => openSettings()}
        hidden={prefs.sidebarHidden}
        lastKind={(prefs.lastKind as FeedKind | null) ?? null}
      />

      {isHome ? (
        <Home
          hidden={prefs.homeHidden}
          onSelect={select}
          onOpenEntry={(id, where) => void openEntryById(id, where)}
          onOpenSettings={openSettings}
          onOpenCreate={openCreate}
        />
      ) : isStages ? (
        <StageOverview onSelect={select} />
      ) : isSystem ? (
        <SystemOverview onOpenSettings={openSettings} />
      ) : isPipeline ? (
        <PipelineMap onOpenSettings={openSettings} />
      ) : selection.type === 'workbench' ? (
        <Workbench key={selection.page + String(selection.taskId ?? '')} taskId={selection.taskId} onOpenSettings={openSettings} page={selection.page} onQueued={() => void loadCreateTasks()} onPage={(page) => select({ type: 'workbench', page })} />
      ) : isCreateSettings ? (
        <SettingsCenter
          initialModule={selection.type === 'create-settings' ? selection.module : undefined}
          initialTab={selection.type === 'create-settings' ? selection.tab : undefined}
          openRequest={selection}
          feeds={feeds}
          folders={folders}
          prefs={prefs}
          onPrefChange={updatePref}
          onFeedsChanged={() => void loadFeeds()}
          // Server-side changes can flip which buttons the reader shows.
          onSaved={() => void api.config().then(setConfig).catch(() => undefined)}
          onCreateChanged={() => void loadCreateTasks()}
        />
      ) : isCreate ? (
        <CreateHub
          tab={selection.type === 'videos' ? (selection.tab ?? 'all') : 'all'}
          onTab={(tab) => setSelection({ type: 'videos', tab })}
          tasks={createTasks}
          onOpenPage={(page, taskId) => select({ type: 'workbench', page, taskId })}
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
        <div className="flex min-w-0 flex-1 flex-col">
          {selection.type === 'kind' && (
            // 来源类型：侧栏只有一个入口，具体哪一类在这条顶栏里切。
            // 类型多（十几种），换行排开，不出横向滚动条。
            <nav className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-line bg-surface px-3 py-2">
              <span className="mr-1 shrink-0 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
                🧩 来源类型
              </span>
              {kindTabs.map(({ kind, unread }) => (
                <button
                  key={kind}
                  onClick={() => select({ type: 'kind', kind })}
                  className={`flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[13px] transition-colors ${
                    selection.kind === kind
                      ? 'bg-accent text-white'
                      : 'bg-surface-alt text-ink-soft hover:bg-accent/10 hover:text-ink'
                  }`}
                >
                  <FeedIcon kind={kind} size={14} />
                  {KIND_LABEL[kind]}
                  {unread > 0 && (
                    <span className={`text-[11px] ${selection.kind === kind ? 'text-white/80' : 'text-ink-soft'}`}>
                      {unread}
                    </span>
                  )}
                </button>
              ))}
            </nav>
          )}
          <div className="flex min-h-0 flex-1">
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
            onMarkRead={() => void markRead()}
            selected={picked}
            onToggleSelect={togglePick}
            onSelectAll={() => setPicked(new Set(entries.map((e) => e.id)))}
            onClearSelection={() => setPicked(new Set())}
            onOpen={open}
            onToggleStar={toggleStar}
            onLoadMore={loadMore}
            onEntryMenu={onEntryMenu}
          />

          <Reader
            entry={active}
            config={config}
            prefs={prefs}
            onToggleRead={toggleRead}
            onToggleStar={toggleStar}
            onMakeVideo={makeVideo}
            onEnriched={patch}
            onShowHelp={() => setShowHelp(true)}
          />
          </div>
        </div>
      )}

      {showHelp && <ShortcutHelp onClose={() => setShowHelp(false)} />}
      {entryCtx.menu}
      <FeedEditHost />
      {toast && (
        <div className="fixed bottom-6 left-1/2 z-50 -translate-x-1/2 rounded-full bg-accent px-4 py-2 text-sm text-white shadow-lg">
          {toast}
        </div>
      )}
    </div>
  )
}
