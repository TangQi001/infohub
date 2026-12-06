import { useCallback, useEffect, useState } from 'react'

/**
 * 外部 Agent（2026-12-06）：AI 任务交给自己电脑上的 Codex / Claude Code（scripts/agent-runner）。
 * InfoHub 只发任务、收结果；这一页选「AI 后端」、看执行器在不在线、发执行器令牌、看最近任务。
 */
const BASE = import.meta.env.VITE_API_BASE ?? '/api'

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

interface Runner { id: number; name: string; kinds: string[]; last_seen: string; online: boolean }
interface Job {
  id: number; purpose: string; kind: string; status: string; attempts: number; runner: string; error: string
  site: boolean; created_at: string; finished_at: string | null
}
interface State { backend: 'site' | 'my_agent'; runners: Runner[]; jobs: Job[] }

const PURPOSE: Record<string, string> = {
  summary: '摘要', report: '日报', folder_digest: '分组日报', pain: '痛点打分', translation: '翻译', ai_page: 'AI 页面',
  video: '分镜', pick: 'AI 挑选', article: '写文章', draft: '起草管线', plan: '规划视频', account_route: '挑发布账号',
  demand_radar: '需求雷达',
}
const STATUS: Record<string, [string, string]> = {
  pending: ['等领取', 'text-ink-soft'], running: ['进行中', 'text-amber-600'], done: ['完成', 'text-ok'],
  failed: ['失败', 'text-rose-600'], expired: ['超时', 'text-rose-600'],
}
const btn = 'rounded-md border border-line px-2.5 py-1 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'
const ago = (iso: string) => {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000)
  return s < 60 ? `${Math.round(s)} 秒前` : s < 3600 ? `${Math.round(s / 60)} 分钟前` : s < 86400 ? `${Math.round(s / 3600)} 小时前` : iso.slice(0, 10)
}

export default function ExternalAgentPanel({ admin }: { admin: boolean }) {
  const [state, setState] = useState<State | null>(null)
  const [kind, setKind] = useState('any')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [token, setToken] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [s, prefs] = await Promise.all([req<State>('/ai/jobs'), req<{ values: Record<string, string> }>('/preferences')])
      setState(s)
      setKind(prefs.values.ai_agent_kind || 'any')
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }, [])
  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 10000)
    return () => window.clearInterval(t)
  }, [load])

  const save = async (body: Record<string, string>, ok: string) => {
    setMsg(null)
    try {
      await req('/preferences', { method: 'PATCH', body: JSON.stringify(body) })
      setMsg({ ok: true, text: ok })
      void load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }

  const issue = async () => {
    setMsg(null)
    try {
      const r = await req<{ token: string }>('/integrations/api/tokens', {
        method: 'POST', body: JSON.stringify({ name: '外部 Agent 执行器', scopes: ['ai_worker'], days: 365 }),
      })
      setToken(r.token)
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }

  const online = (state?.runners ?? []).filter((r) => r.online)
  const mine = state?.backend === 'my_agent'
  const envLines = `INFOHUB_URL=${window.location.origin}\nINFOHUB_AGENT_TOKEN=${token ?? 'ih_api_…（点上面的按钮生成）'}`

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 px-5 py-4 pb-10 text-xs">
      <p className="leading-relaxed text-ink-soft">
        InfoHub 的 AI 活，可以交给<b>你自己电脑上的 Codex CLI 或 Claude Code</b>来做，用你自己的套餐。InfoHub 只提供接口：
        发任务、收结果；你机器上的执行器在后台领任务、调本机 CLI、交回答案，CLI 的登录和额度都留在你那边。
      </p>
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}

      <section className="space-y-2 rounded-lg border border-line p-3">
        <h3 className="text-sm font-semibold">AI 后端</h3>
        <label className="flex items-start gap-2">
          <input type="radio" checked={!mine} onChange={() => void save({ ai_backend: 'site' }, '已切回站点模型')} />
          <span><b>站点模型</b><span className="block text-ink-soft">用管理员在「模型与供应商」里配的接口，按套餐算每日 AI 次数。</span></span>
        </label>
        <label className="flex items-start gap-2">
          <input type="radio" checked={mine} onChange={() => void save({ ai_backend: 'my_agent', ai_agent_kind: kind }, '我触发的 AI 以后交给我自己的 Agent')} />
          <span>
            <b>我自己的 Agent</b>
            <span className="block text-ink-soft">我触发的摘要、分组日报、流水线 AI 节点、分镜等交给我的执行器，不占站点次数。执行器不在线时会直接提示，不会傻等。</span>
          </span>
        </label>
        {mine && (
          <label className="ml-6 flex items-center gap-2 text-ink-soft">
            用哪个
            <select className="rounded-md border border-line bg-surface px-2 py-1" value={kind}
              onChange={(e) => { setKind(e.target.value); void save({ ai_agent_kind: e.target.value }, '已保存') }}>
              <option value="any">都行（执行器装了哪个用哪个）</option>
              <option value="codex">Codex</option>
              <option value="claude">Claude Code</option>
            </select>
          </label>
        )}
      </section>

      <section className="space-y-2 rounded-lg border border-line p-3">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold">我的执行器</h3>
          <span className={`inline-block h-2 w-2 rounded-full ${online.length ? 'bg-ok' : 'bg-rose-500'}`} />
          <span className="text-ink-soft">{online.length ? `${online.length} 台在线` : '没有在线的执行器'}</span>
        </div>
        {(state?.runners ?? []).length > 0 && (
          <ul className="divide-y divide-line">
            {state!.runners.map((r) => (
              <li key={r.id} className="flex items-center gap-2 py-1.5">
                <span className={`inline-block h-2 w-2 rounded-full ${r.online ? 'bg-ok' : 'bg-surface-alt'}`} />
                <b>{r.name}</b>
                <span className="text-ink-soft">{r.kinds.join(' / ')}</span>
                <span className="ml-auto text-ink-soft">{ago(r.last_seen)}</span>
                {!r.online && (
                  <button className={btn} onClick={() => void req(`/ai/runners/${r.id}`, { method: 'DELETE' }).then(load)}>移除</button>
                )}
              </li>
            ))}
          </ul>
        )}
        <div className="space-y-2 pt-1">
          <p className="text-ink-soft">在你的电脑上（装好并登录了 <code>codex</code> 或 <code>claude</code>）：</p>
          <button className={btnPrimary} onClick={() => void issue()} disabled={!!token}>生成执行器令牌</button>
          {token && <p className="text-amber-700">令牌只显示这一次，复制到下面的配置里。它只能领、交你自己的 AI 任务。</p>}
          <pre className="overflow-x-auto whitespace-pre rounded-md bg-surface-alt p-2 text-[11px] leading-relaxed">{`# ~/.config/infohub/agent.env
${envLines}

# 运行（脚本在仓库的 scripts/agent-runner/，只用 Python 标准库）
python3 infohub_agent.py --kinds codex,claude`}</pre>
          <p className="text-ink-soft">
            想常驻后台，用同目录的 <code>infohub-agent.service</code>（systemd 用户服务）。已经在用 Claude Code / Codex 连 InfoHub 的 MCP，
            也可以直接用 <code>ai_jobs_next</code> / <code>ai_job_submit</code> 两个工具接活。
          </p>
        </div>
      </section>

      {admin && (
        <section className="space-y-1 rounded-lg border border-dashed border-line p-3 text-ink-soft">
          <h3 className="text-sm font-semibold text-ink">全站任务也交给外部 Agent（管理员）</h3>
          <p>
            在「模型与供应商」里加一个类型为「外部 Agent」的供应商（不用填地址和 key，模型写 <code>codex</code>、<code>claude</code> 或 <code>any</code>），
            再到日报、痛点、翻译、需求雷达等的模型下拉里选它。这些全站任务只有管理员账号的执行器能领。
          </p>
        </section>
      )}

      <section className="space-y-2">
        <h3 className="text-sm font-semibold">最近任务</h3>
        {!(state?.jobs ?? []).length ? (
          <p className="text-ink-soft">还没有任务。</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left">
              <thead className="text-ink-soft">
                <tr><th className="py-1 pr-2">#</th><th className="pr-2">用途</th><th className="pr-2">状态</th><th className="pr-2">执行器</th><th className="pr-2">时间</th><th>说明</th></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {state!.jobs.map((j) => {
                  const [label, cls] = STATUS[j.status] ?? [j.status, '']
                  return (
                    <tr key={j.id}>
                      <td className="py-1 pr-2 text-ink-soft">{j.id}</td>
                      <td className="pr-2">{PURPOSE[j.purpose] ?? j.purpose}{j.site && <span className="ml-1 text-ink-soft">（全站）</span>}</td>
                      <td className={`pr-2 ${cls}`}>{label}</td>
                      <td className="pr-2 text-ink-soft">{j.runner || '—'}</td>
                      <td className="pr-2 text-ink-soft">{ago(j.created_at)}</td>
                      <td className="max-w-[16rem] truncate text-ink-soft" title={j.error}>{j.error}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
