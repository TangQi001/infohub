import { useEffect, useState } from 'react'
import { pluginReq, type PluginInfo, type PluginItem, type PluginRequest } from '../lib/plugins'

const plugin = '/plugins/telegram-intelligence'
const button = 'rounded-md border border-line px-3 py-2 hover:bg-surface-2 disabled:opacity-50'
const actions = { api_status: '测试接口', refresh_summary: '立即生成' }
const statuses: Record<string, string> = { pending: '排队中', running: '执行中', done: '完成', failed: '失败' }

function inProgress(request: PluginRequest) {
  return request.status === 'pending' || request.status === 'running'
}

function formatTime(time?: string) {
  return time ? new Date(time).toLocaleString('zh-CN', { timeZone: 'Europe/London', hour12: false }) : '暂无'
}

function requestMessage(request: PluginRequest) {
  if (!request.result) return ''
  try {
    const result: { message?: string } | null = JSON.parse(request.result)
    return result?.message ?? ''
  } catch {
    return request.result
  }
}

export default function TelegramSummaryApi() {
  const [info, setInfo] = useState<PluginInfo>()
  const [latest, setLatest] = useState<{ end?: string; model?: string; publishedAt: string }>()
  const [requests, setRequests] = useState<PluginRequest[]>([])
  const [version, setVersion] = useState(0)
  const [submitting, setSubmitting] = useState<keyof typeof actions>()
  const [loadError, setLoadError] = useState('')
  const [actionError, setActionError] = useState('')
  const busy = requests.some(inProgress)

  useEffect(() => {
    let active = true
    const controller = new AbortController()
    async function load() {
      try {
        const init = { signal: controller.signal }
        const [state, data, queue] = await Promise.all([
          pluginReq<PluginInfo>(plugin, init),
          pluginReq<{ items: PluginItem[] }>(`${plugin}/items?limit=1`, init),
          pluginReq<{ requests: PluginRequest[] }>(`${plugin}/requests`, init),
        ])
        if (!active) return
        const item = data.items.find((row) => row.key === 'latest')
        const summary = item?.data as { end?: string; model?: string } | undefined
        setInfo(state)
        setLatest(item ? { end: summary?.end, model: summary?.model, publishedAt: item.updated_at } : undefined)
        setRequests(queue.requests)
        setLoadError('')
      } catch (error) {
        if (active) setLoadError(error instanceof Error ? error.message : String(error))
      }
    }
    void load()
    const timer = window.setInterval(load, busy ? 5_000 : 30_000)
    return () => { active = false; controller.abort(); window.clearInterval(timer) }
  }, [version, busy])

  async function trigger(action: keyof typeof actions) {
    setSubmitting(action)
    setActionError('')
    try {
      const request = await pluginReq<PluginRequest>(`${plugin}/trigger`, {
        method: 'POST', body: JSON.stringify({ action, payload: {} }),
      })
      setRequests((rows) => [request, ...rows.filter((row) => row.id !== request.id)])
      setVersion((value) => value + 1)
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error))
    } finally {
      setSubmitting(undefined)
    }
  }

  return <div className="mx-auto w-full max-w-4xl space-y-5 px-4 pb-10 pt-4 text-sm">
    <section className="space-y-3 rounded-md border border-line p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Telegram · AI 汇总</h3>
        <button type="button" className={button} onClick={() => setVersion((value) => value + 1)}>刷新状态</button>
      </div>
      <dl className="grid gap-3 sm:grid-cols-2">
        <div><dt className="text-ink-soft">自动生成（伦敦时间）</dt><dd>每天 02:10、08:10、14:10、20:10</dd></div>
        <div><dt className="text-ink-soft">最近生成</dt><dd>{formatTime(latest?.end)}</dd></div>
        <div><dt className="text-ink-soft">最近同步到 InfoHub</dt><dd>{formatTime(latest?.publishedAt)}</dd></div>
        <div><dt className="text-ink-soft">模型</dt><dd>{latest?.model ?? '暂无'}</dd></div>
      </dl>
      <div className="flex flex-wrap gap-2">
        {(Object.keys(actions) as (keyof typeof actions)[]).map((action) =>
          <button key={action} type="button" className={button}
            disabled={!info?.enabled || !!loadError || !!submitting || requests.some((row) => row.action === action && inProgress(row))}
            onClick={() => { void trigger(action) }}>{actions[action]}</button>
        )}
      </div>
      {(loadError || actionError) && <p role="alert" className="text-accent">{actionError || loadError}</p>}
    </section>

    <section className="space-y-2 rounded-md border border-line p-4">
      <h3 className="font-semibold">API 调用</h3>
      <p className="text-ink-soft">管理员登录后可用。外部 API 令牌访问{!info ? '状态未知' : info.exposed ? '已开启' : '未开启'}，可在「系统 → 插件」管理，并使用带「插件」权限的管理员令牌。</p>
      <pre className="overflow-x-auto rounded-md bg-surface-2 p-3 text-xs leading-relaxed">{`GET  /api${plugin}/items?limit=1
POST /api${plugin}/trigger
     {"action":"api_status","payload":{}}
     {"action":"refresh_summary","payload":{}}
GET  /api${plugin}/requests`}</pre>
      <p className="text-ink-soft">测试接口会检查执行器连通性。生成请求进入队列，可用返回的请求 ID 查询结果。</p>
    </section>

    <section className="space-y-2 rounded-md border border-line p-4" aria-live="polite">
      <h3 className="font-semibold">最近请求</h3>
      {requests.length === 0 ? <p className="text-ink-soft">暂无请求</p> : <ul className="divide-y divide-line">
        {requests.map((row) => <li key={row.id} className="py-2">
          <p>#{row.id} · {actions[row.action as keyof typeof actions] ?? row.action} · {statuses[row.status] ?? row.status}</p>
          <p className="text-xs text-ink-soft">{formatTime(row.created_at)}{requestMessage(row) ? ` · ${requestMessage(row)}` : ''}</p>
        </li>)}
      </ul>}
    </section>
  </div>
}
