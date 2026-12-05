import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, CHANNEL_KINDS, KIND_LABEL, type ChannelKindGroup, type ClientConfig, type SourceModule, type Feed, type FeedKind, type Folder, type Preset } from '../lib/api'
import FeedIcon from './FeedIcon'
import Modal from './Modal'
import Icon, { HubMark, SymbolIcon } from './Icon'
import { AccountButton, useAuth } from './Auth'
import { isAdmin } from '../lib/authApi'
import { useContextMenu } from './ContextMenu'
import { feedMenuItems, groupMenuItems } from '../lib/menus'
import type { Mode, Theme } from '../lib/prefs'
import { PUBLISH_PAGES, type PublishPage } from '../lib/publishhubApi'
import { WORKSPACES } from './WorkspaceLauncher'
import { DATA_PAGES, lastDataPage, type WorkbenchPage } from './Workbench'
import type { VideoTab } from './CreateHub'

export type Selection =
  | { type: 'home' }
  | { type: 'all' }
  | { type: 'starred' }
  | { type: 'report' }
  | { type: 'pain' }
  | { type: 'demand-radar' }
  | { type: 'automations' }
  /** CreateHub 的视频页：素材、日报、教程、上传、文件做的视频都在这一页，tab 是顶上的横向标签。 */
  | { type: 'videos'; tab?: VideoTab }
  /** CreateHub 工作台（2026-10-03）：上传素材、素材库、审核与成片、出片引擎。 */
  | { type: 'workbench'; page: WorkbenchPage; taskId?: number }
  /** 设置中心；module 指定打开哪个模块。 */
  | { type: 'create-settings'; module?: string; tab?: string }
  /** CreateHub 总览（2026-10-10）：素材 → 处理 → 制作 → 发布 四个阶段各有多少、卡在哪。 */
  | { type: 'stages' }
  | { type: 'pipeline' }
  /** PublishHub（2026-10-31）：独立发布中台，内嵌在主内容区。 */
  | { type: 'publishhub'; page?: PublishPage }
  | { type: 'system' }
  | { type: 'kind'; kind: FeedKind }
  | { type: 'folder'; folder: string }
  /** 「信息渠道」里自建的模块（2026-12-03）：只看这个模块里的网站。 */
  | { type: 'module'; moduleId: number }
  | { type: 'feed'; feedId: number }

/** 侧栏里可以在 设置中心 → 界面模块 关掉的那几块。首页、全部、分组一直在。 */
export const SIDEBAR_MODULES: { id: string; icon: string; label: string; hint: string }[] = [
  { id: 'report', icon: '📰', label: '日报', hint: '每日日报入口' },
  { id: 'pain', icon: '🎯', label: '痛点雷达', hint: '痛点打分开着时才有' },
  { id: 'starred', icon: '⭐', label: '收藏', hint: '收藏的文章' },
  { id: 'kinds', icon: '🧩', label: '来源类型', hint: '按 RSS / Reddit / HN … 分类浏览，顶栏切换类型' },
  { id: 'favorites', icon: '★', label: '常用源', hint: '右键「设为常用」的源，钉在分组上面' },
]

interface Props {
  onCollapse?: () => void
  mode: Mode
  onToggleMode: () => void
  onWorkspace: (mode: Mode) => void
  feeds: Feed[]
  folders: Folder[]
  selection: Selection
  config: ClientConfig | null
  collapsed: string[]
  /** 一键全部折叠 / 全部展开：传要折叠的分组名（空数组 = 全部展开）。 */
  onSetCollapsed: (names: string[]) => void
  /** 自建的信息渠道模块（审美网站等）。 */
  modules: SourceModule[]
  /** 视频队列里排着和正在做的条数。 */
  createCounts: { active: number }
  onToggleCollapse: (folder: string) => void
  onSelect: (s: Selection) => void
  onChanged: () => void
  telegramEnabled: boolean
  theme: Theme
  onCycleTheme: () => void
  onOpenSettings: () => void
  /** 设置中心 → 界面模块 里关掉的侧栏模块 id。 */
  hidden: string[]
  /** 「来源类型」上次看的类型，点进去接着看。 */
  lastKind: FeedKind | null
}

const THEME_NAME: Record<Theme, string> = { light: '浅色', dark: '深色', system: '跟随系统' }

/** The bucket for feeds with no group. Not a Folder row -- it has no identity to
 *  rename, reorder or delete, it is just "the rest". */
const UNGROUPED = '未分组'

const ICON_CHOICES = { '📁': '文件夹', '🤖': 'AI', '💡': '灵感', '📈': '趋势', '🛠️': '工具', '🎯': '目标', '📰': '文章', '🎬': '视频', '💰': '财经', '🌍': '全球', '🔥': '热点', '🎨': '设计', '🧩': '模块', '📷': '图片' }

function same(a: Selection, b: Selection): boolean {
  if (a.type !== b.type) return false
  if (a.type === 'feed' && b.type === 'feed') return a.feedId === b.feedId
  if (a.type === 'folder' && b.type === 'folder') return a.folder === b.folder
  if (a.type === 'module' && b.type === 'module') return a.moduleId === b.moduleId
  if (a.type === 'kind' && b.type === 'kind') return a.kind === b.kind
  if (a.type === 'publishhub' && b.type === 'publishhub') return (a.page || 'overview') === (b.page || 'overview')
  if (a.type === 'workbench' && b.type === 'workbench') return a.page === b.page
  return true
}

type Drag = { kind: 'feed'; id: number } | { kind: 'folder'; id: number }

export default function Sidebar({
  mode, onToggleMode, onWorkspace, feeds, folders, selection, config, collapsed, createCounts,
  onToggleCollapse, onSetCollapsed, modules, onSelect, onChanged, telegramEnabled, theme, onCycleTheme, onOpenSettings,
  hidden,
  onCollapse,
}: Props) {
  const ctx = useContextMenu()
  // 多用户（2026-12-05）：日报、痛点、需求雷达、自动化、系统总览只给管理员。
  const admin = isAdmin(useAuth().me)
  const shown = (id: string) => !hidden.includes(id) && (admin || !['report', 'pain'].includes(id))
  const [adding, setAdding] = useState(false)
  const [addingGroup, setAddingGroup] = useState(false)
  const [editing, setEditing] = useState<Drag | null>(null)
  const [busy, setBusy] = useState(false)

  const visible = useMemo(() => feeds.filter((f) => f.external_id !== '__seeded__'), [feeds])

  // Drag state. The payload lives in a ref because dataTransfer is unreadable
  // during dragover in most browsers (security: you may only read it on drop),
  // and the drop indicator needs to know what is being dragged before then.
  const dragRef = useRef<Drag | null>(null)
  const [dropHint, setDropHint] = useState<string | null>(null)

  // Local ordering, so a drop lands instantly instead of after a round trip.
  // Re-synced whenever the server's copy changes.
  const [order, setOrder] = useState<{ folders: Folder[]; feeds: Feed[] }>({ folders, feeds: visible })
  useEffect(() => {
    setOrder({ folders, feeds: visible })
  }, [folders, visible])

  // Annotated rather than inferred: without it the ternary at the end produces a
  // union of two array types, and TypeScript refuses to call .map on that.
  const groups = useMemo<{ folder: Folder | null; feeds: Feed[] }[]>(() => {
    const byName = new Map<string, Feed[]>()
    for (const f of order.feeds) {
      const key = f.folder || UNGROUPED
      const list = byName.get(key)
      if (list) list.push(f)
      else byName.set(key, [f])
    }
    for (const list of byName.values()) {
      list.sort((a, b) => a.sort_order - b.sort_order || a.title.localeCompare(b.title))
    }
    const named = [...order.folders]
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
      .map((folder) => ({ folder, feeds: byName.get(folder.name) ?? [] }))

    const loose = byName.get(UNGROUPED) ?? []
    // "Ungrouped" is only worth a row when something is in it.
    return loose.length ? [...named, { folder: null, feeds: loose }] : named
  }, [order])

  const favorites = useMemo(
    () => visible.filter((f) => f.is_favorite).sort((a, b) => a.title.localeCompare(b.title)),
    [visible],
  )

  /** 右键一个源：和滴答清单一样，换分组、设常用、暂停、删除都在这儿。 */
  const openFeedMenu = (ev: React.MouseEvent, feed: Feed) => {
    // 拖动中途不弹菜单，不然松手时菜单和放置提示会叠在一起。
    if (dragRef.current) return
    ctx.open(
      ev,
      feedMenuItems(feed, {
        folders: order.folders,
        onChanged,
        onShow: () => onSelect({ type: 'feed', feedId: feed.id }),
        onEdit: () => setEditing({ kind: 'feed', id: feed.id }),
      }),
      feed.title,
    )
  }

  const rowClass = (selected: boolean) =>
    `nav-row ${selected ? 'is-active' : ''} group/row flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
      selected ? 'bg-accent/12 text-accent font-medium' : 'hover:bg-surface-alt'
    }`

  // ---- drag & drop -------------------------------------------------------
  const endDrag = useCallback(() => {
    dragRef.current = null
    setDropHint(null)
  }, [])

  const dropFeedInto = useCallback(
    async (feedId: number, folderName: string | null, beforeFeedId: number | null) => {
      const moving = order.feeds.find((f) => f.id === feedId)
      if (!moving) return

      const target = folderName === UNGROUPED ? null : folderName
      const siblings = order.feeds
        .filter((f) => (f.folder || null) === target && f.id !== feedId)
        .sort((a, b) => a.sort_order - b.sort_order || a.title.localeCompare(b.title))

      const at = beforeFeedId == null ? siblings.length : siblings.findIndex((f) => f.id === beforeFeedId)
      const next = [...siblings]
      next.splice(at < 0 ? siblings.length : at, 0, { ...moving, folder: target })

      setOrder((prev) => ({
        ...prev,
        feeds: prev.feeds.map((f) => {
          const index = next.findIndex((n) => n.id === f.id)
          return index >= 0 ? { ...f, folder: target, sort_order: index } : f
        }),
      }))

      setBusy(true)
      try {
        await api.reorderFeeds(target, next.map((f) => f.id))
        onChanged()
      } catch {
        onChanged() // resync from the server; the optimistic order was a guess
      } finally {
        setBusy(false)
      }
    },
    [order.feeds, onChanged],
  )

  const dropFolderBefore = useCallback(
    async (folderId: number, beforeFolderId: number | null) => {
      const current = [...order.folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
      const moving = current.find((f) => f.id === folderId)
      if (!moving) return
      const rest = current.filter((f) => f.id !== folderId)
      const at = beforeFolderId == null ? rest.length : rest.findIndex((f) => f.id === beforeFolderId)
      rest.splice(at < 0 ? rest.length : at, 0, moving)

      setOrder((prev) => ({
        ...prev,
        folders: rest.map((f, index) => ({ ...f, sort_order: index })),
      }))
      setBusy(true)
      try {
        await api.reorderFolders(rest.map((f) => f.id))
        onChanged()
      } catch {
        onChanged()
      } finally {
        setBusy(false)
      }
    },
    [order.folders, onChanged],
  )

  const onFeedDrop = useCallback(
    (ev: React.DragEvent, feed: Feed) => {
      ev.preventDefault()
      ev.stopPropagation()
      const drag = dragRef.current
      endDrag()
      if (!drag) return
      if (drag.kind === 'folder') return
      if (drag.id === feed.id) return
      void dropFeedInto(drag.id, feed.folder ?? UNGROUPED, feed.id)
    },
    [dropFeedInto, endDrag],
  )

  const onGroupDrop = useCallback(
    (ev: React.DragEvent, folder: Folder | null) => {
      ev.preventDefault()
      ev.stopPropagation()
      const drag = dragRef.current
      endDrag()
      if (!drag) return
      if (drag.kind === 'feed') {
        void dropFeedInto(drag.id, folder ? folder.name : null, null)
      } else if (folder && drag.id !== folder.id) {
        void dropFolderBefore(drag.id, folder.id)
      }
    },
    [dropFeedInto, dropFolderBefore, endDrag],
  )

  const allowDrop = (ev: React.DragEvent, hint: string) => {
    if (!dragRef.current) return
    ev.preventDefault()
    ev.dataTransfer.dropEffect = 'move'
    setDropHint(hint)
  }

  return (
    <aside className="app-sidebar flex w-64 shrink-0 flex-col" aria-label="工作空间导航">
      <div className="sidebar-brand flex items-center justify-between px-4 py-3.5">
        {/* The brand is the mode switch: one click moves between the reader
            and the video workbench, and the choice persists per browser. */}
        <button
          onClick={() => onWorkspace(mode)}
          className="flex items-center gap-2.5 text-base font-semibold tracking-tight transition-colors hover:text-accent"
          title="返回当前工作区"
        >
          <HubMark size={29} /><span>{WORKSPACES.find(w => w.id === mode)?.name}<span className="brand-caption">{WORKSPACES.find(w => w.id === mode)?.description}</span></span>
        </button>
        <div className="flex items-center gap-1">
        {mode === 'infohub' && (
          <button
            onClick={() => setAdding(true)}
            aria-haspopup="dialog"
            aria-expanded={adding}
            className="rounded-md px-2 py-1 text-lg leading-none text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="添加订阅源"
          >
            <Icon name="plus" size={17} />
          </button>
        )}
        {onCollapse && <button className="panel-collapse-button" onClick={onCollapse} aria-label="收起导航" title="收起导航"><Icon name="back" size={15} /></button>}
        </div>
      </div>

      {mode === 'publishhub' ? (
        <nav className="sidebar-nav flex-1 overflow-y-auto text-sm" aria-label="PublishHub 导航">
          {PUBLISH_PAGES.map(p => <button key={p.id} className={rowClass(selection.type === 'publishhub' && (selection.page || 'overview') === p.id)} onClick={() => onSelect({type:'publishhub', page:p.id})}><Icon name={p.icon} size={18}/><span>{p.label}</span></button>)}
        </nav>
      ) : mode === 'createhub' ? (
        // CreateHub 按「素材 → 处理 → 制作 → 发布」四个阶段排（2026-10-10，docs/modules.md）。页面都是原来的，只是换了归类。
        <nav className="sidebar-nav flex-1 overflow-y-auto px-3 pb-4 text-sm">
          <CreateRow sel={selection} target={{ type: 'stages' }} icon="🧭" label="总览" hint="四个阶段各有多少、卡在哪，点一格进到那一步" onSelect={onSelect} />

          <StageTitle text="① 素材" />
          <CreateRow
            sel={selection}
            target={{ type: 'workbench', page: lastDataPage() }}
            active={selection.type === 'workbench' && DATA_PAGES.has(selection.page)}
            icon="📚" label="资料" hint="文件、文章存档、上传素材包，进去后顶上切换" onSelect={onSelect}
          />
          <button className={rowClass(false)} onClick={onToggleMode} title="切到阅读器：订阅的信息源、按分组和来源类型看抓到的内容">
            <SymbolIcon symbol="📡" />
            <span className="flex-1">信息源（阅读器）</span>
          </button>
          <CreateRow sel={selection} target={{ type: 'starred' }} icon="⭐" label="收藏" hint="阅读器里收藏的文章" onSelect={onSelect} />

          <StageTitle text="② 处理" />
          <CreateRow sel={selection} target={{ type: 'report' }} icon="📰" label="日报" hint="AI 每天把前一天的内容整理成日报" onSelect={onSelect} />
          <CreateRow sel={selection} target={{ type: 'pain' }} icon="🎯" label="痛点雷达" hint="社区帖子里被 AI 判成真痛点的，按分数排" onSelect={onSelect} />
          {/* 视频管线就是产线流程图（2026-10-05）：自动出片全在流程图上用节点搭。 */}
          <CreateRow
            sel={selection}
            target={{ type: 'pipeline' }}
            active={selection.type === 'pipeline' || same(selection, { type: 'workbench', page: 'pipelines' })}
            icon="🔀" label="视频管线" hint="触发 → 素材 → 挑选 → 出片 → 确认 → 发布，一个个节点搭出来" onSelect={onSelect}
          />

          <StageTitle text="③ 制作" />
          <CreateRow
            sel={selection} target={{ type: 'videos' }} icon="🎬" label="视频队列" hint="排进来的素材、出片进度，也可以在这里手动排一条" onSelect={onSelect}
            badge={createCounts.active > 0 ? String(createCounts.active) : undefined}
          />
          <StageTitle text="④ 审核与发布" />
          <CreateRow sel={selection} target={{ type: 'workbench', page: 'factory' }} icon="🗂️" label="审核与成片" hint="预览成片、核对文案、通过、退回和重做" onSelect={onSelect} />
          {/* PublishHub 作为发布模块的主入口（2026-10-31）。
              它内部自带发布台 / 数据看板 / 作品数据 / 账号矩阵 / 添加平台，
              所以只留一个入口——把子页平铺会让侧栏变成两套导航并存。 */}
          <CreateRow
            sel={selection}
            target={{ type: 'publishhub' }}
            icon="📤" label="发布与数据"
            hint="多平台发布 + 各平台数据看板：一条内容一次发到抖音、小红书、B站、微博等 10 个平台，并在同一处看播放、点赞、粉丝变化"
            onSelect={onSelect}
          />
          {/* InfoHub 自带的旧发布链路，和 PublishHub 并行存在，保留入口不删，
              否则原有队列就没法进。语义上它们是「以前那套」。 */}
          <CreateRow sel={selection} target={{ type: 'workbench', page: 'articles' }} icon="📝" label="图文发布（旧）" hint="InfoHub 原生的文章发布，发到知乎、CSDN" onSelect={onSelect} />
          <CreateRow sel={selection} target={{ type: 'workbench', page: 'publish-log' }} icon="🚀" label="发布记录（旧）" hint="InfoHub 原生发布队列的结果与失败原因" onSelect={onSelect} />
          <StageTitle text="设置与总览" />
          <CreateRow
            sel={selection}
            target={{ type: 'create-settings', module: 'models' }}
            active={selection.type === 'create-settings'}
            icon="⚙️" label="设置中心" hint="视频生成、渠道、内容创作与账号设置" onSelect={onSelect}
          />
          <CreateRow sel={selection} target={{ type: 'system' }} icon="🗺️" label="系统总览" hint="服务器上各个服务的状态和连接关系" onSelect={onSelect} />
        </nav>
      ) : (
        <>
      {adding && (
        <AddFeed
          onCancel={() => setAdding(false)}
          telegramEnabled={telegramEnabled}
          xSearchEnabled={config?.x_search_enabled ?? false}
          searchPlatforms={config?.search_platforms ?? {}}
          folders={order.folders}
          onDone={() => {
            setAdding(false)
            onChanged()
          }}
        />
      )}

      <nav className="sidebar-nav flex-1 overflow-y-auto px-3 pb-4 text-sm" onDragEnd={endDrag}>
        {admin && <CreateRow sel={selection} target={{ type: 'demand-radar' }} icon="🎯" label="需求雷达" hint="Codex 生成的需求与机会" onSelect={onSelect} />}
        {admin && <CreateRow sel={selection} target={{ type: 'automations' }} icon="⏱" label="自动化" hint="查看和开关本机任务" onSelect={onSelect} />}
        {shown('favorites') && favorites.length > 0 && (
          <>
            <p className="mt-4 px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
              常用源
            </p>
            {favorites.map((feed) => (
              <button
                key={feed.id}
                className={rowClass(same(selection, { type: 'feed', feedId: feed.id }))}
                onClick={() => onSelect({ type: 'feed', feedId: feed.id })}
                onContextMenu={(ev) => openFeedMenu(ev, feed)}
                title={feed.folder ? `分组：${feed.folder}` : '未分组'}
              >
                <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={feed.icon} />
                <span className="flex-1 truncate">{feed.title}</span>
                {feed.unread > 0 && <span className="text-xs text-ink-soft">{feed.unread}</span>}
              </button>
            ))}
          </>
        )}

        {modules.length > 0 && (
          <>
            <div className="sidebar-group-tools">
              <span className="flex-1">模块</span>
              <button
                onClick={() => onSelect({ type: 'create-settings', module: 'add-module' })}
                className="quiet-icon-button"
                title="新建模块"
                aria-label="新建模块"
              >
                <Icon name="plus" size={16} />
              </button>
            </div>
            {modules.map((m) => {
              const unread = visible.reduce((n, f) => (f.module_id === m.id ? n + f.unread : n), 0)
              return (
                <div key={m.id} className={rowClass(same(selection, { type: 'module', moduleId: m.id }))}>
                  <button
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                    onClick={() => onSelect({ type: 'module', moduleId: m.id })}
                    title={`只看「${m.name}」里的 ${m.feed_count} 个网站`}
                  >
                    <SymbolIcon symbol={m.icon || '🧩'} />
                    <span className="flex-1 truncate">{m.name}</span>
                  </button>
                  {unread > 0 && <span className="text-xs text-ink-soft">{unread}</span>}
                  <button
                    onClick={() => onSelect({ type: 'create-settings', module: `mod:${m.id}` })}
                    className="quiet-icon-button sidebar-overflow"
                    title="管理这个模块的网站"
                    aria-label={`管理${m.name}`}
                  >
                    <Icon name="sliders" size={14} />
                  </button>
                </div>
              )
            })}
          </>
        )}

        <div className="sidebar-group-tools">
          <span className="flex-1">
            分组
          </span>
          {groups.length > 1 && (() => {
            const names = groups.map((g) => (g.folder ? g.folder.name : UNGROUPED))
            const allCollapsed = names.every((n) => collapsed.includes(n))
            return (
              <button
                onClick={() => onSetCollapsed(allCollapsed ? [] : names)}
                className="quiet-icon-button"
                title={allCollapsed ? '全部展开' : '全部折叠'}
                aria-label={allCollapsed ? '全部展开分组' : '全部折叠分组'}
              >
                <Icon name={allCollapsed ? 'expandAll' : 'collapseAll'} size={15} />
              </button>
            )
          })()}
          <button
            onClick={() => onSelect({ type: 'create-settings', module: 'sources' })}
            className="quiet-icon-button"
            aria-label="管理渠道和分组"
            title="管理渠道和分组"
          >
            <Icon name="sliders" size={15} />
          </button>
          <button
            onClick={() => setAddingGroup(true)}
            className="quiet-icon-button"
            title="新建分组"
            aria-label="新建分组"
          >
            <Icon name="plus" size={16} />
          </button>
        </div>

        {addingGroup && (
          <NewGroup
            onCancel={() => setAddingGroup(false)}
            onDone={() => {
              setAddingGroup(false)
              onChanged()
            }}
          />
        )}

        {groups.map(({ folder, feeds: list }) => {
          const name = folder ? folder.name : UNGROUPED
          const unread = list.reduce((n, f) => n + f.unread, 0)
          const isCollapsed = collapsed.includes(name)
          const headerHint = `group:${folder?.id ?? 'none'}`
          const openGroupActions = (ev: React.MouseEvent) => {
            if (!folder || dragRef.current) return
            ctx.open(ev, groupMenuItems(folder, {
              onChanged,
              onShow: () => onSelect({ type: 'folder', folder: name }),
              onToggleCollapse: () => onToggleCollapse(name),
              collapsed: isCollapsed,
              unread,
              onEdit: () => setEditing({ kind: 'folder', id: folder.id }),
            }), name)
          }

          return (
            <div
              key={name}
              className="mt-3"
              draggable={Boolean(folder)}
              onDragStart={(ev) => {
                if (!folder) return
                dragRef.current = { kind: 'folder', id: folder.id }
                ev.dataTransfer.effectAllowed = 'move'
              }}
              onDragOver={(ev) => allowDrop(ev, headerHint)}
              onDragLeave={() => setDropHint((h) => (h === headerHint ? null : h))}
              onDrop={(ev) => onGroupDrop(ev, folder)}
            >
              <div
                className={`group/header sidebar-group-row ${same(selection, { type: 'folder', folder: name }) ? 'is-active' : ''} ${
                  dropHint === headerHint ? 'bg-accent/15 ring-1 ring-accent/40' : ''
                }`}
                onContextMenu={(ev) => {
                  if (folder) openGroupActions(ev)
                }}
              >
                <button
                  onClick={() => onToggleCollapse(name)}
                  className="quiet-icon-button"
                  title={isCollapsed ? '展开' : '折叠'}
                  aria-label={`${isCollapsed ? '展开' : '折叠'}${name}`}
                  aria-expanded={!isCollapsed}
                >
                  <Icon name={isCollapsed ? 'right' : 'down'} size={12} />
                </button>
                <button
                  className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                  onClick={() => folder ? onSelect({ type: 'folder', folder: folder.name }) : onToggleCollapse(name)}
                  title={folder ? `只看「${folder.name}」` : '没有归入任何分组的源'}
                >
                  <Icon name="folder" size={15} className="shrink-0" />
                  <span className="truncate">{name}</span>
                </button>
                {unread > 0 && <span className="text-[11px] text-ink-soft">{unread}</span>}
                {folder && (
                  <button
                    onClick={openGroupActions}
                    data-action-id={headerHint}
                    aria-haspopup="dialog"
                    aria-expanded={ctx.anchor?.dataset.actionId === headerHint}
                    className="quiet-icon-button sidebar-overflow"
                    aria-label={`${name}的分组操作`}
                    title="分组操作"
                  >
                    <Icon name="more" size={14} />
                  </button>
                )}
              </div>

              {folder && editing?.kind === 'folder' && editing.id === folder.id && (
                <GroupEditor
                  folder={folder}
                  feedCount={list.length}
                  allowDeleteFeeds
                  onClose={() => setEditing(null)}
                  onChanged={() => {
                    setEditing(null)
                    onChanged()
                  }}
                />
              )}

              {!isCollapsed &&
                list.map((feed) => {
                  const hint = `feed:${feed.id}`
                  return (
                    <div
                      key={feed.id}
                      draggable
                      onDragStart={(ev) => {
                        // The group container is draggable too and wraps every
                        // row, so an un-stopped dragstart overwrites dragRef
                        // with the *folder* payload and every row drop is then
                        // thrown away as "a folder was dragged". Stop here.
                        ev.stopPropagation()
                        dragRef.current = { kind: 'feed', id: feed.id }
                        ev.dataTransfer.effectAllowed = 'move'
                      }}
                      onDragOver={(ev) => {
                        // Same reason: letting this bubble to the group's
                        // onDragOver replaces the row hint with the group hint,
                        // so the insert line never lights up.
                        ev.stopPropagation()
                        allowDrop(ev, hint)
                      }}
                      onDragLeave={(ev) => {
                        ev.stopPropagation()
                        setDropHint((h) => (h === hint ? null : h))
                      }}
                      onDrop={(ev) => onFeedDrop(ev, feed)}
                      className={dropHint === hint ? 'border-t-2 border-accent' : 'border-t-2 border-transparent'}
                    >
                      <div
                        className={rowClass(same(selection, { type: 'feed', feedId: feed.id }))}
                        onContextMenu={(ev) => openFeedMenu(ev, feed)}
                      >
                        <span className="cursor-grab text-ink-soft opacity-0 group-hover/row:opacity-60" title="拖动排序或换分组">
                          <Icon name="grip" size={12} />
                        </span>
                        <button
                          className="flex min-w-0 flex-1 items-center gap-2"
                          onClick={() => onSelect({ type: 'feed', feedId: feed.id })}
                          title={`${feed.title}${feed.last_error ? ` · ${feed.last_error}` : ''}`}
                        >
                          <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={feed.icon} />
                          <span className={`flex-1 truncate text-left ${feed.is_active ? '' : 'line-through opacity-50'}`}>
                            {feed.title}
                          </span>
                        </button>
                        {feed.pain_scan && <span title="已开启痛点扫描"><Icon name="radar" size={12} /></span>}
                        {feed.last_error && <span title={feed.last_error} className="source-warning-dot" aria-label="来源暂不可用" />}
                        {feed.unread > 0 && <span className="text-xs text-ink-soft">{feed.unread}</span>}
                        <button
                          onClick={(ev) => openFeedMenu(ev, feed)}
                          data-action-id={hint}
                          aria-haspopup="dialog"
                          aria-expanded={ctx.anchor?.dataset.actionId === hint}
                          className="quiet-icon-button sidebar-overflow"
                          aria-label={`${feed.title}的渠道操作`}
                          title="渠道操作"
                        >
                          <Icon name="more" size={14} />
                        </button>
                      </div>
                      {editing?.kind === 'feed' && editing.id === feed.id && (
                        <Modal labelId="sidebar-feed-editor" onClose={() => setEditing(null)}>
                          <h2 id="sidebar-feed-editor" className="manager-dialog-title">编辑渠道</h2>
                          <FeedMenu
                            feed={feed}
                            folders={order.folders}
                            onClose={() => setEditing(null)}
                            onChanged={() => {
                              setEditing(null)
                              onChanged()
                            }}
                          />
                        </Modal>
                      )}
                    </div>
                  )
                })}

              {!isCollapsed && list.length === 0 && (
                <p className="px-3 py-2 text-[11px] text-ink-soft">
                  空分组 —— 把订阅源拖进来
                </p>
              )}
            </div>
          )
        })}

        {visible.length === 0 && (
          <p className="px-2 py-8 text-center text-xs text-ink-soft">
            还没有订阅源，点右上角 + 添加。
          </p>
        )}
      </nav>
      </>
      )}

      <footer className="sidebar-footer flex items-center gap-1 border-t border-line px-3 py-3">
        <button
          onClick={onCycleTheme}
          className="rounded-md px-2 py-1.5 text-sm hover:bg-surface-alt"
          title={`主题：${THEME_NAME[theme]} —— 点击切换`}
        >
          <Icon name={theme === 'dark' ? 'moon' : theme === 'light' ? 'sun' : 'monitor'} size={17} />
        </button>
        {busy && <span className="text-[11px] text-ink-soft">保存中…</span>}
        {admin ? (
          <button
            onClick={() => onSelect({ type: 'system' })}
            className="ml-auto rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="系统总览：服务器上各个服务的状态和连接关系"
          >
            <Icon name="activity" size={17} />
          </button>
        ) : <span className="ml-auto" />}
        <button
          onClick={onOpenSettings}
          className="rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink"
          title="设置（,）"
        >
          <Icon name="settings" size={17} />
        </button>
        <AccountButton />
      </footer>
      {ctx.menu}
    </aside>
  )
}

const PANEL = 'manager-dialog-body'
const INPUT = 'w-full rounded-md border border-line bg-surface px-2 py-1.5'

export function NewGroup({ onCancel, onDone }: { onCancel: () => void; onDone: () => void }) {
  const [name, setName] = useState('')
  const [icon, setIcon] = useState('📁')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.addFolder({ name: name.trim(), icon })
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal labelId="new-group-title" onClose={onCancel} canClose={!busy}>
    <form onSubmit={submit} className={PANEL}>
      <h2 id="new-group-title" className="font-semibold text-ink">新建分组</h2>
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="分组名称"
        aria-label="分组名称"
        maxLength={120}
        className={INPUT}
        autoFocus
      />
      <details className="manager-icon-options"><summary>图标</summary><IconPicker value={icon} onChange={setIcon} /></details>
      {error && <p className="text-accent">{error}</p>}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="flex-1 rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
        >
          {busy ? '创建中…' : '创建'}
        </button>
        <button type="button" onClick={onCancel} className="rounded-md px-2 py-1.5 hover:bg-surface-alt">
          取消
        </button>
      </div>
    </form>
    </Modal>
  )
}

/** 「信息渠道」里新建模块（2026-12-03）：一组网站的集合，建好后在侧栏「模块」里有入口。 */
export function NewModule({ onCancel, onDone }: { onCancel: () => void; onDone: (m: SourceModule) => void }) {
  const [name, setName] = useState('')
  const [icon, setIcon] = useState('🧩')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault()
    setBusy(true)
    setError(null)
    try {
      onDone(await api.addSourceModule({ name: name.trim(), icon }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal labelId="new-module-title" onClose={onCancel} canClose={!busy}>
    <form onSubmit={submit} className={PANEL}>
      <h2 id="new-module-title" className="font-semibold text-ink">新建模块</h2>
      <p className="text-xs leading-relaxed text-ink-soft">模块是一组网站，比如「审美网站」「行业博客」。建好后往里添加网站，侧栏「模块」里点它只看这些网站的内容。</p>
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="模块名称"
        aria-label="模块名称"
        maxLength={60}
        className={INPUT}
        autoFocus
      />
      <details className="manager-icon-options" open><summary>图标</summary><IconPicker value={icon} onChange={setIcon} /></details>
      {error && <p className="text-accent">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={busy || !name.trim()}
          className="flex-1 rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40">
          {busy ? '创建中…' : '创建'}
        </button>
        <button type="button" onClick={onCancel} className="rounded-md px-2 py-1.5 hover:bg-surface-alt">取消</button>
      </div>
    </form>
    </Modal>
  )
}

/** 模块设置页：改名、换图标、删除（删模块不删网站）。 */
export function ModuleEditor({ module, onChanged, onDeleted }: {
  module: SourceModule; onChanged: () => void; onDeleted: () => void
}) {
  const [name, setName] = useState(module.name)
  const [icon, setIcon] = useState(module.icon || '🧩')
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  useEffect(() => { setName(module.name); setIcon(module.icon || '🧩'); setConfirming(false); setMsg(null) }, [module])

  const run = async (fn: () => Promise<unknown>, done: () => void, ok?: string) => {
    setBusy(true)
    setMsg(null)
    try {
      await fn()
      if (ok) setMsg({ ok: true, text: ok })
      done()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  const dirty = name.trim() !== module.name || icon !== (module.icon || '🧩')
  return (
    <div className="channel-manager">
      <form className="module-editor" onSubmit={(ev) => {
        ev.preventDefault()
        void run(() => api.updateSourceModule(module.id, { name: name.trim(), icon }), onChanged, '已保存')
      }}>
        <label className="feed-dialog-field"><span>模块名称</span>
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} disabled={busy} />
        </label>
        <div className="feed-dialog-field"><span>图标</span><IconPicker value={icon} onChange={setIcon} /></div>
        <div className="flex items-center gap-2">
          <button type="submit" className="channel-primary" disabled={busy || !dirty || !name.trim()}>保存</button>
          {msg && <span className={`text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</span>}
        </div>
      </form>
      <div className="module-danger">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">删除模块</p>
          <p className="text-xs text-ink-soft">里面的 {module.feed_count} 个网站不会删除，仍在「全部」和原来的分组里。</p>
        </div>
        {confirming ? <>
          <button className="channel-danger" disabled={busy} onClick={() => void run(() => api.deleteSourceModule(module.id), onDeleted)}>确认删除</button>
          <button className="channel-secondary" disabled={busy} onClick={() => setConfirming(false)}>取消</button>
        </> : <button className="channel-secondary" disabled={busy} onClick={() => setConfirming(true)}>删除…</button>}
      </div>
    </div>
  )
}

function IconPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1 pt-2">
      {Object.entries(ICON_CHOICES).map(([choice, label]) => (
        <button
          key={choice}
          type="button"
          onClick={() => onChange(choice)}
          aria-label={label}
          title={label}
          aria-pressed={value === choice}
          className="quiet-icon-button"
        >
          <SymbolIcon symbol={choice} size={16} />
        </button>
      ))}
    </div>
  )
}

export function GroupEditor(props: Parameters<typeof GroupMenu>[0]) {
  return <Modal labelId="group-editor-title" onClose={props.onClose}>
    <h2 id="group-editor-title" className="manager-dialog-title">编辑分组</h2>
    <GroupMenu {...props} />
  </Modal>
}

function GroupMenu({
  folder, feedCount, allowDeleteFeeds = false, onClose, onChanged,
}: {
  folder: Folder
  feedCount: number
  allowDeleteFeeds?: boolean
  onClose: () => void
  onChanged: () => void
}) {
  const [name, setName] = useState(folder.name)
  const [icon, setIcon] = useState(folder.icon || '📁')
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  if (confirming) {
    return (
      <div className={PANEL}>
        <p className="leading-relaxed">
          删除分组「{folder.name}」？里面有 {feedCount} 个订阅源。
        </p>
        <button
          disabled={busy}
          onClick={() => run(() => api.deleteFolder(folder.id, false))}
          className="w-full rounded-md border border-line px-2 py-1.5 hover:bg-surface-alt"
        >
          只删分组，订阅源移到「未分组」
        </button>
        {allowDeleteFeeds && feedCount > 0 && <button
          disabled={busy}
          onClick={() => run(() => api.deleteFolder(folder.id, true))}
          className="w-full rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
        >
          连同 {feedCount} 个订阅源一起删除
        </button>}
        {error && <p className="text-accent">{error}</p>}
        <button onClick={() => setConfirming(false)} className="w-full rounded-md px-2 py-1 hover:bg-surface-alt">
          取消
        </button>
      </div>
    )
  }

  return (
    <form className={PANEL} onSubmit={(ev) => {
      ev.preventDefault()
      if (!busy && name.trim()) void run(() => api.updateFolder(folder.id, { name: name.trim(), icon }))
    }}>
      <input value={name} onChange={(e) => setName(e.target.value)} aria-label="分组名称" maxLength={120} className={INPUT} autoFocus />
      <IconPicker value={icon} onChange={setIcon} />
      {error && <p className="text-accent">{error}</p>}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="flex-1 rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
        >
          保存
        </button>
        <button type="button" onClick={onClose} className="rounded-md px-2 py-1.5 hover:bg-surface-alt">
          取消
        </button>
      </div>
      <button
        type="button"
        onClick={() => setConfirming(true)}
        className="w-full rounded-md px-2 py-1 text-accent hover:bg-accent/10"
      >
        删除分组…
      </button>
    </form>
  )
}

function FeedMenu({
  feed, folders, onClose, onChanged,
}: {
  feed: Feed
  folders: Folder[]
  onClose: () => void
  onChanged: () => void
}) {
  const [title, setTitle] = useState(feed.title)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  // 分组下拉里的「未分组」传空字符串：null 在 PATCH 里表示「不改」，传 null 选了会没反应。
  return (
    <div className={PANEL}>
      <input value={title} onChange={(e) => setTitle(e.target.value)} aria-label="渠道名称" className={INPUT} />
      <select
        value={feed.folder ?? ''}
        onChange={(e) => run(() => api.updateFeed(feed.id, { folder: e.target.value }))}
        className={INPUT}
      >
        <option value="">未分组</option>
        {folders.map((f) => (
          <option key={f.id} value={f.name}>
            {f.name}
          </option>
        ))}
      </select>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={feed.pain_scan}
          onChange={(e) => run(() => api.updateFeed(feed.id, { pain_scan: e.target.checked }))}
        />
        <span>痛点扫描（把这个源的内容送去打分）</span>
      </label>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={feed.is_active}
          onChange={(e) => run(() => api.updateFeed(feed.id, { is_active: e.target.checked }))}
        />
        <span>启用抓取</span>
      </label>
      {feed.last_error && <p className="leading-relaxed text-ink-soft">最近一次：{feed.last_error}</p>}
      {error && <p className="text-accent">{error}</p>}
      <div className="flex gap-2">
        <button
          disabled={busy || !title.trim() || title === feed.title}
          onClick={() => run(() => api.updateFeed(feed.id, { title: title.trim() }))}
          className="flex-1 rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
        >
          保存名称
        </button>
        <button onClick={onClose} className="rounded-md px-2 py-1.5 hover:bg-surface-alt">
          关闭
        </button>
      </div>
      {confirming ? (
        <button
          disabled={busy}
          onClick={() => run(() => api.deleteFeed(feed.id))}
          className="w-full rounded-md bg-accent px-2 py-1.5 font-medium text-white"
        >
          确认删除「{feed.title}」及其全部内容
        </button>
      ) : (
        <button
          onClick={() => setConfirming(true)}
          className="w-full rounded-md px-2 py-1 text-accent hover:bg-accent/10"
        >
          删除订阅源…
        </button>
      )}
    </div>
  )
}

export function AddFeed({
  onDone, onCancel, telegramEnabled, xSearchEnabled, searchPlatforms, folders, initialFolder = '', module, sourceModule, designFirst = false,
}: {
  onDone: () => void
  onCancel: () => void
  telegramEnabled: boolean
  xSearchEnabled: boolean
  /** 哪些平台有能拿来搜的号（小红书 / 抖音 / 快手要登录，B 站不用）。 */
  searchPlatforms: Record<string, boolean>
  initialFolder?: string
  /** 内置渠道页（RSS / 社交媒体 / 审美）：来源类型只给这一类的。 */
  module?: ChannelKindGroup
  /** 自建模块（2026-12-03）：只加网站类（网页 / RSS / 审美站点），加完属于这个模块。 */
  sourceModule?: SourceModule
  /** 自建模块里默认选「审美站点」（这个模块已经全是审美站点，比如内置的「审美网站」）。 */
  designFirst?: boolean
  folders: Folder[]
}) {
  const [kind, setKind] = useState<FeedKind>(designFirst ? 'design' : module ? CHANNEL_KINDS[module][0] : 'rss')
  const [autoDetect, setAutoDetect] = useState(!designFirst && (!module || module === 'rss'))
  const [title, setTitle] = useState('')
  const [discovery, setDiscovery] = useState<Awaited<ReturnType<typeof api.discoverFeed>> | null>(null)
  const [candidate, setCandidate] = useState('')
  const [discovering, setDiscovering] = useState(false)
  const [value, setValue] = useState('')
  const [folder, setFolder] = useState(initialFolder)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [sites, setSites] = useState<Awaited<ReturnType<typeof api.designChannelOptions>> | null>(null)
  const [isActive, setIsActive] = useState(true)
  const [painScan, setPainScan] = useState<boolean | undefined>()
  const [aiPage, setAIPage] = useState<boolean | undefined>()

  const pickSite = module === 'design' || (!autoDetect && kind === 'design')
  useEffect(() => {
    if (!module && !sourceModule) api.presets().then(setPresets).catch(() => setPresets([]))
  }, [module, sourceModule])
  useEffect(() => {
    if (pickSite && !sites) api.designChannelOptions().then(setSites).catch((err: Error) => setError(err.message))
  }, [pickSite, sites])

  const addPreset = async (p: Preset) => {
    setBusy(true)
    setError(null)
    try {
      // 已有的源不会重复加，也不会被改动；加完表单收起，侧栏里出现预设的文件夹
      await api.applyPreset(p.name)
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const placeholder: Record<FeedKind, string> = {
    website: 'https://example.com/blog',
    rss: 'https://example.com/feed.xml',
    telegram: '-1001234567890 或 @频道名',
    github_trending: 'python:daily（留空 = 全部语言）',
    hackernews: 'front_page 或 story:100（按分数过滤）',
    twitter: '@账号 或 https://x.com/账号',
    reddit: 'SaaS 或 Entrepreneur:top:week 或 search:关键词',
    mediacrawler: '（已停用：MediaCrawler 换成了「国内平台搜索」）',
    social_search: 'bilibili:AI 剪辑（平台:搜索词，平台填 douyin / bilibili / kuaishou / xiaohongshu）',
    douyin_hot: 'hot（留空即可）',
    xhs_hot_60s: 'hot（留空即可）',
    push: '随便起个 ID，例如 my-collector',
    x_search: '"is there a tool" -filter:links lang:en（X 搜索语法）',
    xhs_search: '有没有工具能（搜索词）',
    v2ex: 'qna:ask 或 outsourcing 或 jobs:gig（节点名[:过滤]）',
    epwk: 'all 或 qtkf（任务大厅分类路径）',
    design: 'behance / dribbble / awwwards（三选一）',
  }

  const hint: Partial<Record<FeedKind, string>> = {
    website: '定期读取此网页。列表页会收集能识别的文章链接；单篇网页内容变化时保存新版本。',
    hackernews:
      'search:"短语" 搜全部帖子，ask:"短语" 只搜 Ask HN；短语要加英文引号，不加会按单词匹配、结果很杂。这两种默认开痛点扫描。',
    push: '不由服务器抓取：外部程序带 X-Push-Token 往 /api/feeds/{id}/entries 推条目（口令在 .env 的 INFOHUB_PUSH_TOKEN）。',
    x_search: xSearchEnabled
      ? '一个源 = 一个搜索词，默认一天搜一轮。引号里的短语会再核对一遍必须出现在正文里。'
      : '先在「设置 → 信息渠道 → 社交媒体」里登录 X 账号，关键词频道才能更新。',
    xhs_search: searchPlatforms.xiaohongshu
      ? '一个源 = 一个搜索词，按最新排取一页；标题像在求助的会开详情取正文。用小红书的搜索号（标识 radar）去搜。'
      : '还没有登录好的小红书号：在「设置 → 信息渠道 → 社交媒体 → 搜索号」登录小红书（专门拿来搜，不拿来发）。',
    social_search:
      '一个源 = 一个平台的一个搜索词，默认一天搜一轮。B 站不登录也能搜；抖音、快手、小红书要在「设置 → 信息渠道 → 社交媒体 → 搜索号」登录网页版。' +
      (['douyin', 'kuaishou', 'xiaohongshu'].filter((p) => !searchPlatforms[p]).length
        ? `现在还没号的：${['douyin', 'kuaishou', 'xiaohongshu'].filter((p) => !searchPlatforms[p]).map((p) => ({ douyin: '抖音', kuaishou: '快手', xiaohongshu: '小红书' })[p]).join('、')}。`
        : ''),
    v2ex: '过滤可选 ask（只留求工具 / 有偿类）、gig（只留外包兼职）或不填（全收）。',
    epwk: '外包悬赏任务，只能匿名看第一页，一天一轮；只留软件 / AI / 工具类。',
    design: '从支持的站点收集公开作品，封面会提前归档。',
    reddit:
      'Reddit 对这台机器限流很紧，一轮里每个版块之间会等一分多钟，版块越多一轮越久。',
    douyin_hot: '抖音网页热搜榜，每小时更新，临时连接失败会自动重试。',
    xhs_hot_60s:
      '⚠ 第三方来源：经公开接口 60s.viki.moe 获取小红书热榜，随时可能失效；失败会计入错误数。不想依赖它就停用这个源。',
  }

  const identify = async () => {
    setDiscovering(true)
    setError(null)
    try {
      const found = await api.discoverFeed(value.trim())
      const result = module === 'rss' ? { ...found, candidates: found.candidates.filter((c) => c.kind === 'rss') } : found
      if (!result.candidates.length) {
        setError('这个网址未找到 RSS 或 Atom。可以换一个网址，或切到「RSS 地址」手动填写。')
        return null
      }
      setDiscovery(result)
      setCandidate(result.candidates[0]?.external_id || '')
      return result
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      return null
    } finally {
      setDiscovering(false)
    }
  }

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const detected = autoDetect ? discovery || await identify() : null
      if (autoDetect && !detected) return
      const source = detected?.candidates.find((c) => c.external_id === candidate) || detected?.candidates[0]
      await api.addFeed({
        kind: source?.kind || kind,
        external_id: source?.external_id || value.trim() || (kind === 'douyin_hot' || kind === 'xhs_hot_60s' ? 'hot' : kind === 'github_trending' ? ':daily' : ''),
        title: title.trim() || source?.title || (kind === 'douyin_hot' ? '抖音热榜' : kind === 'xhs_hot_60s' ? '小红书热榜（第三方 60s 接口）' : undefined),
        folder: folder.trim() || undefined,
        is_active: isActive,
        pain_scan: painScan,
        ai_page_enabled: aiPage,
        module_id: sourceModule?.id,
      })
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal labelId="add-feed-title" onClose={onCancel} canClose={!busy && !discovering}>
    <form onSubmit={submit} className="space-y-5 p-6 text-sm">
      <header className="flex items-start gap-3">
        <span className="rounded-xl bg-surface-alt p-3 text-accent"><Icon name="rss" size={21} /></span>
        <div className="min-w-0 flex-1"><h2 id="add-feed-title" className="text-lg font-semibold">{sourceModule ? `添加网站到「${sourceModule.name}」` : module === 'rss' ? '添加 RSS 订阅' : module === 'social' ? '添加社交媒体渠道' : module === 'design' ? '添加审美网站' : '添加渠道'}</h2></div>
        <button type="button" onClick={onCancel} disabled={busy || discovering} className="tool-button" aria-label="关闭添加订阅源"><Icon name="close" size={18} /></button>
      </header>
      {module !== 'design' && <label className="feed-dialog-field"><span>{module === 'rss' ? '添加方式' : '来源类型'}</span>
      <select
        value={autoDetect ? 'auto' : kind}
        onChange={(e) => { setAutoDetect(e.target.value === 'auto'); setKind(e.target.value === 'auto' ? 'rss' : e.target.value as FeedKind); setDiscovery(null); setError(null); if (module === 'social' || e.target.value === 'design' || kind === 'design') setValue(''); setPainScan(undefined) }}
        disabled={busy || discovering}
      >
        {module === 'rss' ? <><option value="auto">从网站查找 RSS</option><option value="rss">直接填写 RSS 地址</option></> : sourceModule ? <>
          <option value="auto">网站网址（自动识别 RSS）</option>
          <option value="rss">RSS / Atom 地址</option>
          <option value="website">网页订阅（没有 RSS）</option>
          <option value="design">审美站点（Behance / Dribbble / Awwwards）</option>
        </> : module === 'social' ? <>
          <option value="twitter">X：关注账号</option>
          <option value="x_search">X：跟踪关键词</option>
          <option value="social_search">抖音 / 小红书 / 快手 / B站：搜索关键词</option>
          <option value="xhs_search">小红书搜索（求助帖）</option>
          <option value="douyin_hot">抖音热榜</option>
          <option value="xhs_hot_60s">小红书热榜（第三方 60s 接口，可能失效）</option>
          <option value="reddit">Reddit</option>
          <option value="telegram" disabled={!telegramEnabled}>Telegram{telegramEnabled ? '' : '（未在 .env 中启用）'}</option>
        </> : <>
        <option value="auto">网站网址（自动识别）</option>
        <option value="rss">RSS / Atom</option>
        <option value="website">网页订阅（无 RSS）</option>
        <option value="github_trending">GitHub Trending</option>
        <option value="hackernews">Hacker News</option>
        <option value="reddit">Reddit</option>
        <option value="douyin_hot">抖音热榜</option>
        <option value="xhs_hot_60s">小红书热榜（第三方 60s 接口，可能失效）</option>
        <option value="twitter">X (Twitter)</option>
        <option value="design">审美专栏（Behance / Dribbble / Awwwards）</option>
        <option value="telegram" disabled={!telegramEnabled}>
          Telegram{telegramEnabled ? '' : '（未在 .env 中启用）'}
        </option>
        <optgroup label="按关键词搜求助帖">
          <option value="x_search">X 搜索</option>
          <option value="xhs_search">小红书搜索</option>
          <option value="social_search">国内平台搜索（抖音 / B站 / 快手 / 小红书）</option>
          <option value="v2ex">V2EX 节点</option>
          <option value="epwk">一品威客任务大厅</option>
          <option value="push">外部推送</option>
        </optgroup>
        </>}
      </select>
      </label>}
      {pickSite ? <label className="feed-dialog-field"><span>网站</span>
        <select value={value} onChange={(e) => setValue(e.target.value)} disabled={busy || !sites} autoFocus>
          <option value="">{sites ? '选择网站' : '正在读取站点'}</option>
          {sites?.map((site) => <option key={site.id} value={site.id}>{site.title}</option>)}
        </select>
      </label> : <label className="feed-dialog-field"><span>{autoDetect || kind === 'rss' || kind === 'website' ? '网站或订阅地址' : kind === 'twitter' ? '账号' : kind === 'x_search' ? '搜索词' : '来源标识'}</span>
      <input
        value={value}
        onChange={(e) => { setValue(e.target.value); setDiscovery(null); setError(null) }}
        placeholder={autoDetect ? 'https://huggingface.co/blog 或任意网站网址' : placeholder[kind]}
        disabled={busy || discovering}
        autoFocus
      />
      </label>}
      {autoDetect && <div className="space-y-2"><p className="text-xs leading-relaxed text-ink-soft">粘贴普通网页或 RSS 地址，自动查找订阅；文章打开后会补全正文。</p><button type="button" onClick={() => void identify()} disabled={busy || discovering || !value.trim()} className="rounded-lg border border-line px-3 py-2 text-xs hover:bg-surface-alt disabled:opacity-40">{discovering ? '正在识别…' : '识别订阅地址'}</button></div>}
      {autoDetect && discovery && <div className="space-y-2 rounded-lg border border-line bg-surface-alt p-3"><p className="text-xs leading-relaxed text-ink-soft">{discovery.message}</p><label className="feed-dialog-field"><span>识别结果</span><select value={candidate} onChange={(e) => setCandidate(e.target.value)}>{discovery.candidates.map((c) => <option key={c.external_id} value={c.external_id}>{c.title} · {KIND_LABEL[c.kind]}</option>)}</select></label><p className="break-all text-[11px] text-ink-soft">{candidate}</p></div>}
      {!autoDetect && hint[kind] && <p className="text-xs leading-relaxed text-ink-soft">{hint[kind]}</p>}
      <label className="feed-dialog-field"><span>显示名称 <span className="text-ink-soft/70">（可选）</span></span><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="留空使用网站名称" maxLength={300} disabled={busy || discovering} /></label>
      <label className="feed-dialog-field"><span>添加到分组</span>
      <select
        value={folder}
        onChange={(e) => setFolder(e.target.value)}
        disabled={busy || discovering}
      >
        <option value="">未分组</option>
        {folders.map((f) => (
          <option key={f.id} value={f.name}>
            {f.name}
          </option>
        ))}
      </select>
      </label>
      {(module || sourceModule) && <details className="space-y-2">
        <summary className="cursor-pointer text-xs text-ink-soft">采集与处理选项</summary>
        <label className="flex items-center gap-2"><input type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />启用采集</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={painScan ?? kind === 'x_search'} onChange={(e) => setPainScan(e.target.checked)} />痛点扫描</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={aiPage ?? kind === 'github_trending'} onChange={(e) => setAIPage(e.target.checked)} />自动生成 AI 阅读页</label>
      </details>}
      {error && <p role="alert" className="rounded-lg bg-accent/5 p-3 text-xs text-accent">{error}</p>}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
      <button type="button" onClick={onCancel} disabled={busy || discovering} className="rounded-lg border border-line px-4 py-2 text-sm disabled:opacity-40">取消</button>
      <button
        type="submit"
        disabled={busy || discovering || ((autoDetect || !['github_trending', 'douyin_hot', 'xhs_hot_60s'].includes(kind)) && !value.trim())}
        className="rounded-lg bg-accent px-4 py-2 font-medium text-white disabled:opacity-40"
      >
        {discovering ? '正在识别…' : busy ? '添加中…' : '添加渠道'}
      </button>
      </div>
      {presets.length > 0 && (
        <details className="space-y-1.5 border-t border-line pt-3">
          <summary className="cursor-pointer text-xs text-ink-soft">从预设批量添加</summary>
          {presets.map((p) => (
            <button
              key={p.name}
              type="button"
              disabled={busy}
              onClick={() => addPreset(p)}
              title={p.description}
              className="w-full rounded-md border border-line px-2 py-1.5 text-left hover:bg-surface-alt disabled:opacity-40"
            >
              <span className="font-medium">{p.title}</span>
              <span className="ml-1 text-[11px] text-ink-soft">（{p.count} 个源）</span>
              <span className="mt-0.5 block text-[11px] leading-snug text-ink-soft">{p.description}</span>
            </button>
          ))}
        </details>
      )}
    </form>
    </Modal>
  )
}


function StageTitle({ text }: { text: string }) {
  return <p className="mt-4 mb-1 px-2 text-[11px] font-semibold tracking-wide text-ink-soft">{text}</p>
}

/** CreateHub 侧栏的一行。active 不给时按 target 和当前选中是否同一页判断。 */
function CreateRow({
  sel, target, active, icon, label, hint, badge, onSelect,
}: {
  sel: Selection
  target: Selection
  active?: boolean
  icon: string
  label: string
  hint: string
  badge?: string
  onSelect: (s: Selection) => void
}) {
  const on = active ?? same(sel, target)
  return (
    <button
      className={`nav-row ${on ? 'is-active' : ''} group/row flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
        on ? 'bg-accent/12 text-accent font-medium' : 'hover:bg-surface-alt'
      }`}
      onClick={() => onSelect(target)}
      title={hint}
    >
      <SymbolIcon symbol={icon} />
      <span className="flex-1">{label}</span>
      {badge && <span className="text-xs text-ink-soft">{badge}</span>}
    </button>
  )
}
