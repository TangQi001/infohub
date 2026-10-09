import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, KIND_LABEL, type ClientConfig, type Feed, type FeedKind, type Folder, type Preset } from '../lib/api'
import FeedIcon from './FeedIcon'
import { AccountButton } from './Auth'
import { useContextMenu } from './ContextMenu'
import { feedMenuItems, groupMenuItems } from '../lib/menus'
import type { Mode, Theme } from '../lib/prefs'
import { DATA_PAGES, lastDataPage, type WorkbenchPage } from './Workbench'
import type { VideoTab } from './CreateHub'

export type Selection =
  | { type: 'home' }
  | { type: 'all' }
  | { type: 'starred' }
  | { type: 'report' }
  | { type: 'pain' }
  /** CreateHub 的视频页：素材、日报、教程、上传、文件做的视频都在这一页，tab 是顶上的横向标签。 */
  | { type: 'videos'; tab?: VideoTab }
  /** CreateHub 工作台（2026-10-03）：上传素材、素材库、稿件台、出片引擎。 */
  | { type: 'workbench'; page: WorkbenchPage }
  /** 设置中心；module 指定打开哪个模块（渠道与分组、信息采集……）。 */
  | { type: 'create-settings'; module?: string; tab?: string }
  /** CreateHub 总览（2026-10-10）：素材 → 处理 → 制作 → 发布 四个阶段各有多少、卡在哪。 */
  | { type: 'stages' }
  | { type: 'pipeline' }
  | { type: 'system' }
  | { type: 'kind'; kind: FeedKind }
  | { type: 'folder'; folder: string }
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
  mode: Mode
  onToggleMode: () => void
  feeds: Feed[]
  folders: Folder[]
  selection: Selection
  config: ClientConfig | null
  collapsed: string[]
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

const THEME_ICON: Record<Theme, string> = { light: '☀️', dark: '🌙', system: '🖥️' }
const THEME_NAME: Record<Theme, string> = { light: '浅色', dark: '深色', system: '跟随系统' }

/** The bucket for feeds with no group. Not a Folder row -- it has no identity to
 *  rename, reorder or delete, it is just "the rest". */
const UNGROUPED = '未分组'

const ICON_CHOICES = ['📁', '🤖', '🧪', '💡', '📈', '🛠️', '🎯', '📰', '🎬', '💰', '🌍', '🔥']

function same(a: Selection, b: Selection): boolean {
  if (a.type !== b.type) return false
  if (a.type === 'feed' && b.type === 'feed') return a.feedId === b.feedId
  if (a.type === 'folder' && b.type === 'folder') return a.folder === b.folder
  if (a.type === 'kind' && b.type === 'kind') return a.kind === b.kind
  if (a.type === 'workbench' && b.type === 'workbench') return a.page === b.page
  return true
}

type Drag = { kind: 'feed'; id: number } | { kind: 'folder'; id: number }

export default function Sidebar({
  mode, onToggleMode, feeds, folders, selection, config, collapsed, createCounts,
  onToggleCollapse, onSelect, onChanged, telegramEnabled, theme, onCycleTheme, onOpenSettings,
  hidden, lastKind,
}: Props) {
  const ctx = useContextMenu()
  const shown = (id: string) => !hidden.includes(id)
  const [adding, setAdding] = useState(false)
  const [addingGroup, setAddingGroup] = useState(false)
  const [menuFor, setMenuFor] = useState<string | null>(null)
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

  const totalUnread = visible.reduce((n, f) => n + f.unread, 0)
  const kinds = useMemo(() => [...new Set(visible.map((f) => f.kind))] as FeedKind[], [visible])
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
        onEdit: () => setMenuFor(`feed:${feed.id}`),
      }),
      feed.title,
    )
  }

  const rowClass = (selected: boolean) =>
    `group/row flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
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
    <aside className="flex w-64 shrink-0 flex-col border-r border-line bg-surface-alt/40">
      <div className="flex items-center justify-between px-4 py-3.5">
        {/* The brand is the mode switch: one click moves between the reader
            and the video workbench, and the choice persists per browser. */}
        <button
          onClick={onToggleMode}
          className="text-base font-semibold tracking-tight transition-colors hover:text-accent"
          title={mode === 'infohub' ? '切换到 CreateHub（视频生成）' : '切换回 InfoHub（阅读）'}
        >
          {mode === 'infohub' ? 'InfoHub' : 'CreateHub'}
        </button>
        {mode === 'infohub' && (
          <button
            onClick={() => setAdding((v) => !v)}
            className="rounded-md px-2 py-1 text-lg leading-none text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="添加订阅源"
          >
            +
          </button>
        )}
      </div>

      {mode === 'createhub' ? (
        // CreateHub 按「素材 → 处理 → 制作 → 发布」四个阶段排（2026-10-10，docs/modules.md）。页面都是原来的，只是换了归类。
        <nav className="flex-1 overflow-y-auto px-2 pb-4 text-sm">
          <CreateRow sel={selection} target={{ type: 'stages' }} icon="🧭" label="总览" hint="四个阶段各有多少、卡在哪，点一格进到那一步" onSelect={onSelect} />

          <StageTitle text="① 素材" />
          <CreateRow
            sel={selection}
            target={{ type: 'workbench', page: lastDataPage() }}
            active={selection.type === 'workbench' && DATA_PAGES.has(selection.page)}
            icon="📚" label="资料" hint="文件、文章存档、上传素材包，进去后顶上切换" onSelect={onSelect}
          />
          <button className={rowClass(false)} onClick={onToggleMode} title="切到阅读器：订阅的信息源、按分组和来源类型看抓到的内容">
            <span>📡</span>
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
          <CreateRow
            sel={selection}
            target={{ type: 'create-settings', module: 'models' }}
            active={selection.type === 'create-settings' && selection.module === 'models'}
            icon="🛠️" label="出片引擎与模型" hint="beatreel 的模板、写分镜 / 生图 / 配音模型、AI 供应商" onSelect={onSelect}
          />

          <StageTitle text="④ 发布" />
          <CreateRow sel={selection} target={{ type: 'workbench', page: 'factory' }} icon="🗂️" label="稿件台" hint="出好的片子在这里看、通过、退回、重做" onSelect={onSelect} />
          <CreateRow sel={selection} target={{ type: 'workbench', page: 'articles' }} icon="📝" label="图文发布" hint="把文章发到知乎、CSDN" onSelect={onSelect} />
          <CreateRow
            sel={selection}
            target={{ type: 'create-settings', module: 'publish', tab: 'accounts' }}
            active={selection.type === 'create-settings' && selection.module === 'publish' && selection.tab === 'accounts'}
            icon="👥" label="自媒体账号" hint="各平台的账号、扫码登录、发布时怎么挑号" onSelect={onSelect}
          />
          <CreateRow
            sel={selection}
            target={{ type: 'create-settings', module: 'publish', tab: 'queue' }}
            active={selection.type === 'create-settings' && selection.module === 'publish' && selection.tab !== 'accounts'}
            icon="🚀" label="发布队列与记录" hint="发不发、几点发、多久一条；每次发布成没成" onSelect={onSelect}
          />

          <StageTitle text="设置与总览" />
          <CreateRow
            sel={selection}
            target={{ type: 'create-settings', module: 'video' }}
            active={selection.type === 'create-settings' && !['models', 'publish', 'platform'].includes(selection.module ?? '')}
            icon="⚙️" label="设置中心" hint="渠道与分组、信息采集、内容处理、日报与出片、界面模块" onSelect={onSelect}
          />
          <CreateRow
            sel={selection}
            target={{ type: 'create-settings', module: 'platform', tab: 'modules' }}
            active={selection.type === 'create-settings' && selection.module === 'platform'}
            icon="🧱" label="模块" hint="CreateHub 由哪些模块拼成、各自跑在哪、现在好不好" onSelect={onSelect}
          />
          <CreateRow sel={selection} target={{ type: 'system' }} icon="🗺️" label="系统总览" hint="服务器上各个服务的状态和连接关系" onSelect={onSelect} />
        </nav>
      ) : (
        <>
      {adding && (
        <AddFeed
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

      <nav className="flex-1 overflow-y-auto px-2 pb-4 text-sm" onDragEnd={endDrag}>
        <button className={rowClass(same(selection, { type: 'home' }))} onClick={() => onSelect({ type: 'home' })}>
          <span>🏠</span>
          <span className="flex-1">首页</span>
        </button>

        <button className={rowClass(same(selection, { type: 'all' }))} onClick={() => onSelect({ type: 'all' })}>
          <span>🗞️</span>
          <span className="flex-1">全部</span>
          {totalUnread > 0 && <span className="text-xs text-ink-soft">{totalUnread}</span>}
        </button>

        {shown('report') && (
          <button
            className={rowClass(same(selection, { type: 'report' }))}
            onClick={() => onSelect({ type: 'report' })}
            title="每日日报"
          >
            <span>📰</span>
            <span className="flex-1">日报</span>
          </button>
        )}

        {shown('pain') && config?.pain_enabled && (
          <button
            className={rowClass(same(selection, { type: 'pain' }))}
            onClick={() => onSelect({ type: 'pain' })}
            title="按痛点分数排序的社区内容"
          >
            <span>🎯</span>
            <span className="flex-1">痛点雷达</span>
          </button>
        )}

        {shown('starred') && (
          <button
            className={rowClass(same(selection, { type: 'starred' }))}
            onClick={() => onSelect({ type: 'starred' })}
          >
            <span>⭐</span>
            <span className="flex-1">收藏</span>
          </button>
        )}

        {/* 来源类型收成一个入口：点进去在顶栏切 RSS / Reddit / HN …，侧栏留给自己的分组。 */}
        {shown('kinds') && kinds.length > 0 && (
          <button
            className={rowClass(selection.type === 'kind')}
            onClick={() =>
              onSelect({ type: 'kind', kind: lastKind && kinds.includes(lastKind) ? lastKind : kinds[0] })
            }
            title="按来源类型浏览，进去后在顶栏切换类型"
          >
            <span>🧩</span>
            <span className="flex-1">来源类型</span>
            <span className="text-xs text-ink-soft">
              {selection.type === 'kind' ? KIND_LABEL[selection.kind] : `${kinds.length} 类`}
            </span>
          </button>
        )}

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

        <div className="mt-4 flex items-center px-2 pb-1">
          <span className="flex-1 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
            分组
          </span>
          <button
            onClick={() => onSelect({ type: 'create-settings', module: 'sources' })}
            className="rounded px-1 text-[11px] text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="在设置中心里批量管理渠道和分组"
          >
            管理
          </button>
          <button
            onClick={() => setAddingGroup(true)}
            className="rounded px-1 text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="新建分组"
          >
            ＋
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
                className={`group/header flex items-center gap-1 rounded px-2 py-1 ${
                  dropHint === headerHint ? 'bg-accent/15 ring-1 ring-accent/40' : ''
                }`}
                onContextMenu={(ev) => {
                  if (dragRef.current) return
                  if (!folder) {
                    ev.preventDefault()
                    onToggleCollapse(name)
                    return
                  }
                  ctx.open(
                    ev,
                    groupMenuItems(folder, {
                      onChanged,
                      onShow: () => onSelect({ type: 'folder', folder: folder.name }),
                      onToggleCollapse: () => onToggleCollapse(name),
                      collapsed: isCollapsed,
                      unread,
                      onEdit: () => setMenuFor(name),
                    }),
                    `${folder.icon || '📁'} ${folder.name}`,
                  )
                }}
              >
                <button
                  onClick={() => onToggleCollapse(name)}
                  className="text-[10px] text-ink-soft hover:text-ink"
                  title={isCollapsed ? '展开' : '折叠'}
                >
                  {isCollapsed ? '▸' : '▾'}
                </button>
                {folder?.icon && <span className="text-xs">{folder.icon}</span>}
                <button
                  className="flex-1 truncate text-left text-[11px] font-semibold uppercase tracking-wider text-ink-soft hover:text-ink"
                  onClick={() => folder && onSelect({ type: 'folder', folder: folder.name })}
                  title={folder ? `只看「${folder.name}」` : '没有归入任何分组的源'}
                >
                  {name}
                </button>
                {unread > 0 && <span className="text-[11px] text-ink-soft">{unread}</span>}
                {folder && (
                  <button
                    onClick={() => setMenuFor(menuFor === name ? null : name)}
                    className="rounded px-1 text-ink-soft opacity-0 hover:bg-surface-alt hover:text-ink group-hover/header:opacity-100"
                    title="分组操作"
                  >
                    ⋯
                  </button>
                )}
              </div>

              {folder && menuFor === name && (
                <GroupMenu
                  folder={folder}
                  feedCount={list.length}
                  onClose={() => setMenuFor(null)}
                  onChanged={() => {
                    setMenuFor(null)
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
                        dragRef.current = { kind: 'feed', id: feed.id }
                        ev.dataTransfer.effectAllowed = 'move'
                      }}
                      onDragOver={(ev) => allowDrop(ev, hint)}
                      onDragLeave={() => setDropHint((h) => (h === hint ? null : h))}
                      onDrop={(ev) => onFeedDrop(ev, feed)}
                      className={dropHint === hint ? 'border-t-2 border-accent' : 'border-t-2 border-transparent'}
                    >
                      <div
                        className={rowClass(same(selection, { type: 'feed', feedId: feed.id }))}
                        onContextMenu={(ev) => openFeedMenu(ev, feed)}
                      >
                        <span className="cursor-grab text-ink-soft opacity-0 group-hover/row:opacity-60" title="拖动排序或换分组">
                          ⠿
                        </span>
                        <button
                          className="flex min-w-0 flex-1 items-center gap-2"
                          onClick={() => onSelect({ type: 'feed', feedId: feed.id })}
                          title={feed.last_error ?? feed.external_id}
                        >
                          <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={feed.icon} />
                          <span className={`flex-1 truncate text-left ${feed.is_active ? '' : 'line-through opacity-50'}`}>
                            {feed.title}
                          </span>
                        </button>
                        {feed.pain_scan && <span title="已开启痛点扫描">🎯</span>}
                        {feed.last_error && <span title={feed.last_error}>⚠️</span>}
                        {feed.unread > 0 && <span className="text-xs text-ink-soft">{feed.unread}</span>}
                        <button
                          onClick={() => setMenuFor(menuFor === hint ? null : hint)}
                          className="rounded px-1 text-ink-soft opacity-0 hover:bg-surface-alt hover:text-ink group-hover/row:opacity-100"
                          title="订阅源操作"
                        >
                          ⋯
                        </button>
                      </div>
                      {menuFor === hint && (
                        <FeedMenu
                          feed={feed}
                          folders={order.folders}
                          onClose={() => setMenuFor(null)}
                          onChanged={() => {
                            setMenuFor(null)
                            onChanged()
                          }}
                        />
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

      <footer className="flex items-center gap-1 border-t border-line px-3 py-2">
        <button
          onClick={onCycleTheme}
          className="rounded-md px-2 py-1.5 text-sm hover:bg-surface-alt"
          title={`主题：${THEME_NAME[theme]} —— 点击切换`}
        >
          {THEME_ICON[theme]}
        </button>
        {busy && <span className="text-[11px] text-ink-soft">保存中…</span>}
        <button
          onClick={() => onSelect({ type: 'system' })}
          className="ml-auto rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink"
          title="系统总览：服务器上各个服务的状态和连接关系"
        >
          🗺️
        </button>
        <button
          onClick={onOpenSettings}
          className="rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink"
          title="设置（,）"
        >
          ⚙️
        </button>
        <AccountButton />
      </footer>
      {ctx.menu}
    </aside>
  )
}

const PANEL = 'mx-2 my-1 space-y-2 rounded-lg border border-line bg-surface p-2.5 text-xs'
const INPUT = 'w-full rounded-md border border-line bg-surface px-2 py-1.5'

/** Bring a just-opened inline panel fully into view.
 *
 *  These panels open in place inside a scrolling column, so one belonging to the
 *  last group renders below the fold: the Save and Delete buttons are in the DOM
 *  and simply cannot be seen or reached, because the container is already
 *  scrolled to its end. `nearest` scrolls only when that is actually the case,
 *  so a panel opened mid-list does not jump the sidebar around for no reason.
 */
function usePanelInView<T extends HTMLElement = HTMLDivElement>() {
  const ref = useRef<T>(null)
  useEffect(() => {
    ref.current?.scrollIntoView({ block: 'nearest' })
  }, [])
  return ref
}

function NewGroup({ onCancel, onDone }: { onCancel: () => void; onDone: () => void }) {
  const panel = usePanelInView<HTMLFormElement>()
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
    <form ref={panel} onSubmit={submit} className={PANEL}>
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="分组名称"
        className={INPUT}
        autoFocus
      />
      <IconPicker value={icon} onChange={setIcon} />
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
  )
}

function IconPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1">
      {ICON_CHOICES.map((choice) => (
        <button
          key={choice}
          type="button"
          onClick={() => onChange(choice)}
          className={`rounded px-1.5 py-0.5 ${value === choice ? 'bg-accent/20 ring-1 ring-accent' : 'hover:bg-surface-alt'}`}
        >
          {choice}
        </button>
      ))}
    </div>
  )
}

function GroupMenu({
  folder, feedCount, onClose, onChanged,
}: {
  folder: Folder
  feedCount: number
  onClose: () => void
  onChanged: () => void
}) {
  const panel = usePanelInView()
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
      <div ref={panel} className={PANEL}>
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
        <button
          disabled={busy}
          onClick={() => run(() => api.deleteFolder(folder.id, true))}
          className="w-full rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
        >
          连同 {feedCount} 个订阅源一起删除
        </button>
        {error && <p className="text-accent">{error}</p>}
        <button onClick={() => setConfirming(false)} className="w-full rounded-md px-2 py-1 hover:bg-surface-alt">
          取消
        </button>
      </div>
    )
  }

  return (
    <div ref={panel} className={PANEL}>
      <input value={name} onChange={(e) => setName(e.target.value)} className={INPUT} autoFocus />
      <IconPicker value={icon} onChange={setIcon} />
      {error && <p className="text-accent">{error}</p>}
      <div className="flex gap-2">
        <button
          disabled={busy || !name.trim()}
          onClick={() => run(() => api.updateFolder(folder.id, { name: name.trim(), icon }))}
          className="flex-1 rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
        >
          保存
        </button>
        <button onClick={onClose} className="rounded-md px-2 py-1.5 hover:bg-surface-alt">
          取消
        </button>
      </div>
      <button
        onClick={() => setConfirming(true)}
        className="w-full rounded-md px-2 py-1 text-accent hover:bg-accent/10"
      >
        删除分组…
      </button>
    </div>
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
  const panel = usePanelInView()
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
    <div ref={panel} className={PANEL}>
      <input value={title} onChange={(e) => setTitle(e.target.value)} className={INPUT} />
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

function AddFeed({
  onDone, telegramEnabled, xSearchEnabled, searchPlatforms, folders,
}: {
  onDone: () => void
  telegramEnabled: boolean
  xSearchEnabled: boolean
  /** 哪些平台有能拿来搜的号（小红书 / 抖音 / 快手要登录，B 站不用）。 */
  searchPlatforms: Record<string, boolean>
  folders: Folder[]
}) {
  const [kind, setKind] = useState<FeedKind>('rss')
  const [value, setValue] = useState('')
  const [folder, setFolder] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])

  useEffect(() => {
    api.presets().then(setPresets).catch(() => setPresets([]))
  }, [])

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
    rss: 'https://example.com/feed.xml',
    telegram: '-1001234567890 或 @频道名',
    github_trending: 'python:daily（留空 = 全部语言）',
    hackernews: 'front_page 或 story:100（按分数过滤）',
    twitter: 'dotey（只填用户名，不含 @）',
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
  }

  const hint: Partial<Record<FeedKind, string>> = {
    hackernews:
      'search:"短语" 搜全部帖子，ask:"短语" 只搜 Ask HN；短语要加英文引号，不加会按单词匹配、结果很杂。这两种默认开痛点扫描。',
    push: '不由服务器抓取：外部程序带 X-Push-Token 往 /api/feeds/{id}/entries 推条目（口令在 .env 的 INFOHUB_PUSH_TOKEN）。',
    x_search: xSearchEnabled
      ? '一个源 = 一个搜索词，默认一天搜一轮。引号里的短语会再核对一遍必须出现在正文里。'
      : '还没填 X 账号的 auth_token（设置中心 → 信息采集 → 需求雷达），填之前这类源不会抓取。',
    xhs_search: searchPlatforms.xiaohongshu
      ? '一个源 = 一个搜索词，按最新排取一页；标题像在求助的会开详情取正文。用小红书的搜索号（标识 radar）去搜。'
      : '还没有登录好的小红书号：在「设置 → 发布 → 自媒体账号」加一个标识为 radar 的小红书号并扫码（专门拿来搜，不拿来发）。',
    social_search:
      '一个源 = 一个平台的一个搜索词，默认一天搜一轮。B 站不登录也能搜；抖音、快手、小红书要一个标识为 radar 的号在网页版登录（设置 → 发布 → 自媒体账号）。' +
      (['douyin', 'kuaishou', 'xiaohongshu'].filter((p) => !searchPlatforms[p]).length
        ? `现在还没号的：${['douyin', 'kuaishou', 'xiaohongshu'].filter((p) => !searchPlatforms[p]).map((p) => ({ douyin: '抖音', kuaishou: '快手', xiaohongshu: '小红书' })[p]).join('、')}。`
        : ''),
    v2ex: '过滤可选 ask（只留求工具 / 有偿类）、gig（只留外包兼职）或不填（全收）。',
    epwk: '外包悬赏任务，只能匿名看第一页，一天一轮；只留软件 / AI / 工具类。',
    reddit:
      'Reddit 对这台机器限流很紧，一轮里每个版块之间会等一分多钟，版块越多一轮越久。',
    douyin_hot: '抖音网页热搜榜（匿名接口，直连）。每小时一次，返回空内容会记为失败。',
    xhs_hot_60s:
      '⚠ 第三方来源：经公开接口 60s.viki.moe 获取小红书热榜，随时可能失效；失败会计入错误数。不想依赖它就停用这个源。',
  }

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.addFeed({
        kind,
        external_id: value.trim() || (kind === 'douyin_hot' || kind === 'xhs_hot_60s' ? 'hot' : ''),
        title: kind === 'douyin_hot' ? '抖音热榜' : kind === 'xhs_hot_60s' ? '小红书热榜（第三方 60s 接口）' : undefined,
        folder: folder.trim() || undefined,
      })
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="mx-2 mb-2 space-y-2 rounded-lg border border-line bg-surface p-3 text-sm">
      <select
        value={kind}
        onChange={(e) => setKind(e.target.value as FeedKind)}
        className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
      >
        <option value="rss">RSS / Atom</option>
        <option value="github_trending">GitHub Trending</option>
        <option value="hackernews">Hacker News</option>
        <option value="reddit">Reddit</option>
        <option value="douyin_hot">抖音热榜</option>
        <option value="xhs_hot_60s">小红书热榜（第三方 60s 接口，可能失效）</option>
        <option value="twitter">X (Twitter)</option>
        <option value="telegram" disabled={!telegramEnabled}>
          Telegram{telegramEnabled ? '' : '（未在 .env 中启用）'}
        </option>
        <optgroup label="需求雷达（按关键词搜求助帖）">
          <option value="x_search">X 搜索</option>
          <option value="xhs_search">小红书搜索</option>
          <option value="social_search">国内平台搜索（抖音 / B站 / 快手 / 小红书）</option>
          <option value="v2ex">V2EX 节点</option>
          <option value="epwk">一品威客任务大厅</option>
          <option value="push">外部推送</option>
        </optgroup>
      </select>
      <input
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder={placeholder[kind]}
        className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
        autoFocus
      />
      {hint[kind] && <p className="text-[11px] leading-relaxed text-ink-soft">{hint[kind]}</p>}
      <select
        value={folder}
        onChange={(e) => setFolder(e.target.value)}
        className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
      >
        <option value="">未分组</option>
        {folders.map((f) => (
          <option key={f.id} value={f.name}>
            {f.name}
          </option>
        ))}
      </select>
      {error && <p className="text-xs text-accent">{error}</p>}
      <button
        type="submit"
        disabled={busy || (kind !== 'github_trending' && kind !== 'douyin_hot' && kind !== 'xhs_hot_60s' && !value.trim())}
        className="w-full rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
      >
        {busy ? '添加中…' : '添加'}
      </button>
      {presets.length > 0 && (
        <div className="space-y-1.5 border-t border-line pt-2">
          <p className="text-[11px] text-ink-soft">或者一次加一整套：</p>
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
        </div>
      )}
    </form>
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
      className={`group/row flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
        on ? 'bg-accent/12 text-accent font-medium' : 'hover:bg-surface-alt'
      }`}
      onClick={() => onSelect(target)}
      title={hint}
    >
      <span>{icon}</span>
      <span className="flex-1">{label}</span>
      {badge && <span className="text-xs text-ink-soft">{badge}</span>}
    </button>
  )
}
