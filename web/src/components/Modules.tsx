import { useCallback, useEffect, useState } from 'react'
import { api, type ModuleList, type PlatformModuleState } from '../lib/api'

/**
 * 设置中心 → 平台 →「模块」（2026-10-10）：CreateHub 由哪些模块拼成、每个跑在哪、替掉了什么、现在好不好。
 * 表在后端 app/modules/__init__.py，状态是 api/modules.py 现场查的。点「去设置」跳到这个模块的设置页。
 */

const DOT: Record<PlatformModuleState, string> = {
  ok: 'bg-emerald-500',
  warn: 'bg-amber-500',
  off: 'bg-zinc-400',
  down: 'bg-red-500',
}
const STATE_TEXT: Record<PlatformModuleState, string> = { ok: '正常', warn: '要注意', off: '关着', down: '没在跑' }
const RUNS_IN: Record<string, string> = {
  api: 'api 容器',
  worker: 'worker 容器',
  browser: 'browser 容器',
  host: '宿主机',
  beatreel: 'beatreel 服务',
}
const PROC: Record<string, string> = {
  worker: '采集 / 定时任务（worker）',
  browser: '浏览器与发布（browser）',
  ops_runner: '宿主机助手',
  create_runner: '出片助手',
}

function ago(sec: number): string {
  if (sec < 90) return `${sec} 秒前`
  if (sec < 5400) return `${Math.floor(sec / 60)} 分钟前`
  if (sec < 172800) return `${Math.floor(sec / 3600)} 小时前`
  return `${Math.floor(sec / 86400)} 天前`
}

export default function ModulesPage({ onOpenSettings }: { onOpenSettings?: (module: string, tab: string) => void }) {
  const [data, setData] = useState<ModuleList | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setData(await api.modules())
      setErr(null)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 30_000)
    return () => window.clearInterval(t)
  }, [load])

  if (!data) return <p className="px-6 py-4 text-sm text-ink-soft">{err ? `没拿到：${err}` : '加载中…'}</p>

  return (
    <div className="mx-auto w-full max-w-5xl space-y-5 px-5 py-4 text-xs">
      <div className="space-y-1 leading-relaxed">
        <p>
          CreateHub 按「素材收集 → 处理 → 视频制作 → 发布」四段拼起来，每段由几个模块组成。模块之间只通过数据库和任务队列打交道，
          要单独拆出去部署，搬走它的代码目录和它在 docker compose 里的服务就行。
        </p>
        {err && <p className="text-accent">刷新失败：{err}</p>}
      </div>

      <section className="flex flex-wrap gap-2">
        {Object.entries(data.processes).map(([name, hb]) => {
          const stale = !hb || hb.age > (name === 'create_runner' ? 300 : 180)
          return (
            <span key={name} className="flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1">
              <span className={`h-2 w-2 rounded-full ${stale ? 'bg-zinc-400' : 'bg-emerald-500'}`} />
              {PROC[name] ?? name}
              <span className="text-ink-soft">{hb ? `心跳 ${ago(hb.age)}` : '没有心跳'}</span>
            </span>
          )
        })}
      </section>

      {data.stages.map((s) => {
        const mods = data.modules.filter((m) => m.stage === s.id)
        if (!mods.length) return null
        return (
          <section key={s.id} className="space-y-2">
            <h3 className="text-sm font-semibold">{s.label}</h3>
            <div className="grid gap-2 md:grid-cols-2">
              {mods.map((m) => (
                <div key={m.id} className="space-y-1.5 rounded-md border border-line bg-surface px-3 py-2.5">
                  <div className="flex items-center gap-2">
                    <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${DOT[m.state]}`} title={STATE_TEXT[m.state]} />
                    <p className="flex-1 font-semibold">{m.name}</p>
                    <span className="text-ink-soft">{m.runs_in.map((r) => RUNS_IN[r] ?? r).join(' + ')}</span>
                  </div>
                  <p className={m.state === 'down' ? 'text-accent' : m.state === 'warn' ? 'text-amber-600' : 'text-ink-soft'}>
                    {STATE_TEXT[m.state]}
                    {m.status ? ` · ${m.status}` : ''}
                  </p>
                  <p className="leading-relaxed">{m.desc}</p>
                  {m.replaces && <p className="text-ink-soft">替掉：{m.replaces}</p>}
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-soft">
                    <code className="truncate">{m.code.join('  ')}</code>
                    {m.settings && onOpenSettings && (
                      <button onClick={() => onOpenSettings(m.settings![0], m.settings![1])} className="ml-auto text-accent hover:underline">
                        去设置 →
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )
      })}
    </div>
  )
}
