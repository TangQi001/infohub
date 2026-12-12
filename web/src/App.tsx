import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type AgentContext,
  type ClientConfig,
  type CreateTask,
  type Entry,
  type EntryNote,
  type EntryQuery,
  type Feed,
  type FeedKind,
  type Folder,
  type FolderDigest,
  type Report,
  type SourceModule,
  KIND_LABEL,
} from './lib/api'
import Sidebar, { type Selection } from './components/Sidebar'
import EntryList from './components/EntryList'
import Reader from './components/Reader'
import NotesList from './components/NotesList'
import FolderDigestView from './components/FolderDigestView'
import AgentPanel from './components/AgentPanel'
import ReportList from './components/ReportList'
import ReportView from './components/ReportView'
import CreateHub from './components/CreateHub'
import { FeedEditHost } from './components/FeedEditDialog'
import { AddSubscriptionHost } from './components/AddSubscription'
import Onboarding from './components/Onboarding'
import SystemOverview from './components/SystemOverview'
import PipelineMap from './components/PipelineMap'
import Workbench from './components/Workbench'
import ShortcutHelp from './components/ShortcutHelp'
import IssueSnap from './components/IssueSnap'
import IssueNotice from './components/IssueNotice'
import { useIssueJobs } from './lib/issueJobs'
import { isPlainHotkey, matchesHotkey } from './lib/hotkey'
import Home from './components/Home'
import DemandRadar from './components/DemandRadar'
import Automations from './components/Automations'
import PluginFrame from './components/PluginFrame'
import DesignGallery from './components/DesignGallery'
import MobileChannelBar from './components/MobileChannelBar'
import SettingsCenter from './components/SettingsCenter'
import StageOverview from './components/StageOverview'
import WorkspaceLauncher from './components/WorkspaceLauncher'
import MemberApp from './components/MemberApp'
import { useAuth } from './components/Auth'
import { isAdmin, isCreator } from './lib/authApi'
import { PublishHub, publishPage } from './lib/extensions'
import FeedIcon from './components/FeedIcon'
import Icon from './components/Icon'
import { useContextMenu } from './components/ContextMenu'
import { entryMenuItems } from './lib/menus'
import { usePrefs, type Mode } from './lib/prefs'
import { usePanels } from './lib/panels'
import ResizablePanel from './components/ResizablePanel'

const PAGE = 50
const AUTO_REFRESH_MS = 5 * 60 * 1000
// A queued report is written by a host-side runner on a 2-minute timer, so the
// page has to poll to notice. Fast enough to feel live, slow enough to be free.
const REPORT_POLL_MS = 15 * 1000

export default function App() {
  const [feeds, setFeeds] = useState<Feed[]>([])
  // 订阅源拉到过一次之后才判断「0 订阅」，免得打开页面时闪一下引导页。
  const [feedsLoaded, setFeedsLoaded] = useState(false)
  const [folders, setFolders] = useState<Folder[]>([])
  const [modules, setModules] = useState<SourceModule[]>([])
  const [config, setConfig] = useState<ClientConfig | null>(null)
  const { prefs, update: updatePref } = usePrefs()
  // 多用户（2026-12-05）：管理员看全部；创作者会员进 CreateHub 时用精简的创作界面（MemberApp）；
  // 免费用户只有阅读器，点创作 / 发布弹会员页。权限真正在后端卡，这里只管入口。
  const { me, openPlan } = useAuth()
  const admin = isAdmin(me)
  const creator = isCreator(me)
  // InfoHub 打开先落在首页；上次停在 CreateHub 的就回到 CreateHub 总览（素材 → 处理 → 制作 → 发布）。
  const [selection, setSelection] = useState<Selection>(() => {
    const params = new URLSearchParams(window.location.search)
    const view = params.get('view')
    if (view === 'automations') return { type: 'automations' }
    if (view === 'demand-radar') return { type: 'demand-radar' }
    if (view?.startsWith('plugin:')) return { type: 'plugin', id: view.slice(7) }
    if (prefs.mode === 'publishhub' && PublishHub) return { type: 'publishhub', page: publishPage(params.get('section')) }
    return prefs.mode === 'createhub' ? { type: 'stages' } : { type: 'all' }
  })
  const [entries, setEntries] = useState<Entry[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  // An entry opened from a daily report may not be in the loaded page at all.
  // Holding it here keeps the reader honest instead of blanking.
  const [pinned, setPinned] = useState<Entry | null>(null)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250)
    return () => window.clearTimeout(timer)
  }, [search])
  const [stats, setStats] = useState<{ total: number; unread: number } | null>(null)
  const [markingRead, setMarkingRead] = useState(false)
  const markingRef = useRef(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const panels = usePanels()
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [showHelp, setShowHelp] = useState(false)
  const [showIssue, setShowIssue] = useState(false)
  const issueJobs = useIssueJobs()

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

  // ---- 笔记视图（收藏 → 我的笔记）--------------------------------------------
  const [starredTab, setStarredTab] = useState<'articles' | 'notes'>('articles')
  const [allNotes, setAllNotes] = useState<EntryNote[]>([])
  const [notesLoading, setNotesLoading] = useState(false)
  const [notesRefreshKey, setNotesRefreshKey] = useState(0)
  const [focusNoteId, setFocusNoteId] = useState<number | null>(null)

  // ---- 文件夹 AI 每日日报 ----------------------------------------------------
  const [folderDigests, setFolderDigests] = useState<FolderDigest[]>([])
  const [activeDigest, setActiveDigest] = useState<FolderDigest | null>(null)
  const [digestGenerating, setDigestGenerating] = useState(false)

  // ---- 右上角全局 AI Agent 助手 ----------------------------------------------
  const [agentOpen, setAgentOpen] = useState(false)
  const [agentQuote, setAgentQuote] = useState<string | null>(null)

  const isHome = selection.type === 'home'
  const noSubs = feedsLoaded && prefs.mode === 'infohub' && !feeds.some((f) => f.external_id !== '__seeded__')
  const isReports = selection.type === 'report'
  const isPain = selection.type === 'pain'
  const isDemandRadar = selection.type === 'demand-radar'
  const isAutomations = selection.type === 'automations'
  const isPlugin = selection.type === 'plugin'
  // 设置中心和系统总览也归在 CreateHub 这一侧：它们都没有条目列表，
  // 沿用 isCreate，加载条目、j/k 快捷键这些逻辑就会一起跳过。
  const isCreateSettings = selection.type === 'create-settings'
  const isSystem = selection.type === 'system'
  // PublishHub 是独立服务，内嵌在主内容区。归到 isCreate 这一侧：它没有条目列表，
  // 走同一条「不加载条目、不绑 j/k」的路径。
  const isPublishHub = selection.type === 'publishhub' && PublishHub != null
  useEffect(() => {
    const url = new URL(window.location.href)
    url.searchParams.set('workspace', prefs.mode)
    if (isDemandRadar || isAutomations) url.searchParams.set('view', selection.type)
    else if (selection.type === 'plugin') url.searchParams.set('view', `plugin:${selection.id}`)
    else url.searchParams.delete('view')
    if (selection.type === 'publishhub') url.searchParams.set('section', selection.page || 'overview')
    else url.searchParams.delete('section')
    window.history.replaceState(null, '', url)
  }, [prefs.mode, selection, isDemandRadar, isAutomations])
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
    isPublishHub ||
    isSystem ||
    isDemandRadar ||
    isAutomations ||
    isPlugin

  const active = useMemo(() => {
    const found = entries.find((e) => e.id === activeId)
    if (found) return found
    return pinned && pinned.id === activeId ? pinned : null
  }, [entries, activeId, pinned])

  const loadFeeds = useCallback(async () => {
    try {
      const [nextFeeds, nextFolders, nextModules] = await Promise.all([
        api.feeds(), api.folders(),
        // 模块拉不到（成员没权限、老服务端）不该连累整个侧栏。
        api.sourceModules().catch(() => [] as SourceModule[]),
      ])
      setFeeds(nextFeeds)
      setFeedsLoaded(true)
      setFolders(nextFolders)
      setModules(nextModules)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])

  const query = useMemo<EntryQuery>(() => {
    const q: EntryQuery = { unreadOnly, search: debouncedSearch.trim() || undefined, limit: PAGE }
    if (selection.type === 'feed') q.feedId = selection.feedId
    if (selection.type === 'folder') q.folder = selection.folder
    if (selection.type === 'module') q.moduleId = selection.moduleId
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
  }, [selection, unreadOnly, debouncedSearch, config])

  const queryRef = useRef(query)
  queryRef.current = query
  const loadedQuery = useRef<EntryQuery | null>(null)
  const listGeneration = useRef(0)
  const moreRequest = useRef<object | null>(null)
  const statsGeneration = useRef(0)
  const refreshStats = useCallback(async () => {
    const generation = ++statsGeneration.current
    try {
      const next = await api.entryStats(query)
      if (queryRef.current === query && generation === statsGeneration.current) setStats(next)
    } catch { /* The list keeps working when a count request fails. */ }
  }, [query])

  const loadEntries = useCallback(async () => {
    if (isReports || isCreate || isHome) return
    const generation = ++listGeneration.current
    moreRequest.current = null
    setLoadingMore(false)
    if (loadedQuery.current !== query) {
      loadedQuery.current = query
      setEntries([])
      setStats(null)
    }
    setLoading(true)
    setError(null)
    void refreshStats()
    try {
      const rows = await api.entries(query)
      if (queryRef.current !== query || generation !== listGeneration.current) return
      setEntries(rows)
      setHasMore(rows.length === PAGE)
    } catch (err) {
      if (queryRef.current === query && generation === listGeneration.current)
        setError(err instanceof Error ? err.message : String(err))
    } finally {
      if (queryRef.current === query && generation === listGeneration.current) setLoading(false)
    }
  }, [query, isReports, isCreate, isHome, refreshStats])

  const entriesRef = useRef(entries)
  entriesRef.current = entries

  const loadMore = useCallback(async () => {
    const current = entriesRef.current
    if (loading || markingRef.current || moreRequest.current || !hasMore || current.length === 0 || isReports || isCreate || isHome) return
    const token = {}
    const generation = listGeneration.current
    moreRequest.current = token
    setLoadingMore(true)
    setError(null)
    try {
      const last = current[current.length - 1]
      const rows = await api.entries({
        ...query, before: last.published_at, beforeId: last.id,
        beforeScore: isPain ? (last.pain_score ?? 0) : undefined,
      })
      if (queryRef.current !== query || generation !== listGeneration.current) return
      setEntries((prev) => {
        const seen = new Set(prev.map((e) => e.id))
        return [...prev, ...rows.filter((r) => !seen.has(r.id))]
      })
      setHasMore(rows.length === PAGE)
    } catch (err) {
      if (queryRef.current === query && generation === listGeneration.current)
        setError(`加载失败，可点击重试：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      if (moreRequest.current === token) {
        moreRequest.current = null
        setLoadingMore(false)
      }
    }
  }, [query, hasMore, loading, isReports, isPain, isCreate, isHome])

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
    setSelection(next === 'createhub' ? { type: 'stages' } : { type: 'all' })
    setActiveId(null)
    setPinned(null)
  }, [prefs.mode, updatePref])

  const switchWorkspace = useCallback((wanted: Mode) => {
    let mode = wanted
    if (!admin && mode !== 'infohub') {
      if (!creator) {
        openPlan('CreateHub 和发布是创作者会员功能')
        return
      }
      // PublishHub 发布中台现在只给管理员；创作者的发布在 CreateHub 的「审核与成片 / 发布记录」里。
      mode = 'createhub'
    }
    updatePref('mode', mode)
    setSelection(mode === 'publishhub' ? {type:'publishhub', page:'overview'} : mode === 'createhub' ? {type:'stages'} : {type:'all'})
    setSidebarOpen(false)
    setActiveId(null)
    setPinned(null)
  }, [updatePref, admin, creator, openPlan])

  const showToast = useCallback((msg: string) => {
    setToast(msg)
    window.setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 5000)
  }, [])

  // ---- 笔记与文件夹日报加载 --------------------------------------------------
  const loadAllNotes = useCallback(async () => {
    setNotesLoading(true)
    try {
      setAllNotes(await api.notes({ limit: 300 }))
    } catch {
      /* 笔记拉取失败不阻塞主流程 */
    } finally {
      setNotesLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAllNotes()
  }, [loadAllNotes])

  useEffect(() => {
    if (selection.type === 'starred') void loadAllNotes()
  }, [selection.type, loadAllNotes])

  const notifyNotesChanged = useCallback(() => {
    setNotesRefreshKey((k) => k + 1)
    void loadAllNotes()
  }, [loadAllNotes])

  const openNote = useCallback(async (note: EntryNote) => {
    setActiveDigest(null)
    setFocusNoteId(note.id)
    try {
      const entry = await api.entry(note.entry_id)
      setPinned(entry)
      setActiveId(entry.id)
    } catch {
      showToast('这篇文章可能已被删除或清理')
    }
  }, [showToast])

  const activeFolder = useMemo(
    () => (selection.type === 'folder' ? folders.find((f) => f.name === selection.folder) ?? null : null),
    [selection, folders],
  )

  const loadFolderDigests = useCallback(async (folderId?: number) => {
    const id = folderId ?? activeFolder?.id
    if (!id) {
      setFolderDigests([])
      return
    }
    try {
      const rows = await api.folderDigests({ folder_id: id, limit: 14 })
      setFolderDigests(rows)
      setActiveDigest((cur) => (cur && cur.folder_id === id ? rows.find((r) => r.id === cur.id) ?? cur : cur))
    } catch {
      /* 分组日报拉取失败不影响文章列表 */
    }
  }, [activeFolder?.id])

  useEffect(() => {
    setActiveDigest(null)
    if (activeFolder?.id) void loadFolderDigests(activeFolder.id)
    else setFolderDigests([])
  }, [activeFolder?.id, loadFolderDigests])

  const digestRunning = useMemo(
    () => folderDigests.some((d) => d.status === 'pending' || d.status === 'running')
      || activeDigest?.status === 'pending' || activeDigest?.status === 'running',
    [folderDigests, activeDigest],
  )
  useEffect(() => {
    if (!digestRunning || !activeFolder?.id) return
    const timer = window.setInterval(() => void loadFolderDigests(activeFolder.id), 3000)
    return () => window.clearInterval(timer)
  }, [digestRunning, activeFolder?.id, loadFolderDigests])

  const generateFolderDigest = useCallback(async (folder: Folder, digestDate?: string) => {
    setDigestGenerating(true)
    try {
      const created = await api.generateFolderDigest(folder.id, digestDate)
      setSelection({ type: 'folder', folder: folder.name })
      setActiveId(null)
      setPinned(null)
      setActiveDigest(created)
      showToast(`已开始生成「${folder.name}」的 AI 每日日报，完成后自动高亮展示`)
      void loadFolderDigests(folder.id)
    } catch (err) {
      showToast(`生成日报失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setDigestGenerating(false)
    }
  }, [showToast, loadFolderDigests])

  const toggleFolderDigest = useCallback(async (folder: Folder) => {
    const next = !folder.daily_digest_enabled
    try {
      await api.updateFolder(folder.id, { daily_digest_enabled: next })
      await loadFeeds()
      if (next) {
        showToast(`已开启「${folder.name}」每日 AI 日报，正在生成今日日报…`)
        await generateFolderDigest({ ...folder, daily_digest_enabled: true })
      } else {
        showToast(`已关闭「${folder.name}」每日 AI 日报`)
      }
    } catch (err) {
      showToast(`设置失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }, [loadFeeds, showToast, generateFolderDigest])

  const openAskAI = useCallback((quote?: string) => {
    if (quote) setAgentQuote(quote)
    setAgentOpen(true)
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
    const label = {infohub:'InfoHub',createhub:'CreateHub',publishhub:'PublishHub'}[prefs.mode]
    document.title = prefs.mode === 'infohub' && totalUnread > 0 ? `(${totalUnread}) ${label}` : label
  }, [totalUnread, prefs.mode])

  // Patch one entry in place instead of refetching the list -- refetching while
  // "unread only" is on would yank the row out from under the reader.
  const patch = useCallback((id: number, changes: Partial<Entry>) => {
    setEntries((prev) => prev.map((e) => (e.id === id ? { ...e, ...changes } : e)))
    setPinned((prev) => (prev && prev.id === id ? { ...prev, ...changes } : prev))
  }, [])

  const markReadOnOpen = prefs.markReadOnOpen
  const open = useCallback(
    async (entry: Entry) => {
      setActiveDigest(null)
      setFocusNoteId(null)
      setActiveId(entry.id)
      if (!markReadOnOpen || entry.is_read) return
      patch(entry.id, { is_read: true })
      try {
        await api.update(entry.id, { is_read: true })
        void loadFeeds()
        void refreshStats()
      } catch {
        patch(entry.id, { is_read: false })
      }
    },
    [patch, loadFeeds, markReadOnOpen, refreshStats],
  )

  // 列表滚动时自动标已读：先本地改，再一次性提交；失败就还原。
  const scrollRead = useCallback(
    async (ids: number[]) => {
      const fresh = ids.filter((id) => entriesRef.current.some((e) => e.id === id && !e.is_read))
      if (!fresh.length) return
      const done = new Set(fresh)
      setEntries((prev) => prev.map((e) => (done.has(e.id) ? { ...e, is_read: true } : e)))
      setPinned((prev) => (prev && done.has(prev.id) ? { ...prev, is_read: true } : prev))
      try {
        await api.markRead(fresh)
        void loadFeeds()
        void refreshStats()
      } catch {
        setEntries((prev) => prev.map((e) => (done.has(e.id) ? { ...e, is_read: false } : e)))
      }
    },
    [loadFeeds, refreshStats],
  )

  const toggleRead = useCallback(
    async (entry: Entry) => {
      const next = !entry.is_read
      patch(entry.id, { is_read: next })
      try {
        await api.update(entry.id, { is_read: next })
        void loadFeeds()
        void refreshStats()
      } catch {
        patch(entry.id, { is_read: !next })
      }
    },
    [patch, loadFeeds, refreshStats],
  )

  const toggleStar = useCallback(
    async (entry: Entry) => {
      const next = !entry.is_starred
      patch(entry.id, { is_starred: next })
      try {
        const updated = await api.update(entry.id, { is_starred: next })
        // The server enqueues CreateHub material on this edge; surface it so
        // the star visibly did something beyond turning gold.
        void refreshStats()
        if (updated.create_task) {
          showToast('已收藏，并加入 CreateHub 视频生成队列 🎬')
        }
      } catch {
        patch(entry.id, { is_starred: !next })
      }
    },
    [patch, showToast, refreshStats],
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

  const markRead = useCallback(async () => {
    if (markingRef.current || loading || search.trim() !== debouncedSearch.trim() || loadedQuery.current !== query) return
    markingRef.current = true
    setMarkingRead(true)
    const ids = picked.size ? [...picked] : null
    try {
      const { updated } = ids ? await api.markRead(ids) : await api.markQueryRead(query)
      if (queryRef.current === query) {
        const done = ids ? new Set(ids) : null
        setEntries((list) => list.map((e) => (!done || done.has(e.id) ? { ...e, is_read: true } : e)))
        setPinned((entry) => entry && entries.some((e) => e.id === entry.id) && (!done || done.has(entry.id))
          ? { ...entry, is_read: true } : entry)
        setPicked(new Set())
        if (query.unreadOnly) {
          const opened = entries.find((e) => e.id === activeId)
          if (opened) setPinned({ ...opened, is_read: !done || done.has(opened.id) || opened.is_read })
          await loadEntries()
        } else void refreshStats()
      }
      showToast(`已将 ${updated} 篇文章标为已读${ids ? '（勾选项）' : '（当前筛选的全部文章）'}`)
      await loadFeeds()
    } catch (err) {
      showToast(`标记失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      markingRef.current = false
      setMarkingRead(false)
    }
  }, [picked, query, entries, activeId, loadEntries, refreshStats, loadFeeds, showToast, loading, search, debouncedSearch])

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
  const setCollapsed = useCallback((names: string[]) => updatePref('collapsedFolders', names), [updatePref])

  // ---- keyboard ----------------------------------------------------------
  const activeIdRef = useRef(activeId)
  activeIdRef.current = activeId
  const isReportsRef = useRef(isReports)
  isReportsRef.current = isReports
  const isCreateRef = useRef(isCreate || isHome)
  isCreateRef.current = isCreate || isHome

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      // 原生 dialog 之外，手写的遮罩层（会员页、账号、编辑源…）打开时也别让 j/k/m/s 落到列表上。
      if (document.querySelector(':is(dialog[open], [role="dialog"], [aria-modal="true"], .fixed.inset-0):not([data-shortcut-help])')) return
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

  // 快速创建 GitHub Issue 的全局快捷键（设置中心可改）。带修饰键的组合在输入框里也生效；
  // 单键组合在输入框里让路，免得打字时弹窗。
  useEffect(() => {
    const hotkey = prefs.issueHotkey
    if (!hotkey) return
    const onKey = (ev: KeyboardEvent) => {
      if (!matchesHotkey(ev, hotkey)) return
      if (isPlainHotkey(hotkey) && (ev.target as HTMLElement | null)?.closest('input, textarea, select, [contenteditable="true"]')) return
      ev.preventDefault()
      setShowHelp(false)
      setShowIssue(true)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [prefs.issueHotkey])

  const issueContext = useMemo(() => {
    const lines = [`页面：${window.location.href}`]
    if (active) lines.push(`正在看：${active.title}${active.url ? `（${active.url}）` : ''}`)
    return lines.join('\n')
  }, [active, showIssue]) // eslint-disable-line react-hooks/exhaustive-deps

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
    if (!admin) {
      // 插件（日报、痛点、需求雷达、自动化、数据插件）有没有权限由后端插件列表决定，入口只在有权限时出现。
      const reader = ['home', 'all', 'feed', 'folder', 'module', 'kind', 'starred', 'create-settings',
        'report', 'pain', 'demand-radar', 'automations', 'plugin'].includes(next.type)
      if (next.type === 'system') return
      if (!reader) {
        if (!creator) {
          openPlan('CreateHub 和发布是创作者会员功能')
          return
        }
        updatePref('mode', 'createhub')
        setSidebarOpen(false)
        return
      }
      if (next.type !== 'create-settings') updatePref('mode', 'infohub')
      setSelection(next)
      setSidebarOpen(false)
      setActiveId(null)
      setPinned(null)
      return
    }
    if (next.type === 'publishhub') updatePref('mode', 'publishhub')
    else if (['home','all','feed','folder','module','kind','starred','report','pain','demand-radar','automations','plugin'].includes(next.type)) updatePref('mode', 'infohub')
    // 设置中心按当前工作区显示那一块的设置（2026-12-03），打开它不切工作区。
    else if (prefs.mode === 'publishhub' && next.type !== 'create-settings') updatePref('mode', 'createhub')
    setSelection(next)
    setSidebarOpen(false)
    setActiveId(null)
    setPinned(null)
    setActiveDigest(null)
    setFocusNoteId(null)
  }, [prefs.mode, updatePref, admin, creator, openPlan])

  // 会员过期 / 免费用户带着上次的 CreateHub 状态进来：退回阅读器。
  useEffect(() => {
    if (!admin && !creator && prefs.mode !== 'infohub') {
      updatePref('mode', 'infohub')
      setSelection({ type: 'all' })
    }
  }, [admin, creator, prefs.mode, updatePref])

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
  // 审美专栏：选中的源全是 design 类（分组、单个源或「来源类型 → 审美」）就换成图片墙。
  const isDesign = useMemo(() => {
    if (selection.type === 'kind') return selection.kind === 'design'
    if (selection.type === 'feed') return feedById.get(selection.feedId)?.kind === 'design'
    if (selection.type === 'folder') {
      const inFolder = feeds.filter((f) => f.folder === selection.folder)
      return inFolder.length > 0 && inFolder.every((f) => f.kind === 'design')
    }
    if (selection.type === 'module') {
      const inModule = feeds.filter((f) => f.module_id === selection.moduleId)
      return inModule.length > 0 && inModule.every((f) => f.kind === 'design')
    }
    return false
  }, [selection, feeds, feedById])
  // 图片墙顶上的站点切换：在某个模块里看，就只列这个模块的站点。
  const galleryFeeds = useMemo(() => {
    const moduleId = selection.type === 'module' ? selection.moduleId
      : selection.type === 'feed' ? feedById.get(selection.feedId)?.module_id : null
    return moduleId ? feeds.filter((f) => f.module_id === moduleId) : feeds
  }, [selection, feeds, feedById])
  const selectDesignFeed = useCallback((feedId: number | null) => {
    if (feedId != null) { select({ type: 'feed', feedId }); return }
    const current = selection.type === 'feed' ? feedById.get(selection.feedId) : null
    if (current?.module_id) select({ type: 'module', moduleId: current.module_id })
    else if (current?.folder) select({ type: 'folder', folder: current.folder })
    else if (selection.type === 'feed') select({ type: 'kind', kind: 'design' })
  }, [select, selection, feedById])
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

  const agentContext = useMemo<AgentContext>(() => {
    const activeFeed = selection.type === 'feed'
      ? feedById.get(selection.feedId)
      : active ? feedById.get(active.feed_id) : undefined
    const resolvedFolder = activeFolder
      ?? (activeFeed?.folder ? folders.find((f) => f.name === activeFeed.folder) ?? null : null)
    const view = selection.type === 'starred' && starredTab === 'notes' ? 'starred_notes' : selection.type
    return {
      workspace: prefs.mode,
      view,
      folder_id: resolvedFolder?.id,
      folder_name: resolvedFolder?.name ?? activeFeed?.folder ?? (selection.type === 'folder' ? selection.folder : undefined),
      feed_id: activeFeed?.id,
      feed_title: activeFeed?.title,
      entry_id: active?.id,
      entry_title: active ? (active.title_translated || active.title) : undefined,
      digest_id: activeDigest?.id,
      digest_date: activeDigest?.digest_date,
    }
  }, [selection, starredTab, prefs.mode, activeFolder, active, activeDigest, feedById, folders])

  const agentPage = useMemo(() => {
    if (selection.type === 'starred') return starredTab === 'notes' ? 'starred_notes' : 'starred'
    if (selection.type === 'home') return 'home'
    if (selection.type === 'report') return 'report'
    if (prefs.mode === 'createhub') return 'createhub'
    if (prefs.mode === 'publishhub') return 'publishhub'
    return 'reader'
  }, [selection.type, starredTab, prefs.mode])

  const onAgentMutated = useCallback(() => {
    void loadFeeds()
    void loadEntries()
    notifyNotesChanged()
    if (activeFolder?.id) void loadFolderDigests(activeFolder.id)
    if (isCreate) void loadCreateTasks()
  }, [loadFeeds, loadEntries, notifyNotesChanged, activeFolder?.id, loadFolderDigests, isCreate, loadCreateTasks])

  if (!admin && creator && prefs.mode !== 'infohub') {
    return <MemberApp onBack={() => switchWorkspace('infohub')} />
  }

  return (
    <div className="app-shell flex h-full min-w-0 text-[14px]">

      {sidebarOpen && <button aria-label="关闭导航" className="fixed inset-0 z-30 bg-black/30 lg:hidden" onClick={() => setSidebarOpen(false)} />}
      <div className={`sidebar-shell ${sidebarOpen ? 'flex' : 'hidden'} fixed inset-y-0 left-0 z-40 lg:static lg:flex`}>
      <ResizablePanel id="navigation" label="导航" width={panels.widths.navigation} collapsed={panels.layout.navigation.collapsed} onWidth={width => panels.update('navigation', { width })} onExpand={() => panels.update('navigation', { collapsed: false })}>
      <Sidebar
        onCollapse={() => { if (window.matchMedia('(min-width:1024px)').matches) panels.toggle('navigation'); else setSidebarOpen(false) }}
        mode={prefs.mode}
        onToggleMode={toggleMode}
        onWorkspace={switchWorkspace}
        feeds={feeds}
        folders={folders}
        selection={selection}
        config={config}
        collapsed={prefs.collapsedFolders}
        createCounts={createCounts}
        onToggleCollapse={toggleCollapse}
        onSetCollapsed={setCollapsed}
        modules={modules}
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
        onToggleFolderDigest={(folder) => void toggleFolderDigest(folder)}
        onGenerateFolderDigest={(folder) => void generateFolderDigest(folder)}
      />
      </ResizablePanel>
      </div>
      <main className="workspace-main flex min-w-0 flex-1 flex-col overflow-hidden">

        <div className="workspace-content flex min-h-0 min-w-0 flex-1 overflow-hidden">
        <div className="relative flex min-h-0 min-w-0 flex-1 overflow-hidden">
      <WorkspaceLauncher mode={prefs.mode} theme={prefs.theme} onMode={switchWorkspace} onSelect={select} admin={admin} creator={creator}
        onTheme={() => updatePref('theme', prefs.theme === 'dark' ? 'light' : 'dark')}
        onSidebar={() => { if (window.matchMedia('(min-width:1024px)').matches) panels.toggle('navigation'); else setSidebarOpen(v => !v) }}
        lastKind={(prefs.lastKind as FeedKind | null) ?? null} hidden={prefs.sidebarHidden} painEnabled={config?.pain_enabled ?? false}
        agentOpen={agentOpen} onToggleAgent={() => setAgentOpen((v) => !v)} />
      {noSubs && (isHome || selection.type === 'all') ? (
        <Onboarding />
      ) : isHome ? (
        <Home
          hidden={prefs.homeHidden}
          onSelect={select}
          onOpenEntry={(id, where) => void openEntryById(id, where)}
          onOpenSettings={openSettings}
          onOpenCreate={openCreate}
        />
      ) : isAutomations ? (
        <Automations onTokens={() => openSettings('developer', 'tokens')} />
      ) : isDemandRadar ? (
        <DemandRadar />
      ) : selection.type === 'plugin' ? (
        <PluginFrame key={selection.id} id={selection.id} />
      ) : isStages ? (
        <StageOverview onSelect={select} />
      ) : isSystem ? (
        <SystemOverview onOpenSettings={openSettings} />
      ) : isPipeline ? (
        <PipelineMap onOpenSettings={openSettings} />
      ) : isPublishHub && PublishHub ? (
        <PublishHub page={selection.type === 'publishhub' ? selection.page || 'overview' : 'overview'}
          onPage={(page: string) => select({type:'publishhub', page})} onCreate={openCreate}
          onReadReport={(feedId: number, entryId?: number) => { select({type:'feed', feedId}); void loadFeeds(); if (entryId) void openEntryById(entryId, 'feed') }} />
      ) : selection.type === 'workbench' ? (
        <Workbench key={selection.page + String(selection.taskId ?? '')} taskId={selection.taskId} onOpenSettings={openSettings} page={selection.page} onQueued={() => void loadCreateTasks()} onPage={(page) => select({ type: 'workbench', page })} />
      ) : isCreateSettings ? (
        <SettingsCenter
          initialModule={selection.type === 'create-settings' ? selection.module : undefined}
          initialTab={selection.type === 'create-settings' ? selection.tab : undefined}
          openRequest={selection}
          feeds={feeds}
          folders={folders}
          modules={modules}
          workspace={prefs.mode}
          config={config}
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
        <div className="reports-workspace flex min-h-0 min-w-0 flex-1">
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
        </div>
      ) : (
        <div className="flex min-w-0 flex-1 flex-col">
          {selection.type === 'kind' && (
            // 来源类型：侧栏只有一个入口，具体哪一类在这条顶栏里切。
            // 类型多（十几种），换行排开，不出横向滚动条。
            <nav className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-line bg-surface px-3 py-2">
              <span className="mr-1 shrink-0 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
                <Icon name="panels" size={13} className="mr-1 inline" /> 来源类型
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
          {isDesign ? (
            <DesignGallery
              top={<MobileChannelBar feeds={feeds} folders={folders} modules={modules} selection={selection} onSelect={select}
                onOpenNav={() => setSidebarOpen(true)} />}
              entries={entries}
              feeds={galleryFeeds}
              activeFeedId={selection.type === 'feed' ? selection.feedId : null}
              active={active}
              loading={loading}
              loadingMore={loadingMore}
              hasMore={hasMore}
              error={error}
              unreadOnly={Boolean(query.unreadOnly)}
              stats={stats}
              onToggleUnreadOnly={() => setUnreadOnly((v) => !v)}
              onRefresh={() => void loadEntries()}
              onLoadMore={loadMore}
              onSelectFeed={selectDesignFeed}
              onOpen={open}
              onClose={() => setActiveId(null)}
              onToggleStar={toggleStar}
              onEntryMenu={onEntryMenu}
            />
          ) : (
          <div className={`reader-layout flex min-h-0 min-w-0 flex-1 ${active || activeDigest ? 'has-active-entry' : ''}`}>
          <ResizablePanel id="articles" label={selection.type === 'starred' && starredTab === 'notes' ? '笔记' : '文章'} width={panels.widths.articles} collapsed={panels.layout.articles.collapsed} onWidth={width => panels.update('articles', { width })} onExpand={() => panels.update('articles', { collapsed: false })}>
          {selection.type === 'starred' && starredTab === 'notes' ? (
            <NotesList
              notes={allNotes}
              loading={notesLoading}
              activeEntryId={activeId}
              activeNoteId={focusNoteId}
              starredCount={stats?.total}
              onSwitchToArticles={() => setStarredTab('articles')}
              onOpenNote={(note) => void openNote(note)}
              onChanged={notifyNotesChanged}
              onCollapse={() => panels.toggle('articles')}
            />
          ) : (
            <EntryList
              onCollapse={() => panels.toggle('articles')}
              channels={{ folders, modules, selection, onSelect: select, onOpenNav: () => setSidebarOpen(true) }}
              entries={entries}
              feeds={feeds}
              activeId={activeId}
              loading={loading || search.trim() !== debouncedSearch.trim()}
              loadingMore={loadingMore}
              hasMore={hasMore}
              error={error}
              stats={stats}
              query={query}
              markingRead={markingRead}
              unreadOnly={Boolean(query.unreadOnly)}
              search={search}
              onSearch={setSearch}
              onToggleUnreadOnly={() => setUnreadOnly((v) => !v)}
              onRefresh={() => {
                void loadEntries()
                if (activeFolder?.id) void loadFolderDigests(activeFolder.id)
              }}
              onMarkRead={() => void markRead()}
              onScrollRead={prefs.markReadOnScroll ? (ids) => void scrollRead(ids) : undefined}
              selected={picked}
              onToggleSelect={togglePick}
              onSelectAll={() => setPicked(new Set(entries.map((e) => e.id)))}
              onClearSelection={() => setPicked(new Set())}
              onOpen={open}
              onToggleStar={toggleStar}
              onLoadMore={loadMore}
              onEntryMenu={onEntryMenu}
              starredSwitch={selection.type === 'starred' ? { notesCount: allNotes.length, onSwitchToNotes: () => setStarredTab('notes') } : undefined}
              folderDigests={activeFolder ? {
                folder: activeFolder,
                digests: folderDigests,
                activeDigestId: activeDigest?.id ?? null,
                generating: digestGenerating || digestRunning,
                onSelectDigest: (d) => {
                  setActiveId(null)
                  setPinned(null)
                  setFocusNoteId(null)
                  setActiveDigest(d)
                },
                onGenerate: () => void generateFolderDigest(activeFolder),
              } : undefined}
            />
          )}
          </ResizablePanel>
          {activeDigest && !active ? (
            <FolderDigestView
              digest={activeDigest}
              busy={digestGenerating}
              onBack={() => setActiveDigest(null)}
              onRegenerate={(folderId, day) => {
                const f = folders.find((x) => x.id === folderId)
                if (f) void generateFolderDigest(f, day)
              }}
              onOpenEntry={(entryId) => {
                setActiveDigest(null)
                void openEntryById(entryId)
              }}
              onAskAI={() => openAskAI()}
            />
          ) : (
            <Reader
              key={active?.id ?? 'empty'}
              onBack={() => setActiveId(null)}
              entry={active}
              config={config}
              prefs={prefs}
              notesRefreshKey={notesRefreshKey}
              focusNoteId={focusNoteId}
              onToggleRead={toggleRead}
              onToggleStar={toggleStar}
              onMakeVideo={makeVideo}
              onEnriched={patch}
              onNotesChanged={notifyNotesChanged}
              onAskAI={openAskAI}
              onShowHelp={() => setShowHelp(true)}
            />
          )}
          </div>
          )}
        </div>
      )}
        </div>

      {agentOpen && (
        <AgentPanel
          page={agentPage}
          context={agentContext}
          selectedQuote={agentQuote}
          onClearQuote={() => setAgentQuote(null)}
          onMutated={onAgentMutated}
          onClose={() => setAgentOpen(false)}
        />
      )}

        </div>
      </main>

      {showHelp && <ShortcutHelp onClose={() => setShowHelp(false)} issueHotkey={prefs.issueHotkey} />}
      {showIssue && <IssueSnap context={issueContext} onClose={() => setShowIssue(false)} onOpenSettings={() => openSettings('github', 'issue')} onQueue={issueJobs.queue} />}
      <IssueNotice notice={issueJobs.notice} onRetry={(p) => { void issueJobs.queue(p) }} onDismiss={issueJobs.dismiss} />
      {entryCtx.menu}
      <FeedEditHost />
      <AddSubscriptionHost folders={folders} config={config} onChanged={() => { void loadFeeds(); void loadEntries() }} />
      {toast && (
        <div role="status" className="app-toast fixed bottom-6 left-1/2 z-50 -translate-x-1/2 rounded-xl bg-accent px-4 py-3 text-sm text-white shadow-lg">
          {toast}
        </div>
      )}
    </div>
  )
}
