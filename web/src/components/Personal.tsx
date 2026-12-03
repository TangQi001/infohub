import { useEffect, useState } from 'react'
import { APP_LINKS, appVersion, isAndroidApp } from '../lib/nativeApp'
const BASE = import.meta.env.VITE_API_BASE ?? '/api'
type Preferences = { values: Record<string, string | number>; models: string[]; templates: { id: string; name: string }[] }
type Usage = { days: number; by_user: { calls: number; input_tokens: number; output_tokens: number; cost_usd: number | null; unpriced_calls: number; videos: number; storage_bytes: number }[] }
export type PersonalSection = 'profile' | 'video' | 'source' | 'creative' | 'publish'
const FIELDS = {
  video: ['createhub_beatreel_template', 'createhub_beatreel_aspect'],
  source: ['pain_model'],
  creative: ['ai_model'],
  publish: ['publish_window', 'publish_min_gap_minutes', 'publish_daily_cap'],
}

export default function Personal({ section = 'profile' }: { section?: PersonalSection }) {
  const [data, setData] = useState<Preferences | null>(null)
  const [usage, setUsage] = useState<Usage | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    const path = section === 'profile' ? '/ai/usage' : '/preferences'
    fetch(BASE + path, { credentials: 'include', signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error('读取失败')
        if (section === 'profile') setUsage(await res.json() as Usage)
        else setData(await res.json() as Preferences)
      }).catch((e: Error) => { if (!controller.signal.aborted) setMessage(e.message) })
    return () => controller.abort()
  }, [section])
  const save = async () => {
    if (!data || section === 'profile') return
    setBusy(true)
    try {
      const values = Object.fromEntries(FIELDS[section].map((key) => [key, data.values[key] ?? '']))
      const res = await fetch(BASE + '/preferences', { method: 'PATCH', credentials: 'include',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) })
      if (!res.ok) throw new Error(String((await res.json()).detail ?? '保存失败'))
      setMessage('已保存，下次任务使用这些偏好。')
    } catch (e) { setMessage((e as Error).message) } finally { setBusy(false) }
  }
  const field = (key: string, value: string) => data && setData({ ...data, values: { ...data.values, [key]: value } })
  const row = usage?.by_user[0]
  const input = 'rounded-md border border-line bg-surface px-3 py-2'
  return <div className="mx-auto max-w-2xl space-y-6 p-6">
    {section !== 'profile' && <p className="text-sm text-ink-soft">留空时使用工作区默认设置。</p>}
    {message && <p role="status" className="text-sm text-accent">{message}</p>}
    {data && section !== 'profile' && <div className="grid grid-cols-2 gap-4">
      {section === 'video' && <>
      <label className="flex flex-col gap-2 text-sm">视频模板<select className={input} value={data.values.createhub_beatreel_template ?? ''} onChange={(e) => field('createhub_beatreel_template', e.target.value)}>
        <option value="">跟随设置</option><option value="auto">自动选择</option>
        {data.templates.filter((t) => t.id !== 'auto').map((t) => <option key={t.id} value={t.id}>{t.name || t.id}</option>)}
      </select></label>
      <label className="flex flex-col gap-2 text-sm">画面方向<select className={input} value={data.values.createhub_beatreel_aspect ?? ''} onChange={(e) => field('createhub_beatreel_aspect', e.target.value)}>
        <option value="">跟随设置</option><option value="9:16">竖屏 9:16</option><option value="16:9">横屏 16:9</option>
      </select></label>
      </>}
      {section === 'source' && <label className="col-span-2 flex flex-col gap-2 text-sm">管线 AI 选材模型<select className={input} value={data.values.pain_model ?? ''} onChange={(e) => field('pain_model', e.target.value)}>
        <option value="">跟随设置</option>{data.models.map((m) => <option key={m} value={m}>{m}</option>)}
      </select></label>}
      {section === 'creative' && <label className="col-span-2 flex flex-col gap-2 text-sm">分镜写作模型<select className={input} value={data.values.ai_model ?? ''} onChange={(e) => field('ai_model', e.target.value)}>
        <option value="">跟随设置</option>{data.models.map((m) => <option key={m} value={m}>{m}</option>)}
      </select></label>}
      {section === 'publish' && <>
      <label className="col-span-2 flex flex-col gap-2 text-sm">我的发布时间窗（北京时间）<input className={input} value={data.values.publish_window ?? ''} placeholder="留空跟随设置，例如 09:00-21:00" onChange={(e) => field('publish_window', e.target.value)} /></label>
      <label className="flex flex-col gap-2 text-sm">每个账号发布间隔（分钟）<input type="number" min="0" max="1440" className={input} value={data.values.publish_min_gap_minutes ?? ''} placeholder="跟随设置" onChange={(e) => field('publish_min_gap_minutes', e.target.value)} /></label>
      <label className="flex flex-col gap-2 text-sm">每个账号每日发布上限<input type="number" min="0" max="1000" className={input} value={data.values.publish_daily_cap ?? ''} placeholder="跟随设置；0 暂停我的队列" onChange={(e) => field('publish_daily_cap', e.target.value)} /></label>
      <p className="col-span-2 text-xs text-ink-soft">个人发布节奏仍受管理员的时间窗、间隔和上限约束。</p>
      </>}
      <button className="rounded-md bg-accent px-3 py-2 text-sm text-white disabled:opacity-40" disabled={busy} onClick={() => void save()}>保存偏好</button>
    </div>}
    {section === 'profile' && isAndroidApp() && <section className="space-y-3 border-t border-line pt-5 text-sm">
      <h3 className="font-semibold">手机 App</h3>
      <p className="text-xs text-ink-soft">当前版本 {appVersion() ?? '未知'}。App 会在打开时自动检查新版本、下载并安装；第一次需要在系统设置里允许 InfoHub 安装应用。</p>
      <div className="flex flex-wrap gap-2">
        <a href={APP_LINKS.checkUpdate} className="rounded-md bg-accent px-3 py-2 text-white">检查更新</a>
        <a href={APP_LINKS.serverSettings} className="rounded-md border border-line bg-surface px-3 py-2">服务器地址</a>
        <a href={APP_LINKS.clearLogin} className="rounded-md border border-line bg-surface px-3 py-2 text-accent">清除保存的登录</a>
      </div>
    </section>}
    {row && <section className="space-y-2 border-t border-line pt-5 text-sm">
      <h3 className="font-semibold">最近 {usage?.days} 天</h3>
      <p>模型调用 {row.calls} 次，输入 {row.input_tokens} / 输出 {row.output_tokens} tokens。</p>
      <p>已计价的模型费用：{row.cost_usd === null ? '尚无已计价记录' : '$' + row.cost_usd.toFixed(4)}。{row.unpriced_calls > 0 && String(row.unpriced_calls) + ' 次未计价。'}</p>
      <p>累计成片 {row.videos} 条，素材和成片占用 {(row.storage_bytes / 1048576).toFixed(1)} MB。</p>
      <p className="text-xs text-ink-soft">模型费用按管理员填写的单价估算；出片引擎单独调用的费用不在此计价。</p>
    </section>}
    {section === 'profile' && usage && !row && <p className="text-sm text-ink-soft">暂无用量记录。</p>}
  </div>
}
