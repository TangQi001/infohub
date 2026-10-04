import { useEffect, useState } from 'react'
import { api, type Feed } from '../lib/api'
import FeedIcon, { KIND_EMOJI } from './FeedIcon'

/**
 * 渠道（订阅源）的「重命名 / 换图标」弹窗。
 *
 * 右键菜单在侧栏、设置中心的渠道表、条目右键里都有，各处不想各自养一份弹窗状态，
 * 所以做成「全局一个」：菜单调 openFeedEditor(feed, onChanged)，App 里挂着的 <FeedEditHost />
 * 收到事件就弹出来。
 */

type Request = { feed: Feed; onChanged: () => void }
const EVENT = 'infohub:edit-feed'

export function openFeedEditor(feed: Feed, onChanged: () => void) {
  window.dispatchEvent(new CustomEvent<Request>(EVENT, { detail: { feed, onChanged } }))
}

// 常用的几类：信息源、科技、财经、社区、内容形式……挑不到就在下面自己填 emoji 或图片地址。
const CHOICES = [
  '📡', '📰', '🗞️', '📝', '📚', '📖', '🔖', '⭐', '🔥', '💡', '🎯', '🧪',
  '🤖', '🧠', '💻', '🛠️', '⚙️', '🔧', '🐙', '🟠', '🚀', '🛰️', '🔬', '📊',
  '📈', '💰', '💹', '🏦', '🌍', '🇨🇳', '🇺🇸', '🇯🇵', '🎬', '🎵', '📷', '🎮',
  '💬', '👽', '✈️', '𝕏', '📕', '📒', '💼', '🏠', '❤️', '🍜', '⚽', '🎨',
]

export function FeedEditHost() {
  const [req, setReq] = useState<Request | null>(null)
  const [title, setTitle] = useState('')
  const [icon, setIcon] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const onOpen = (e: Event) => {
      const r = (e as CustomEvent<Request>).detail
      setReq(r)
      setTitle(r.feed.title)
      setIcon(r.feed.icon ?? '')
      setError(null)
    }
    window.addEventListener(EVENT, onOpen)
    return () => window.removeEventListener(EVENT, onOpen)
  }, [])

  useEffect(() => {
    if (!req) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setReq(null)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [req])

  if (!req) return null
  const { feed } = req
  const dirty = title.trim() !== feed.title || icon.trim() !== (feed.icon ?? '')

  const save = async () => {
    if (!title.trim()) return
    setBusy(true)
    setError(null)
    try {
      await api.updateFeed(feed.id, { title: title.trim(), icon: icon.trim() })
      req.onChanged()
      setReq(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && setReq(null)}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
        className="w-full max-w-md space-y-4 rounded-xl border border-line bg-surface p-5 shadow-xl"
      >
        <div className="flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-surface-alt">
            <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={icon.trim() || null} size={24} />
          </span>
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-semibold">重命名 / 换图标</h3>
            <p className="truncate text-xs text-ink-soft" title={feed.external_id}>
              {feed.external_id}
            </p>
          </div>
        </div>

        <label className="block space-y-1 text-xs">
          <span className="text-ink-soft">名称</span>
          <input
            autoFocus
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={300}
            className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-accent"
          />
        </label>

        <div className="space-y-1.5 text-xs">
          <span className="text-ink-soft">图标</span>
          <div className="grid grid-cols-12 gap-1">
            {CHOICES.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setIcon(c)}
                className={`flex h-7 items-center justify-center rounded text-base ${
                  icon === c ? 'bg-accent/20 ring-1 ring-accent' : 'hover:bg-surface-alt'
                }`}
              >
                {c}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <input
              value={icon}
              onChange={(e) => setIcon(e.target.value)}
              placeholder="或者自己填：一个 emoji，或者图片地址 https://…"
              className="min-w-0 flex-1 rounded-md border border-line bg-surface px-2 py-1 outline-none focus:border-accent"
            />
            <button
              type="button"
              onClick={() => setIcon('')}
              className="shrink-0 rounded-md border border-line px-2 py-1 hover:bg-surface-alt"
              title={`默认图标：${feed.kind === 'rss' ? '网站自己的 favicon，' : ''}${KIND_EMOJI[feed.kind]}`}
            >
              恢复默认
            </button>
          </div>
        </div>

        {error && <p className="text-xs text-accent">{error}</p>}

        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => setReq(null)} className="rounded-md px-3 py-1.5 text-sm hover:bg-surface-alt">
            取消
          </button>
          <button
            type="submit"
            disabled={busy || !title.trim() || !dirty}
            className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
          >
            {busy ? '保存中…' : '保存'}
          </button>
        </div>
      </form>
    </div>
  )
}
