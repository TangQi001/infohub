import { useCallback, useEffect, useState } from 'react'
const BASE = import.meta.env.VITE_API_BASE ?? '/api'
type Pipe = { id: number; name: string; enabled: boolean; last_run: { status: string; summary: string } | null }
async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + '/pipelines' + path, { credentials: 'include', headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) throw new Error(String((await res.json()).detail ?? res.statusText))
  return res.status === 204 ? undefined as T : await res.json() as T
}
export default function MemberPipelines() {
  const [pipes, setPipes] = useState<Pipe[]>([])
  const [name, setName] = useState('')
  const [brief, setBrief] = useState('')
  const [writer, setWriter] = useState('engine')
  const [template, setTemplate] = useState('')
  const [templates, setTemplates] = useState<{ id: string; name: string }[]>([])
  const [schedule, setSchedule] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => req<Pipe[]>('').then(setPipes), [])
  useEffect(() => { void load().catch((e: Error) => setMessage(e.message)) }, [load])
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    try { await fn(); await load(); setMessage('已完成') } catch (e) { setMessage((e as Error).message) } finally { setBusy(false) }
  }
  useEffect(() => {
    fetch(BASE + '/preferences', { credentials: 'include' }).then(async (r) => {
      if (r.ok) setTemplates((await r.json()).templates ?? [])
    }).catch((e: Error) => setMessage(e.message))
  }, [])
  const create = async () => {
    const types = [schedule ? 'trigger.schedule' : 'trigger.manual', 'source.uploads', 'filter.limit', 'generate.video', 'review.gate']
    const cfg = [schedule ? { time: schedule, days: '每天' } : {}, {}, { count: 1 }, { brief, writer, template }, { mode: 'manual' }]
    const nodes = types.map((type, i) => ({ id: 'n' + (i + 1), type, config: cfg[i] }))
    const edges = types.slice(1).map((_, i) => ({ from: 'n' + (i + 1), to: 'n' + (i + 2) }))
    await req('', { method: 'POST', body: JSON.stringify({ name, graph: { nodes, edges }, enabled: false }) })
    setName(''); setBrief(''); setSchedule('')
  }
  const input = 'rounded-md border border-line bg-surface px-3 py-2 text-sm'
  const button = 'rounded-md border border-line px-3 py-1.5 text-sm hover:bg-surface-alt disabled:opacity-40'
  return <div className="mx-auto max-w-3xl space-y-5 p-6">
    <h2 className="font-semibold">我的视频管线</h2>
    <p className="text-sm text-ink-soft">每次从自己的素材包取一份尚未排片的内容。出好后到「审核与成片」审核，出片受每日额度限制。</p>
    {message && <p role="status" className="text-sm text-accent">{message}</p>}
    <div className="space-y-3">{pipes.map((p) => <article key={p.id} className="space-y-2 rounded-lg border border-line p-4">
      <div className="flex items-center gap-3"><h3 className="mr-auto font-medium">{p.name}</h3>
        <button className={button} disabled={busy} onClick={() => void act(() => req('/' + p.id, { method: 'PATCH', body: JSON.stringify({ enabled: !p.enabled }) }))}>{p.enabled ? '暂停自动运行' : '启用自动运行'}</button>
        <button className={button} disabled={busy} onClick={() => void act(() => req('/' + p.id + '/run', { method: 'POST' }))}>运行一次</button>
        <button className={button} disabled={busy} onClick={() => void act(() => req('/' + p.id, { method: 'DELETE' }))}>删除</button>
      </div>
      <p className="text-xs text-ink-soft">{p.last_run ? p.last_run.status + ' · ' + p.last_run.summary : '尚未运行'}</p>
    </article>)}</div>
    <section className="space-y-3 border-t border-line pt-5">
      <h3 className="font-medium">新建管线</h3>
      <div className="grid grid-cols-2 gap-3">
        <label className="flex flex-col gap-1 text-sm">名称<input className={input} value={name} maxLength={60} onChange={(e) => setName(e.target.value)} /></label>
        <label className="flex flex-col gap-1 text-sm">每天运行时间（北京时间，留空手动）<input type="time" className={input} value={schedule} onChange={(e) => setSchedule(e.target.value)} /></label>
        <label className="flex flex-col gap-1 text-sm">谁写分镜<select className={input} value={writer} onChange={(e) => setWriter(e.target.value)}><option value="engine">beatreel 写分镜</option><option value="infohub">InfoHub 写好后交给 beatreel</option></select></label>
        <label className="flex flex-col gap-1 text-sm">视频模板<select className={input} value={template} onChange={(e) => setTemplate(e.target.value)}><option value="">跟随设置</option>{templates.map((t) => <option key={t.id} value={t.id}>{t.name || t.id}</option>)}</select></label>
        <label className="col-span-2 flex flex-col gap-1 text-sm">视频要求<textarea className={input} rows={3} value={brief} maxLength={2000} onChange={(e) => setBrief(e.target.value)} placeholder="受众、口吻、时长、重点" /></label>
      </div>
      <p className="text-xs text-ink-soft">新管线默认暂停。启用有时间的管线后，每天自动排一条；运行一次也会消耗出片额度。InfoHub 写分镜时请选择具体模板。</p>
      <button className={button} disabled={busy || !name.trim() || (writer === 'infohub' && (!template || template === 'auto'))} onClick={() => void act(create)}>创建</button>
    </section>
  </div>
}
