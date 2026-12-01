import { api, type Report } from '../lib/api'

interface Props {
  report: Report | null
  loading: boolean
  busy: boolean
  onRegenerate: (day: string) => void
  onOpenEntry: (entryId: number) => void
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function dateline(day: string): string {
  const parsed = new Date(`${day}T00:00:00`)
  if (Number.isNaN(parsed.getTime())) return day
  return `${parsed.getFullYear()} 年 ${parsed.getMonth() + 1} 月 ${parsed.getDate()} 日 · ${
    WEEKDAYS[parsed.getDay()]
  }`
}

export default function ReportView({ report, loading, busy, onRegenerate, onOpenEntry }: Props) {
  if (loading) {
    return <Shell><p className="text-sm text-ink-soft">加载中…</p></Shell>
  }

  if (!report) {
    return (
      <Shell>
        <div className="text-center text-sm text-ink-soft">
          <p>选择一份日报</p>
          <p className="mt-2 text-xs">
            每天汇总值得关注的内容，按主题整理，留给你清晰的阅读脉络。
          </p>
        </div>
      </Shell>
    )
  }

  const payload = report.payload

  if (report.status !== 'ready' || !payload) {
    return (
      <section className="report-view flex min-w-0 flex-1 flex-col overflow-hidden">
        <ReportHeader report={report} busy={busy} onRegenerate={onRegenerate} />
        <div className="flex flex-1 items-center justify-center px-6">
          <div className="max-w-md text-center text-sm text-ink-soft">
            {report.status === 'failed' ? (
              <>
                <p className="mb-2 text-accent">这一天的日报生成失败了</p>
                <p className="whitespace-pre-wrap break-words text-left text-xs leading-relaxed">
                  {report.error || '没有更多信息'}
                </p>
                <p className="mt-4 text-xs">
                  你可以点击右上角「重新生成」再试一次。
                </p>
              </>
            ) : (
              <>
                <p>{report.status === 'running' ? '正在生成…' : '已排队，等待生成'}</p>
                <p className="mt-2 text-xs">
                  正在为你汇总与整理内容，完成后会自动显示。
                </p>
              </>
            )}
          </div>
        </div>
      </section>
    )
  }

  return (
    <section className="report-view flex min-w-0 flex-1 flex-col overflow-hidden">
      <ReportHeader report={report} busy={busy} onRegenerate={onRegenerate} />

      <div className="flex-1 overflow-y-auto">
        <article className="reader-paper mx-auto max-w-3xl px-6 py-8">
          <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-accent">
            InfoHub 日报
          </p>
          <h1 className="mt-2 text-2xl font-semibold leading-tight tracking-tight">
            {payload.headline || '每日信息汇总'}
          </h1>
          <p className="mt-1.5 text-xs text-ink-soft">
            {dateline(payload.date)}
            {report.entry_count > 0 && ` · 读了 ${report.entry_count} 条`}
            {report.model && ` · ${report.model}`}
          </p>

          {payload.overview && (
            <div className="mt-6 rounded-lg border-l-2 border-accent bg-surface-alt/60 px-4 py-3.5">
              <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
                今日概览
              </p>
              <p className="text-[15px] leading-relaxed">{payload.overview}</p>
            </div>
          )}

          {payload.outline.length > 0 && (
            <nav className="mt-6">
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
                大纲
              </p>
              <ol className="space-y-1.5">
                {payload.outline.map((row, index) => (
                  <li key={`${row.title}-${index}`} className="flex gap-2 text-sm leading-relaxed">
                    <span className="w-5 shrink-0 text-right tabular-nums text-ink-soft">
                      {index + 1}.
                    </span>
                    <span>
                      <a
                        href={`#section-${index}`}
                        className="font-medium underline decoration-dotted underline-offset-2 hover:text-accent"
                      >
                        {row.title}
                      </a>
                      {row.hint && <span className="text-ink-soft"> —— {row.hint}</span>}
                    </span>
                  </li>
                ))}
              </ol>
            </nav>
          )}

          {payload.sections.map((section, index) => (
            <section key={`${section.category}-${index}`} id={`section-${index}`} className="mt-9 scroll-mt-4">
              <h2 className="border-b border-line pb-1.5 text-lg font-semibold tracking-tight">
                {section.category}
              </h2>
              {section.summary && (
                <p className="mt-2.5 text-sm leading-relaxed text-ink-soft">{section.summary}</p>
              )}
              <div className="mt-3 space-y-3.5">
                {section.items.map((item, itemIndex) => (
                  <div key={`${item.title}-${itemIndex}`} className="text-sm leading-relaxed">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      {item.entry_id != null ? (
                        <button
                          onClick={() => onOpenEntry(item.entry_id as number)}
                          className="text-left font-semibold hover:text-accent"
                          title="在阅读器里打开这一条"
                        >
                          {item.title}
                        </button>
                      ) : (
                        <span className="font-semibold">{item.title}</span>
                      )}
                      {item.source && <span className="text-xs text-ink-soft">{item.source}</span>}
                      {item.url && (
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-xs text-accent underline"
                        >
                          原文
                        </a>
                      )}
                    </div>
                    {item.note && <p className="mt-0.5 text-ink-soft">{item.note}</p>}
                  </div>
                ))}
              </div>
            </section>
          ))}

          {payload.watchlist.length > 0 && (
            <section className="mt-9">
              <h2 className="border-b border-line pb-1.5 text-lg font-semibold tracking-tight">
                值得继续跟
              </h2>
              <ul className="mt-3 space-y-1.5 text-sm leading-relaxed">
                {payload.watchlist.map((row, index) => (
                  <li key={index} className="flex gap-2">
                    <span className="text-ink-soft">·</span>
                    <span>{row}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <p className="mt-10 text-xs text-ink-soft">
            {report.generated_at &&
              `生成于 ${new Date(report.generated_at).toLocaleString('zh-CN')}`}
          </p>
        </article>
      </div>
    </section>
  )
}

function ReportHeader({
  report, busy, onRegenerate,
}: {
  report: Report
  busy: boolean
  onRegenerate: (day: string) => void
}) {
  return (
    <header className="flex items-center gap-2 border-b border-line px-5 py-2.5 text-xs text-ink-soft">
      <span className="truncate">{report.date}</span>
      <div className="ml-auto flex shrink-0 items-center gap-1">
        <button
          onClick={() => onRegenerate(report.date)}
          disabled={busy || report.status === 'running'}
          className="rounded-md px-2 py-1 hover:bg-surface-alt disabled:opacity-40"
          title="重新排队生成这一天的日报"
        >
          {busy ? '…' : '重新生成'}
        </button>
        {/* A real link, not a fetch: the browser's own download handling gets
            the filename from Content-Disposition and streams straight to disk. */}
        <a
          href={api.reportPdfUrl(report.date)}
          download
          aria-disabled={report.status !== 'ready'}
          className={`rounded-md px-2 py-1 ${
            report.status === 'ready'
              ? 'hover:bg-surface-alt'
              : 'pointer-events-none opacity-40'
          }`}
          title="下载 PDF"
        >
          ⬇ PDF
        </a>
      </div>
    </header>
  )
}

function Shell({ children }: { children: React.ReactNode }) {
  return <section className="flex flex-1 items-center justify-center px-6">{children}</section>
}
