import { useMemo, useState } from 'react'
import { api, KIND_LABEL, type Feed, type FeedKind } from '../lib/api'
import FeedIcon from './FeedIcon'
import type { Theme } from '../lib/prefs'

export type Selection =
  | { type: 'all' }
  | { type: 'starred' }
  | { type: 'kind'; kind: FeedKind }
  | { type: 'folder'; folder: string }
  | { type: 'feed'; feedId: number }

interface Props {
  feeds: Feed[]
  selection: Selection
  onSelect: (s: Selection) => void
  onChanged: () => void
  telegramEnabled: boolean
  theme: Theme
  onCycleTheme: () => void
  onOpenSettings: () => void
}

const THEME_ICON: Record<Theme, string> = { light: '☀️', dark: '🌙', system: '🖥️' }
const THEME_NAME: Record<Theme, string> = { light: '浅色', dark: '深色', system: '跟随系统' }

function same(a: Selection, b: Selection): boolean {
  if (a.type !== b.type) return false
  if (a.type === 'feed' && b.type === 'feed') return a.feedId === b.feedId
  if (a.type === 'folder' && b.type === 'folder') return a.folder === b.folder
  if (a.type === 'kind' && b.type === 'kind') return a.kind === b.kind
  return true
}

export default function Sidebar({
  feeds, selection, onSelect, onChanged, telegramEnabled, theme, onCycleTheme, onOpenSettings,
}: Props) {
  const [adding, setAdding] = useState(false)
  const visible = useMemo(() => feeds.filter((f) => f.external_id !== '__seeded__'), [feeds])

  const byFolder = useMemo(() => {
    const map = new Map<string, Feed[]>()
    for (const f of visible) {
      const key = f.folder || '未分组'
      const list = map.get(key)
      if (list) list.push(f)
      else map.set(key, [f])
    }
    return [...map.entries()].sort(([a], [b]) => a.localeCompare(b))
  }, [visible])

  const totalUnread = visible.reduce((n, f) => n + f.unread, 0)
  const kinds = useMemo(
    () => [...new Set(visible.map((f) => f.kind))] as FeedKind[],
    [visible],
  )

  const rowClass = (selected: boolean) =>
    `flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
      selected ? 'bg-accent/12 text-accent font-medium' : 'hover:bg-surface-alt'
    }`

  return (
    <aside className="flex w-64 shrink-0 flex-col border-r border-line bg-surface-alt/40">
      <div className="flex items-center justify-between px-4 py-3.5">
        <span className="text-base font-semibold tracking-tight">InfoHub</span>
        <button
          onClick={() => setAdding((v) => !v)}
          className="rounded-md px-2 py-1 text-lg leading-none text-ink-soft hover:bg-surface-alt hover:text-ink"
          title="添加订阅源"
        >
          +
        </button>
      </div>

      {adding && (
        <AddFeed
          telegramEnabled={telegramEnabled}
          onDone={() => {
            setAdding(false)
            onChanged()
          }}
        />
      )}

      <nav className="flex-1 overflow-y-auto px-2 pb-4 text-sm">
        <button className={rowClass(same(selection, { type: 'all' }))} onClick={() => onSelect({ type: 'all' })}>
          <span>🗞️</span>
          <span className="flex-1">全部</span>
          {totalUnread > 0 && <span className="text-xs text-ink-soft">{totalUnread}</span>}
        </button>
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

        {byFolder.map(([folder, list]) => {
          const unread = list.reduce((n, f) => n + f.unread, 0)
          return (
            <div key={folder} className="mt-4">
              <button
                className="flex w-full items-center px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-soft hover:text-ink"
                onClick={() => onSelect({ type: 'folder', folder })}
              >
                <span className="flex-1 text-left">{folder}</span>
                {unread > 0 && <span>{unread}</span>}
              </button>
              {list.map((feed) => (
                <button
                  key={feed.id}
                  className={rowClass(same(selection, { type: 'feed', feedId: feed.id }))}
                  onClick={() => onSelect({ type: 'feed', feedId: feed.id })}
                  title={feed.last_error ?? feed.external_id}
                >
                  <FeedIcon kind={feed.kind} siteUrl={feed.site_url} />
                  <span className={`flex-1 truncate ${feed.is_active ? '' : 'line-through opacity-50'}`}>
                    {feed.title}
                  </span>
                  {feed.last_error && <span title={feed.last_error}>⚠️</span>}
                  {feed.unread > 0 && <span className="text-xs text-ink-soft">{feed.unread}</span>}
                </button>
              ))}
            </div>
          )
        })}

        {visible.length === 0 && (
          <p className="px-2 py-8 text-center text-xs text-ink-soft">
            还没有订阅源，点右上角 + 添加。
          </p>
        )}
      </nav>

      <footer className="flex items-center gap-1 border-t border-line px-3 py-2">
        <button
          onClick={onCycleTheme}
          className="rounded-md px-2 py-1.5 text-sm hover:bg-surface-alt"
          title={`主题：${THEME_NAME[theme]} —— 点击切换`}
        >
          {THEME_ICON[theme]}
        </button>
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

function AddFeed({ onDone, telegramEnabled }: { onDone: () => void; telegramEnabled: boolean }) {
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
      <input
        value={folder}
        onChange={(e) => setFolder(e.target.value)}
        placeholder="分组（可选）"
        className="w-full rounded-md border border-line bg-surface px-2 py-1.5"
      />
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
