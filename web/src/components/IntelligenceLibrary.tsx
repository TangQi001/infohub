import { useEffect, useState } from 'react'
import { api, type IntelligenceItem, type IntelligenceRepository } from '../lib/api'

const labels = { relay: '中转站与倍率', news: 'AI 新动态', deal: '低价与卡网', report: '汇总简报' }
const initial = { q: '', category: '', source: '', days: 0 }
const control = 'rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink'

function size(bytes: number | null) {
  if (bytes === null) return '暂无在线采样'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KiB`
  return `${(bytes / 1048576).toFixed(1)} MiB`
}

function time(when: string | null) {
  return when ? new Date(when).toLocaleString() : '暂无'
}

export default function IntelligenceLibrary() {
  const [libraries, setLibraries] = useState<IntelligenceRepository[]>([])
  const [selected, setSelected] = useState('telegram')
  const [form, setForm] = useState(initial)
  const [filter, setFilter] = useState(initial)
  const [cursor, setCursor] = useState<number | undefined>()
  const [next, setNext] = useState<number | null>(null)
  const [items, setItems] = useState<IntelligenceItem[]>([])
  const [version, setVersion] = useState(0)
  const [busy, setBusy] = useState(true)
  const [statsError, setStatsError] = useState('')
  const [error, setError] = useState('')
  const library = libraries.find((entry) => entry.id === selected)

  useEffect(() => {
    let alive = true
    api.intelligenceRepositories().then((result) => {
      if (alive) { setLibraries(result); setStatsError('') }
    }).catch((reason: Error) => { if (alive) setStatsError(reason.message) })
    return () => { alive = false }
  }, [version])

  useEffect(() => {
    let alive = true
    setBusy(true)
    setError('')
    api.intelligenceItems(selected, { ...filter, before: cursor }).then((result) => {
      if (!alive) return
      setItems((previous) => cursor === undefined ? result.items : [...previous, ...result.items])
      setNext(result.next_before)
    }).catch((reason: Error) => { if (alive) setError(reason.message) })
      .finally(() => { if (alive) setBusy(false) })
    return () => { alive = false }
  }, [selected, filter, cursor, version])

  function search(updated: typeof initial) {
    setForm(updated)
    setItems([])
    setFilter({ ...updated, q: updated.q.trim() })
    setCursor(undefined)
    setNext(null)
  }

  return (
    <div className="mx-auto w-full max-w-5xl space-y-4 px-4 pb-10 pt-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <select aria-label="存储库" className={control} value={selected} onChange={(event) => { setSelected(event.target.value); search(initial) }}>
          {(libraries.length ? libraries : [{ id: 'telegram', title: 'Telegram AI 情报库' }]).map((entry) =>
            <option key={entry.id} value={entry.id}>{entry.title}</option>)}
        </select>
        <button className={control} onClick={() => { setCursor(undefined); setVersion((value) => value + 1) }}>刷新</button>
      </div>
      {statsError && <p role="alert" className="text-accent">占用统计：{statsError}</p>}
      {library && <>
        <dl className="grid grid-cols-2 gap-2 rounded-md border border-line p-3 md:grid-cols-4">
          {[
            ['提取入库', `${library.entries} 条`], ['近 30 天原始消息', `${library.messages} 条`],
            ['磁盘占用', size(library.disk_bytes)], ['采集服务内存', size(library.ram_bytes)],
          ].map(([label, value]) => <div key={label}><dt className="text-xs text-ink-soft">{label}</dt><dd className="mt-1 font-medium">{value}</dd></div>)}
        </dl>
        <p className="text-xs text-ink-soft">最近入库：{time(library.latest)} · 内存采样：{time(library.ram_at)}。内存是采集服务占用，不是文件大小。</p>
        {library.sources.length > 0 && <details className="rounded-md border border-line p-3">
          <summary className="cursor-pointer font-medium">群组筛选参考 · 近 14 天被简报引用的消息</summary>
          <p className="my-2 text-xs text-ink-soft">引用数是样本指标，不等同于可信度。点来源可筛选其入库条目。</p>
          <div className="grid gap-1 sm:grid-cols-2">
            {library.sources.map((source) => <button key={source.source} type="button" className="rounded-md px-2 py-1 text-left hover:bg-surface-2"
              onClick={() => search({ ...form, source: source.source })}>{source.source} · {source.selected} / {source.messages}</button>)}
          </div>
        </details>}
      </>}
      <form className="flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); search(form) }}>
        <input aria-label="搜索存储库" className={`${control} min-w-40 flex-1`} maxLength={150} placeholder="搜索站点、模型、倍率或商品" value={form.q}
          onChange={(event) => setForm({ ...form, q: event.target.value })} />
        <select aria-label="类别" className={control} value={form.category} onChange={(event) => setForm({ ...form, category: event.target.value })}>
          <option value="">所有类别</option>{Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <select aria-label="来源" className={control} value={form.source} onChange={(event) => setForm({ ...form, source: event.target.value })}>
          <option value="">所有来源</option>{library?.sources.map((source) => <option key={source.source}>{source.source}</option>)}
        </select>
        <select aria-label="入库时间范围" className={control} value={form.days} onChange={(event) => setForm({ ...form, days: Number(event.target.value) })}>
          <option value={0}>不限时间</option><option value={1}>近 24 小时</option><option value={7}>近 7 天</option><option value={30}>近 30 天</option>
        </select>
        <button className="rounded-md bg-accent px-3 py-2 font-medium text-white" type="submit">筛选</button>
        <button className={control} type="button" onClick={() => search(initial)}>清除</button>
      </form>
      {error && <p role="alert" className="text-accent">{error}</p>}
      {busy && <p className="text-ink-soft">加载存储库…</p>}
      {!busy && !error && items.length === 0 && <p className="text-ink-soft">没有符合条件的入库条目。</p>}
      <div className="space-y-2">
        {items.map((item) => <details key={item.id} className="rounded-md border border-line px-3 py-2">
          <summary className="cursor-pointer font-medium">{labels[item.category]} · {item.title} <small className="font-normal text-ink-soft">{time(item.at)}</small></summary>
          <p className="mt-2 whitespace-pre-wrap break-words leading-relaxed">{item.body}</p>
          <div className="mt-2 flex flex-wrap gap-2 text-xs">
            {item.evidence.filter((entry) => /^https:\/\/t\.me\/[A-Za-z0-9_]{3,32}\/[1-9]\d*$/.test(entry.url)).map((entry) =>
              <a key={entry.url} className="text-accent underline" href={entry.url} target="_blank" rel="noreferrer">原帖 · {entry.source}</a>)}
          </div>
        </details>)}
      </div>
      {next !== null && <button type="button" disabled={busy} className={control} onClick={() => setCursor(next)}>加载更多</button>}
    </div>
  )
}
