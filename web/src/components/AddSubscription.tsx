import { useEffect, useMemo, useRef, useState } from 'react'
import {
  api, KIND_LABEL, type CatalogEntry, type ClientConfig, type FeedKind, type Folder, type OpmlImportResult,
  type Preset, type PreviewCandidate,
} from '../lib/api'
import { AddFeed } from './AddFeed'
import { useAuth } from './Auth'
import FeedCatalog, { CatalogRow } from './FeedCatalog'
import FeedIcon from './FeedIcon'
import Icon from './Icon'
import Modal from './Modal'
import { formatDate, t, type MessageKey } from '../lib/i18n'

/**
 * 「添加订阅」对话框（2026-12-05）：侧栏的「添加订阅」、0 订阅时的引导页、文章列表的空状态都打开它。
 *
 * 三页：
 * - 添加：一个输入框。网址 → 自动识别 + 预览最近几条 → 选分组订阅；@账号 / x.com 链接 → X；r/版块 → Reddit；
 *   其他文字 → 在订阅源目录里搜前 5 条。下面折叠着按来源类型手动添加（AddFeed，按套餐过滤）。
 * - 发现：订阅源目录（FeedCatalog）。
 * - 导入 / 导出：订阅包（presets）、OPML 导入、OPML 导出。
 *
 * 全局一个：任何地方调 openAddSubscription(tab)，App 里挂着的 <AddSubscriptionHost /> 打开它。
 */

export type AddTab = 'add' | 'discover' | 'import'

const OPEN_EVENT = 'infohub:add-subscription'
const CHANGED_EVENT = 'infohub:subscriptions-changed'

export function openAddSubscription(tab: AddTab = 'add', query = ''): void {
  window.dispatchEvent(new CustomEvent(OPEN_EVENT, { detail: { tab, query } }))
}

/** 订阅变了（订阅包、OPML 等不经过对话框的地方也用）：App 重新拉订阅源和文章。 */
export function notifySubscriptionsChanged(): void {
  window.dispatchEvent(new Event(CHANGED_EVENT))
}

export function AddSubscriptionHost({ folders, config, onChanged }: {
  folders: Folder[]
  config: ClientConfig | null
  onChanged: () => void
}) {
  const [open, setOpen] = useState<{ tab: AddTab; query: string } | null>(null)
  const changed = useRef(onChanged)
  changed.current = onChanged
  useEffect(() => {
    const onOpen = (ev: Event) => setOpen((ev as CustomEvent<{ tab: AddTab; query: string }>).detail)
    const onChange = () => changed.current()
    window.addEventListener(OPEN_EVENT, onOpen)
    window.addEventListener(CHANGED_EVENT, onChange)
    return () => {
      window.removeEventListener(OPEN_EVENT, onOpen)
      window.removeEventListener(CHANGED_EVENT, onChange)
    }
  }, [])
  if (!open) return null
  return <AddSubscription key={`${open.tab}:${open.query}`} initialTab={open.tab} initialQuery={open.query}
    folders={folders} config={config} onClose={() => setOpen(null)} onChanged={() => changed.current()} />
}

const TABS: { id: AddTab; label: MessageKey; icon: 'plus' | 'compass' | 'download' }[] = [
  { id: 'add', label: 'addSub.tab.add', icon: 'plus' },
  { id: 'discover', label: 'addSub.tab.discover', icon: 'compass' },
  { id: 'import', label: 'addSub.tab.import', icon: 'download' },
]

export default function AddSubscription({ initialTab = 'add', initialQuery = '', folders, config, onClose, onChanged }: {
  initialTab?: AddTab
  initialQuery?: string
  folders: Folder[]
  config: ClientConfig | null
  onClose: () => void
  onChanged: () => void
}) {
  const [tab, setTab] = useState<AddTab>(initialTab)
  const [catalogQuery, setCatalogQuery] = useState(initialQuery)
  return (
    <Modal labelId="add-sub-title" onClose={onClose} className="add-sub-dialog">
      <div className="add-sub">
        <header className="add-sub-head">
          <h2 id="add-sub-title">{t('addSub.title')}</h2>
          <button type="button" onClick={onClose} className="tool-button" aria-label={t('common.close')}><Icon name="close" size={18} /></button>
        </header>
        <div className="add-sub-tabs" role="tablist" aria-label={t('addSub.tabsLabel')}>
          {TABS.map((d) => (
            <button key={d.id} role="tab" aria-selected={tab === d.id} className={tab === d.id ? 'is-active' : ''} onClick={() => setTab(d.id)}>
              <Icon name={d.icon} size={14} />{t(d.label)}
            </button>
          ))}
        </div>
        <div className="add-sub-body">
          {tab === 'add' && <SmartAdd folders={folders} config={config} initial={initialTab === 'add' ? initialQuery : ''} onChanged={onChanged}
            onBrowse={(q) => { setCatalogQuery(q); setTab('discover') }} onClose={onClose} />}
          {tab === 'discover' && <FeedCatalog compact initialQuery={catalogQuery} folders={folders} defaultFolder="" onChanged={onChanged}
            emptyHint={<>{t('addSub.discoverEmptyBefore')}<button className="add-sub-inline-link" onClick={() => setTab('add')}>{t('addSub.discoverEmptyLink')}</button>{t('addSub.discoverEmptyAfter')}</>} />}
          {tab === 'import' && <ImportExport onChanged={onChanged} />}
        </div>
      </div>
    </Modal>
  )
}

// ------------------------------------------------------------------ 添加
type Intent =
  | { type: 'none' }
  | { type: 'url'; url: string }
  | { type: 'twitter'; handle: string }
  | { type: 'reddit'; name: string }
  | { type: 'search'; q: string }

const X_HOSTS = /^(www\.|mobile\.)?(x|twitter)\.com$/i

export function classify(raw: string): Intent {
  const v = raw.trim()
  if (!v) return { type: 'none' }
  const at = v.match(/^@([A-Za-z0-9_]{1,15})$/)
  if (at) return { type: 'twitter', handle: at[1] }
  const sub = v.match(/^\/?r\/([A-Za-z0-9_]{2,21})\/?$/i)
  if (sub) return { type: 'reddit', name: sub[1] }
  const looksUrl = /^https?:\/\//i.test(v) || /^[\w-]+(\.[\w-]+)+(:\d+)?(\/\S*)?$/.test(v)
  if (looksUrl && !/\s/.test(v)) {
    try {
      const u = new URL(/^https?:\/\//i.test(v) ? v : `https://${v}`)
      if (X_HOSTS.test(u.hostname)) {
        const handle = u.pathname.split('/').filter(Boolean)[0] ?? ''
        if (/^[A-Za-z0-9_]{1,15}$/.test(handle) && !['home', 'search', 'explore', 'i', 'settings'].includes(handle.toLowerCase())) {
          return { type: 'twitter', handle }
        }
      }
      if (/(^|\.)reddit\.com$/i.test(u.hostname)) {
        const m = u.pathname.match(/^\/r\/([A-Za-z0-9_]{2,21})/i)
        if (m) return { type: 'reddit', name: m[1] }
      }
      return { type: 'url', url: u.href }
    } catch {
      /* 不是网址，按关键词 */
    }
  }
  return { type: 'search', q: v }
}

function host(url: string): string {
  try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url }
}

function ago(iso: string | null): string {
  if (!iso) return ''
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000)
  if (Number.isNaN(days)) return ''
  if (days <= 0) return t('common.time.today')
  if (days === 1) return t('common.time.yesterday')
  if (days < 30) return t('common.time.daysAgo', { n: days })
  return formatDate(iso, { year: 'numeric', month: 'short', day: 'numeric' })
}

function SmartAdd({ folders, config, initial, onChanged, onBrowse, onClose }: {
  folders: Folder[]
  config: ClientConfig | null
  initial: string
  onChanged: () => void
  onBrowse: (q: string) => void
  onClose: () => void
}) {
  const { me, openPlan } = useAuth()
  const allowedKinds = me.role === 'admin' ? null : me.limits?.kinds ?? null
  const allowed = (k: FeedKind) => !allowedKinds || allowedKinds.includes(k)
  const [value, setValue] = useState(initial)
  const [intent, setIntent] = useState<Intent>(() => classify(initial))
  const [preview, setPreview] = useState<{ url: string; candidates: PreviewCandidate[]; message: string } | null>(null)
  const [picked, setPicked] = useState(0)
  const [hits, setHits] = useState<{ q: string; total: number; items: CatalogEntry[] } | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [folder, setFolder] = useState('')
  const [newFolder, setNewFolder] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string[]>([])
  const seq = useRef(0)
  const lastUrl = useRef('')
  const immediate = useRef(false)
  const sorted = useMemo(() => [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id), [folders])
  const targetFolder = folder === '__new__' ? newFolder.trim() : folder

  // 停 600ms（网址）/ 300ms（关键词）再识别；粘贴和回车立即识别。
  const run = (next: Intent) => {
    const mine = ++seq.current
    setError('')
    if (next.type === 'url') {
      if (lastUrl.current === next.url) return
      lastUrl.current = next.url
      setLoading(true)
      setPreview(null)
      api.previewFeed(next.url)
        .then((r) => { if (mine === seq.current) { setPreview({ url: next.url, ...r }); setPicked(Math.max(0, r.candidates.findIndex((c) => !c.subscribed))) } })
        .catch((err) => mine === seq.current && setError(err instanceof Error ? err.message : String(err)))
        .finally(() => mine === seq.current && setLoading(false))
    } else if (next.type === 'search') {
      setLoading(true)
      api.catalogSearch({ q: next.q, limit: 5 })
        .then((r) => mine === seq.current && setHits({ q: next.q, total: r.total, items: r.items }))
        .catch((err) => mine === seq.current && setError(err instanceof Error ? err.message : String(err)))
        .finally(() => mine === seq.current && setLoading(false))
    } else {
      setLoading(false)
    }
  }
  useEffect(() => {
    const next = classify(value)
    setIntent(next)
    if (next.type !== 'url') { setPreview(null); lastUrl.current = '' }
    if (next.type !== 'search') setHits(null)
    const delay = immediate.current ? 0 : next.type === 'url' ? 600 : 300
    immediate.current = false
    const t = window.setTimeout(() => run(next), delay)
    return () => window.clearTimeout(t)
  }, [value])

  const subscribe = async (kind: FeedKind, external_id: string, title?: string) => {
    setBusy(true)
    setError('')
    try {
      const feed = await api.addFeed({ kind, external_id, title, folder: targetFolder || undefined })
      setDone((d) => [feed.title || title || external_id, ...d])
      setValue('')
      setPreview(null)
      lastUrl.current = ''
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const candidate = preview?.candidates[picked]
  const canPickFolder = intent.type === 'url' || intent.type === 'search' || (intent.type === 'twitter' && allowed('twitter')) || (intent.type === 'reddit' && allowed('reddit'))

  return (
    <div className="smart-add">
      <label className="smart-add-input">
        <Icon name={intent.type === 'search' ? 'search' : 'rss'} size={16} />
        <input
          autoFocus
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onPaste={() => { immediate.current = true }}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); run(classify(value)) } }}
          placeholder={t('addSub.smart.placeholder')}
          aria-label={t('addSub.smart.inputLabel')}
        />
        {loading && <Icon name="spinner" size={15} className="animate-spin" />}
      </label>
      <p className="smart-add-tip">{t('addSub.smart.tipPrefix')}<code>{t('addSub.smart.tipX')}</code>{t('addSub.smart.tipSep')}<code>{t('addSub.smart.tipReddit')}</code>{t('addSub.smart.tipSuffix')}</p>

      {done.length > 0 && (
        <div className="smart-add-done" role="status">
          <Icon name="check" size={15} />
          <span>{t('addSub.smart.done', { title: done[0], more: done.length > 1 ? t('addSub.smart.doneMore', { n: done.length }) : '' })}</span>
          <button className="add-sub-inline-link" onClick={onClose}>{t('addSub.smart.finish')}</button>
        </div>
      )}

      {intent.type === 'url' && preview && (
        <div className="smart-add-result">
          <p className="smart-add-message">{preview.message}</p>
          <ul className="preview-list" role="radiogroup" aria-label={t('addSub.smart.candidatesLabel')}>
            {preview.candidates.map((c, i) => (
              <li key={c.external_id}>
                <label className={`preview-card ${i === picked ? 'is-picked' : ''}`}>
                  <input type="radio" name="preview" checked={i === picked} disabled={c.subscribed} onChange={() => setPicked(i)} />
                  <div className="min-w-0 flex-1">
                    <p className="preview-title">
                      <FeedIcon kind={c.kind} siteUrl={c.site_url} size={16} />
                      <span className="truncate">{c.title}</span>
                      <span className="feed-catalog-badge">{c.kind === 'rss' ? 'RSS' : KIND_LABEL[c.kind]}</span>
                      {c.subscribed && <span className="feed-catalog-badge is-featured">{t('common.subscribed')}</span>}
                    </p>
                    <p className="preview-url" title={c.external_id}>{host(c.site_url)} · {c.external_id}</p>
                    {c.items.length > 0 && (
                      <ol className="preview-items">
                        {c.items.slice(0, 5).map((it, j) => (
                          <li key={j}><span className="truncate">{it.title}</span><time>{ago(it.published_at)}</time></li>
                        ))}
                      </ol>
                    )}
                    {c.kind === 'website' && <p className="preview-note">{t('addSub.smart.noRss')}</p>}
                  </div>
                </label>
              </li>
            ))}
          </ul>
        </div>
      )}

      {intent.type === 'twitter' && (
        <SuggestCard icon="twitter" title={t('addSub.smart.twitterTitle', { handle: intent.handle })} note={t('addSub.smart.twitterNote')}
          locked={!allowed('twitter')} onPlan={() => openPlan(t('addSub.smart.twitterPlanReason'))} />
      )}
      {intent.type === 'reddit' && (
        <SuggestCard icon="reddit" title={t('addSub.smart.redditTitle', { name: intent.name })} note={t('addSub.smart.redditNote')}
          locked={!allowed('reddit')} onPlan={() => openPlan()} />
      )}

      {intent.type === 'search' && hits && (
        <div className="smart-add-result">
          <p className="smart-add-message">{hits.total ? t('addSub.smart.searchHits', { n: hits.total.toLocaleString() }) : t('addSub.smart.searchNone')}</p>
          {hits.items.length > 0 && (
            <ul className="feed-catalog-list">
              {hits.items.map((e) => (
                <CatalogRow key={e.id} entry={e} folder={targetFolder} expanded={open === e.id}
                  onToggle={() => setOpen(open === e.id ? null : e.id)}
                  onSubscribed={() => {
                    setHits((h) => h && { ...h, items: h.items.map((x) => (x.id === e.id ? { ...x, subscribed: true } : x)) })
                    setOpen(null)
                    setDone((d) => [e.title, ...d])
                    onChanged()
                  }} />
              ))}
            </ul>
          )}
          {hits.total > hits.items.length && (
            <button className="add-sub-more" onClick={() => onBrowse(hits.q)}>{t('addSub.smart.viewAll', { n: hits.total.toLocaleString() })}<Icon name="arrow" size={13} /></button>
          )}
        </div>
      )}

      {error && <p role="alert" className="smart-add-error">{error}</p>}

      {canPickFolder && (
        <div className="smart-add-actions">
          <label className="smart-add-folder">
            <span>{t('addSub.smart.folder')}</span>
            <select className="channel-select" value={folder} onChange={(e) => setFolder(e.target.value)}>
              <option value="">{t('addSub.smart.noFolder')}</option>
              {sorted.map((f) => <option key={f.id} value={f.name}>{f.icon} {f.name}</option>)}
              <option value="__new__">{t('addSub.smart.newFolderOption')}</option>
            </select>
            {folder === '__new__' && <input className="smart-add-new-folder" autoFocus value={newFolder} maxLength={120}
              onChange={(e) => setNewFolder(e.target.value)} placeholder={t('addSub.smart.newFolderPlaceholder')} aria-label={t('addSub.smart.newFolderLabel')} />}
          </label>
          {intent.type === 'url' && (
            <button className="channel-primary" disabled={busy || loading || !candidate || candidate.subscribed || (folder === '__new__' && !newFolder.trim())}
              onClick={() => candidate && void subscribe(candidate.kind, candidate.external_id, candidate.title)}>
              <Icon name="plus" size={14} />{busy ? t('common.subscribing') : t('common.subscribe')}
            </button>
          )}
          {intent.type === 'twitter' && allowed('twitter') && (
            <button className="channel-primary" disabled={busy} onClick={() => void subscribe('twitter', intent.handle, `@${intent.handle}`)}>
              <Icon name="plus" size={14} />{busy ? t('common.subscribing') : t('common.subscribe')}
            </button>
          )}
          {intent.type === 'reddit' && allowed('reddit') && (
            <button className="channel-primary" disabled={busy} onClick={() => void subscribe('reddit', intent.name, `r/${intent.name}`)}>
              <Icon name="plus" size={14} />{busy ? t('common.subscribing') : t('common.subscribe')}
            </button>
          )}
        </div>
      )}

      {intent.type === 'none' && !done.length && (
        <div className="smart-add-shortcuts">
          <button onClick={() => onBrowse('')}><Icon name="compass" size={15} />{t('addSub.smart.browseCatalog')}</button>
          <button onClick={() => setValue('https://sspai.com')}><Icon name="sparkles" size={15} />{t('addSub.smart.trySspai')}</button>
        </div>
      )}

      <details className="smart-add-more">
        <summary>{t('addSub.smart.moreKinds')}</summary>
        <div className="smart-add-more-body">
          {allowedKinds && !allowedKinds.includes('twitter') && (
            <p className="smart-add-lock"><Icon name="lock" size={13} />{t('addSub.smart.creatorKindsLock')}<button className="add-sub-inline-link" onClick={() => openPlan()}>{t('common.learnPlan')}</button></p>
          )}
          <AddFeed embedded allowedKinds={allowedKinds} folders={sorted} onCancel={onClose}
            onDone={() => { setDone((d) => [t('addSub.smart.newFeedFallback'), ...d]); onChanged() }}
            telegramEnabled={config?.telegram_enabled ?? false}
            xSearchEnabled={config?.x_search_enabled ?? false}
            searchPlatforms={config?.search_platforms ?? {}} />
        </div>
      </details>
    </div>
  )
}

function SuggestCard({ icon, title, note, locked, onPlan }: {
  icon: 'twitter' | 'reddit'
  title: string
  note: string
  locked: boolean
  onPlan: () => void
}) {
  return (
    <div className={`suggest-card ${locked ? 'is-locked' : ''}`}>
      <FeedIcon kind={icon} size={20} />
      <div className="min-w-0 flex-1">
        <p className="preview-title"><span className="truncate">{title}</span>{locked && <span className="feed-catalog-badge is-warn"><Icon name="lock" size={11} className="mr-0.5 inline" />{t('common.creatorBadge')}</span>}</p>
        <p className="preview-note">{locked ? t('addSub.smart.lockedNote') : note}</p>
      </div>
      {locked && <button className="channel-secondary" onClick={onPlan}><Icon name="crown" size={14} className="mr-1" />{t('common.learnPlan')}</button>}
    </div>
  )
}

// ------------------------------------------------------------------ 导入 / 导出
function ImportExport({ onChanged }: { onChanged: () => void }) {
  const { openPlan } = useAuth()
  const [result, setResult] = useState<OpmlImportResult | null>(null)
  const [busy, setBusy] = useState<'' | 'import' | 'export'>('')
  const [error, setError] = useState('')
  const file = useRef<HTMLInputElement>(null)

  const importFile = async (f: File) => {
    setBusy('import')
    setError('')
    setResult(null)
    try {
      if (f.size > 2 * 1024 * 1024) throw new Error(t('addSub.io.tooLarge'))
      const r = await api.importOpml(await f.text())
      setResult(r)
      if (r.added) onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy('')
      if (file.current) file.current.value = ''
    }
  }

  const exportFile = async () => {
    setBusy('export')
    setError('')
    try {
      const blob = await api.exportOpml()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `infohub-${new Date().toISOString().slice(0, 10)}.opml`
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="import-export">
      <section>
        <h3>{t('addSub.io.importTitle')}</h3>
        <p className="import-export-hint">{t('addSub.io.importHint')}</p>
        <input ref={file} type="file" accept=".opml,.xml,text/xml,text/x-opml,application/xml" hidden
          onChange={(e) => { const f = e.target.files?.[0]; if (f) void importFile(f) }} />
        <button className="channel-primary" disabled={!!busy} onClick={() => file.current?.click()}>
          <Icon name="file" size={14} />{busy === 'import' ? t('addSub.io.importing') : t('addSub.io.choose')}
        </button>
        {result && (
          <div className="import-result" role="status">
            <p><b>{t('addSub.io.resultAdded', { n: result.added })}</b>{t('addSub.io.resultRest', { n: result.existing })}{result.skipped.length ? t('addSub.io.resultSkipped', { n: result.skipped.length }) : ''}{result.failed ? t('addSub.io.resultFailed', { n: result.failed }) : ''}</p>
            {result.limit_reached && (
              <p className="smart-add-lock"><Icon name="lock" size={13} />{t('addSub.io.limitReached')}<button className="add-sub-inline-link" onClick={() => openPlan(t('addSub.io.upgradeReason'))}>{t('common.upgrade')}</button></p>
            )}
            {result.added > 0 && <p className="import-export-hint">{t('addSub.io.fetching')}</p>}
            {result.skipped.length > 0 && (
              <details>
                <summary>{t('addSub.io.viewSkipped', { n: result.skipped.length })}</summary>
                <ul>{result.skipped.slice(0, 100).map((s, i) => <li key={i}><code>{s.url}</code> — {s.reason}</li>)}</ul>
              </details>
            )}
          </div>
        )}
      </section>
      <section>
        <h3>{t('addSub.io.exportTitle')}</h3>
        <p className="import-export-hint">{t('addSub.io.exportHint')}</p>
        <button className="channel-secondary" disabled={!!busy} onClick={() => void exportFile()}>
          <Icon name="download" size={14} className="mr-1" />{busy === 'export' ? t('addSub.io.exporting') : t('addSub.io.export')}
        </button>
      </section>
      <section>
        <h3>{t('addSub.io.presetsTitle')}</h3>
        <p className="import-export-hint">{t('addSub.io.presetsHint')}</p>
        <PresetCards onChanged={onChanged} />
      </section>
      {error && <p role="alert" className="smart-add-error">{error}</p>}
    </div>
  )
}

/** 订阅包卡片：导入页和 0 订阅引导页共用。 */
export function PresetCards({ onChanged, limit }: { onChanged: () => void; limit?: number }) {
  const { openPlan } = useAuth()
  const [presets, setPresets] = useState<Preset[] | null>(null)
  const [state, setState] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState('')
  useEffect(() => { api.presets().then(setPresets).catch(() => setPresets([])) }, [])

  const add = async (p: Preset) => {
    setBusy(p.name)
    try {
      const r = await api.applyPreset(p.name)
      setState((s) => ({ ...s, [p.name]: r.limit_reached ? `limit:${r.added}` : `ok:${r.added}` }))
      if (r.added) onChanged()
    } catch (err) {
      setState((s) => ({ ...s, [p.name]: `err:${err instanceof Error ? err.message : String(err)}` }))
    } finally {
      setBusy('')
    }
  }

  if (presets === null) return <p className="import-export-hint">{t('common.reading')}</p>
  if (!presets.length) return <p className="import-export-hint">{t('addSub.presets.none')}</p>
  return (
    <ul className="preset-grid">
      {presets.slice(0, limit).map((p) => {
        const [kind, detail] = (state[p.name] ?? '').split(/:(.*)/s)
        return (
          <li key={p.name} className="preset-card">
            <div className="preset-card-head">
              <span className="preset-icon" aria-hidden="true">{p.icon || '📚'}</span>
              <div className="min-w-0 flex-1">
                <p className="preset-title">{p.title}</p>
                <p className="preset-count">{t('addSub.presets.count', { n: p.count })}{p.folder ? t('addSub.presets.folder', { name: p.folder }) : ''}</p>
              </div>
            </div>
            <p className="preset-desc">{p.description}</p>
            {p.sample && p.sample.length > 0 && <p className="preset-sample">{p.sample.join(' · ')}{p.count > p.sample.length ? ' …' : ''}</p>}
            <div className="preset-actions">
              {kind === 'ok' ? (
                <span className="feed-catalog-done"><Icon name="check" size={14} />{Number(detail) ? t('addSub.presets.added', { n: detail }) : t('addSub.presets.allSubscribed')}</span>
              ) : kind === 'limit' ? (
                <span className="preset-limit">{t('addSub.presets.limit', { n: detail })}<button className="add-sub-inline-link" onClick={() => openPlan(t('addSub.io.upgradeReason'))}>{t('common.upgrade')}</button></span>
              ) : (
                <button className="channel-primary" disabled={!!busy} onClick={() => void add(p)}>
                  <Icon name="plus" size={14} />{busy === p.name ? t('addSub.presets.adding') : t('addSub.presets.add')}
                </button>
              )}
              {kind === 'err' && <span className="smart-add-error">{detail}</span>}
            </div>
          </li>
        )
      })}
    </ul>
  )
}
