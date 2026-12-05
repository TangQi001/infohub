import { useEffect, useState } from 'react'
import { api, type SetupStatus } from '../lib/api'

/**
 * 设置中心「开始使用」（2026-12-05，开源版）：新站点要配的几样东西。数据来自 GET /api/setup/status。
 * 每项一个状态点：已就绪 / 待配置 / 建议处理 / 提示；有目标页的给「去设置」。
 */

const STATUS: Record<string, { text: string; dot: string }> = {
  ok: { text: '已就绪', dot: 'bg-ok' },
  todo: { text: '待配置', dot: 'bg-rose-500' },
  warn: { text: '建议处理', dot: 'bg-amber-500' },
  info: { text: '提示', dot: 'bg-ink-soft/50' },
}

export default function SetupChecklist({ onGo }: { onGo: (module: string, tab: string | null) => void }) {
  const [data, setData] = useState<SetupStatus | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = () => {
    setError(null)
    api.setupStatus().then(setData, (e) => setError(e instanceof Error ? e.message : String(e)))
  }
  useEffect(load, [])

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 px-4 pb-10 pt-4 text-sm">
      {error && <p className="text-xs text-accent">{error}</p>}
      {!data && !error && <p className="text-xs text-ink-soft">检查中…</p>}
      {data && (
        <>
          <div className="flex items-center gap-3 rounded-xl border border-line p-4">
            <div className="flex-1">
              <p className="font-semibold">{data.todo ? `还有 ${data.todo} 项要配置` : '基本配置都好了'}</p>
              <p className="mt-0.5 text-xs text-ink-soft">
                {data.done} / {data.total} 项已就绪。没有 AI 供应商也能当普通 RSS 阅读器用；摘要、翻译增强、AI 页面需要它。
              </p>
            </div>
            <button onClick={load} className="rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt">重新检查</button>
          </div>
          <ul className="divide-y divide-line rounded-xl border border-line">
            {data.items.map((item) => {
              const st = STATUS[item.status] ?? STATUS.info
              return (
                <li key={item.id} className="flex items-start gap-3 px-4 py-3">
                  <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${st.dot}`} aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="flex flex-wrap items-center gap-2">
                      <b className="font-medium">{item.label}</b>
                      <span className="text-[11px] text-ink-soft">{st.text}</span>
                    </p>
                    <p className="mt-0.5 text-xs leading-relaxed text-ink-soft">{item.detail}</p>
                  </div>
                  {item.target && (
                    <button
                      onClick={() => onGo(item.target!.module, item.target!.tab)}
                      className={`shrink-0 rounded-md px-2.5 py-1 text-xs ${item.status === 'todo' ? 'bg-accent text-white hover:opacity-90' : 'border border-line hover:bg-surface-alt'}`}
                    >
                      去设置
                    </button>
                  )}
                </li>
              )
            })}
          </ul>
        </>
      )}
    </div>
  )
}
