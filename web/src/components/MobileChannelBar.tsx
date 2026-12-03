import { useEffect, useMemo, useRef } from 'react'
import type { Feed, Folder, SourceModule } from '../lib/api'
import Icon from './Icon'
import type { Selection } from './Sidebar'

/**
 * 手机 / 平板上的「频道条」。
 *
 * 宽屏有常驻侧栏，窄屏侧栏是藏起来的抽屉，入口以前埋在「右上角图标 → 面板 → 分组导航」里，
 * 用户根本找不到，只能看「全部」。这里把最常用的切换直接摆在列表顶部：
 * 第一行 全部 / 收藏 / 各分组，选中分组后第二行是该分组下的各个源；「频道」按钮打开完整侧栏。
 * 宽屏（≥1024px）由 CSS 隐藏。
 */
export default function MobileChannelBar({ feeds, folders, modules = [], selection, onSelect, onOpenNav }: {
  feeds: Feed[]
  folders: Folder[]
  /** 信息渠道里自建的模块（审美网站等），排在收藏后面。 */
  modules?: SourceModule[]
  selection: Selection
  onSelect: (s: Selection) => void
  onOpenNav: () => void
}) {
  const active = useMemo(() => feeds.filter((f) => f.is_active), [feeds])
  const total = useMemo(() => active.reduce((n, f) => n + f.unread, 0), [active])
  const unreadOf = (name: string) => active.filter((f) => f.folder === name).reduce((n, f) => n + f.unread, 0)
  const loose = useMemo(() => active.filter((f) => !f.folder || !folders.some((x) => x.name === f.folder)), [active, folders])

  // 当前所在分组：选了分组就是它，选了某个源就是那个源所在的分组。
  const folderName = selection.type === 'folder'
    ? selection.folder
    : selection.type === 'feed' ? feeds.find((f) => f.id === selection.feedId)?.folder ?? null : null
  const subFeeds = useMemo(() => (folderName ? active.filter((f) => f.folder === folderName) : []), [active, folderName])

  const row = useRef<HTMLDivElement>(null)
  // 选中的 chip 滚到可见位置，免得切换后它躲在屏幕外。
  useEffect(() => {
    row.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'center' })
  }, [selection])

  const isFeed = (id: number) => selection.type === 'feed' && selection.feedId === id
  const chip = (key: string, pressed: boolean, label: React.ReactNode, onClick: () => void, count?: number) => (
    <button key={key} type="button" className="channel-chip" aria-pressed={pressed} onClick={onClick}>
      {label}{count ? <small>{count > 999 ? '999+' : count}</small> : null}
    </button>
  )

  return (
    <nav className="channel-bar" aria-label="频道">
      <div className="channel-row" ref={row}>
        <button type="button" className="channel-chip channel-menu" onClick={onOpenNav} aria-label="打开完整频道导航">
          <Icon name="menu" size={15} />频道
        </button>
        {chip('all', selection.type === 'all', '全部', () => onSelect({ type: 'all' }), total)}
        {chip('starred', selection.type === 'starred', '收藏', () => onSelect({ type: 'starred' }))}
        {modules.map((m) => chip(`m${m.id}`, selection.type === 'module' && selection.moduleId === m.id,
          <>{m.icon ? <span aria-hidden>{m.icon}</span> : null}{m.name}</>, () => onSelect({ type: 'module', moduleId: m.id }),
          active.filter((f) => f.module_id === m.id).reduce((n, f) => n + f.unread, 0)))}
        {folders.map((f) => chip(`f${f.id}`, folderName === f.name, <>{f.icon ? <span aria-hidden>{f.icon}</span> : null}{f.name}</>,
          () => onSelect({ type: 'folder', folder: f.name }), unreadOf(f.name)))}
        {loose.map((f) => chip(`l${f.id}`, isFeed(f.id), f.title, () => onSelect({ type: 'feed', feedId: f.id }), f.unread))}
      </div>
      {folderName && subFeeds.length > 0 && (
        <div className="channel-row channel-sub" aria-label={`${folderName} 下的来源`}>
          {chip('sub-all', selection.type === 'folder', '全部来源', () => onSelect({ type: 'folder', folder: folderName }))}
          {subFeeds.map((f) => chip(`s${f.id}`, isFeed(f.id), f.title, () => onSelect({ type: 'feed', feedId: f.id }), f.unread))}
        </div>
      )}
    </nav>
  )
}
