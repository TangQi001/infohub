import { useMemo, useState } from 'react'
import { api, type EntryNote, type NoteColor } from '../lib/api'
import Icon from './Icon'

export const NOTE_COLORS: { id: NoteColor; label: string; dot: string }[] = [
  { id: 'yellow', label: '琥珀黄', dot: '#f5c542' },
  { id: 'green', label: '青草绿', dot: '#4ade80' },
  { id: 'blue', label: '晴空蓝', dot: '#60a5fa' },
  { id: 'pink', label: '珊瑚粉', dot: '#f472b6' },
  { id: 'purple', label: '丁香紫', dot: '#c084fc' },
]

interface Props {
  notes: EntryNote[]
  loading: boolean
  activeEntryId: number | null
  activeNoteId: number | null
  starredCount?: number
  onSwitchToArticles: () => void
  onOpenNote: (note: EntryNote) => void
  onChanged: () => void
  onCollapse?: () => void
}

function relativeTime(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (mins < 1) return '刚刚'
  if (mins < 60) return `${mins} 分钟前`
  if (mins < 60 * 24) return `${Math.round(mins / 60)} 小时前`
  const days = Math.round(mins / 1440)
  if (days < 30) return `${days} 天前`
  return new Date(iso).toLocaleDateString('zh-CN')
}

export default function NotesList({
  notes,
  loading,
  activeEntryId,
  activeNoteId,
  starredCount,
  onSwitchToArticles,
  onOpenNote,
  onChanged,
  onCollapse,
}: Props) {
  const [search, setSearch] = useState('')
  const [colorFilter, setColorFilter] = useState<NoteColor | 'all'>('all')
  const [editingId, setEditingId] = useState<number | null>(null)
  const [draftNote, setDraftNote] = useState('')
  const [draftColor, setDraftColor] = useState<NoteColor>('yellow')
  const [saving, setSaving] = useState(false)

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return notes.filter((n) => {
      if (colorFilter !== 'all' && n.color !== colorFilter) return false
      if (!q) return true
      return (
        n.quote.toLowerCase().includes(q) ||
        n.note.toLowerCase().includes(q) ||
        (n.entry_title_translated || '').toLowerCase().includes(q) ||
        n.entry_title.toLowerCase().includes(q) ||
        n.feed_title.toLowerCase().includes(q)
      )
    })
  }, [notes, search, colorFilter])

  const startEdit = (ev: React.MouseEvent, item: EntryNote) => {
    ev.stopPropagation()
    setEditingId(item.id)
    setDraftNote(item.note)
    setDraftColor(item.color)
  }

  const saveEdit = async (ev: React.FormEvent, item: EntryNote) => {
    ev.preventDefault()
    ev.stopPropagation()
    setSaving(true)
    try {
      await api.updateNote(item.id, { note: draftNote, color: draftColor })
      setEditingId(null)
      onChanged()
    } finally {
      setSaving(false)
    }
  }

  const remove = async (ev: React.MouseEvent, item: EntryNote) => {
    ev.stopPropagation()
    if (!window.confirm('删除这条高亮与笔记？')) return
    await api.deleteNote(item.id)
    if (editingId === item.id) setEditingId(null)
    onChanged()
  }

  return (
    <section className="entry-list flex min-h-0 min-w-0 w-[24rem] shrink-0 flex-col" aria-label="我的笔记">
      <div className="inbox-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="inbox-search">
          <Icon name="search" size={16} />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索高亮引文、笔记想法或文章"
            aria-label="搜索笔记"
            type="search"
          />
        </div>

        {/* 收藏视图切换：收藏文章 / 我的笔记 */}
        <div className="starred-view-switch" role="tablist" aria-label="收藏视图切换">
          <button role="tab" aria-selected={false} onClick={onSwitchToArticles}>
            <Icon name="star" size={13} />
            <span>收藏文章</span>
            {starredCount != null && <em>{starredCount}</em>}
          </button>
          <button role="tab" aria-selected={true} className="is-active">
            <Icon name="note" size={13} />
            <span>我的笔记</span>
            <em>{notes.length}</em>
          </button>
        </div>

        <header className="inbox-toolbar">
          <div className="note-color-filters" role="group" aria-label="按高亮颜色筛选">
            <button
              className={`note-filter-chip ${colorFilter === 'all' ? 'is-active' : ''}`}
              onClick={() => setColorFilter('all')}
            >
              全部
            </button>
            {NOTE_COLORS.map((c) => (
              <button
                key={c.id}
                className={`note-filter-dot ${colorFilter === c.id ? 'is-active' : ''}`}
                style={{ '--hl-dot': c.dot } as React.CSSProperties}
                onClick={() => setColorFilter(colorFilter === c.id ? 'all' : c.id)}
                title={c.label}
                aria-label={`按${c.label}筛选`}
                aria-pressed={colorFilter === c.id}
              />
            ))}
          </div>
          <div className="ml-auto flex items-center gap-1">
            {onCollapse && (
              <button
                onClick={onCollapse}
                className="panel-collapse-button articles-collapse-button"
                title="收起列表"
                aria-label="收起列表"
              >
                <Icon name="back" size={14} />
              </button>
            )}
            <button onClick={onChanged} className="tool-button" title="刷新笔记" aria-label="刷新笔记">
              <Icon name="refresh" size={15} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </header>

        <div className="inbox-entries">
          {loading && notes.length === 0 && (
            <p className="px-4 py-6 text-sm text-ink-soft">加载笔记中…</p>
          )}
          {!loading && filtered.length === 0 && (
            <div className="px-4 py-12 text-center text-sm text-ink-soft">
              <Icon name="highlight" size={26} className="mx-auto mb-2 opacity-40" />
              <p>{notes.length === 0 ? '还没有任何划线笔记' : '没有匹配的笔记'}</p>
              <p className="mt-1.5 text-xs leading-relaxed">
                在阅读文章时选中任意文字，即可选择颜色高亮并写下你的想法。
              </p>
            </div>
          )}

          {filtered.map((item) => {
            const isActive = activeNoteId === item.id || (activeNoteId == null && activeEntryId === item.entry_id)
            const isEditing = editingId === item.id
            const title = item.entry_title_translated || item.entry_title || '（无标题）'
            return (
              <article
                key={item.id}
                onClick={() => { if (!isEditing) onOpenNote(item) }}
                className={`entry-card note-card hl-${item.color} ${isActive ? 'is-active' : ''} group/note cursor-pointer transition-colors`}
              >
                <div className="mb-1.5 flex items-center gap-1.5 text-[10px] text-ink-soft">
                  <span className={`note-swatch-mini hl-${item.color}`} />
                  <span className="truncate font-medium">{item.feed_title || '文章'}</span>
                  {item.folder && <span className="truncate opacity-75">· {item.folder}</span>}
                  <span className="ml-auto shrink-0">{relativeTime(item.created_at)}</span>
                </div>

                <blockquote className={`note-card-quote hl-${item.color}`}>
                  {item.quote}
                </blockquote>

                {isEditing ? (
                  <form
                    className="mt-2 space-y-2"
                    onClick={(ev) => ev.stopPropagation()}
                    onSubmit={(ev) => void saveEdit(ev, item)}
                  >
                    <div className="flex items-center gap-1.5">
                      {NOTE_COLORS.map((c) => (
                        <button
                          key={c.id}
                          type="button"
                          onClick={() => setDraftColor(c.id)}
                          className={`note-swatch-btn ${draftColor === c.id ? 'is-active' : ''}`}
                          style={{ '--hl-dot': c.dot } as React.CSSProperties}
                          title={c.label}
                        />
                      ))}
                    </div>
                    <textarea
                      value={draftNote}
                      onChange={(e) => setDraftNote(e.target.value)}
                      rows={3}
                      placeholder="写下你的想法…"
                      className="w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs leading-relaxed outline-none focus:border-accent"
                      autoFocus
                    />
                    <div className="flex items-center gap-1.5">
                      <button
                        type="submit"
                        disabled={saving}
                        className="rounded-md bg-accent px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-40"
                      >
                        {saving ? '保存中…' : '保存'}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingId(null)}
                        className="rounded-md px-2 py-1 text-[11px] text-ink-soft hover:bg-surface-alt"
                      >
                        取消
                      </button>
                    </div>
                  </form>
                ) : (
                  item.note && (
                    <p className="note-card-thought mt-2 whitespace-pre-line text-xs leading-relaxed text-ink">
                      {item.note}
                    </p>
                  )
                )}

                <div className="mt-2.5 flex items-center gap-2 text-[11px] text-ink-soft">
                  <span className="min-w-0 flex-1 truncate">{title}</span>
                  {!isEditing && (
                    <span className="flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover/note:opacity-100">
                      <button
                        onClick={(ev) => startEdit(ev, item)}
                        className="rounded p-1 hover:bg-surface-alt hover:text-ink"
                        title="编辑批注"
                        aria-label="编辑批注"
                      >
                        <Icon name="edit" size={12} />
                      </button>
                      <button
                        onClick={(ev) => void remove(ev, item)}
                        className="rounded p-1 hover:bg-surface-alt hover:text-accent"
                        title="删除笔记"
                        aria-label="删除笔记"
                      >
                        <Icon name="trash" size={12} />
                      </button>
                    </span>
                  )}
                </div>
              </article>
            )
          })}
        </div>
      </div>
    </section>
  )
}
