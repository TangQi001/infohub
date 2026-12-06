import type { FolderDigest } from '../lib/api'
import Icon from './Icon'

interface Props {
  digest: FolderDigest
  busy?: boolean
  onBack: () => void
  onRegenerate: (folderId: number, digestDate: string) => void
  onOpenEntry: (entryId: number) => void
  onAskAI?: (prompt?: string) => void
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function formatDate(day: string): string {
  const parsed = new Date(`${day}T00:00:00`)
  if (Number.isNaN(parsed.getTime())) return day
  return `${parsed.getFullYear()} 年 ${parsed.getMonth() + 1} 月 ${parsed.getDate()} 日 · ${WEEKDAYS[parsed.getDay()]}`
}

export default function FolderDigestView({ digest, busy, onBack, onRegenerate, onOpenEntry, onAskAI }: Props) {
  const payload = digest.payload
  const generating = busy || digest.status === 'pending' || digest.status === 'running'
  const button = 'reader-tool inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 hover:bg-surface-alt disabled:opacity-40'

  return (
    <section className="article-reader flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" aria-label="分组 AI 每日日报">
      <header className="reader-toolbar flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-xs text-ink-soft">
        <button onClick={onBack} className={`${button} reader-back`} aria-label="返回列表">
          <Icon name="back" size={15} /> 列表
        </button>
        <span className="inline-flex items-center gap-1.5 font-medium text-accent">
          <Icon name="sparkles" size={14} />
          {digest.folder_name} · AI 每日日报
        </span>
        <span className="min-w-0 flex-1 truncate">{digest.digest_date}</span>
        <div className="reader-actions flex flex-wrap items-center gap-1">
          <button
            onClick={() => onRegenerate(digest.folder_id, digest.digest_date)}
            disabled={generating}
            className={button}
          >
            <Icon name="refresh" size={14} className={generating ? 'animate-spin' : ''} />
            {generating ? '生成中…' : '重新生成'}
          </button>
          {onAskAI && (
            <button onClick={() => onAskAI()} className={`${button} text-accent`}>
              <Icon name="sparkles" size={14} /> 问 AI
            </button>
          )}
        </div>
      </header>

      <div className="reader-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <article className="reader-paper mx-auto max-w-3xl px-5 py-8 sm:px-8">
          <p className="inline-flex items-center gap-1.5 rounded-full bg-accent/10 px-2.5 py-1 text-[11px] font-semibold tracking-wide text-accent">
            <Icon name="sparkles" size={12} />
            {digest.folder_name} · 每日 AI 总结
          </p>

          {generating && !payload ? (
            <div className="mt-8 rounded-xl border border-line bg-surface-alt/60 p-8 text-center">
              <Icon name="spinner" size={24} className="mx-auto animate-spin text-accent" />
              <p className="mt-3 text-sm font-medium">正在为你总结「{digest.folder_name}」的今日内容…</p>
              <p className="mt-1 text-xs text-ink-soft">AI 正在通读本分组最新文章并提炼要点，完成后会自动显示。</p>
            </div>
          ) : digest.status === 'failed' && !payload ? (
            <div className="mt-8 rounded-xl border border-accent/30 bg-accent/5 p-6">
              <p className="text-sm font-medium text-accent">这篇分组日报生成失败了</p>
              <p className="mt-2 whitespace-pre-wrap break-words text-xs leading-relaxed text-ink-soft">
                {digest.error || '未知错误'}
              </p>
              <button
                onClick={() => onRegenerate(digest.folder_id, digest.digest_date)}
                className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90"
              >
                <Icon name="refresh" size={13} /> 重试生成
              </button>
            </div>
          ) : (
            <>
              <h1 className="reader-title mt-3 break-words text-2xl font-semibold leading-snug tracking-tight">
                {payload?.headline || digest.headline || `「${digest.folder_name}」每日日报`}
              </h1>
              <p className="reader-metadata mt-2 flex flex-wrap gap-x-2 gap-y-1 text-xs text-ink-soft">
                <span>{formatDate(digest.digest_date)}</span>
                {payload?.window && payload.window !== digest.digest_date && <span>· 统计范围：{payload.window}</span>}
                {digest.entry_count > 0 && <span>· 共分析 {digest.entry_count} 篇文章</span>}
                {digest.model && <span>· {digest.model}</span>}
              </p>

              {generating && (
                <p role="status" className="mt-4 flex items-center gap-2 rounded-lg bg-accent/8 px-3 py-2 text-xs text-accent">
                  <Icon name="spinner" size={13} className="animate-spin" />
                  正在后台重新生成，完成后自动刷新…
                </p>
              )}

              {(payload?.overview || digest.summary) && (
                <section className="mt-6 rounded-xl border-l-3 border-accent bg-accent/[0.06] px-4 py-4">
                  <h2 className="mb-1.5 text-xs font-semibold tracking-wider text-accent">今日概览</h2>
                  <p className="whitespace-pre-line text-[15px] leading-relaxed">
                    {payload?.overview || digest.summary}
                  </p>
                </section>
              )}

              {payload && payload.highlights.length > 0 && (
                <section className="mt-8">
                  <h2 className="mb-3 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-ink-soft">
                    <Icon name="file" size={13} /> 精选要点（{payload.highlights.length}）
                  </h2>
                  <div className="space-y-3">
                    {payload.highlights.map((item, idx) => (
                      <div
                        key={`${item.entry_id ?? idx}-${idx}`}
                        className="rounded-xl border border-line bg-surface p-4 transition-colors hover:border-accent/40"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 flex-1">
                            {item.entry_id ? (
                              <button
                                onClick={() => onOpenEntry(item.entry_id!)}
                                className="text-left text-[15px] font-semibold leading-snug text-ink hover:text-accent hover:underline"
                              >
                                {item.title}
                              </button>
                            ) : (
                              <p className="text-[15px] font-semibold leading-snug text-ink">{item.title}</p>
                            )}
                            {item.source && (
                              <p className="mt-0.5 text-[11px] text-ink-soft">{item.source}</p>
                            )}
                          </div>
                          <div className="flex shrink-0 items-center gap-1.5">
                            {item.entry_id && (
                              <button
                                onClick={() => onOpenEntry(item.entry_id!)}
                                className="rounded-md bg-surface-alt px-2 py-1 text-[11px] text-ink-soft hover:bg-accent/10 hover:text-accent"
                              >
                                阅读原文
                              </button>
                            )}
                            {item.url && /^https?:\/\//i.test(item.url) && (
                              <a
                                href={item.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="rounded-md p-1 text-ink-soft hover:bg-surface-alt hover:text-accent"
                                title="外部链接"
                              >
                                <Icon name="external" size={13} />
                              </a>
                            )}
                          </div>
                        </div>
                        {item.summary && (
                          <p className="mt-2 text-sm leading-relaxed text-ink-soft">{item.summary}</p>
                        )}
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {payload && payload.trends.length > 0 && (
                <section className="mt-8">
                  <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-ink-soft">趋势与信号</h2>
                  <ul className="space-y-2 rounded-xl border border-line bg-surface-alt/50 p-4 text-sm leading-relaxed">
                    {payload.trends.map((item, i) => (
                      <li key={i} className="flex items-start gap-2">
                        <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {payload && payload.takeaways.length > 0 && (
                <section className="mt-7">
                  <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-ink-soft">启发与关注点</h2>
                  <ul className="space-y-2 rounded-xl border border-line bg-surface-alt/50 p-4 text-sm leading-relaxed">
                    {payload.takeaways.map((item, i) => (
                      <li key={i} className="flex items-start gap-2">
                        <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-ink-soft" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </>
          )}
        </article>
      </div>
    </section>
  )
}
