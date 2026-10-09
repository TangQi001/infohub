import { useEffect, useState } from 'react'
import { api, type FileListing, type FileRoot } from '../lib/api'
import { choiceOptions, fieldVisible, type NodeField, type NodeType } from '../lib/flowsApi'
import { Toggle } from './Settings'

/**
 * 管线节点面板里的表单控件：按节点类型的 fields 说明生成。
 * 值都是本地的，面板上点「保存」才整张图存回去。
 */

const ctrl =
  'w-full min-w-0 rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent disabled:opacity-50'

// ------------------------------------------------------------------ 下拉要用的参考数据（只取一次）

export interface PubAccounts {
  platforms: { id: string; label: string; media?: 'video' | 'article' }[]
  accounts: { id: number; platform: string; key: string; name: string; is_default: boolean; logged_in: boolean | null; note: string }[]
}
type Template = { id: string; name: string; tagline: string; category: string; aspect: string }

let rootsP: Promise<FileRoot[]> | null = null
let accountsP: Promise<PubAccounts> | null = null
let templatesP: Promise<Template[]> | null = null

const once = <T,>(get: () => Promise<T>, slot: () => Promise<T> | null, set: (p: Promise<T> | null) => void) => {
  let p = slot()
  if (!p) {
    p = get()
    // 失败了下回再试，不把失败缓存住。
    p.catch(() => set(null))
    set(p)
  }
  return p
}

export const loadRoots = () => once(api.fileRoots, () => rootsP, (p) => (rootsP = p))
export const loadAccounts = () => once(api.publishAccounts, () => accountsP, (p) => (accountsP = p))
export const loadTemplates = () =>
  once(
    () => api.engine().then((e) => e.beatreel?.templates ?? []),
    () => templatesP,
    (p) => (templatesP = p),
  )

function useLoaded<T>(want: boolean, load: () => Promise<T>): { data: T | null; error: string | null } {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (!want) return
    let alive = true
    load()
      .then((d) => alive && setData(d))
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)))
    return () => {
      alive = false
    }
  }, [want, load])
  return { data, error }
}

export const useAccounts = (want = true) => useLoaded(want, loadAccounts)

// ------------------------------------------------------------------ 一项

export function FlowField({
  field, value, onChange, disabled, config, type,
}: {
  field: NodeField
  value: unknown
  onChange: (v: unknown) => void
  disabled?: boolean
  /** 这个节点眼下（还没保存）的整份配置：字段带 when 时按它决定显不显示，例如引擎选 beatreel 就藏掉老引擎的模型。 */
  config?: Record<string, unknown>
  /** 节点类型：when 依赖的那一项还没值时按它的默认值算。 */
  type?: NodeType
}) {
  if (config && !fieldVisible(field, config, type)) return null
  return (
    <div className="space-y-1.5 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
      {field.kind === 'bool' ? (
        <div className="flex items-center gap-3">
          <span className="min-w-0 flex-1 font-medium">{field.label}</span>
          <Toggle on={Boolean(value)} onChange={(v) => !disabled && onChange(v)} />
        </div>
      ) : (
        <>
          <p className="font-medium">{field.label}</p>
          <Control field={field} value={value} onChange={onChange} disabled={disabled} />
        </>
      )}
      {field.help && <p className="leading-relaxed text-ink-soft">{field.help}</p>}
    </div>
  )
}

function Control({
  field, value, onChange, disabled,
}: {
  field: NodeField
  value: unknown
  onChange: (v: unknown) => void
  disabled?: boolean
}) {
  switch (field.kind) {
    case 'int':
      return (
        <input
          type="number"
          value={value === undefined || value === null ? '' : String(value)}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value === '' ? '' : Math.trunc(Number(e.target.value)))}
          className={ctrl}
        />
      )
    case 'text':
      return (
        <textarea
          rows={3}
          value={String(value ?? '')}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
          className={`${ctrl} resize-y leading-relaxed`}
        />
      )
    case 'time':
      return (
        <input type="time" value={String(value ?? '')} disabled={disabled} onChange={(e) => onChange(e.target.value)} className={ctrl} />
      )
    case 'choice': {
      const opts = choiceOptions(field)
      const cur = String(value ?? '')
      return (
        <select value={cur} disabled={disabled} onChange={(e) => onChange(e.target.value)} className={ctrl}>
          {!opts.some((o) => o.value === cur) && <option value={cur}>{cur === '' ? '（留空）' : cur}</option>}
          {opts.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      )
    }
    case 'folder':
      return <FolderField value={value} onChange={onChange} disabled={disabled} />
    case 'template':
      return <TemplateField value={value} onChange={onChange} disabled={disabled} />
    case 'platform_accounts':
      return <AccountsField value={value} onChange={onChange} disabled={disabled} media="video" />
    case 'article_accounts':
      return <AccountsField value={value} onChange={onChange} disabled={disabled} media="article" />
    default:
      return (
        <input type="text" value={String(value ?? '')} disabled={disabled} onChange={(e) => onChange(e.target.value)} className={ctrl} />
      )
  }
}

// ------------------------------------------------------------------ 文件夹：根目录 + 路径，一层一层点进去

function FolderField({ value, onChange, disabled }: { value: unknown; onChange: (v: unknown) => void; disabled?: boolean }) {
  const v = (value && typeof value === 'object' ? value : {}) as { root?: string; path?: string }
  const root = v.root ?? ''
  const path = v.path ?? ''
  const roots = useLoaded(true, loadRoots)
  const [browsing, setBrowsing] = useState(false)
  const [listing, setListing] = useState<FileListing | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!browsing || !root) return
    let alive = true
    setListing(null)
    api
      .files(root, path)
      .then((l) => {
        if (!alive) return
        setListing(l)
        setError(null)
      })
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)))
    return () => {
      alive = false
    }
  }, [browsing, root, path])

  const set = (patch: { root?: string; path?: string }) => onChange({ root, path, ...patch })
  const up = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''
  const dirs = (listing?.items ?? []).filter((i) => i.type === 'dir')

  return (
    <div className="space-y-1.5">
      <select value={root} disabled={disabled} onChange={(e) => set({ root: e.target.value, path: '' })} className={ctrl}>
        {!root && <option value="">（选一个根目录）</option>}
        {root && !(roots.data ?? []).some((r) => r.id === root) && <option value={root}>{root}</option>}
        {(roots.data ?? []).map((r) => (
          <option key={r.id} value={r.id} disabled={!r.mounted}>
            {r.label}
            {r.mounted ? '' : '（没挂进来）'}
          </option>
        ))}
      </select>
      {roots.error && <p className="text-accent">{roots.error}</p>}
      <div className="flex gap-1.5">
        <input
          type="text"
          value={path}
          placeholder="（根目录）"
          disabled={disabled}
          onChange={(e) => set({ path: e.target.value })}
          className={`${ctrl} font-mono`}
        />
        <button
          disabled={disabled || !root}
          onClick={() => setBrowsing((b) => !b)}
          className="shrink-0 rounded-md border border-line px-2 py-1 hover:bg-surface-alt disabled:opacity-40"
        >
          {browsing ? '收起' : '📂 浏览'}
        </button>
      </div>
      {browsing && root && (
        <div className="rounded-md border border-line bg-surface">
          <div className="flex items-center gap-1 border-b border-line px-2 py-1">
            <span className="min-w-0 flex-1 truncate font-mono text-ink-soft">{listing?.label ?? root}/{path}</span>
            {path && (
              <button onClick={() => set({ path: up })} className="rounded px-1.5 hover:bg-surface-alt">
                ↑ 上一级
              </button>
            )}
          </div>
          {error ? (
            <p className="px-2 py-1.5 text-accent">{error}</p>
          ) : !listing ? (
            <p className="px-2 py-1.5 text-ink-soft">读取中…</p>
          ) : (
            <ul className="max-h-44 overflow-y-auto">
              {dirs.length === 0 && <li className="px-2 py-1.5 text-ink-soft">这里没有子文件夹了</li>}
              {dirs.map((d) => (
                <li key={d.name}>
                  <button
                    onClick={() => set({ path: path ? `${path}/${d.name}` : d.name })}
                    className="flex w-full items-center gap-1.5 px-2 py-1 text-left hover:bg-surface-alt"
                  >
                    <span>📁</span>
                    <span className="min-w-0 flex-1 truncate">{d.name}</span>
                    {d.count != null && <span className="text-ink-soft">{d.count} 项</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ beatreel 模板

function TemplateField({ value, onChange, disabled }: { value: unknown; onChange: (v: unknown) => void; disabled?: boolean }) {
  const tpl = useLoaded(true, loadTemplates)
  const id = 'flow-tpl-list'
  const cur = String(value ?? '')
  const hit = (tpl.data ?? []).find((t) => t.id === cur)
  return (
    <div className="space-y-1">
      <input
        type="text"
        list={id}
        value={cur}
        placeholder="auto"
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className={`${ctrl} font-mono`}
      />
      <datalist id={id}>
        <option value="auto">让 AI 挑模板</option>
        {(tpl.data ?? []).map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
            {t.tagline ? ` · ${t.tagline}` : ''}
          </option>
        ))}
      </datalist>
      <p className="text-ink-soft">
        {cur === ''
          ? '留空 = 跟设置里的模板走；填 auto = 让 AI 按素材挑'
          : cur === 'auto'
            ? 'auto = 让 AI 按素材挑模板'
            : hit
            ? `${hit.name}${hit.aspect ? ` · ${hit.aspect}` : ''}`
            : tpl.data
              ? 'beatreel 的模板表里没有这个 id'
              : ''}
        {tpl.error ? `（模板表读不到：${tpl.error}）` : ''}
      </p>
    </div>
  )
}

// ------------------------------------------------------------------ 发哪些平台、哪个号

function AccountsField({ value, onChange, disabled, media }: { value: unknown; onChange: (v: unknown) => void; disabled?: boolean; media: 'video' | 'article' }) {
  const acc = useAccounts()
  const targets = (value && typeof value === 'object' ? value : {}) as Record<string, string>
  const set = (platform: string, pick: string | null) => {
    const next = { ...targets }
    if (pick === null) delete next[platform]
    else next[platform] = pick
    onChange(next)
  }
  if (acc.error) return <p className="text-accent">账号读不到：{acc.error}</p>
  if (!acc.data) return <p className="text-ink-soft">读账号…</p>
  const platforms = [
    // 视频的「发布」节点只列视频平台，「图文发布」节点只列图文平台（账号表是同一张）。
    ...acc.data.platforms.filter((p) => (p.media === 'article') === (media === 'article')),
    // 图里写着、但账号表里已经没有的平台也列出来，免得悄悄丢掉。
    ...Object.keys(targets)
      .filter((p) => !acc.data!.platforms.some((x) => x.id === p))
      .map((p) => ({ id: p, label: p })),
  ]
  return (
    <div className="space-y-1.5">
      {platforms.map((p) => {
        const mine = acc.data!.accounts.filter((a) => a.platform === p.id)
        const checked = p.id in targets
        const pick = targets[p.id] ?? 'default'
        const cur = mine.find((a) => a.key === pick)
        const def = mine.find((a) => a.is_default)
        return (
          <div key={p.id} className="space-y-0.5">
            <div className="flex items-center gap-2">
              <label className="flex w-16 shrink-0 items-center gap-1.5">
                <input type="checkbox" checked={checked} disabled={disabled} onChange={() => set(p.id, checked ? null : 'default')} />
                {p.label}
              </label>
              <select
                value={pick}
                disabled={disabled || !checked}
                onChange={(e) => set(p.id, e.target.value)}
                className={`${ctrl} disabled:opacity-40`}
              >
                <option value="default">默认号{def ? `（${def.name}）` : ''}</option>
                <option value="ai">🤖 AI 按定位挑</option>
                {pick !== 'default' && pick !== 'ai' && !cur && <option value={pick}>{pick}（找不到这个号）</option>}
                {mine.map((a) => (
                  <option key={a.id} value={a.key}>
                    {a.name}
                    {a.is_default ? '（默认）' : ''}
                    {a.logged_in === false ? ' · 掉线了' : a.logged_in ? ' · 在线' : ''}
                  </option>
                ))}
              </select>
            </div>
            {checked && cur?.logged_in === false && <p className="pl-16 text-accent">这个号掉线了，先去设置里扫码</p>}
            {checked && mine.length === 0 && <p className="pl-16 text-ink-soft">这个平台还没加账号</p>}
          </div>
        )
      })}
      {platforms.length === 0 && <p className="text-ink-soft">还没有可发的平台。</p>}
    </div>
  )
}
