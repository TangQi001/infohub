import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, KIND_LABEL, type ClientConfig, type Feed, type FeedKind, type Folder } from '../lib/api'
import FeedIcon from './FeedIcon'
import type { Mode, Theme } from '../lib/prefs'

export type Selection =
  | { type: 'all' }
  | { type: 'starred' }
  | { type: 'report' }
  | { type: 'pain' }
  | { type: 'create-material' }
  | { type: 'create-daily' }
  | { type: 'kind'; kind: FeedKind }
  | { type: 'folder'; folder: string }
  | { type: 'feed'; feedId: number }

interface Props {
  mode: Mode
  onToggleMode: () => void
  feeds: Feed[]
  folders: Folder[]
  selection: Selection
  config: ClientConfig | null
  collapsed: string[]
  createCounts: { material: number; daily: number }
  onToggleCollapse: (folder: string) => void
  onSelect: (s: Selection) => void
  onChanged: () => void
  telegramEnabled: boolean
  theme: Theme
  onCycleTheme: () => void
  onOpenSettings: () => void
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
  return true
}

type Drag = { kind: 'feed'; id: number } | { kind: 'folder'; id: number }

export default function Sidebar({
  mode, onToggleMode, feeds, folders, selection, config, collapsed, createCounts,
  onToggleCollapse, onSelect, onChanged, telegramEnabled, theme, onCycleTheme, onOpenSettings,
}: Props) {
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
        <nav className="flex-1 overflow-y-auto px-2 pb-4 text-sm">
          <button
            className={rowClass(same(selection, { type: 'create-material' }))}
            onClick={() => onSelect({ type: 'create-material' })}
            title="把收藏的文章做成视频"
          >
            <span>🎬</span>
            <span className="flex-1">素材收藏</span>
            {createCounts.material > 0 && <span className="text-xs text-ink-soft">{createCounts.material}</span>}
          </button>
          <button
            className={rowClass(same(selection, { type: 'create-daily' }))}
            onClick={() => onSelect({ type: 'create-daily' })}
            title="把每日日报做成视频"
          >
            <span>📰</span>
            <span className="flex-1">每日日报</span>
            {createCounts.daily > 0 && <span className="text-xs text-ink-soft">{createCounts.daily}</span>}
          </button>
          <p className="mt-4 px-2 text-[11px] leading-relaxed text-ink-soft">
            视频由服务器上的 agent 流水线在后台生成：阅读器里点 ★ 收藏的文章自动进素材队列，
            日报生成完成后自动进日报队列。
          </p>
        </nav>
      ) : (
        <>
      {adding && (
        <AddFeed
          telegramEnabled={telegramEnabled}
          mediacrawlerEnabled={config?.mediacrawler_enabled ?? false}
          folders={order.folders}
          onDone={() => {
            setAdding(false)
            onChanged()
          }}
        />
      )}

      <nav className="flex-1 overflow-y-auto px-2 pb-4 text-sm" onDragEnd={endDrag}>
        <button className={rowClass(same(selection, { type: 'all' }))} onClick={() => onSelect({ type: 'all' })}>
          <span>🗞️</span>
          <span className="flex-1">全部</span>
          {totalUnread > 0 && <span className="text-xs text-ink-soft">{totalUnread}</span>}
        </button>

        <button
          className={rowClass(same(selection, { type: 'report' }))}
          onClick={() => onSelect({ type: 'report' })}
          title="每日日报"
        >
          <span>📰</span>
          <span className="flex-1">日报</span>
        </button>

        {config?.pain_enabled && (
          <button
            className={rowClass(same(selection, { type: 'pain' }))}
            onClick={() => onSelect({ type: 'pain' })}
            title="按痛点分数排序的社区内容"
          >
            <span>🎯</span>
            <span className="flex-1">痛点雷达</span>
          </button>
        )}

        <button
          className={rowClass(same(selection, { type: 'starred' }))}
          onClick={() => onSelect({ type: 'starred' })}
        >
          <span>⭐</span>
          <span className="flex-1">收藏</span>
        </button>

        {kinds.length > 1 && (
          <>
            <p className="mt-4 px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
              来源类型
            </p>
            {kinds.map((kind) => (
              <button
                key={kind}
                className={rowClass(same(selection, { type: 'kind', kind }))}
                onClick={() => onSelect({ type: 'kind', kind })}
              >
                <FeedIcon kind={kind} />
                <span className="flex-1 truncate">{KIND_LABEL[kind]}</span>
              </button>
            ))}
          </>
        )}

        <div className="mt-4 flex items-center px-2 pb-1">
          <span className="flex-1 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
            分组
          </span>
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
                      <div className={rowClass(same(selection, { type: 'feed', feedId: feed.id }))}>
                        <span className="cursor-grab text-ink-soft opacity-0 group-hover/row:opacity-60" title="拖动排序或换分组">
                          ⠿
                        </span>
                        <button
                          className="flex min-w-0 flex-1 items-center gap-2"
                          onClick={() => onSelect({ type: 'feed', feedId: feed.id })}
                          title={feed.last_error ?? feed.external_id}
                        >
                          <FeedIcon kind={feed.kind} siteUrl={feed.site_url} />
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
          onClick={onOpenSettings}
          className="ml-auto rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink"
          title="设置（,）"
        >
          ⚙️
        </button>
      </footer>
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

  return (
    <div ref={panel} className={PANEL}>
      <input value={title} onChange={(e) => setTitle(e.target.value)} className={INPUT} />
      <select
        value={feed.folder ?? ''}
        onChange={(e) => run(() => api.updateFeed(feed.id, { folder: e.target.value || null }))}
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
  onDone, telegramEnabled, mediacrawlerEnabled, folders,
}: {
  onDone: () => void
  telegramEnabled: boolean
  mediacrawlerEnabled: boolean
  folders: Folder[]
}) {
  const [kind, setKind] = useState<FeedKind>('rss')
  const [value, setValue] = useState('')
  const [folder, setFolder] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const placeholder: Record<FeedKind, string> = {
    rss: 'https://example.com/feed.xml',
    telegram: '-1001234567890 或 @频道名',
    github_trending: 'python:daily（留空 = 全部语言）',
    hackernews: 'front_page 或 story:100（按分数过滤）',
    twitter: 'dotey（只填用户名，不含 @）',
    reddit: 'SaaS 或 Entrepreneur:top:week 或 search:关键词',
    mediacrawler: 'xhs:search:AI 工具（平台:类型:参数）',
  }

  const hint: Partial<Record<FeedKind, string>> = {
    reddit:
      'Reddit 对这台机器限流很紧，一轮里每个版块之间会等一分多钟，版块越多一轮越久。',
    mediacrawler: mediacrawlerEnabled
      ? '平台可填 xhs / dy / ks / bili / wb / tieba / zhihu。'
      : '还没配置 MediaCrawler 服务地址（设置 → 抓取），配置前这类源不会抓取。',
  }

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.addFeed({
        kind,
        external_id: value.trim(),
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
        <option value="mediacrawler">国内社区（小红书 / 抖音 / B站 …）</option>
        <option value="twitter">X (Twitter)</option>
        <option value="telegram" disabled={!telegramEnabled}>
          Telegram{telegramEnabled ? '' : '（未在 .env 中启用）'}
        </option>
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
        disabled={busy || (kind !== 'github_trending' && !value.trim())}
        className="w-full rounded-md bg-accent px-2 py-1.5 font-medium text-white disabled:opacity-40"
      >
        {busy ? '添加中…' : '添加'}
      </button>
    </form>
  )
}
