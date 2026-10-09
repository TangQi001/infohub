import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { api, type ModuleState, type SystemModule, type SystemOverview as Overview } from '../lib/api'
import { Toggle } from './Settings'

/**
 * 系统总览：服务器上的服务分成几条线，每个模块现在怎么样、彼此怎么连。
 *
 * 页面本身不认识任何具体服务——线、模块、连线全部来自宿主机采集器写的 system.json
 * （tools/system/modules.json 定义，collect.py 每分钟探测一次），后端再补上数据库里
 * 现成的数字和设置值。加一个模块只改 modules.json，这里一行不动。
 *
 * 连线上的开关就是设置里的同名开关：关掉等于把那两个模块断开。
 */

const STATE_DOT: Record<ModuleState, string> = {
  ok: 'bg-ok',
  warn: 'bg-amber-500',
  error: 'bg-accent',
  off: 'bg-line',
  unknown: 'bg-ink-soft/40',
}

const STATE_TEXT: Record<ModuleState, string> = {
  ok: '正常',
  warn: '留意',
  error: '出错',
  off: '关着',
  unknown: '未知',
}

const KIND_TEXT: Record<string, string> = {
  docker: '容器',
  timer: '定时任务',
  service: '常驻服务',
  script: '脚本',
  api: '接口',
  external: '外部服务',
}

const POLL_MS = 30_000

function when(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const mins = (d.getTime() - Date.now()) / 60_000
  const abs = Math.abs(mins)
  const rel =
    abs < 1
      ? '刚刚'
      : abs < 60
        ? `${Math.round(abs)} 分钟${mins < 0 ? '前' : '后'}`
        : abs < 48 * 60
          ? `${Math.round(abs / 60)} 小时${mins < 0 ? '前' : '后'}`
          : ''
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm}${rel ? `（${rel}）` : ''}`
}

const stateOf = (m: SystemModule): ModuleState => m.status?.state ?? 'unknown'

function ModuleCard({
  m,
  live,
  expanded,
  onToggle,
}: {
  m: SystemModule
  live: string[]
  expanded: boolean
  onToggle: () => void
}) {
  const state = stateOf(m)
  return (
    <div
      className={`w-64 shrink-0 rounded-lg border bg-surface ${state === 'error' ? 'border-accent/60' : 'border-line'}`}
    >
      <button onClick={onToggle} className="w-full p-3 text-left">
        <div className="flex items-center gap-2">
          <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${STATE_DOT[state]}`} title={STATE_TEXT[state]} />
          <span className="min-w-0 flex-1 truncate text-sm font-semibold">{m.name}</span>
          <span className="shrink-0 rounded bg-surface-alt px-1.5 py-0.5 text-[10px] text-ink-soft">
            {KIND_TEXT[m.kind] ?? m.kind}
          </span>
        </div>
        {m.status?.text && <p className="mt-1.5 text-xs leading-snug">{m.status.text}</p>}
        {m.schedule && <p className="mt-1 text-[11px] text-ink-soft">⏱ {m.schedule}</p>}
        {live.map((line) => (
          <p key={line} className="mt-1 text-[11px] text-ink-soft">
            {line}
          </p>
        ))}
      </button>
      {expanded && (
        <div className="space-y-1.5 border-t border-line px-3 py-2.5 text-[11px] leading-relaxed">
          {m.desc && <p>{m.desc}</p>}
          {(m.status?.last_run || m.status?.next_run) && (
            <p className="text-ink-soft">
              上次 {when(m.status?.last_run)} · 下次 {when(m.status?.next_run)}
            </p>
          )}
          {m.status?.detail && (
            <p className="whitespace-pre-wrap break-words font-mono text-ink-soft">{m.status.detail}</p>
          )}
          {m.entry && (
            <p className="break-all text-ink-soft">
              入口：<span className="font-mono">{m.entry}</span>
            </p>
          )}
          {(m.config ?? []).map((c) => (
            <p key={`${c.label}-${c.path ?? c.setting_group ?? c.note ?? ''}`} className="break-all text-ink-soft">
              {c.label}：
              {c.path ? (
                <span className="font-mono">{c.path}</span>
              ) : c.setting_group ? (
                `设置 › ${c.setting_group}`
              ) : (
                c.note
              )}
            </p>
          ))}
        </div>
      )}
    </div>
  )
}

export default function SystemOverview() {
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setData(await api.system())
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), POLL_MS)
    return () => window.clearInterval(timer)
  }, [load])

  const modules = useMemo(() => data?.modules ?? [], [data])
  const byId = useMemo(() => new Map(modules.map((m) => [m.id, m])), [modules])
  const counts = useMemo(() => {
    const c: Record<ModuleState, number> = { ok: 0, warn: 0, error: 0, off: 0, unknown: 0 }
    for (const m of modules) c[stateOf(m)]++
    return c
  }, [modules])

  const flip = async (key: string, value: boolean) => {
    if (
      key === 'publish_enabled' &&
      value &&
      !window.confirm('打开发布队列后，稿件台里排进队列的片子会按节奏真的发到平台上，发出去就收不回。确定打开？')
    ) {
      return
    }
    setBusyKey(key)
    try {
      await api.saveSettings({ [key]: value })
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyKey(null)
    }
  }

  const edges = data?.edges ?? []

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-y-auto">
      <header className="sticky top-0 z-10 flex items-center gap-3 border-b border-line bg-surface/95 px-5 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">🗺️ 系统总览</h2>
          <p className="mt-0.5 text-xs text-ink-soft">
            服务器上的服务分成几条线。点模块看详情；连线上的开关就是设置里的同名开关，关掉就是把两个模块断开。
          </p>
        </div>
        {data?.generated_at && (
          <span className="shrink-0 text-[11px] text-ink-soft">更新于 {when(data.generated_at)}</span>
        )}
        <button
          onClick={() => void load()}
          className="shrink-0 rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt"
        >
          刷新
        </button>
      </header>

      <div className="space-y-2 px-5 py-3">
        {error && <p className="text-sm text-accent">{error}</p>}
        {data?.problem && (
          <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs">{data.problem}</p>
        )}
        {!data && !error && <p className="py-8 text-center text-sm text-ink-soft">加载中…</p>}
        {data && (
          <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-soft">
            {modules.length > 0 && (
              <span>
                {modules.length} 个模块：
                {(['ok', 'warn', 'error', 'off', 'unknown'] as ModuleState[])
                  .filter((s) => counts[s])
                  .map((s) => `${STATE_TEXT[s]} ${counts[s]}`)
                  .join(' · ')}
              </span>
            )}
            {data.host?.load && <span>负载 {data.host.load.map((x) => x.toFixed(2)).join(' / ')}</span>}
            {data.host?.mem && (
              <span>
                内存 {data.host.mem.used_gb.toFixed(1)} / {data.host.mem.total_gb.toFixed(1)} GB
              </span>
            )}
            {data.host?.disk && (
              <span>
                磁盘 {data.host.disk.used_gb.toFixed(0)} / {data.host.disk.total_gb.toFixed(0)} GB
              </span>
            )}
            {data.host?.uptime && <span>已开机 {data.host.uptime}</span>}
          </div>
        )}
      </div>

      {(data?.lines ?? []).map((line) => {
        const items = modules.filter((m) => m.line === line.id)
        if (!items.length) return null
        return (
          <section key={line.id} className="border-t border-line px-5 py-4">
            <h3 className="text-sm font-semibold">{line.name}</h3>
            {line.desc && <p className="mb-3 mt-0.5 text-xs text-ink-soft">{line.desc}</p>}
            <div className="flex flex-wrap items-start gap-2">
              {items.map((m, i) => (
                <Fragment key={m.id}>
                  {line.flow && i > 0 && <span className="self-center px-0.5 text-ink-soft">→</span>}
                  <ModuleCard
                    m={m}
                    live={data?.live[m.id] ?? []}
                    expanded={open === m.id}
                    onToggle={() => setOpen(open === m.id ? null : m.id)}
                  />
                </Fragment>
              ))}
            </div>
          </section>
        )
      })}

      {edges.length > 0 && data && (
        <section className="border-t border-line px-5 pb-10 pt-4">
          <h3 className="text-sm font-semibold">模块之间的连线</h3>
          <p className="mb-3 mt-0.5 text-xs text-ink-soft">
            带开关的是可以断开的连接；标「固定」的是一直在走的数据流。
          </p>
          <div className="divide-y divide-line rounded-lg border border-line">
            {edges.map((e) => {
              const on = e.setting ? Boolean(data.settings[e.setting]) !== Boolean(e.invert) : true
              return (
                <div key={`${e.from}>${e.to}:${e.label}`} className="flex items-center gap-3 px-3 py-2 text-xs">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${on ? 'bg-ok' : 'bg-line'}`} />
                  <span className="min-w-0 flex-1">
                    <span className="font-medium">{byId.get(e.from)?.name ?? e.from}</span>
                    <span className="px-1.5 text-ink-soft">→</span>
                    <span className="font-medium">{byId.get(e.to)?.name ?? e.to}</span>
                    <span className="ml-2 text-ink-soft">{e.label}</span>
                  </span>
                  {e.setting ? (
                    busyKey === e.setting ? (
                      <span className="text-ink-soft">保存中…</span>
                    ) : (
                      <Toggle on={on} onChange={(v) => void flip(e.setting!, e.invert ? !v : v)} />
                    )
                  ) : (
                    <span className="text-[11px] text-ink-soft">固定</span>
                  )}
                </div>
              )
            })}
          </div>
        </section>
      )}
    </section>
  )
}
