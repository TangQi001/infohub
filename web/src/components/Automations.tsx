import { useEffect, useState } from 'react'
import { api, type Automation, type AutomationState } from '../lib/api'
import Icon from './Icon'

export default function Automations({ onTokens }: { onTokens: () => void }) {
  const [data, setData] = useState<AutomationState | null>(null)
  const [loading, setLoading] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let open = true
    let timer: number
    async function load() {
      let delay = 15000
      try {
        const next = await api.automations()
        if (!open) return
        setData(next)
        if (next.items.some(item => item.pending)) delay = 2500
      } catch (err) {
        if (open) setError(err instanceof Error ? err.message : String(err))
      } finally {
        if (open) timer = window.setTimeout(load, delay)
      }
    }
    void load()
    return () => {
      open = false
      window.clearTimeout(timer)
    }
  }, [reload])

  async function toggle(item: Automation) {
    setLoading(item.id)
    setError('')
    try {
      const result = await api.toggleAutomation(item.id, !item.enabled)
      setData(current => current && ({
        ...current,
        items: current.items.map(row => row.id === item.id ? {
          ...row, error: null,
          ...(result.status === 'done' ? { enabled: !item.enabled } : { pending: true }),
        } : row),
      }))
      setReload(value => value + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(null)
    }
  }

  return (
    <section className="min-w-0 flex-1 overflow-y-auto bg-surface-alt">
      <div className="mx-auto max-w-6xl px-5 py-8 sm:px-9">
        <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink"><Icon name="clock" size={24} /> 自动化</h1>
            <p className="mt-2 text-sm text-ink-soft">查看本机定时任务及 InfoHub 自动化，按需启停。</p>
          </div>
          <button type="button" onClick={onTokens} className="flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-ink hover:bg-accent/10">
            <Icon name="shield" size={16} /> API 与令牌
          </button>
        </header>
        {error && <p role="alert" className="mb-4 text-sm text-red-600">{error}</p>}
        {!data && !error && <p className="text-sm text-ink-soft">正在读取任务…</p>}
        {data && ([
          { kind: 'timer', title: '本机定时任务' },
          { kind: 'infohub', title: 'InfoHub 自动化' },
        ] as const).map(group => (
          <section key={group.kind} className="mb-8">
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="font-semibold text-ink">{group.title}</h2>
              {group.kind === 'timer' && <p className="text-xs text-ink-soft">
                {data.host_online ? '本机助手在线' : '本机助手暂时离线'}
              </p>}
            </div>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {data.items.filter(item => item.kind === group.kind).map(item => {
                const pending = item.pending || loading === item.id
                const unavailable = item.kind === 'timer' && (!data.host_online || item.controllable === false)
                return (
                  <article key={item.id} className="min-w-0 rounded-xl border border-line bg-surface p-4">
                    <div className="flex items-start justify-between gap-3">
                      <h3 className="font-medium text-ink">{item.name}</h3>
                      <button type="button" role="switch" aria-checked={item.enabled} aria-label={item.name}
                        disabled={pending || unavailable || loading !== null} onClick={() => void toggle(item)}
                        className={`relative h-6 w-11 shrink-0 rounded-full border border-line transition-colors disabled:opacity-60 ${item.enabled ? 'bg-accent' : 'bg-surface-alt'}`}>
                        <span className={`absolute top-[3px] size-4 rounded-full bg-white shadow transition-transform ${item.enabled ? 'left-[3px] translate-x-5' : 'left-[3px]'}`} />
                      </button>
                    </div>
                    <p className="mt-2 text-sm text-ink-soft">{item.description}</p>
                    <p aria-live="polite" className="mt-3 text-xs font-medium text-ink-soft">
                      {pending ? '正在切换'
                        : !item.enabled ? '已暂停'
                        : item.active === false ? '已启用 · 当前未运行'
                        : item.enabled_at_boot === false ? '运行中 · 开机时不启动'
                        : '已开启'}
                    </p>
                    {item.error && <p role="alert" className="mt-2 break-words text-xs text-red-600">{item.error}</p>}
                  </article>
                )
              })}
            </div>
          </section>
        ))}
      </div>
    </section>
  )
}
