import { useEffect, useState } from 'react'
import { api, type CollectModule, type SettingField } from '../lib/api'

/**
 * 设置中心 → 抓取与提取 →「抓取频率」：按模块设置抓取间隔。
 * 模块列表来自后端 collectors/schedule.py 的登记表：新加一个采集模块，这里自己多一行，不用改页面。
 * 间隔写进共用的设置草稿（和别的设置页一样，点顶上的「保存」才生效，worker 一分钟内按新间隔重排）。
 */

function ago(iso: string | null): string {
  if (!iso) return '还没抓过'
  const sec = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000))
  if (sec < 90) return `${sec} 秒前`
  if (sec < 5400) return `${Math.round(sec / 60)} 分钟前`
  if (sec < 172800) return `${Math.round(sec / 3600)} 小时前`
  return `${Math.round(sec / 86400)} 天前`
}

function every(minutes: number): string {
  if (minutes % 1440 === 0) return minutes === 1440 ? '每天一次' : `每 ${minutes / 1440} 天一次`
  if (minutes % 60 === 0) return minutes === 60 ? '每小时一次' : `每 ${minutes / 60} 小时一次`
  return `每 ${minutes} 分钟一次`
}

export default function CollectModules({ fields, draft, onChange }: {
  fields: SettingField[]
  draft: Record<string, unknown>
  onChange: (key: string, value: number) => void
}) {
  const [mods, setMods] = useState<CollectModule[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api.collectModules().then((r) => { if (live) setMods(r.modules) }).catch((e: Error) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [])

  const known = new Set(fields.map((f) => f.key))
  return (
    <div className="mx-auto w-full max-w-3xl px-5 pb-10 pt-4">
      <p className="mb-3 text-xs leading-snug text-ink-soft">
        InfoHub 按模块抓取：每个采集模块有自己的抓取间隔，在这里分别设置。以后新增的采集模块会自动出现在这里。
        改完点右上角「保存」，一分钟内生效。
      </p>
      {err && <p className="text-sm text-accent">{err}</p>}
      {!mods && !err && <p className="text-sm text-ink-soft">加载中…</p>}
      <ul className="divide-y divide-line rounded-lg border border-line">
        {(mods ?? []).filter((m) => known.has(m.key)).map((m) => {
          const raw = draft[m.key]
          const value = typeof raw === 'number' ? raw : Number(raw ?? m.interval)
          return (
            <li key={m.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3" data-collect-module={m.id}>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{m.label}</p>
                <p className="mt-0.5 text-xs text-ink-soft">
                  {m.feeds === 0 ? '还没有源' : `${m.active}/${m.feeds} 个源在抓`}
                  {' · '}上次抓取：{ago(m.last_fetched_at)}
                  {m.failing > 0 && <span className="text-accent"> · {m.failing} 个源报错</span>}
                  {m.runs_in === 'browser' && ' · 在浏览器容器里跑'}
                </p>
                {m.help && <p className="mt-0.5 text-xs leading-snug text-ink-soft">{m.help}</p>}
              </div>
              <label className="flex shrink-0 items-center gap-2 text-xs text-ink-soft">
                <span>{Number.isFinite(value) && value > 0 ? every(value) : '每'}</span>
                <input
                  type="number" min={1} value={Number.isFinite(value) ? value : ''} aria-label={`${m.label} 抓取间隔（分钟）`}
                  onChange={(e) => onChange(m.key, Number(e.target.value))}
                  className="w-24 rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink outline-none focus:border-accent"
                />
                <span>分钟</span>
              </label>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
