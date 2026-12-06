import { api, type Entry, type Feed, type Folder } from './api'
import type { MenuItem } from '../components/ContextMenu'
import { openFeedEditor } from '../components/FeedEditDialog'

/**
 * 右键菜单的内容。侧栏的源、分组头、条目列表、设置中心的渠道表都从这里取，
 * 同一个动作在哪儿点都是同一段代码、同一个确认框。
 */

/** 跑一个会改服务端的动作；失败就直说，成功后让调用方刷新。 */
async function run(fn: () => Promise<unknown>, done: () => void) {
  try {
    await fn()
  } catch (err) {
    window.alert(`操作失败：${err instanceof Error ? err.message : String(err)}`)
  } finally {
    done()
  }
}

/** 「移到分组」二级菜单：未分组、现有分组（当前所在的打勾）、新建分组。 */
export function moveToGroupItems(
  current: string | null,
  folders: Folder[],
  move: (folder: string | null) => void,
): MenuItem[] {
  const sorted = [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
  return [
    { label: '未分组', glyph: 'inbox', checked: !current, onClick: () => move(null) },
    ...sorted.map<MenuItem>((f) => ({
      label: f.name,
      glyph: 'folder',
      checked: current === f.name,
      onClick: () => move(f.name),
    })),
    { separator: true },
    {
      label: '新建分组…',
      glyph: 'plus',
      onClick: () => {
        const name = window.prompt('新分组的名字')?.trim()
        // 后端遇到没见过的分组名会顺手建出来（_ensure_folder），这里不用先建。
        if (name) move(name)
      },
    },
  ]
}

export interface FeedMenuHandlers {
  folders: Folder[]
  onChanged: () => void
  /** 只看这个源。在设置中心里没有阅读视图，可以不给。 */
  onShow?: () => void
  /** 打开侧栏里那块完整的编辑面板。 */
  onEdit?: () => void
}

export function feedMenuItems(feed: Feed, h: FeedMenuHandlers): MenuItem[] {
  const patch = (body: Parameters<typeof api.updateFeed>[1]) => run(() => api.updateFeed(feed.id, body), h.onChanged)
  const items: MenuItem[] = []

  if (h.onShow) items.push({ label: '查看渠道', glyph: 'eye', onClick: h.onShow })
  if (feed.site_url) {
    items.push({ label: '打开网站', glyph: 'external', onClick: () => window.open(feed.site_url!, '_blank', 'noopener') })
  }
  if (items.length) items.push({ separator: true })

  items.push(
    {
      label: feed.is_favorite ? '取消常用' : '设为常用',
      glyph: 'star',
      onClick: () => void patch({ is_favorite: !feed.is_favorite }),
    },
    {
      label: '移到分组',
      glyph: 'folder',
      hint: feed.folder ?? '未分组',
      children: moveToGroupItems(feed.folder, h.folders, (folder) =>
        // 空字符串才是「移出分组」；null 在 PATCH 里表示「不改」。
        void patch({ folder: folder ?? '' }),
      ),
    },
    { separator: true },
    {
      label: '全部标为已读',
      glyph: 'checks',
      disabled: feed.unread === 0,
      hint: feed.unread ? String(feed.unread) : undefined,
      onClick: () => void run(() => api.markAllRead({ feed_id: feed.id }), h.onChanged),
    },
    {
      label: '痛点扫描',
      glyph: 'radar',
      checked: feed.pain_scan,
      onClick: () => void patch({ pain_scan: !feed.pain_scan }),
    },
    {
      label: feed.is_active ? '暂停抓取' : '恢复抓取',
      glyph: feed.is_active ? 'pause' : 'play',
      onClick: () => void patch({ is_active: !feed.is_active }),
    },
    { label: '重命名 / 换图标…', glyph: 'edit', onClick: () => openFeedEditor(feed, h.onChanged) },
  )
  if (h.onEdit) items.push({ label: '更多设置…', glyph: 'settings', onClick: h.onEdit })
  items.push(
    { separator: true },
    {
      label: '删除渠道…',
      glyph: 'trash',
      danger: true,
      onClick: () => {
        if (window.confirm(`删除「${feed.title}」及它抓到的全部内容？删了就找不回来。`)) {
          void run(() => api.deleteFeed(feed.id), h.onChanged)
        }
      },
    },
  )
  return items
}

export interface GroupMenuHandlers {
  onChanged: () => void
  onShow: () => void
  onToggleCollapse: () => void
  collapsed: boolean
  unread: number
  /** 打开侧栏里的分组编辑面板（换图标、连源一起删）。 */
  onEdit: () => void
  /** 开关该分组的每日 AI 日报。 */
  onToggleDigest?: (folder: Folder) => void
  /** 立即生成该分组的今日 AI 日报。 */
  onGenerateDigest?: (folder: Folder) => void
}

export function groupMenuItems(folder: Folder, h: GroupMenuHandlers): MenuItem[] {
  const items: MenuItem[] = [
    { label: '查看分组', glyph: 'eye', onClick: h.onShow },
    { label: h.collapsed ? '展开' : '折叠', glyph: h.collapsed ? 'down' : 'right', onClick: h.onToggleCollapse },
    {
      label: '全部标为已读',
      glyph: 'checks',
      disabled: h.unread === 0,
      hint: h.unread ? String(h.unread) : undefined,
      onClick: () => void run(() => api.markAllRead({ folder: folder.name }), h.onChanged),
    },
    { separator: true },
    {
      label: '每日 AI 日报',
      glyph: 'sparkles',
      checked: Boolean(folder.daily_digest_enabled),
      hint: folder.daily_digest_enabled ? '已开启' : undefined,
      onClick: () => {
        if (h.onToggleDigest) h.onToggleDigest(folder)
        else void run(() => api.updateFolder(folder.id, { daily_digest_enabled: !folder.daily_digest_enabled }), h.onChanged)
      },
    },
  ]
  if (h.onGenerateDigest) {
    items.push({
      label: '立即生成今日日报',
      glyph: 'file',
      onClick: () => h.onGenerateDigest!(folder),
    })
  }
  items.push(
    { separator: true },
    { label: '编辑分组…', glyph: 'edit', onClick: h.onEdit },
    { separator: true },
    {
      label: '删除分组…',
      glyph: 'trash',
      danger: true,
      onClick: () => {
        if (window.confirm(`删除分组「${folder.name}」？里面的订阅源会移到「未分组」，不会被删。`)) {
          void run(() => api.deleteFolder(folder.id, false), h.onChanged)
        }
      },
    },
  )
  return items
}

export interface EntryMenuHandlers {
  feed: Feed | undefined
  folders: Folder[]
  onToggleStar: (e: Entry) => void
  onToggleRead: (e: Entry) => void
  /** 排进 CreateHub 视频队列。 */
  onMakeVideo: (e: Entry) => void
  onFeedsChanged: () => void
  onShowFeed: (feedId: number) => void
}

export function entryMenuItems(entry: Entry, h: EntryMenuHandlers): MenuItem[] {
  const items: MenuItem[] = [
    {
      label: entry.is_starred ? '取消收藏' : '收藏',
      icon: entry.is_starred ? '★' : '☆',
      hint: 's',
      onClick: () => h.onToggleStar(entry),
    },
    {
      label: entry.is_read ? '标为未读' : '标为已读',
      icon: entry.is_read ? '○' : '●',
      hint: 'm',
      onClick: () => h.onToggleRead(entry),
    },
    { label: '做成视频', icon: '🎬', hint: 'v', onClick: () => h.onMakeVideo(entry) },
  ]
  if (entry.url) {
    items.push(
      { label: '打开原文', icon: '↗', hint: 'o', onClick: () => window.open(entry.url!, '_blank', 'noopener') },
      {
        label: '复制链接',
        icon: '🔗',
        onClick: () => void navigator.clipboard?.writeText(entry.url!).catch(() => undefined),
      },
    )
  }
  if (h.feed) {
    items.push(
      { separator: true },
      {
        label: `来源：${h.feed.title}`,
        icon: '📡',
        children: feedMenuItems(h.feed, {
          folders: h.folders,
          onChanged: h.onFeedsChanged,
          onShow: () => h.onShowFeed(h.feed!.id),
        }),
      },
    )
  }
  return items
}
