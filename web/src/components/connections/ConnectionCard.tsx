import type { Account } from '../../lib/accountsApi'

/** 账号连接页的一张平台卡片：状态、上次检查、用途，和 登录 / 导入 Cookie / 检查 / 退出。 */

export const PLATFORM_MARK: Record<string, { char: string; tint: string }> = {
  x: { char: '𝕏', tint: 'bg-zinc-900 text-white' },
  douyin: { char: '抖', tint: 'bg-zinc-800 text-white' },
  xiaohongshu: { char: '红', tint: 'bg-rose-500 text-white' },
  kuaishou: { char: '快', tint: 'bg-orange-500 text-white' },
  bilibili: { char: 'B', tint: 'bg-sky-500 text-white' },
  zhihu: { char: '知', tint: 'bg-blue-600 text-white' },
  csdn: { char: 'C', tint: 'bg-red-600 text-white' },
  weibo: { char: '微', tint: 'bg-amber-500 text-white' },
  channels: { char: '视', tint: 'bg-emerald-600 text-white' },
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, (Date.now() - t) / 1000)
  if (s < 60) return '刚刚'
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} 天前`
  return new Date(t).toLocaleDateString('zh-CN')
}

export function StatusBadge({ account, checking }: { account?: Account | null; checking?: boolean }) {
  const base = 'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium'
  if (checking) return <span className={`${base} bg-sky-500/10 text-sky-700`}><span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />检查中</span>
  const status = account?.status ?? (account?.has_session ? 'unknown' : 'never')
  if (!account || status === 'never') return <span className={`${base} bg-surface-alt text-ink-soft`}>未连接</span>
  if (status === 'connected') return <span className={`${base} bg-ok/10 text-ok`}><span className="h-1.5 w-1.5 rounded-full bg-current" />已连接</span>
  if (status === 'expired') return <span className={`${base} bg-red-500/10 text-red-600`}>已过期</span>
  return <span className={`${base} bg-amber-500/10 text-amber-700`}>待检查</span>
}

export interface CardProps {
  platform: string
  label: string
  /** 这个登录拿来做什么。 */
  usage: string
  account?: Account | null
  loginOnly?: boolean
  /** 只看不动（成员看采集号）。 */
  readOnly?: boolean
  busy?: string | null
  note?: { ok: boolean; text: string } | null
  disabled?: boolean
  confirmingLogout?: boolean
  onLogin?: () => void
  onImport?: () => void
  onCheck?: () => void
  onLogout?: () => void
}

export default function ConnectionCard(p: CardProps) {
  const mark = PLATFORM_MARK[p.platform] ?? { char: p.label.slice(0, 1), tint: 'bg-surface-alt text-ink' }
  const a = p.account
  const connected = !!a?.has_session
  const checked = a?.last_checked_at ?? a?.checked_at ?? null
  const err = a && a.status === 'expired' ? a.last_error || a.detail : ''
  const lock = p.disabled || !!p.busy
  return (
    <div className="flex min-w-0 flex-col gap-2.5 rounded-xl border border-line bg-surface p-3.5">
      <div className="flex items-start gap-3">
        <span aria-hidden="true" className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-base font-bold ${mark.tint}`}>
          {mark.char}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-sm font-semibold">{p.label}</span>
            {a && a.name && a.name !== p.label && a.key !== 'main' && <span className="truncate text-xs text-ink-soft">· {a.name}</span>}
            {p.loginOnly && <span className="rounded-full border border-line px-1.5 py-px text-[10px] text-ink-soft" title="能登录、能定时检查，暂不能自动发布">仅登录</span>}
          </div>
          <p className="mt-0.5 text-xs leading-relaxed text-ink-soft">{p.usage}</p>
        </div>
        <StatusBadge account={a} checking={p.busy === 'check'} />
      </div>

      {(checked || err) && (
        <p className="text-[11px] leading-relaxed text-ink-soft" title={a?.last_error || a?.detail || undefined}>
          {checked && <>检查于 {ago(checked)}</>}
          {err && <span className="text-red-600">{checked ? ' · ' : ''}{err.slice(0, 80)}</span>}
        </p>
      )}
      {p.note && <p className={`text-[11px] leading-relaxed ${p.note.ok ? 'text-ink-soft' : 'text-accent'}`}>{p.note.text}</p>}

      {!p.readOnly && (
        <div className="flex flex-wrap gap-1.5">
          <button className="channel-primary" disabled={lock} onClick={p.onLogin}>
            {connected ? '重新登录' : p.platform === 'x' ? '登录' : '扫码登录'}
          </button>
          <button className="channel-secondary" disabled={lock} onClick={p.onImport}>导入 Cookie</button>
          {connected && <button className="channel-secondary" disabled={lock} onClick={p.onCheck}>检查</button>}
          {connected && (
            <button
              className={`ml-auto rounded-md px-2 text-xs disabled:opacity-40 ${p.confirmingLogout ? 'bg-red-500/10 font-medium text-red-600' : 'text-ink-soft hover:bg-surface-alt hover:text-ink'}`}
              disabled={lock}
              onClick={p.onLogout}
              title="删掉服务器上存的登录态"
            >
              {p.confirmingLogout ? '确认退出？' : '退出'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
