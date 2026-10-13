import { useEffect, useState } from 'react'
const BASE = import.meta.env.VITE_API_BASE ?? '/api'
type Preferences = { values: Record<string, string | number>; models: string[]; templates: { id: string; name: string }[] }
type Usage = { days: number; by_user: { calls: number; input_tokens: number; output_tokens: number; cost_usd: number | null; unpriced_calls: number; videos: number; storage_bytes: number }[] }
export default function Personal() {
  const [data, setData] = useState<Preferences | null>(null)
  const [usage, setUsage] = useState<Usage | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    Promise.all([fetch(BASE + '/preferences', { credentials: 'include' }), fetch(BASE + '/ai/usage', { credentials: 'include' })])
      .then(async ([a, b]) => {
        if (!a.ok || !b.ok) throw new Error('读取失败')
        setData(await a.json() as Preferences); setUsage(await b.json() as Usage)
      }).catch((e: Error) => setMessage(e.message))
  }, [])
  const save = async () => {
    if (!data) return
    setBusy(true)
    try {
      const res = await fetch(BASE + '/preferences', { method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data.values) })
      if (!res.ok) throw new Error(String((await res.json()).detail ?? '保存失败'))
      setMessage('已保存，下次任务使用这些偏好。')
    } catch (e) { setMessage((e as Error).message) } finally { setBusy(false) }
  }
  const field = (key: string, value: string) => data && setData({ ...data, values: { ...data.values, [key]: value } })
  const row = usage?.by_user[0]
  const input = 'rounded-md border border-line bg-surface px-3 py-2'
  return <div className="mx-auto max-w-2xl space-y-6 p-6">
    <h2 className="font-semibold">我的偏好与用量</h2>
    <p className="text-sm text-ink-soft">留空跟随管理员设置。管线里单独选择的模板和画面方向优先。</p>
    {message && <p role="status" className="text-sm text-accent">{message}</p>}
    {data && <div className="grid grid-cols-2 gap-4">
      <label className="flex flex-col gap-2 text-sm">视频模板<select className={input} value={data.values.createhub_beatreel_template ?? ''} onChange={(e) => field('createhub_beatreel_template', e.target.value)}>
        <option value="">跟随设置</option><option value="auto">自动选择</option>
        {data.templates.filter((t) => t.id !== 'auto').map((t) => <option key={t.id} value={t.id}>{t.name || t.id}</option>)}
      </select></label>
      <label className="flex flex-col gap-2 text-sm">画面方向<select className={input} value={data.values.createhub_beatreel_aspect ?? ''} onChange={(e) => field('createhub_beatreel_aspect', e.target.value)}>
        <option value="">跟随设置</option><option value="9:16">竖屏 9:16</option><option value="16:9">横屏 16:9</option>
      </select></label>
      <label className="col-span-2 flex flex-col gap-2 text-sm">管线 AI 挑选模型<select className={input} value={data.values.pain_model ?? ''} onChange={(e) => field('pain_model', e.target.value)}>
        <option value="">跟随设置</option>{data.models.map((m) => <option key={m} value={m}>{m}</option>)}
      </select></label>
      <label className="col-span-2 flex flex-col gap-2 text-sm">InfoHub 写分镜模型<select className={input} value={data.values.ai_model ?? ''} onChange={(e) => field('ai_model', e.target.value)}>
        <option value="">跟随设置</option>{data.models.map((m) => <option key={m} value={m}>{m}</option>)}
      </select></label>
      <label className="col-span-2 flex flex-col gap-2 text-sm">我的发布时间窗（北京时间）<input className={input} value={data.values.publish_window ?? ''} placeholder="留空跟随设置，例如 09:00-21:00" onChange={(e) => field('publish_window', e.target.value)} /></label>
      <label className="flex flex-col gap-2 text-sm">每个账号发布间隔（分钟）<input type="number" min="0" max="1440" className={input} value={data.values.publish_min_gap_minutes ?? ''} placeholder="跟随设置" onChange={(e) => field('publish_min_gap_minutes', e.target.value)} /></label>
      <label className="flex flex-col gap-2 text-sm">每个账号每日发布上限<input type="number" min="0" max="1000" className={input} value={data.values.publish_daily_cap ?? ''} placeholder="跟随设置；0 暂停我的队列" onChange={(e) => field('publish_daily_cap', e.target.value)} /></label>
      <p className="col-span-2 text-xs text-ink-soft">个人发布节奏仍受管理员的时间窗、间隔和上限约束。</p>
      <button className="rounded-md bg-accent px-3 py-2 text-sm text-white disabled:opacity-40" disabled={busy} onClick={() => void save()}>保存偏好</button>
    </div>}
    {row && <section className="space-y-2 border-t border-line pt-5 text-sm">
      <h3 className="font-semibold">最近 {usage?.days} 天</h3>
      <p>模型调用 {row.calls} 次，输入 {row.input_tokens} / 输出 {row.output_tokens} tokens。</p>
      <p>已计价的模型费用：{row.cost_usd === null ? '尚无已计价记录' : '$' + row.cost_usd.toFixed(4)}。{row.unpriced_calls > 0 && String(row.unpriced_calls) + ' 次未计价。'}</p>
      <p>累计成片 {row.videos} 条，素材和成片占用 {(row.storage_bytes / 1048576).toFixed(1)} MB。</p>
      <p className="text-xs text-ink-soft">模型费用按管理员填写的单价估算；出片引擎单独调用的费用不在此计价。</p>
    </section>}
  </div>
}
