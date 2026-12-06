import { useEffect, useState } from 'react'
import { api, type DemandRadarState } from '../lib/api'
import Icon from './Icon'

function formatDate(value: string) {
  return new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
}

export default function DemandRadar() {
  const [data, setData] = useState<DemandRadarState | null>(null)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [reload, setReload] = useState(0)
  const busy = submitting || data?.status === 'pending' || data?.status === 'running'

  useEffect(() => {
    let open = true
    let timer: number
    async function load() {
      let delay = 30000
      try {
        const next = await api.demandRadar()
        if (!open) return
        setData(next)
        setError('')
        if (next.status === 'pending' || next.status === 'running') delay = 3000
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

  async function generate() {
    setSubmitting(true)
    try {
      const { status } = await api.generateDemandRadar()
      setData(current => current ? { ...current, status, error: null } : current)
      setReload(current => current + 1)
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section className="min-w-0 flex-1 overflow-y-auto bg-surface-alt">
      <div className="mx-auto max-w-6xl px-5 py-8 sm:px-9">
        <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
              <Icon name="radar" size={24} /> 需求雷达
            </h1>
            <p className="mt-2 text-sm text-ink-soft">
              {data?.model ? `模型 ${data.model}` : '跟随默认模型'} · 近 14 天的 Ask HN 公开帖子
            </p>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => void generate()}
            className="flex items-center gap-2 rounded-lg bg-accent px-4 py-2 font-medium text-white disabled:opacity-60"
          >
            <Icon name="refresh" size={15} />
            {data?.status === 'running' ? '正在生成' : busy ? '已排队' : '生成新一轮'}
          </button>
        </header>

        <div aria-live="polite" className="mb-4 space-y-2 text-sm text-ink-soft">
          {error && <p className="text-red-600" role="alert">{error}</p>}
          {data?.error && <p className="text-red-600" role="alert">{data.error}</p>}
          {data?.status === 'pending' && <p>已排队，马上开始生成（选了外部 Agent 时要等执行器来领）。</p>}
          {data?.status === 'running' && <p>正在采集原帖并生成机会卡片。</p>}
          {data?.generated_at && data.report && (
            <p>更新于 {formatDate(data.generated_at)} · 分析 {data.report.source_count} 条帖子</p>
          )}
        </div>

        {!data?.report?.items.length ? (
          <p className="rounded-xl border border-line bg-surface p-6 text-ink-soft">
            {data?.report ? '本轮样本没有支持明确机会的证据。'
              : busy ? '首轮结果会在生成完成后显示。'
              : data ? '暂无雷达结果。' : error ? '暂时无法读取需求雷达。' : '正在加载需求雷达…'}
          </p>
        ) : (
          <div className="grid items-start gap-4 xl:grid-cols-2">
            {data.report.items.map(item => (
              <article key={item.title} className="min-w-0 space-y-4 rounded-xl border border-line bg-surface p-5">
                <div>
                  <h2 className="text-lg font-semibold text-ink">{item.title}</h2>
                  <p className="mt-1 text-sm text-ink-soft">{item.audience}</p>
                </div>
                <dl className="space-y-3 leading-relaxed">
                  <div><dt className="font-medium text-ink">观察到的需求</dt><dd className="text-ink-soft">{item.demand}</dd></div>
                  <div><dt className="font-medium text-ink">可做的工具</dt><dd className="text-ink-soft">{item.opportunity}</dd></div>
                  <div><dt className="font-medium text-ink">下一步验证</dt><dd className="text-ink-soft">{item.validation}</dd></div>
                </dl>
                <ul className="space-y-2 border-t border-line pt-3">
                  {item.sources.map(source => (
                    <li key={source.url}>
                      <a href={source.url} target="_blank" rel="noreferrer" className="break-words text-sm text-accent hover:underline">
                        {source.title}
                      </a>
                    </li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
