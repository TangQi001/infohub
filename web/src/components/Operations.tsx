import { useCallback, useEffect, useState } from 'react'
import { api, type EngineInfo, type OpsRequest } from '../lib/api'
import type { OpenSettings } from '../lib/settingsTargets'

export default function OperationsPage({ embedded = false, onOpenSettings }: { embedded?: boolean; onOpenSettings: OpenSettings }) {
  const [engine, setEngine] = useState<EngineInfo | null>(null)
  const [logs, setLogs] = useState<OpsRequest[]>([])
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    try { const [e, l] = await Promise.all([api.engine(), api.ops()]); setEngine(e); setLogs(l); setError(null) }
    catch (e) { setError(e instanceof Error ? e.message : String(e)) }
  }, [])
  useEffect(() => { void load(); const id = window.setInterval(() => void load(), 30_000); return () => window.clearInterval(id) }, [load])
  return (
    <section className={embedded ? 'border-t border-line px-5 py-5' : 'min-w-0 flex-1 overflow-y-auto px-5 py-5'}>
      <div className="flex items-center gap-3"><h2 className="text-sm font-semibold">引擎与助手运行记录</h2>
        <button className="ml-auto text-xs text-accent hover:underline" onClick={() => void load()}>刷新</button>
        <button className="text-xs text-accent hover:underline" onClick={() => onOpenSettings('models', 'engine')}>引擎设置 →</button>
      </div>
      <p className="mt-1 text-xs text-ink-soft">这里只查看任务和执行结果；成片预览及审核在「审核与成片」。</p>
      {error && <p role="alert" className="mt-3 text-xs text-accent">{error}</p>}
      <h3 className="mt-5 text-xs font-semibold text-ink-soft">最近引擎任务</h3>
      <ul className="mt-2 divide-y divide-line text-xs">
        {(engine?.beatreel?.jobs ?? []).map((job) => <li key={job.id} className="flex gap-3 py-2"><span className="min-w-0 flex-1 truncate">{job.title || job.topic || job.id}</span><span className="shrink-0 text-ink-soft">{job.state}</span></li>)}
        {engine && !engine.beatreel?.jobs?.length && <li className="py-3 text-ink-soft">暂无引擎任务</li>}
      </ul>
      <h3 className="mt-5 text-xs font-semibold text-ink-soft">助手执行记录</h3>
      <ul className="mt-2 divide-y divide-line text-xs">
        {logs.map((log) => <li key={log.id} className="py-3">
          <div className="flex gap-3"><span className="font-medium">{log.label}</span><span className="ml-auto shrink-0 text-ink-soft">{new Date(log.created_at).toLocaleString('zh-CN', { hour12: false })}</span>
            <span className={log.status === 'failed' ? 'text-accent' : log.status === 'done' ? 'text-ok' : 'text-ink-soft'}>{({ pending: '排队', running: '执行中', done: '完成', failed: '失败' })[log.status]}</span></div>
          {log.result && <details className="mt-1 text-ink-soft"><summary className="cursor-pointer">查看执行结果</summary><p className="mt-2 whitespace-pre-wrap break-words">{log.result}</p></details>}
        </li>)}
        {!logs.length && <li className="py-3 text-ink-soft">暂无助手记录</li>}
      </ul>
    </section>
  )
}
