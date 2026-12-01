import { useEffect, useState } from 'react'
import { api, KIND_LABEL, type Feed } from '../lib/api'
import { Section, Toggle } from './Settings'
import FeedIcon from './FeedIcon'

export default function AIPageSources({ feeds, onChanged }: { feeds: Feed[]; onChanged: () => void }) {
  const [query, setQuery] = useState('')
  const visible = feeds.filter(f => f.external_id !== '__seeded__')
  const rows = visible.filter(f => `${f.title} ${f.external_id}`.toLowerCase().includes(query.toLowerCase()))
  return <Section title="按信息源自动转写">
    <p className="text-xs leading-relaxed text-ink-soft">信息源开关与展示要求单独保存。开启后预处理最新内容，历史内容打开时生成；是否优先展示由上方「默认查看 AI 页面版」控制。</p>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <input aria-label="搜索转写信息源" value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索信息源…" className="min-w-0 rounded-md border border-line bg-surface px-3 py-2 text-sm outline-none focus:border-accent" />
      <span className="text-xs text-ink-soft">已开启 {visible.filter(f => f.ai_page_enabled).length} / {visible.length}</span>
    </div>
    <div className="divide-y divide-line border-y border-line">
      {rows.map(feed => <SourceRow key={feed.id} feed={feed} onChanged={onChanged} />)}
      {!rows.length && <p className="py-6 text-center text-sm text-ink-soft">没有匹配的信息源</p>}
    </div>
  </Section>
}

function SourceRow({ feed, onChanged }: { feed: Feed; onChanged: () => void }) {
  const [prompt, setPrompt] = useState(feed.ai_page_prompt || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const [editing, setEditing] = useState(false)
  useEffect(() => { setPrompt(feed.ai_page_prompt || '') }, [feed.ai_page_prompt])
  const save = async (body: Parameters<typeof api.updateFeed>[1]) => {
    if (busy) return
    setBusy(true); setError(''); setSaved(false)
    try { await api.updateFeed(feed.id, body); setSaved(true); onChanged() }
    catch (err) { setError(err instanceof Error ? err.message : String(err)) }
    finally { setBusy(false) }
  }
  return <div className="py-4">
    <div className="flex flex-wrap items-center gap-3">
      <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={feed.icon} size={18} />
      <div className="min-w-0 flex-1"><p className="truncate text-sm font-medium">{feed.title}</p><p className="text-xs text-ink-soft">{KIND_LABEL[feed.kind]}{!feed.is_active ? ' · 抓取已暂停' : ''}</p></div>
      <span className="text-xs text-ink-soft">自动转写</span>
      <Toggle label={`${feed.title}自动转写`} on={feed.ai_page_enabled} disabled={busy} onChange={v => void save({ ai_page_enabled: v })} />
      <button aria-expanded={editing} onClick={() => setEditing(v => !v)} className="rounded-md border border-line px-2.5 py-1.5 text-xs text-accent hover:bg-surface-alt">AI 提示词{feed.ai_page_prompt ? ' · 已设置' : ''}</button>
    </div>
    {editing && <div className="mt-3 text-xs text-ink-soft">
      <p>此信息源的 AI 提示词。可以在开启自动转写前先保存。</p>
      <textarea aria-label={`${feed.title}展示要求`} value={prompt} maxLength={3000} rows={3} onChange={e => { setPrompt(e.target.value); setSaved(false) }} placeholder="例如：先解释项目用途，再列亮点、使用场景和榜单数据。留空使用通用规则。" className="mt-2 w-full rounded-md border border-line bg-surface p-2.5 text-sm text-ink outline-none focus:border-accent" />
      <div className="mt-2 flex flex-wrap items-center gap-3"><button disabled={busy || prompt === (feed.ai_page_prompt || '')} onClick={() => void save({ ai_page_prompt: prompt })} className="rounded-md bg-accent px-3 py-1.5 text-white disabled:opacity-40">保存此源提示词</button><span>修改后，下次打开会按新要求更新页面。</span></div>
    </div>}
    {saved && <p role="status" className="mt-2 text-xs text-ok">已保存</p>}
    {error && <p role="alert" className="mt-2 text-xs text-accent">{error}</p>}
  </div>
}
