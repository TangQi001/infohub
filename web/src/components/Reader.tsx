import { useCallback, useEffect, useState } from 'react'
import { api, KIND_LABEL, type ClientConfig, type Entry } from '../lib/api'
import PainCard from './PainCard'
import type { Prefs } from '../lib/prefs'

interface Props {
  entry: Entry | null
  config: ClientConfig | null
  prefs: Prefs
  onToggleRead: (e: Entry) => void
  onToggleStar: (e: Entry) => void
  onMakeVideo: (e: Entry) => Promise<void>
  onEnriched: (id: number, changes: Partial<Entry>) => void
  onShowHelp: () => void
}

export default function Reader({
  entry, config, prefs, onToggleRead, onToggleStar, onMakeVideo, onEnriched, onShowHelp,
}: Props) {
  const [busy, setBusy] = useState<'summary' | 'translation' | 'video' | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Clear transient state when moving to another article.
  useEffect(() => {
    setError(null)
    setBusy(null)
  }, [entry?.id])

  const enrich = useCallback(
    async (what: 'summary' | 'translation', id: number, title: string) => {
      setBusy(what)
      setError(null)
      try {
        if (what === 'summary') {
          const { summary } = await api.summarize(id)
          onEnriched(id, { summary })
        } else {
          const { translation } = await api.translate(id)
          onEnriched(id, { translation })
        }
      } catch (err) {
        setError(`${title}: ${err instanceof Error ? err.message : String(err)}`)
      } finally {
        setBusy(null)
      }
    },
    [onEnriched],
  )

  // Auto-enrich on open, when the reader asked for it in Settings.
  const entryId = entry?.id
  const hasTranslation = Boolean(entry?.translation)
  const hasSummary = Boolean(entry?.summary)
  useEffect(() => {
    if (entryId == null) return
    if (prefs.autoTranslate && !hasTranslation && config?.translate_enabled) {
      void enrich('translation', entryId, '翻译失败')
    } else if (prefs.autoSummarise && !hasSummary && config?.ai_enabled) {
      void enrich('summary', entryId, '生成摘要失败')
    }
    // Deliberately keyed on the entry: re-running for the same one would loop.
  }, [entryId, prefs.autoTranslate, prefs.autoSummarise, config, hasTranslation, hasSummary, enrich])

  if (!entry) {
    return (
      <section className="flex flex-1 items-center justify-center text-sm text-ink-soft">
        <div className="text-center">
          <p>选择一篇文章</p>
          <button onClick={onShowHelp} className="mt-2 text-xs underline decoration-dotted hover:text-ink">
            按 <kbd className="rounded border border-line px-1">?</kbd> 查看快捷键
          </button>
        </div>
      </section>
    )
  }

  const run = (what: 'summary' | 'translation') =>
    enrich(what, entry.id, what === 'summary' ? '生成摘要失败' : '翻译失败')

  return (
    <section className="flex flex-1 flex-col overflow-hidden">
      <header className="flex items-center gap-2 border-b border-line px-5 py-2.5 text-xs text-ink-soft">
        <span className="truncate">
          {entry.feed_title} · {KIND_LABEL[entry.feed_kind]}
          {entry.author ? ` · ${entry.author}` : ''}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-1">
          {config?.ai_enabled && (
            <button
              onClick={() => run('summary')}
              disabled={busy !== null}
              className="rounded-md px-2 py-1 hover:bg-surface-alt disabled:opacity-40"
            >
              {busy === 'summary' ? '…' : 'AI 摘要'}
            </button>
          )}
          {config?.translate_enabled && (
            <button
              onClick={() => run('translation')}
              disabled={busy !== null}
              className="rounded-md px-2 py-1 hover:bg-surface-alt disabled:opacity-40"
              title={`翻译成 ${config.translate_target_lang}`}
            >
              {busy === 'translation' ? '…' : '翻译'}
            </button>
          )}
          <button
            onClick={() => {
              setBusy('video')
              void onMakeVideo(entry).finally(() => setBusy(null))
            }}
            disabled={busy !== null}
            className="rounded-md px-2 py-1 hover:bg-surface-alt disabled:opacity-40"
            title="把这条排进 CreateHub 视频队列（快捷键 v）"
          >
            {busy === 'video' ? '排队中…' : '🎬 做成视频'}
          </button>
          <button onClick={() => onToggleStar(entry)} className="rounded-md px-2 py-1 hover:bg-surface-alt">
            {entry.is_starred ? '★' : '☆'}
          </button>
          <button onClick={() => onToggleRead(entry)} className="rounded-md px-2 py-1 hover:bg-surface-alt">
            {entry.is_read ? '标为未读' : '标为已读'}
          </button>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto">
        <article className="mx-auto max-w-2xl px-6 py-8">
          <h1 className="text-2xl font-semibold leading-tight tracking-tight">
            {entry.title_translated || entry.title}
          </h1>
          {entry.title_translated && (
            <p className="mt-1.5 text-base leading-snug text-ink-soft">{entry.title}</p>
          )}
          <p className="mt-2 text-xs text-ink-soft">
            {new Date(entry.published_at).toLocaleString('zh-CN')}
            {entry.url && (
              <>
                {' · '}
                <a href={entry.url} target="_blank" rel="noopener noreferrer" className="text-accent underline">
                  打开原文
                </a>
              </>
            )}
          </p>

          {error && (
            <p className="mt-4 rounded-md border border-accent/40 bg-accent/10 px-3 py-2 text-sm text-accent">
              {error}
            </p>
          )}

          {entry.pain && <PainCard verdict={entry.pain} score={entry.pain_score} />}

          {entry.summary && (
            <div className="mt-5 rounded-lg border border-line bg-surface-alt/60 p-4">
              <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">AI 摘要</p>
              <div className="whitespace-pre-wrap text-sm leading-relaxed">{entry.summary}</div>
            </div>
          )}

          {entry.translation && (
            <div className="mt-5 rounded-lg border border-line bg-surface-alt/60 p-4">
              <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
                中文译文
              </p>
              <div className="article-body whitespace-pre-wrap">{entry.translation}</div>
            </div>
          )}

          {entry.translation && entry.content_html && (
            <p className="mt-6 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">
              原文
            </p>
          )}
          {entry.content_html ? (
            <div
              className="article-body mt-2"
              // Feed content is HTML by definition. This is a single-user, self
              // hosted reader, so it renders as-is rather than being sanitised
              // into uselessness -- only subscribe to sources you trust.
              dangerouslySetInnerHTML={{ __html: entry.content_html }}
            />
          ) : (
            <p className="mt-6 text-sm text-ink-soft">
              订阅源里没有正文内容。{' '}
              {entry.url && (
                <a href={entry.url} target="_blank" rel="noopener noreferrer" className="text-accent underline">
                  到原网页阅读
                </a>
              )}
            </p>
          )}
        </article>
      </div>
    </section>
  )
}
