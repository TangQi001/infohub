import Icon from './Icon'
import { useMemo } from 'react'
import type { Report, ReportStatus } from '../lib/api'

interface Props {
  reports: Report[]
  activeDate: string | null
  loading: boolean
  error: string | null
  busyDate: string | null
  onSelect: (day: string) => void
  onGenerate: (day: string) => void
  onRefresh: () => void
}

const STATUS_LABEL: Record<ReportStatus, string> = {
  pending: '排队中',
  running: '生成中',
  ready: '',
  failed: '生成失败',
}

const STATUS_CLASS: Record<ReportStatus, string> = {
  pending: 'text-ink-soft',
  running: 'text-accent',
  ready: '',
  failed: 'text-accent',
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function localDate(offsetDays = 0): string {
  const now = new Date()
  now.setDate(now.getDate() - offsetDays)
  // Deliberately not toISOString(): that converts to UTC first, which in
  // Beijing turns "today before 08:00" into yesterday.
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

function label(day: string): string {
  const parsed = new Date(`${day}T00:00:00`)
  if (Number.isNaN(parsed.getTime())) return day
  if (day === localDate(0)) return '今天'
  if (day === localDate(1)) return '昨天'
  return `${parsed.getMonth() + 1} 月 ${parsed.getDate()} 日 · ${WEEKDAYS[parsed.getDay()]}`
}

export default function ReportList({
  reports, activeDate, loading, error, busyDate, onSelect, onGenerate, onRefresh,
}: Props) {
  const today = localDate(0)
  const yesterday = localDate(1)
  const have = useMemo(() => new Set(reports.map((r) => r.date)), [reports])

  // The two days worth a one-click button. Yesterday is the one the scheduler
  // makes on its own; today is the one you ask for when you cannot wait.
  const quick = [yesterday, today].filter((d) => !have.has(d))

  return (
    <section className="report-list flex w-[26rem] shrink-0 flex-col border-r border-line">
      <header className="flex items-center gap-2 border-b border-line px-3 py-2.5">
        <span className="flex-1 text-sm font-semibold">日报</span>
        <button
          onClick={onRefresh}
          className="rounded-md px-1.5 py-1.5 text-ink-soft hover:bg-surface-alt"
          title="刷新"
        >
          <Icon name="refresh" size={16} />
        </button>
      </header>

      <div className="flex-1 overflow-y-auto">
        {error && <p className="px-4 py-6 text-sm text-accent">{error}</p>}
        {loading && reports.length === 0 && (
          <p className="px-4 py-6 text-sm text-ink-soft">加载中…</p>
        )}

        {quick.length > 0 && (
          <div className="border-b border-line/60 px-3.5 py-3">
            <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
              还没生成
            </p>
            <div className="flex flex-wrap gap-2">
              {quick.map((day) => (
                <button
                  key={day}
                  disabled={busyDate === day}
                  onClick={() => onGenerate(day)}
                  className="rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40"
                >
                  {busyDate === day ? '排队中…' : `生成${label(day)}的日报`}
                </button>
              ))}
            </div>
          </div>
        )}

        {!loading && reports.length === 0 && (
          <p className="px-4 py-10 text-center text-sm text-ink-soft">
            还没有日报
            <br />
            <span className="text-xs">
              到点后会自动为前一天排一份；也可以用上面的按钮现在就生成
            </span>
          </p>
        )}

        {reports.map((report) => (
          <article
            key={report.date}
            onClick={() => onSelect(report.date)}
            className={`report-list-card cursor-pointer border-b border-line/60 px-3.5 py-3 transition-colors ${
              report.date === activeDate ? 'bg-accent/10' : 'hover:bg-surface-alt/70'
            }`}
          >
            <div className="mb-1 flex items-center gap-2 text-[11px] text-ink-soft">
              <span className="font-medium">{label(report.date)}</span>
              <span className="opacity-60">{report.date}</span>
              {report.status !== 'ready' && (
                <span className={`ml-auto ${STATUS_CLASS[report.status]}`}>
                  {STATUS_LABEL[report.status]}
                </span>
              )}
              {report.status === 'ready' && report.entry_count > 0 && (
                <span className="ml-auto">{report.entry_count} 条</span>
              )}
            </div>
            <h3 className="line-clamp-2 text-sm font-semibold leading-snug">
              {report.headline || (report.status === 'failed' ? '生成失败' : '等待生成…')}
            </h3>
            {report.status === 'failed' && report.error && (
              <p className="mt-1 line-clamp-2 text-xs text-ink-soft">{report.error}</p>
            )}
          </article>
        ))}
      </div>
    </section>
  )
}
