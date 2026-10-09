import { useCallback, useEffect, useState } from 'react'
import { api, type PublishOverview } from '../lib/api'

/**
 * 发布记录（M7，2026-10-10）：排着队的和每一次往平台发的尝试。
 * 管理员在 设置 → 发布 →「发布记录」看全部；成员在「发布记录」标签里只看得到自己内容的。
 */
export default function PublishLogPage() {
  const [data, setData] = useState<PublishOverview | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setData(await api.publishLog(200))
      setErr(null)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 20_000)
    return () => window.clearInterval(t)
  }, [load])

  if (!data) return <p className="px-6 py-4 text-sm text-ink-soft">{err ? `没拿到：${err}` : '加载中…'}</p>

  return (
    <div className="mx-auto w-full max-w-5xl space-y-4 px-5 py-4 text-xs">
      <p className={`rounded-md border px-3 py-2 ${data.enabled ? 'border-emerald-500/40 bg-emerald-500/5' : 'border-line bg-surface-alt/40'}`}>
        {data.enabled
          ? `发布队列开着：${data.window || '全天'}之间按节奏发。${data.private ? '现在是测试模式，视频都按「仅自己可见」发，快手和小红书不发。' : ''}`
          : '发布队列关着：通过的片子会排着，不会发出去。管理员在「设置 → 发布 → 发布队列」里打开。'}
        {err && <span className="ml-2 text-accent">刷新失败：{err}</span>}
      </p>

      <section className="space-y-1.5">
        <h3 className="text-sm font-semibold">排着队的（{data.queue.length}）</h3>
        {data.queue.length === 0 && <p className="text-ink-soft">没有。</p>}
        {data.queue.map((q) => (
          <p key={q.id} className="flex gap-2">
            <span className={q.status === 'publishing' ? 'text-accent' : 'text-ink-soft'}>{q.status === 'publishing' ? '正在发' : '排队'}</span>
            <span className="truncate">{q.title}</span>
          </p>
        ))}
      </section>

      <section className="space-y-1.5">
        <h3 className="text-sm font-semibold">发布记录</h3>
        {data.log.length === 0 && <p className="text-ink-soft">还没发过。</p>}
        {data.log.length > 0 && (
          <table className="w-full table-fixed border-collapse">
            <thead className="text-left text-ink-soft">
              <tr>
                <th className="w-32 py-1 font-normal">时间</th>
                <th className="py-1 font-normal">内容</th>
                <th className="w-36 py-1 font-normal">平台 · 号</th>
                <th className="w-[40%] py-1 font-normal">结果</th>
              </tr>
            </thead>
            <tbody>
              {data.log.map((r) => (
                <tr key={r.id} className="border-t border-line align-top">
                  <td className="py-1.5 text-ink-soft">{new Date(r.at).toLocaleString('zh-CN', { hour12: false }).slice(0, 16)}</td>
                  <td className="truncate py-1.5" title={r.title}>
                    {r.title}
                  </td>
                  <td className="py-1.5">
                    {r.platform_label} · {r.account}
                  </td>
                  <td className="py-1.5">
                    {r.ok ? (
                      <span className="text-ok">
                        发出了{r.seconds ? `（${r.seconds} 秒）` : ''}
                        {r.url && (
                          <a href={r.url} target="_blank" rel="noreferrer" className="ml-1.5 hover:underline">
                            看 ↗
                          </a>
                        )}
                      </span>
                    ) : (
                      <span className="text-accent">失败：{r.detail || '没写原因'}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  )
}
