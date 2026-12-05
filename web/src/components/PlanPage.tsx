import { useEffect, useState } from 'react'
import Icon from './Icon'
import { billingApi, type BillingMe, type Me } from '../lib/authApi'
import { t } from '../lib/i18n'

/**
 * 会员页（2026-12-05）：当前套餐、到期时间、今天的用量、创作者权益、输兑换码。
 * 任何接口回 402（「需要创作者会员」）都会弹出它（authApi.watchUnauthorized → AuthGate）。
 * 现在只卖兑换码：购买方式写在设置「注册与会员 → 购买说明」里，这里原样显示。
 */

export function planLabel(me: Me): string {
  if (me.role === 'admin') return t('plan.label.admin')
  return me.creator ? t('plan.label.creator') : t('plan.label.free')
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
      setMsg({ ok: true, text: t('plan.redeem.success', { date: day(next.expires_at) }) })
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
        aria-label={t('plan.title')}
      >
        <header className="flex items-center gap-2 border-b border-line px-5 py-3">
          <Icon name="crown" size={18} />
          <h2 className="text-sm font-semibold">{t('plan.title')}</h2>
          <button onClick={onClose} className="ml-auto text-ink-soft hover:text-ink" aria-label={t('common.close')}><Icon name="close" size={16} /></button>
        </header>

        <div className="space-y-5 px-5 py-4 text-sm">
          {reason && !creator && (
            <p className="flex items-center gap-2 rounded-lg bg-accent/10 px-3 py-2 text-xs text-accent">
              <Icon name="lock" size={14} /> {reason}
            </p>
          )}
          {error && <p className="text-xs text-accent">{error}</p>}
          {!data && !error && <p className="text-xs text-ink-soft">{t('common.loading')}</p>}

          {data && (
            <>
              <section className="plan-cards grid gap-3 sm:grid-cols-2">
                <div className={`rounded-xl border p-4 ${!creator && !admin ? 'border-accent' : 'border-line'}`}>
                  <p className="text-xs text-ink-soft">{t('plan.free.tag')}</p>
                  <p className="mt-1 text-lg font-semibold">{t('plan.free.name')}</p>
                  <ul className="mt-2 space-y-1 text-xs text-ink-soft">
                    <li>· {t('plan.free.perkOwn')}</li>
                    <li>· {t('plan.free.perkFeeds', { n: data.free_limits.max_feeds })}</li>
                    <li>· {t('plan.free.perkAi', { n: data.free_limits.ai_daily })}</li>
                    <li>· {t('plan.free.perkSources')}</li>
                  </ul>
                  {!creator && !admin && <p className="mt-3 text-xs font-medium text-accent">{t('plan.current')}</p>}
                </div>
                <div className={`rounded-xl border p-4 ${creator && !admin ? 'border-accent' : 'border-line'}`}>
                  <p className="text-xs text-ink-soft">{t('plan.creator.tag')}</p>
                  <p className="mt-1 text-lg font-semibold">{t('plan.creator.name')}</p>
                  <ul className="mt-2 space-y-1 text-xs text-ink-soft">
                    {data.perks.map((p) => <li key={p}>· {p}</li>)}
                    <li>· {t('plan.creator.limits', { feeds: data.creator_limits.max_feeds, ai: data.creator_limits.ai_daily })}</li>
                  </ul>
                  {creator && !admin && <p className="mt-3 text-xs font-medium text-accent">{t('plan.currentUntil', { date: day(data.expires_at) })}</p>}
                </div>
              </section>

              {admin ? (
                <p className="text-xs text-ink-soft">{t('plan.adminNote')}</p>
              ) : (
                <>
                  <section className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
                    <div className="rounded-lg border border-line p-3">
                      <p className="text-ink-soft">{t('plan.usage.feeds')}</p>
                      <p className="mt-1 text-base font-semibold">{data.feeds} / {data.limits.max_feeds ?? '∞'}</p>
                    </div>
                    <div className="rounded-lg border border-line p-3">
                      <p className="text-ink-soft">{t('plan.usage.ai')}</p>
                      <p className="mt-1 text-base font-semibold">{aiUsed} / {data.limits.ai_daily ?? '∞'}</p>
                    </div>
                    <div className="col-span-2 rounded-lg border border-line p-3 sm:col-span-1">
                      <p className="text-ink-soft">{t('plan.usage.expires')}</p>
                      <p className="mt-1 text-base font-semibold">{creator ? day(data.expires_at) : t('plan.usage.notActive')}</p>
                    </div>
                  </section>

                  <form onSubmit={redeem} className="space-y-2 rounded-xl border border-line p-4">
                    <h3 className="flex items-center gap-1.5 text-xs font-semibold"><Icon name="ticket" size={14} /> {t('plan.redeem.title', { action: creator ? t('plan.redeem.renew') : t('plan.redeem.activate') })}</h3>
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
                        {busy ? t('plan.redeem.submitting') : t('plan.redeem.submit')}
                      </button>
                    </div>
                    {msg && <p className={`text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
                    <p className="text-xs text-ink-soft">{t('plan.redeem.note')}</p>
                  </form>

                  <section className="rounded-xl bg-surface-alt p-4 text-xs leading-relaxed">
                    <h3 className="mb-1 font-semibold">{t('plan.purchase.title')}</h3>
                    {data.purchase_note
                      ? <p className="whitespace-pre-wrap"><Linkified text={data.purchase_note} /></p>
                      : <p className="text-ink-soft">{t('plan.purchase.empty')}</p>}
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
