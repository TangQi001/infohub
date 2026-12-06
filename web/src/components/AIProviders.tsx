import { useCallback, useEffect, useState } from 'react'

/**
 * AI 供应商（M4，2026-10-09）：日报等 AI 活用哪几家网关、哪把 key。管理员填，所有用户共用。
 * 模型写成「供应商名/模型名」，设置里的模型选项（比如「日报写稿模型」）认的就是这个。
 */
const BASE = import.meta.env.VITE_API_BASE ?? '/api'

interface Provider {
  id: number
  name: string
  base_url: string
  api_style: 'chat' | 'responses' | 'external'
  api_key: string
  has_key: boolean
  models: string[]
  enabled: boolean
  use_proxy: boolean
  note: string
  pricing: Record<string, { input: number; output: number }>
}

interface Usage {
  days: number
  by_purpose: { purpose: string; model: string; calls: number; input_tokens: number; output_tokens: number; failed: number; cost_usd: number | null; unpriced_calls: number }[]
  by_user: { owner_id: number | null; username: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: number | null; unpriced_calls: number; videos: number; storage_bytes: number }[]
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { credentials: 'include', headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* no body */
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

const input = 'w-full rounded-md border border-line bg-surface px-2 py-1.5 text-xs'
const btn = 'rounded-md border border-line px-2.5 py-1 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'

const PURPOSE: Record<string, string> = {
  video: '写视频分镜', report: '日报', test: '连通测试', summary: '摘要', pain: '痛点打分', pick: 'AI 挑选', article: '写文章',
  draft: '起草管线', plan: '规划视频', account_route: '挑发布账号',
}
const k = (n: number) => (n >= 10000 ? `${(n / 1000).toFixed(0)}k` : String(n))

export default function AIProviders() {
  const [rows, setRows] = useState<Provider[] | null>(null)
  const [usage, setUsage] = useState<Usage | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [editing, setEditing] = useState<number | 'new' | null>(null)

  const load = useCallback(async () => {
    try {
      const [p, u] = await Promise.all([req<Provider[]>('/ai/providers'), req<Usage>('/ai/usage?days=7')])
      setRows(p)
      setUsage(u)
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }, [])
  useEffect(() => void load(), [load])

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try {
      await fn()
      setMsg({ ok: true, text: ok })
      void load()
      return true
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
      return false
    }
  }

  const test = async (p: Provider) => {
    const model = window.prompt(`测哪个模型？（${p.name}/ 后面的部分）`, p.models[0] ?? '')
    if (!model) return
    setMsg({ ok: true, text: `正在测 ${p.name}/${model}…` })
    try {
      const r = await req<{ ok: boolean; reply?: string; seconds?: number; error?: string }>('/ai/test', {
        method: 'POST',
        body: JSON.stringify({ model: `${p.name}/${model}` }),
      })
      setMsg(r.ok ? { ok: true, text: `通了：${p.name}/${model}，${r.seconds}s，回答「${r.reply}」` } : { ok: false, text: r.error || '不通' })
      void load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 px-5 py-4 pb-10 text-xs">
      <p className="leading-relaxed text-ink-soft">
        日报等 AI 活用的模型都在这里配：一家网关一行，模型写成「供应商名/模型名」（例如 <code>nai-chat/deepseek-v4.1-flash</code>）。
        key 只有管理员看得到末四位，成员用的也是这里的 key，按各自额度记账。这一页每项单独保存。
      </p>
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}

      <div className="space-y-2">
        {(rows || []).map((p) =>
          editing === p.id ? (
            <ProviderForm
              key={p.id}
              initial={p}
              onCancel={() => setEditing(null)}
              onSave={(body) =>
                act(() => req(`/ai/providers/${p.id}`, { method: 'PATCH', body: JSON.stringify(body) }), `已保存 ${p.name}`).then(
                  (ok) => ok && setEditing(null),
                )
              }
            />
          ) : (
            <article key={p.id} className={`rounded-lg border border-line p-3 ${p.enabled ? '' : 'opacity-50'}`}>
              <div className="flex flex-wrap items-center gap-2">
                <b className="text-sm">{p.name}</b>
                <span className="rounded bg-surface-alt px-1.5 py-0.5 text-ink-soft">{p.api_style === 'external' ? '外部 Agent' : p.api_style === 'responses' ? 'Responses' : 'Chat'}</span>
                {!p.use_proxy && <span className="rounded bg-surface-alt px-1.5 py-0.5 text-ink-soft">直连</span>}
                <span className="truncate text-ink-soft">{p.base_url}</span>
                {p.api_style === 'external'
                  ? <span className="text-ink-soft">交给管理员的执行器（Codex / Claude Code），见「外部 Agent」页</span>
                  : <span className={p.has_key ? 'text-ink-soft' : 'text-accent'}>{p.has_key ? `key ${p.api_key}` : '没填 key'}</span>}
                <span className="ml-auto flex gap-1">
                  <button className={btn} onClick={() => void test(p)} disabled={!p.has_key || p.api_style === 'external'}>测一下</button>
                  <button className={btn} onClick={() => setEditing(p.id)}>编辑</button>
                  <button className={btn} onClick={() => void act(() => req(`/ai/providers/${p.id}`, { method: 'PATCH', body: JSON.stringify({ enabled: !p.enabled }) }), p.enabled ? '已停用' : '已启用')}>
                    {p.enabled ? '停用' : '启用'}
                  </button>
                  <button
                    className={btn}
                    onClick={() => {
                      if (window.confirm(`删除供应商「${p.name}」？用到它的模型设置会失效。`))
                        void act(() => req(`/ai/providers/${p.id}`, { method: 'DELETE' }), '已删除')
                    }}
                  >
                    删除
                  </button>
                </span>
              </div>
              {p.models.length > 0 && <p className="mt-1.5 text-ink-soft">模型：{p.models.join('、')}</p>}
              {p.note && <p className="mt-1 text-ink-soft">{p.note}</p>}
            </article>
          ),
        )}
        {rows && rows.length === 0 && <p className="py-4 text-center text-ink-soft">还没有供应商。点下面「添加」，或在服务器上跑 <code>python3 ops/import_pi_models.py</code> 从 pi 导入。</p>}
      </div>

      {editing === 'new' ? (
        <ProviderForm
          onCancel={() => setEditing(null)}
          onSave={(body) =>
            act(() => req('/ai/providers', { method: 'POST', body: JSON.stringify(body) }), '已添加').then((ok) => ok && setEditing(null))
          }
        />
      ) : (
        <button className={btnPrimary} onClick={() => setEditing('new')}>添加供应商</button>
      )}

      {usage && <div className="space-y-1 text-xs text-ink-soft">{usage.by_user.map((u) => <p key={String(u.owner_id)}>{u.username}：{u.videos} 条成片，素材与成片 {(u.storage_bytes / 1048576).toFixed(1)} MB，已计价费用 {u.cost_usd === null ? '无' : '$' + u.cost_usd.toFixed(4)}{u.unpriced_calls > 0 && '，另有 ' + u.unpriced_calls + ' 次未计价'}</p>)}</div>}
      {usage && (
        <section className="space-y-2 pt-2">
          <h3 className="font-semibold text-ink-soft">最近 {usage.days} 天用量</h3>
          {usage.by_purpose.length === 0 ? (
            <p className="text-ink-soft">还没有调用记录。</p>
          ) : (
            <table className="w-full border-collapse">
              <thead>
                <tr className="border-b border-line text-left text-ink-soft">
                  <th className="py-1">用途</th>
                  <th>模型</th>
                  <th className="text-right">次数</th>
                  <th className="text-right">输入</th>
                  <th className="text-right">输出</th>
                  <th className="text-right">失败</th>
                  <th className="text-right">估算费用（USD）</th>
                </tr>
              </thead>
              <tbody>
                {usage.by_purpose.map((r) => (
                  <tr key={r.purpose + r.model} className="border-b border-line/60">
                    <td className="py-1">{PURPOSE[r.purpose] ?? r.purpose}</td>
                    <td>{r.model}</td>
                    <td className="text-right">{r.calls}</td>
                    <td className="text-right">{k(r.input_tokens)}</td>
                    <td className="text-right">{k(r.output_tokens)}</td>
                    <td className={`text-right ${r.failed ? 'text-accent' : ''}`}>{r.failed}</td>
                    <td className="text-right">{r.cost_usd === null ? '未计价' : '$' + r.cost_usd.toFixed(4)}{r.unpriced_calls > 0 && r.cost_usd !== null ? '（另有 ' + r.unpriced_calls + ' 次未计价）' : ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {usage.by_user.length > 0 && (
            <p className="text-ink-soft">
              按人：{usage.by_user.map((u) => `${u.username} ${u.calls} 次 / ${k(u.input_tokens + u.output_tokens)} tokens`).join('；')}
            </p>
          )}
        </section>
      )}
    </div>
  )
}

function ProviderForm({
  initial,
  onSave,
  onCancel,
}: {
  initial?: Provider
  onSave: (body: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const [name, setName] = useState(initial?.name ?? '')
  const [baseUrl, setBaseUrl] = useState(initial?.base_url ?? '')
  const [key, setKey] = useState('')
  const [style, setStyle] = useState<'chat' | 'responses' | 'external'>(initial?.api_style ?? 'chat')
  const external = style === 'external'
  const [models, setModels] = useState((initial?.models ?? []).join(', '))
  const [proxy, setProxy] = useState(initial?.use_proxy ?? true)
  const [note, setNote] = useState(initial?.note ?? '')
  const [pricing, setPricing] = useState<Record<string, { input: string; output: string }>>(Object.fromEntries(
    Object.entries(initial?.pricing ?? {}).map(([m, price]) => [m, { input: String(price.input), output: String(price.output) }]),
  ))

  const submit = () => {
    const body: Record<string, unknown> = {
      base_url: baseUrl.trim(),
      api_style: style,
      models: models.split(/[,，\s]+/).filter(Boolean),
      use_proxy: proxy,
      note,
      pricing: Object.fromEntries(Object.entries(pricing).filter(([, p]) => p.input.trim() !== '' && p.output.trim() !== '').map(([m, p]) => [m, { input: Number(p.input), output: Number(p.output) }])),
    }
    if (!initial) body.name = name.trim()
    // 编辑时 key 框留空 = 不改。
    if (key.trim() || !initial) body.api_key = key.trim()
    onSave(body)
  }

  return (
    <div className="space-y-2 rounded-lg border border-accent/40 p-3">
      <div className="grid grid-cols-2 gap-2">
        <input className={input} value={name} disabled={!!initial} onChange={(e) => setName(e.target.value)} placeholder="名字（如 nai-chat）" />
        <select className={input} value={style} onChange={(e) => setStyle(e.target.value as 'chat' | 'responses' | 'external')}>
          <option value="chat">Chat Completions（大多数网关）</option>
          <option value="responses">Responses</option>
          <option value="external">外部 Agent（自己机器上的 Codex / Claude Code）</option>
        </select>
        {external && (
          <p className="col-span-2 leading-relaxed text-ink-soft">
            不用填地址和 key：选了这个供应商的功能会把任务交给<b>管理员账号</b>的执行器（scripts/agent-runner）。
            模型写 <code>codex</code>、<code>claude</code> 或 <code>any</code>。执行器的安装见「外部 Agent」页。
          </p>
        )}
        {!external && <input className={input + ' col-span-2'} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="地址，带 /v1（如 https://example.com/v1）" />}
        {!external && <input
          className={input + ' col-span-2'}
          type="password"
          autoComplete="off"
          value={key}
          onChange={(e) => setKey(e.target.value)}
          placeholder={initial?.has_key ? `API key（留空不改，现在是 ${initial.api_key}）` : 'API key'}
        />}
        <input className={input + ' col-span-2'} value={models} onChange={(e) => setModels(e.target.value)} placeholder="模型名，逗号隔开（如 deepseek-v4.1-flash, glm-5.3）" />
        <input className={input + ' col-span-2'} value={note} onChange={(e) => setNote(e.target.value)} placeholder="备注（可选）" />
      </div>
      <fieldset className="space-y-1.5">
        <legend className="text-ink-soft">模型单价（每百万 token，美元；留空表示不估算）</legend>
        {models.split(/[,，\s]+/).filter(Boolean).map((m) => (
          <div key={m} className="grid grid-cols-3 items-center gap-2">
            <span>{m}</span>
            {(['input', 'output'] as const).map((side) => (
              <input key={side} className={input} type="number" min="0" step="any" placeholder={side === 'input' ? '输入单价' : '输出单价'}
                value={pricing[m]?.[side] ?? ''} onChange={(e) => setPricing({ ...pricing, [m]: { input: pricing[m]?.input ?? '', output: pricing[m]?.output ?? '', [side]: e.target.value } })} />
            ))}
          </div>
        ))}
      </fieldset>
      <label className="flex items-center gap-1.5 text-ink-soft">
        <input type="checkbox" checked={proxy} onChange={(e) => setProxy(e.target.checked)} />
        走出网代理（INFOHUB_HTTP_PROXY）。国内直连的网关（deepseek 官方、硅基流动）取消勾选。
      </label>
      <div className="flex gap-2">
        <button className={btnPrimary} disabled={(!initial && !name.trim()) || (!external && !baseUrl.trim())} onClick={submit}>保存</button>
        <button className={btn} onClick={onCancel}>取消</button>
      </div>
    </div>
  )
}
