import { useCallback, useEffect, useState } from 'react'
import { billingApi, type BillingEventRow, type RedeemCodeRow } from '../lib/authApi'

/**
 * 管理员：兑换码（2026-12-05）。批量生成（明文只显示这一次，复制走）、按批次看用了多少、作废没用过的、看会员流水。
 * 给某个人直接加 / 减天数在「用户管理」表里的「会员 → 调整」。
 */

const input = 'rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs'
const btn = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'

function fmt(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

const KIND: Record<string, string> = { redeem: '兑换', grant: '赠送', revoke: '扣减', payment: '支付' }

export default function BillingAdmin() {
  const [form, setForm] = useState({ count: '10', days: '30', batch: '', note: '' })
  const [made, setMade] = useState<{ batch: string; days: number; codes: string[] } | null>(null)
  const [codes, setCodes] = useState<RedeemCodeRow[]>([])
  const [batches, setBatches] = useState<{ batch: string; total: number; used: number }[]>([])
  const [filter, setFilter] = useState<{ batch?: string; used?: boolean }>({})
  const [events, setEvents] = useState<BillingEventRow[]>([])
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)

  const load = useCallback(async () => {
    try {
      const [c, e] = await Promise.all([billingApi.codes(filter), billingApi.events()])
      setCodes(c.codes)
      setBatches(c.batches)
      setEvents(e.events)
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }, [filter])
  useEffect(() => void load(), [load])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    const count = Number(form.count)
    const days = Number(form.days)
    if (!Number.isInteger(count) || count < 1 || count > 500 || !Number.isInteger(days) || days < 1) {
      setMsg({ ok: false, text: '数量 1–500，天数至少 1' })
      return
    }
    setBusy(true)
    setMsg(null)
    try {
      const r = await billingApi.createCodes({ count, days, batch: form.batch.trim(), note: form.note.trim() })
      setMade(r)
      setCopied(false)
      setForm({ ...form, batch: '', note: '' })
      void load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(false)
    }
  }

  const copyAll = async () => {
    if (!made) return
    try {
      await navigator.clipboard.writeText(made.codes.join('\n'))
      setCopied(true)
    } catch {
      setMsg({ ok: false, text: '浏览器不让复制，请手动选中下面的文字复制' })
    }
  }

  const voidCode = async (row: RedeemCodeRow) => {
    if (!window.confirm(`作废兑换码 …${row.hint}？作废后就不能再用了。`)) return
    try {
      await billingApi.voidCode(row.id)
      void load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }

  return (
    <div className="space-y-4 text-xs">
      <form onSubmit={create} className="space-y-2 rounded-lg border border-line p-3">
        <h3 className="font-semibold text-ink-soft">生成创作者兑换码</h3>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <label className="space-y-1"><span className="text-ink-soft">数量</span>
            <input value={form.count} onChange={(e) => setForm({ ...form, count: e.target.value.replace(/\D/g, '') })} className={input + ' w-full'} /></label>
          <label className="space-y-1"><span className="text-ink-soft">每个码几天</span>
            <input value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value.replace(/\D/g, '') })} className={input + ' w-full'} /></label>
          <label className="space-y-1"><span className="text-ink-soft">批次名（可选）</span>
            <input value={form.batch} onChange={(e) => setForm({ ...form, batch: e.target.value })} placeholder="例如 淘宝-12月" className={input + ' w-full'} /></label>
          <label className="space-y-1"><span className="text-ink-soft">备注（可选）</span>
            <input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} className={input + ' w-full'} /></label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {[['30', '月卡'], ['90', '季卡'], ['365', '年卡']].map(([d, label]) => (
            <button key={d} type="button" className={btn} onClick={() => setForm({ ...form, days: d })}>{label} {d} 天</button>
          ))}
          <button type="submit" disabled={busy} className={btnPrimary + ' ml-auto'}>{busy ? '生成中…' : '生成'}</button>
        </div>
      </form>

      {made && (
        <div className="space-y-2 rounded-lg border border-accent p-3">
          <div className="flex items-center gap-2">
            <b>批次 {made.batch}：{made.codes.length} 个 × {made.days} 天</b>
            <button className={btn + ' ml-auto'} onClick={() => void copyAll()}>{copied ? '已复制' : '全部复制'}</button>
          </div>
          <p className="text-accent">明文只显示这一次，关掉就看不到了（库里只存哈希）。先复制保存好。</p>
          <textarea readOnly value={made.codes.join('\n')} rows={Math.min(made.codes.length, 10)}
            className="w-full rounded-md border border-line bg-surface-alt p-2 font-mono text-xs" onFocus={(e) => e.currentTarget.select()} />
        </div>
      )}

      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-ink-soft">兑换码</h3>
          <select value={filter.batch ?? ''} onChange={(e) => setFilter({ ...filter, batch: e.target.value || undefined })} className={input}>
            <option value="">全部批次</option>
            {batches.map((b) => <option key={b.batch} value={b.batch}>{b.batch || '（无批次）'} · {b.used}/{b.total} 已用</option>)}
          </select>
          <select
            value={filter.used === undefined ? '' : String(filter.used)}
            onChange={(e) => setFilter({ ...filter, used: e.target.value === '' ? undefined : e.target.value === 'true' })}
            className={input}
          >
            <option value="">全部</option>
            <option value="false">未使用</option>
            <option value="true">已使用</option>
          </select>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[560px] border-collapse">
            <thead>
              <tr className="border-b border-line text-left text-ink-soft">
                <th className="py-1.5 pr-2">末四位</th><th className="pr-2">天数</th><th className="pr-2">批次</th>
                <th className="pr-2">使用者</th><th className="pr-2">使用时间</th><th className="pr-2">生成时间</th><th />
              </tr>
            </thead>
            <tbody>
              {codes.map((c) => (
                <tr key={c.id} className="border-b border-line/60">
                  <td className="py-1.5 pr-2 font-mono">…{c.hint}</td>
                  <td className="pr-2">{c.days}</td>
                  <td className="pr-2">{c.batch}{c.note && <span className="text-ink-soft"> · {c.note}</span>}</td>
                  <td className="pr-2">{c.used_by_name ?? (c.used_by ? `#${c.used_by}` : <span className="text-ink-soft">未使用</span>)}</td>
                  <td className="pr-2 text-ink-soft">{fmt(c.used_at)}</td>
                  <td className="pr-2 text-ink-soft">{fmt(c.created_at)}</td>
                  <td className="text-right">{!c.used_by && <button className={btn} onClick={() => void voidCode(c)}>作废</button>}</td>
                </tr>
              ))}
              {codes.length === 0 && <tr><td colSpan={7} className="py-3 text-center text-ink-soft">还没有兑换码</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      <div className="space-y-2">
        <h3 className="font-semibold text-ink-soft">会员流水</h3>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] border-collapse">
            <thead>
              <tr className="border-b border-line text-left text-ink-soft">
                <th className="py-1.5 pr-2">时间</th><th className="pr-2">用户</th><th className="pr-2">类型</th>
                <th className="pr-2">天数</th><th className="pr-2">之后到期</th><th className="pr-2">备注</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id} className="border-b border-line/60">
                  <td className="py-1.5 pr-2 text-ink-soft">{fmt(e.created_at)}</td>
                  <td className="pr-2">{e.username ?? `#${e.user_id}`}</td>
                  <td className="pr-2">{KIND[e.kind] ?? e.kind}</td>
                  <td className="pr-2">{e.days > 0 ? `+${e.days}` : e.days}</td>
                  <td className="pr-2 text-ink-soft">{fmt(e.expires_after)}</td>
                  <td className="pr-2 text-ink-soft">{e.note}</td>
                </tr>
              ))}
              {events.length === 0 && <tr><td colSpan={6} className="py-3 text-center text-ink-soft">还没有记录</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
