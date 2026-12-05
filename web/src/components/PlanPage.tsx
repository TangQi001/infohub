import { useEffect, useState } from 'react'
import Icon from './Icon'
import { billingApi, type BillingMe, type Me } from '../lib/authApi'

/**
 * 会员页（2026-12-05）：当前套餐、到期时间、今天的用量、创作者权益、输兑换码。
 * 任何接口回 402（「需要创作者会员」）都会弹出它（authApi.watchUnauthorized → AuthGate）。
 * 现在只卖兑换码：购买方式写在设置「注册与会员 → 购买说明」里，这里原样显示。
 */

export function planLabel(me: Me): string {
  if (me.role === 'admin') return '管理员'
  return me.creator ? '创作者' : '免费版'
}

function day(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** 购买说明里的网址变成可点的链接，其余原样。 */
function Linkified({ text }: { text: string }) {
  const parts = text.split(/(https?:\/\/[^\s]+)/g)
  return (
    <>
      {parts.map((part, i) =>
        /^https?:\/\//.test(part) ? (
          <a key={i} href={part} target="_blank" rel="noreferrer" className="text-accent underline break-all">{part}</a>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  )
}

export default function PlanPage({ reason, onClose, onChanged }: { reason?: string; onClose: () => void; onChanged?: () => Promise<void> | void }) {
  const [data, setData] = useState<BillingMe | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  useEffect(() => {
    billingApi.me().then(setData, (e) => setError(e instanceof Error ? e.message : String(e)))
  }, [])

  const redeem = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!code.trim()) return
    setBusy(true)
    setMsg(null)
    try {
      const next = await billingApi.redeem(code.trim())
      setData(next)
      setCode('')
      setMsg({ ok: true, text: `兑换成功：创作者会员到 ${day(next.expires_at)}` })
      await onChanged?.()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  const admin = data?.plan === 'admin'
  const creator = !!data?.creator
  const aiUsed = data?.usage?.total ?? 0

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/35 px-4" onClick={onClose}>
      <div
        className="plan-page max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-line bg-surface shadow-xl"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="会员"
      >
        <header className="flex items-center gap-2 border-b border-line px-5 py-3">
          <Icon name="crown" size={18} />
          <h2 className="text-sm font-semibold">会员</h2>
          <button onClick={onClose} className="ml-auto text-ink-soft hover:text-ink" aria-label="关闭"><Icon name="close" size={16} /></button>
        </header>

        <div className="space-y-5 px-5 py-4 text-sm">
          {reason && !creator && (
            <p className="flex items-center gap-2 rounded-lg bg-accent/10 px-3 py-2 text-xs text-accent">
              <Icon name="lock" size={14} /> {reason}
            </p>
          )}
          {error && <p className="text-xs text-accent">{error}</p>}
          {!data && !error && <p className="text-xs text-ink-soft">加载中…</p>}

          {data && (
            <>
              <section className="plan-cards grid gap-3 sm:grid-cols-2">
                <div className={`rounded-xl border p-4 ${!creator && !admin ? 'border-accent' : 'border-line'}`}>
                  <p className="text-xs text-ink-soft">免费版</p>
                  <p className="mt-1 text-lg font-semibold">InfoHub 阅读器</p>
                  <ul className="mt-2 space-y-1 text-xs text-ink-soft">
                    <li>· 自己的订阅、分组、模块、已读与收藏</li>
                    <li>· 订阅最多 {data.free_limits.max_feeds} 个源</li>
                    <li>· 每天手动 AI（摘要 / 翻译 / AI 页面）{data.free_limits.ai_daily} 次</li>
                    <li>· RSS、网页、GitHub、HN、Reddit、V2EX、审美站点、热榜</li>
                  </ul>
                  {!creator && !admin && <p className="mt-3 text-xs font-medium text-accent">当前套餐</p>}
                </div>
                <div className={`rounded-xl border p-4 ${creator && !admin ? 'border-accent' : 'border-line'}`}>
                  <p className="text-xs text-ink-soft">创作者</p>
                  <p className="mt-1 text-lg font-semibold">阅读 + 创作 + 发布</p>
                  <ul className="mt-2 space-y-1 text-xs text-ink-soft">
                    {data.perks.map((p) => <li key={p}>· {p}</li>)}
                    <li>· 订阅最多 {data.creator_limits.max_feeds} 个源，每天手动 AI {data.creator_limits.ai_daily} 次</li>
                  </ul>
                  {creator && !admin && <p className="mt-3 text-xs font-medium text-accent">当前套餐 · 到 {day(data.expires_at)}</p>}
                </div>
              </section>

              {admin ? (
                <p className="text-xs text-ink-soft">你是管理员，不受套餐限制。兑换码在「账号 → 会员与兑换码」里生成。</p>
              ) : (
                <>
                  <section className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
                    <div className="rounded-lg border border-line p-3">
                      <p className="text-ink-soft">订阅</p>
                      <p className="mt-1 text-base font-semibold">{data.feeds} / {data.limits.max_feeds ?? '∞'}</p>
                    </div>
                    <div className="rounded-lg border border-line p-3">
                      <p className="text-ink-soft">今天 AI</p>
                      <p className="mt-1 text-base font-semibold">{aiUsed} / {data.limits.ai_daily ?? '∞'}</p>
                    </div>
                    <div className="col-span-2 rounded-lg border border-line p-3 sm:col-span-1">
                      <p className="text-ink-soft">创作者到期</p>
                      <p className="mt-1 text-base font-semibold">{creator ? day(data.expires_at) : '未开通'}</p>
                    </div>
                  </section>

                  <form onSubmit={redeem} className="space-y-2 rounded-xl border border-line p-4">
                    <h3 className="flex items-center gap-1.5 text-xs font-semibold"><Icon name="ticket" size={14} /> {creator ? '续费' : '开通创作者'}：输入兑换码</h3>
                    <div className="flex flex-wrap gap-2">
                      <input
                        value={code}
                        onChange={(e) => setCode(e.target.value)}
                        placeholder="XXXX-XXXX-XXXX-XXXX"
                        autoComplete="off"
                        spellCheck={false}
                        className="min-w-0 flex-1 rounded-md border border-line bg-surface px-2.5 py-2 font-mono text-sm uppercase tracking-wider"
                      />
                      <button type="submit" disabled={busy || !code.trim()} className="rounded-md bg-accent px-4 py-2 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40">
                        {busy ? '兑换中…' : '兑换'}
                      </button>
                    </div>
                    {msg && <p className={`text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
                    <p className="text-xs text-ink-soft">续费从原到期时间往后加，不会浪费剩下的天数。</p>
                  </form>

                  <section className="rounded-xl bg-surface-alt p-4 text-xs leading-relaxed">
                    <h3 className="mb-1 font-semibold">怎么买兑换码</h3>
                    {data.purchase_note
                      ? <p className="whitespace-pre-wrap"><Linkified text={data.purchase_note} /></p>
                      : <p className="text-ink-soft">管理员还没有填写购买方式，请联系管理员。</p>}
                  </section>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
