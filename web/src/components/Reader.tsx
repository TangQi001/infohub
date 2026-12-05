import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import DOMPurify from 'dompurify'
import { api, designCoverUrl, isDailyReport, KIND_LABEL, type ClientConfig, type Entry } from '../lib/api'
import PainCard from './PainCard'
import AIPage from './AIPage'
import { ToolTopicBoard } from '../lib/extensions'
import Icon from './Icon'
import { useAuth } from './Auth'
import { isCreator } from '../lib/authApi'
import type { Prefs } from '../lib/prefs'

interface Props {
  entry: Entry | null
  config: ClientConfig | null
  prefs: Prefs
  onBack: () => void
  onToggleRead: (e: Entry) => void
  onToggleStar: (e: Entry) => void
  onMakeVideo: (e: Entry) => Promise<void>
  onEnriched: (id: number, changes: Partial<Entry>) => void
  onShowHelp: () => void
}

type ReadingMode = 'translation' | 'original' | 'both' | 'ai'
type Enrichment = 'summary' | 'translation'

function safeBody(html: string, source: string | null, design: boolean): string {
  const body = document.createElement('template')
  body.innerHTML = DOMPurify.sanitize(html, {
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'iframe', 'object', 'embed'],
    FORBID_ATTR: ['style', 'class', 'id'],
  })
  for (const element of body.content.querySelectorAll('a[href], img[src]')) {
    const attr = element.tagName === 'A' ? 'href' : 'src'
    try {
      let src = element.getAttribute(attr)!
      let base = source || window.location.href
      if (design && attr === 'src') {
        const cover = designCoverUrl(src)
        if (!cover) { element.remove(); continue }
        src = cover
        base = window.location.href
        element.removeAttribute('srcset')
      }
      const url = new URL(src, base)
      if (!['http:', 'https:', 'mailto:'].includes(url.protocol)) { element.removeAttribute(attr); continue }
      element.setAttribute(attr, url.href)
      if (attr === 'href') {
        if (url.origin !== window.location.origin) {
          element.setAttribute('target', '_blank')
          element.setAttribute('rel', 'noopener noreferrer')
        } else {
          element.removeAttribute('target')
          element.removeAttribute('rel')
        }
      } else {
        element.setAttribute('loading', 'lazy')
        element.setAttribute('referrerpolicy', 'no-referrer')
      }
    } catch { element.removeAttribute(attr) }
  }
  return body.innerHTML
}

function languageName(code: string): string {
  try { return new Intl.DisplayNames(['zh-CN'], { type: 'language' }).of(code) || code }
  catch { return code }
}

/** Split on the paragraph boundary used by the translation service. Keeping
 * these blocks paired makes the bilingual view useful for long technical
 * posts (especially Hugging Face articles with headings and code examples).
 */
function textBlocks(value: string | null | undefined): string[] {
  return (value || '').trim().split(/\n\s*\n/).map(block => block.trim()).filter(Boolean)
}

/** Translations made before paragraphs were kept arrive as one wall of text.
 * Long unbroken blocks are cut at sentence ends into paragraphs of a readable
 * length; blocks that already have line breaks are left exactly as they are. */
const SENTENCE = /[^。！？!?；]+(?:[。！？!?；]+[”’」』）)"]*|$)/g
function readableBlocks(value: string | null | undefined): string[] {
  const out: string[] = []
  for (const block of textBlocks(value)) {
    if (block.length <= 260 || block.includes('\n')) { out.push(block); continue }
    let current = ''
    for (const sentence of block.match(SENTENCE) || [block]) {
      current += sentence
      if (current.length >= 150) { out.push(current.trim()); current = '' }
    }
    if (current.trim()) out.push(current.trim())
  }
  return out
}

const LIST_LINE = /^(?:[•·▪◦*-]|\d{1,2}[.、)）])\s*/
const BULLET = /^[•·▪◦*-]\s*/

const DATE_LINE = /\d{4}\s*年|\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)\s+[A-Z]/

/** One plain-text block as code, a list, a short subheading or a paragraph.
 * `code` holds the paragraphs that are identical in the original and the
 * translation: the translator passes code through untouched, so an
 * untranslated block with code-like characters is code, not prose. A subheading is a short line without closing
 * punctuation that introduces a real paragraph (dates and page chrome are not). */
function TextBlock({ block, next, code }: { block: string; next?: string; code?: Set<string> }) {
  const lines = block.split('\n').map(line => line.trim()).filter(Boolean)
  if (code?.has(block) && /[;{}=<>$]|^\s{2,}|\w\(/m.test(block) && !/[\u4e00-\u9fff]/.test(block)) {
    return <pre lang="en"><code>{block}</code></pre>
  }
  if (lines.length > 0 && lines.every(line => LIST_LINE.test(line))) {
    return <ul className="text-list">{lines.map((line, i) => <li key={i}>{line.replace(BULLET, '')}</li>)}</ul>
  }
  if (next && next.length >= 60 && lines.length === 1 && block.length <= 30 && !DATE_LINE.test(block) && !/[。！？.!?：:，,；;、）)」”"]$/.test(block)) {
    return <h3 className="text-subhead">{block}</h3>
  }
  return <p className="whitespace-pre-line">{block}</p>
}

function TextBody({ blocks, lang, className = '', code }: { blocks: string[]; lang: string; className?: string; code?: Set<string> }) {
  return <div className={`article-body ${lang.startsWith('zh') ? 'zh-body' : ''} ${className}`} lang={lang}>
    {blocks.map((block, index) => <TextBlock key={index} block={block} next={blocks[index + 1]} code={code} />)}
  </div>
}

export default function Reader({ entry, config, prefs, onBack, onToggleRead, onToggleStar, onMakeVideo, onEnriched, onShowHelp }: Props) {
  const creator = isCreator(useAuth().me)
  const [busy, setBusy] = useState<Enrichment | 'video' | null>(null)
  const busyRef = useRef(false)
  const mounted = useRef(true)
  const attempted = useRef(new Set<string>())
  const [error, setError] = useState<string | null>(null)
  const [mode, setMode] = useState<ReadingMode>('translation')
  const [fetchingPage, setFetchingPage] = useState(false)
  const [aiRequestId, setAIRequestId] = useState<number | null>(null)
  const aiRequests = useRef(new Set<number>())
  const aiAttempt = useRef('')
  const activeEntryId = useRef(entry?.id)
  activeEntryId.current = entry?.id
  const html = useMemo(() => entry?.content_html
    ? safeBody(entry.content_html, entry.page_final_url || entry.url, entry.feed_kind === 'design')
    : '', [entry?.content_html, entry?.url, entry?.page_final_url, entry?.feed_kind])
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])

  const enrich = useCallback(async (what: Enrichment, id: number) => {
    if (busyRef.current) return
    busyRef.current = true
    attempted.current.add(`${id}:${what}`)
    setBusy(what)
    setError(null)
    try {
      if (what === 'summary') {
        const { summary } = await api.summarize(id)
        onEnriched(id, { summary })
      } else {
        onEnriched(id, await api.translate(id))
        if (mounted.current && activeEntryId.current === id) setMode(prev => prev === 'ai' ? prev : 'translation')
      }
    } catch (err) {
      if (mounted.current) setError(`${what === 'summary' ? '生成摘要失败' : '翻译失败'}：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      busyRef.current = false
      if (mounted.current) setBusy(null)
    }
  }, [onEnriched])

  // 热点工具选题（tool-scout）：正文换成可操作的选题看板，AI 摘要 / 翻译 / 页面版都不适用。
  const isToolTopics = entry?.feed_kind === 'push' && entry?.author === 'ToolScout' && ToolTopicBoard != null
  const dailyReport = isDailyReport(entry)
  const isOperationalReport = dailyReport || isToolTopics
  const entryId = entry?.id
  useEffect(() => {
    aiAttempt.current = ''
    setError(null)
    setMode(config?.ai_page_default_view && entry?.ai_page_enabled && (config.ai_page_enabled || entry.ai_page) ? 'ai' : 'translation')
  }, [entryId, config?.ai_page_default_view, config?.ai_page_enabled, entry?.ai_page_enabled])
  const pagePending = fetchingPage || entry?.page_status === 'pending' || entry?.page_status === 'running'
  const autoPage = Boolean(entry?.url && ['rss', 'website', 'hackernews', 'github_trending'].includes(entry.feed_kind) && config?.webpage_fetch_enabled !== false)
  const generateAIPage = useCallback(async (id: number, force = false, prompt?: string) => {
    if (aiRequests.current.has(id)) return
    aiRequests.current.add(id)
    setAIRequestId(id)
    try { onEnriched(id, await api.aiPage(id, force, prompt)) }
    catch (err) { if (mounted.current && activeEntryId.current === id) setError(`AI 转写失败：${err instanceof Error ? err.message : String(err)}`) }
    finally { aiRequests.current.delete(id); if (mounted.current) setAIRequestId(prev => prev === id ? null : prev) }
  }, [onEnriched])

  useEffect(() => {
    if (entryId == null || isOperationalReport || !config?.ai_page_enabled || pagePending || (autoPage && !entry?.page_status)) return
    if (!entry?.ai_page_enabled && mode !== 'ai') return
    const key = `${entryId}:${entry?.page_fetched_at || ''}`
    if (aiAttempt.current === key) return
    aiAttempt.current = key
    void generateAIPage(entryId)
  }, [entryId, isOperationalReport, config?.ai_page_enabled, entry?.ai_page_enabled, mode, pagePending, autoPage, entry?.page_status, entry?.page_fetched_at, generateAIPage])

  useEffect(() => {
    if (entryId == null || !['pending', 'running'].includes(entry?.ai_page_status || '')) return
    let cancelled = false
    let timer: number
    const started = Date.now()
    const poll = async () => {
      try {
        const fresh = await api.entry(entryId)
        if (cancelled) return
        onEnriched(entryId, fresh)
        if (!['pending', 'running'].includes(fresh.ai_page_status || '')) return
      } catch { if (cancelled) return }
      if (Date.now() - started < 600000) timer = window.setTimeout(poll, 2500)
      else if (!cancelled) setError('AI 转写仍在后台执行，稍后重新打开可查看结果。')
    }
    timer = window.setTimeout(poll, 1500)
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [entryId, entry?.ai_page_status, onEnriched])
  const fetchPage = useCallback(async (id: number, force = false) => {
    setFetchingPage(true)
    setError(null)
    try {
      const fresh = await api.fetchContent(id, force)
      if (mounted.current) onEnriched(id, fresh)
    } catch (err) {
      if (mounted.current) setError(`读取网页失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      if (mounted.current) setFetchingPage(false)
    }
  }, [onEnriched])

  useEffect(() => {
    if (entryId == null || !autoPage || entry?.page_status || attempted.current.has(`${entryId}:page`)) return
    attempted.current.add(`${entryId}:page`)
    void fetchPage(entryId)
  }, [entryId, autoPage, entry?.page_status, fetchPage])

  useEffect(() => {
    if (entryId == null || !['pending', 'running'].includes(entry?.page_status || '')) return
    let cancelled = false
    let timer: number
    const started = Date.now()
    const poll = async () => {
      try {
        const fresh = await api.entry(entryId)
        if (cancelled) return
        onEnriched(entryId, fresh)
        if (!['pending', 'running'].includes(fresh.page_status || '')) return
      } catch (err) {
        if (cancelled) return
      }
      if (Date.now() - started < 120000) timer = window.setTimeout(poll, 1500)
      else if (!cancelled) setError('网页仍在后台抓取，稍后重新打开文章即可查看结果。')
    }
    timer = window.setTimeout(poll, 1000)
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [entryId, entry?.page_status, onEnriched])

  const target = config?.translate_target_lang || 'zh-CN'
  const wrongLanguage = Boolean(entry?.translation_target_lang && entry.translation_target_lang !== target)
  const hasTranslation = Boolean(entry?.translation && !wrongLanguage)
  const hasSummary = Boolean(entry?.summary)
  const partial = Boolean(entry?.translation_is_partial)
  useEffect(() => {
    if (isOperationalReport || entryId == null || busyRef.current || pagePending || (autoPage && !entry?.page_status)) return
    if (prefs.autoTranslate && (!hasTranslation || partial) && config?.translate_enabled && !attempted.current.has(`${entryId}:translation`)) {
      void enrich('translation', entryId)
    } else if (prefs.autoSummarise && !hasSummary && config?.ai_enabled && !attempted.current.has(`${entryId}:summary`)) {
      void enrich('summary', entryId)
    }
  }, [isOperationalReport, entryId, prefs.autoTranslate, prefs.autoSummarise, config?.translate_enabled, config?.ai_enabled, target, hasTranslation, partial, hasSummary, busy, enrich, pagePending, autoPage, entry?.page_status])

  // Paragraph pairs only when both sides split into (nearly) the same number of
  // paragraphs; otherwise pairing by index would drift and put the wrong
  // English next to the Chinese, so the view falls back to two columns.
  const bilingualBlocks = useMemo(() => {
    if (!entry?.translation || !entry.content_text) return []
    const source = textBlocks(entry.content_text)
    const translated = textBlocks(entry.translation)
    if (source.length < 2 || Math.abs(source.length - translated.length) > Math.max(1, Math.round(source.length * 0.1))) return []
    const count = Math.max(source.length, translated.length)
    return Array.from({ length: count }, (_, index) => ({
      original: source[index] || '',
      translation: translated[index] || '',
    }))
  }, [entry?.translation, entry?.content_text])
  const translationBlocks = useMemo(() => readableBlocks(entry?.translation), [entry?.translation])
  const sourceBlocks = useMemo(() => {
    const translatedSet = new Set(textBlocks(entry?.translation))
    return new Set(textBlocks(entry?.content_text).filter(block => translatedSet.has(block)))
  }, [entry?.content_text, entry?.translation])

  if (!entry) return (
    <section className="article-reader reader-empty flex min-w-0 flex-1 items-center justify-center">
      <div className="reader-empty-content">
        <div className="empty-illustration" aria-hidden="true"><div className="empty-page empty-page-back" /><div className="empty-page"><Icon name="book" size={28} /><i /><i /><i /></div><span className="empty-spark"><Icon name="sparkles" size={16} /></span></div>
        <p className="eyebrow">A LITTLE SPACE TO THINK</p>
        <h2>留一点时间，给值得读的。</h2>
        <p className="empty-description">从左侧挑选一篇文章，开始你的阅读。<br />原文、译文和灵感，都在这里。</p>
        <button onClick={onShowHelp} className="empty-shortcut"><Icon name="command" size={13} /><span>按 <kbd>?</kbd> 查看阅读快捷键</span><Icon name="arrow" size={13} /></button>
      </div>
      <span className="reader-empty-footer">READ. REFLECT. MAKE SOMETHING.</span>
    </section>
  )
  const translated = Boolean(entry.translation) && !isOperationalReport
  const shownMode = mode === 'ai' && !isOperationalReport ? 'ai' : translated ? mode : 'original'
  const button = 'reader-tool inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 hover:bg-surface-alt disabled:opacity-40'
  const url = entry.url && /^https?:\/\//i.test(entry.url) ? entry.url : null
  const translationLabel = languageName(entry.translation_target_lang || target)
  const original = html ? <div className={`article-body${dailyReport ? ' daily-report-body' : ''}`} dangerouslySetInnerHTML={{ __html: html }} />
    : entry.content_text ? <div className="article-body whitespace-pre-wrap">{entry.content_text}</div>
    : <p className="text-sm text-ink-soft">订阅源里没有正文内容。{url && <a href={url} target="_blank" rel="noopener noreferrer" className="ml-1 text-accent underline">到原网页阅读</a>}</p>
  return (
    <section className="article-reader flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" aria-label="文章阅读区">
      <header className="reader-toolbar flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-xs text-ink-soft">
        <button onClick={onBack} className={`${button} reader-back`} aria-label="返回文章列表"><Icon name="back" size={15} /> 列表</button>
        <span className="min-w-0 flex-1 truncate">{entry.feed_title} · {isOperationalReport ? '运营日报' : KIND_LABEL[entry.feed_kind]}</span>
        <div className="reader-actions flex flex-wrap items-center gap-1">
          {!isOperationalReport && url && config?.webpage_fetch_enabled !== false && <button onClick={() => void fetchPage(entry.id, true)} disabled={pagePending || busy !== null} className={button}><Icon name="refresh" size={14} className={pagePending ? 'animate-spin' : ''} />{pagePending ? '读取网页中…' : entry.page_fetched_at ? '更新全文' : '抓取全文'}</button>}
          {!isOperationalReport && config?.ai_enabled && <button onClick={() => void enrich('summary', entry.id)} disabled={busy !== null || pagePending} className={button}><Icon name="sparkles" size={14} />{busy === 'summary' ? '生成中…' : 'AI 摘要'}</button>}
          {!isOperationalReport && config?.translate_enabled && <button onClick={() => void enrich('translation', entry.id)} disabled={busy !== null || pagePending} className={`${button} text-accent`} title={`翻译为${languageName(target)}${config.translate_ai_fallback ? '；免费服务不可用时使用已配置 AI，用量计入 AI 统计' : ''}`}>
            <Icon name="languages" size={14} />{busy === 'translation' ? '翻译中…' : partial ? '补全译文' : wrongLanguage ? '更新译文' : translated ? '检查译文' : '翻译全文'}
          </button>}
          {!isOperationalReport && creator && <button onClick={() => {
            if (busyRef.current) return
            busyRef.current = true
            setBusy('video')
            void onMakeVideo(entry).finally(() => { busyRef.current = false; if (mounted.current) setBusy(null) })
          }} disabled={busy !== null} className={button}><Icon name="video" size={14} />{busy === 'video' ? '排队中…' : '做成视频'}</button>}
        </div>
        <div className="reader-quick flex items-center gap-1">
          <button onClick={() => onToggleStar(entry)} className={`${button} ${entry.is_starred ? 'text-accent' : ''}`} aria-label={entry.is_starred ? '取消收藏' : '收藏文章'} aria-pressed={entry.is_starred}><Icon name="star" size={14} className={entry.is_starred ? 'fill-current' : ''} /><span className="reader-optional-label">{entry.is_starred ? '已收藏' : '收藏'}</span></button>
          <button onClick={() => onToggleRead(entry)} className={button} aria-label={entry.is_read ? '标为未读' : '标为已读'} title={entry.is_read ? '标为未读' : '标为已读'}><Icon name="check" size={14} /><span className="reader-optional-label">{entry.is_read ? '标为未读' : '标为已读'}</span></button>
        </div>
      </header>
      <div className="reader-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <article className={`reader-paper mx-auto px-5 py-8 sm:px-8 ${shownMode === 'both' || isToolTopics ? 'max-w-6xl' : dailyReport ? 'max-w-4xl' : 'max-w-3xl'}`}>
          <p className="reader-source-label"><span />{entry.feed_title}</p>
          <h1 className="reader-title break-words text-2xl font-semibold leading-snug tracking-tight">{shownMode === 'ai' ? entry.ai_page?.title || entry.title_translated || entry.title : shownMode === 'original' ? entry.title : entry.title_translated || entry.title}</h1>
          {shownMode !== 'original' && entry.title_translated && entry.title_translated !== entry.title && <p className="mt-2 text-sm leading-relaxed text-ink-soft">{entry.title}</p>}
          <p className="reader-metadata mt-3 flex flex-wrap gap-x-2 gap-y-1 text-xs text-ink-soft">
            <time dateTime={entry.published_at}>{new Date(entry.published_at).toLocaleString('zh-CN')}</time>
            {entry.author && <span>· {entry.author}</span>}<span>· {entry.is_read ? '已读' : '未读'}</span>
            {url && <a href={url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-accent">打开原文 <Icon name="external" size={11} /></a>}
          </p>
          {pagePending && <p role="status" className="mt-4 rounded-lg bg-surface-alt p-3 text-sm text-ink-soft">正在读取原网页，完成后自动显示全文。你可以先阅读已有内容。</p>}
          {entry.page_status === 'failed' && entry.page_error && <p role="status" className="mt-4 rounded-lg border border-line bg-surface-alt p-3 text-sm text-ink-soft">{entry.page_error}。{entry.content_text ? '当前保留已有内容。' : ''}<button onClick={() => void fetchPage(entry.id, true)} disabled={pagePending} className="ml-2 text-accent underline">重新抓取</button></p>}
          {entry.page_fetched_at && !pagePending && <p className="mt-3 text-xs text-ink-soft">{entry.page_method === 'feed' ? '订阅源已提供完整正文' : '已载入网页正文'} · {new Date(entry.page_fetched_at).toLocaleString('zh-CN')}</p>}
          {error && <p role="alert" className="mt-4 rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm text-accent">{error} 可点击上方按钮重试。</p>}
          {busy && busy !== 'video' && <p role="status" className="mt-4 rounded-lg bg-surface-alt p-3 text-sm text-ink-soft">{busy === 'translation' ? '正在翻译全文，长文章需要稍等片刻…' : '正在生成摘要…'}</p>}
          {entry.pain && <PainCard verdict={entry.pain} score={entry.pain_score} />}
          {!isOperationalReport && shownMode !== 'ai' && entry.summary && <section className="summary-card mt-6 rounded-xl border border-line bg-surface-alt/60 p-5" aria-label="AI 摘要"><h2 className="mb-2 text-xs font-semibold text-ink-soft">AI 摘要</h2><div className="whitespace-pre-wrap text-sm leading-relaxed">{entry.summary}</div></section>}
          {!isOperationalReport && <div className="reading-mode-bar my-6 flex flex-wrap items-center gap-2 border-b border-line pb-3">
            <div className="reading-mode-switch inline-flex rounded-lg bg-surface-alt p-1" role="group" aria-label="阅读版本">
              {([['translation', '译文'], ['original', '原文'], ['both', '双语对照'], ['ai', 'AI 页面版']] as const).map(([value, label]) => <button key={value} onClick={() => setMode(value)} disabled={value === 'ai' ? !config?.ai_page_enabled && !entry.ai_page : value !== 'original' && !translated} title={value === 'ai' && !config?.ai_page_enabled && !entry.ai_page ? '请在内容处理的 AI 页面设置中选择可用渠道和模型' : undefined} aria-pressed={shownMode === value} className={`rounded-md px-3 py-1.5 text-xs disabled:opacity-35 ${shownMode === value ? 'bg-surface font-semibold text-accent shadow-sm' : 'text-ink-soft hover:text-ink'}`}>{label}</button>)}
            </div>
            {translated && shownMode !== 'ai' && <span className="text-xs text-ink-soft">{translationLabel} · {partial ? '部分译文' : '全文译文'}</span>}
          </div>}
          {shownMode !== 'ai' && translated && (partial || wrongLanguage) && <div className="mb-5 rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm text-accent">
            {partial ? '当前译文仅包含部分正文。' : '译文语言与当前设置不同。'}
            {config?.translate_enabled && <button onClick={() => void enrich('translation', entry.id)} disabled={busy !== null || pagePending} className="ml-2 underline disabled:opacity-40">{partial ? '翻译完整文章' : '按当前语言重新翻译'}</button>}
          </div>}
          {shownMode === 'ai' && <AIPage entry={entry} enabled={Boolean(config?.ai_page_enabled)} waitingForSource={pagePending || (autoPage && !entry.page_status)} submitting={aiRequestId === entry.id} onGenerate={(prompt) => void generateAIPage(entry.id, true, prompt)} />}
          {shownMode === 'translation' && <section className="min-w-0" aria-label="译文"><TextBody blocks={translationBlocks} lang={entry.translation_target_lang || target} code={sourceBlocks} /></section>}
          {shownMode === 'original' && isToolTopics && ToolTopicBoard && <ToolTopicBoard entryId={entry.id} />}
          {shownMode === 'original' && !isToolTopics && <section className="min-w-0" aria-label={isOperationalReport ? '报告正文' : '原文'} lang={translated ? 'en' : undefined}>{original}</section>}
          {shownMode === 'both' && (bilingualBlocks.length > 0
            ? <section className="bilingual" aria-label="逐段双语对照">
                <div className="bi-head" aria-hidden="true"><span>{translationLabel}</span><span>原文 · English</span></div>
                {bilingualBlocks.map((block, index) => <div key={index} className="bi-pair">
                  <TextBody blocks={block.translation ? [block.translation] : []} lang={entry.translation_target_lang || target} className="bi-zh" code={sourceBlocks} />
                  <TextBody blocks={block.original ? [block.original] : []} lang="en" className="bi-en" code={sourceBlocks} />
                </div>)}
              </section>
            : <section className="bilingual bi-columns" aria-label="双语对照">
                <div className="min-w-0"><h2 className="bi-col-title">{translationLabel}</h2><TextBody blocks={translationBlocks} lang={entry.translation_target_lang || target} code={sourceBlocks} /></div>
                <div className="min-w-0 bi-en-col" lang="en"><h2 className="bi-col-title">原文 · English</h2>{original}</div>
              </section>)}
        </article>
      </div>
    </section>
  )
}
