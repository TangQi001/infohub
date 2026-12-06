import { useCallback, useEffect, useState } from 'react'
import { api, waitOps, type EngineInfo } from '../lib/api'
import { Toggle } from './Settings'

const btn = 'rounded-md border border-line px-3 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const input = 'w-full rounded-md border border-line bg-surface px-3 py-2 text-sm'

export default function EngineSettings({ template, aspect, onChange }: {
  template: string
  aspect: string
  onChange: (key: string, value: string) => void
}) {
  const [info, setInfo] = useState<EngineInfo | null>(null)
  const [active, setActive] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const load = useCallback(async () => {
    try {
      const [engine, system] = await Promise.all([api.engine(), api.system()])
      setInfo(engine)
      const timer = (system.modules ?? []).flatMap((m) => m.timers ?? []).find((t) => t.unit === 'infohub-create.timer')
      setActive(timer ? timer.active : null)
      setError(null)
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
  }, [])
  useEffect(() => { void load() }, [load])

  const check = async () => {
    setBusy(true); setMessage(''); setError(null)
    try {
      const result = await waitOps(await api.runOps('beatreel_status'))
      if (result.status === 'failed') throw new Error(result.result || '检查失败')
      await load()
      setMessage('引擎状态已更新')
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }
  const toggle = async (on: boolean) => {
    if (on && !window.confirm('开启后将处理视频队列，写稿、生图、配音可能产生费用。确定开启自动出片？')) return
    setBusy(true); setMessage(''); setError(null)
    try {
      const result = await waitOps(await api.setUnit('infohub-create.timer', on))
      if (result.status === 'failed') throw new Error(result.result || '切换失败')
      setActive(on)
      setMessage(on ? '自动出片已开启' : '自动出片已暂停；当前任务继续完成')
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }
  const engine = info?.beatreel
  const templates = engine?.templates ?? []
  return (
    <section className="mx-auto w-full max-w-3xl space-y-6 px-6 py-5 pb-10">
      <p className="text-sm leading-relaxed text-ink-soft">配置之后新任务使用的默认值。模板和画面方向改完后点击顶部「保存」；引擎模型在「beatreel 引擎」配置。</p>
      <div className="flex flex-wrap items-center gap-3 border-b border-line pb-4">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold">beatreel 出片引擎</h3>
          <p className="mt-1 text-xs text-ink-soft">{engine?.error || (engine ? `运行中 · 版本 ${engine.health?.version ?? '—'} · ${templates.length} 个模板` : '正在读取引擎状态…')}</p>
        </div>
        <button className={btn} onClick={() => void check()} disabled={busy}>{busy ? '处理中…' : '检查引擎'}</button>
      </div>
      <div className="flex items-center justify-between gap-4 rounded-lg bg-surface-alt/60 p-4">
        <div><p className="text-sm font-medium">自动出片总开关</p><p className="mt-1 text-xs text-ink-soft">关闭后保留队列，暂停认领下一条任务。此开关立即生效。</p></div>
        {active === null ? <span className="shrink-0 text-xs text-ink-soft">状态未读取</span> : <Toggle on={active} disabled={busy} onChange={(on) => void toggle(on)} />}
      </div>
      {error && <p role="alert" className="text-sm text-accent">{error}</p>}
      {message && <p role="status" className="text-sm text-ok">{message}</p>}
      <div className="grid gap-5 sm:grid-cols-2">
        <label className="space-y-2"><span className="block text-sm font-medium">默认模板</span>
          <select className={input} value={template} onChange={(e) => onChange('createhub_beatreel_template', e.target.value)}>
            <option value="auto">自动选择（AI 按素材挑选）</option>
            {template !== 'auto' && !templates.some((t) => t.id === template) && <option value={template}>{template}（当前配置）</option>}
            {templates.map((t) => <option key={t.id} value={t.id}>{t.name} · {t.aspect}</option>)}
          </select>
        </label>
        <label className="space-y-2"><span className="block text-sm font-medium">默认画面方向</span>
          <select className={input} value={aspect} onChange={(e) => onChange('createhub_beatreel_aspect', e.target.value)}>
            <option value="">跟随模板 / AI 决定</option><option value="9:16">竖屏 9:16</option><option value="16:9">横屏 16:9</option>
          </select>
        </label>
      </div>
      <details className="border-t border-line pt-4">
        <summary className="cursor-pointer text-sm font-medium">模板目录（{templates.length}）</summary>
        <input aria-label="搜索模板" className={input + ' mt-3'} placeholder="按名称、分类搜索模板" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <ul className="mt-3 divide-y divide-line">
          {templates.filter((t) => `${t.name} ${t.id} ${t.category}`.toLowerCase().includes(filter.toLowerCase())).map((t) => (
            <li key={t.id} className="py-3"><p className="text-sm font-medium">{t.name} <span className="font-normal text-ink-soft">· {t.aspect} · {t.category}</span></p><p className="mt-1 text-xs text-ink-soft">{t.tagline}</p></li>
          ))}
        </ul>
      </details>
    </section>
  )
}
