import type { PainVerdict } from '../lib/api'

/** Colour by band, not by a gradient: the score is a ranking aid, and five
 *  distinguishable steps read faster than a continuous ramp nobody can decode. */
export function scoreClass(score: number): string {
  if (score >= 75) return 'bg-accent text-white'
  if (score >= 60) return 'bg-accent/20 text-accent'
  if (score >= 45) return 'bg-surface-alt text-ink'
  return 'bg-surface-alt text-ink-soft'
}

export function PainBadge({ score }: { score: number }) {
  return (
    <span
      className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold tabular-nums ${scoreClass(score)}`}
      title={`痛点分 ${score}`}
    >
      {score}
    </span>
  )
}

const DIMENSIONS: { key: keyof PainVerdict; label: string }[] = [
  { key: 'severity', label: '严重度' },
  { key: 'frequency', label: '频次' },
  { key: 'paying', label: '付费迹象' },
  { key: 'buildable', label: '可做性' },
]

function Bar({ value }: { value: number }) {
  return (
    <span className="flex gap-0.5" aria-label={`${value} / 5`}>
      {[1, 2, 3, 4, 5].map((step) => (
        <span
          key={step}
          className={`h-1.5 w-3 rounded-sm ${step <= value ? 'bg-accent' : 'bg-line'}`}
        />
      ))}
    </span>
  )
}

export default function PainCard({ verdict, score }: { verdict: PainVerdict; score: number | null }) {
  if (verdict.is_pain === false) {
    return (
      <div className="mt-5 rounded-lg border border-line bg-surface-alt/40 px-4 py-2.5 text-xs text-ink-soft">
        痛点扫描：判定为不是痛点
        {verdict.one_liner ? ` —— ${verdict.one_liner}` : ''}
      </div>
    )
  }

  return (
    <div className="mt-5 rounded-lg border border-line bg-surface-alt/60 p-4">
      <div className="mb-2 flex items-center gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-soft">痛点判定</p>
        {score != null && (
          <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${scoreClass(score)}`}>
            {score}
          </span>
        )}
      </div>

      {verdict.one_liner && <p className="text-sm font-medium leading-relaxed">{verdict.one_liner}</p>}
      {verdict.who && <p className="mt-1 text-xs text-ink-soft">谁在痛：{verdict.who}</p>}

      <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5">
        {DIMENSIONS.map(({ key, label }) => {
          const value = Number(verdict[key] ?? 0)
          if (!value) return null
          return (
            <div key={key} className="flex items-center gap-2 text-xs">
              <span className="w-14 shrink-0 text-ink-soft">{label}</span>
              <Bar value={value} />
            </div>
          )
        })}
      </div>

      {verdict.paying_evidence && verdict.paying_evidence !== '无' && (
        <p className="mt-3 text-xs leading-relaxed">
          <span className="text-ink-soft">付费依据：</span>
          {verdict.paying_evidence}
        </p>
      )}
      {verdict.buildable_why && (
        <p className="mt-1.5 text-xs leading-relaxed">
          <span className="text-ink-soft">可做性：</span>
          {verdict.buildable_why}
        </p>
      )}
      {verdict.existing && verdict.existing.length > 0 && (
        <p className="mt-1.5 text-xs leading-relaxed">
          <span className="text-ink-soft">现有解法：</span>
          {verdict.existing.join('、')}
        </p>
      )}
      {verdict.opportunity && verdict.opportunity !== '无' && (
        <p className="mt-3 rounded-md bg-surface px-3 py-2 text-xs leading-relaxed">
          <span className="text-ink-soft">切入点：</span>
          {verdict.opportunity}
        </p>
      )}
    </div>
  )
}
