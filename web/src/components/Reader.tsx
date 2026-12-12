import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import DOMPurify from 'dompurify'
import { api, designCoverUrl, isDailyReport, KIND_LABEL, type ClientConfig, type Entry, type EntryNote, type NoteColor } from '../lib/api'
import PainCard from './PainCard'
import AIPage from './AIPage'
import { ChangeReviewBoard, ToolTopicBoard } from '../lib/extensions'
import Icon from './Icon'
import { useAuth } from './Auth'
import { isCreator } from '../lib/authApi'
import type { Prefs } from '../lib/prefs'
import { NOTE_COLORS } from './NotesList'

interface Props {
  entry: Entry | null
  config: ClientConfig | null
  prefs: Prefs
  notesRefreshKey?: number
  focusNoteId?: number | null
  onBack: () => void
  onToggleRead: (e: Entry) => void
  onToggleStar: (e: Entry) => void
  onMakeVideo: (e: Entry) => Promise<void>
  onEnriched: (id: number, changes: Partial<Entry>) => void
  onNotesChanged?: () => void
  onAskAI?: (quote?: string) => void
  onShowHelp: () => void
}

type ReadingMode = 'translation' | 'original' | 'both' | 'ai'
type Enrichment = 'summary' | 'translation'

interface SelectionDraft {
  quote: string
  prefix: string
  suffix: string
  x: number
  y: number
  below: boolean
  color: NoteColor
  composing: boolean
  note: string
}

interface ActiveHighlightPopover {
  note: EntryNote
  x: number
  y: number
  below: boolean
  draftNote: string
  draftColor: NoteColor
}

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

function findBestIndex(haystack: string, needle: string, prefix: string, suffix: string): number {
  if (!needle) return -1
  let best = -1
  let bestScore = -1
  let from = 0
  while (from <= haystack.length - needle.length) {
    const idx = haystack.indexOf(needle, from)
    if (idx < 0) break
    let score = 0
    if (prefix) {
      const before = haystack.slice(Math.max(0, idx - prefix.length), idx)
      if (before.endsWith(prefix.slice(-Math.min(16, prefix.length)))) score += 2
    }
    if (suffix) {
      const after = haystack.slice(idx + needle.length, idx + needle.length + suffix.length)
      if (after.startsWith(suffix.slice(0, Math.min(16, suffix.length)))) score += 2
    }
    if (score > bestScore) {
      bestScore = score
      best = idx
    }
    from = idx + 1
  }
  return best
}

function highlightPlainText(text: string, notes: EntryNote[], activeNoteId: number | null): ReactNode {
  if (!text || notes.length === 0) return text
  const spans: { start: number; end: number; note: EntryNote }[] = []
  for (const n of notes) {
    const candidates = n.quote.includes('\n')
      ? n.quote.split(/\n+/).map((s) => s.trim()).filter((s) => s.length >= 3)
      : [n.quote]
    for (const piece of candidates) {
      const idx = findBestIndex(text, piece, n.context_prefix, n.context_suffix)
      if (idx >= 0) {
        spans.push({ start: idx, end: idx + piece.length, note: n })
      }
    }
  }
  if (spans.length === 0) return text
  spans.sort((a, b) => a.start - b.start || (b.end - b.start) - (a.end - a.start))
  const chosen: typeof spans = []
  let cursor = 0
  for (const s of spans) {
    if (s.start < cursor) continue
    chosen.push(s)
    cursor = s.end
  }
  const out: ReactNode[] = []
  let pos = 0
  for (const s of chosen) {
    if (s.start > pos) out.push(text.slice(pos, s.start))
    out.push(
      <mark
        key={`${s.note.id}-${s.start}`}
        data-note-id={s.note.id}
        className={`reader-hl hl-${s.note.color}${s.note.note ? ' has-note' : ''}${activeNoteId === s.note.id ? ' is-focused' : ''}`}
        title={s.note.note ? `批注：${s.note.note}` : '点击查看或添加批注'}
      >
        {text.slice(s.start, s.end)}
      </mark>,
    )
    pos = s.end
  }
  if (pos < text.length) out.push(text.slice(pos))
  return out
}

function applyHtmlHighlights(html: string, notes: EntryNote[], activeNoteId: number | null): string {
  if (!html || notes.length === 0) return html
  const tpl = document.createElement('template')
  tpl.innerHTML = html
  for (const n of notes) {
    const pieces = n.quote.includes('\n')
      ? n.quote.split(/\n+/).map((s) => s.trim()).filter((s) => s.length >= 3)
      : [n.quote]
    for (const piece of pieces) {
      const walker = document.createTreeWalker(tpl.content, NodeFilter.SHOW_TEXT)
      let matchedNode: Text | null = null
      let matchedIdx = -1
      let node: Node | null
      while ((node = walker.nextNode())) {
        const parent = node.parentElement
        if (!parent || parent.closest('mark, pre, code')) continue
        const val = node.nodeValue || ''
        const idx = findBestIndex(val, piece, n.context_prefix, n.context_suffix)
        if (idx >= 0) {
          matchedNode = node as Text
          matchedIdx = idx
          break
        }
      }
      if (matchedNode && matchedIdx >= 0) {
        const val = matchedNode.nodeValue || ''
        const frag = document.createDocumentFragment()
        if (matchedIdx > 0) frag.appendChild(document.createTextNode(val.slice(0, matchedIdx)))
        const mark = document.createElement('mark')
        mark.className = `reader-hl hl-${n.color}${n.note ? ' has-note' : ''}${activeNoteId === n.id ? ' is-focused' : ''}`
        mark.dataset.noteId = String(n.id)
        mark.title = n.note ? `批注：${n.note}` : '点击查看或添加批注'
        mark.textContent = val.slice(matchedIdx, matchedIdx + piece.length)
        frag.appendChild(mark)
        if (matchedIdx + piece.length < val.length) {
          frag.appendChild(document.createTextNode(val.slice(matchedIdx + piece.length)))
        }
        matchedNode.parentNode?.replaceChild(frag, matchedNode)
      }
    }
  }
  return tpl.innerHTML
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

/** One plain-text block as code, a list, a short subheading or a paragraph. */
function TextBlock({
  block,
  next,
  code,
  notes,
  activeNoteId,
}: {
  block: string
  next?: string
  code?: Set<string>
  notes: EntryNote[]
  activeNoteId: number | null
}) {
  const lines = block.split('\n').map(line => line.trim()).filter(Boolean)
  if (code?.has(block) && /[;{}=<>$]|^\s{2,}|\w\(/m.test(block) && !/[\u4e00-\u9fff]/.test(block)) {
    return <pre lang="en"><code>{block}</code></pre>
  }
  if (lines.length > 0 && lines.every(line => LIST_LINE.test(line))) {
    return (
      <ul className="text-list">
        {lines.map((line, i) => (
          <li key={i}>{highlightPlainText(line.replace(BULLET, ''), notes, activeNoteId)}</li>
        ))}
      </ul>
    )
  }
  if (next && next.length >= 60 && lines.length === 1 && block.length <= 30 && !DATE_LINE.test(block) && !/[。！？.!?：:，,；;、）)」”"]$/.test(block)) {
    return <h3 className="text-subhead">{highlightPlainText(block, notes, activeNoteId)}</h3>
  }
  return <p className="whitespace-pre-line">{highlightPlainText(block, notes, activeNoteId)}</p>
}

function TextBody({
  blocks,
  lang,
  className = '',
  code,
  notes,
  activeNoteId,
}: {
  blocks: string[]
  lang: string
  className?: string
  code?: Set<string>
  notes: EntryNote[]
  activeNoteId: number | null
}) {
  return (
    <div className={`article-body ${lang.startsWith('zh') ? 'zh-body' : ''} ${className}`} lang={lang}>
      {blocks.map((block, index) => (
        <TextBlock
          key={index}
          block={block}
          next={blocks[index + 1]}
          code={code}
          notes={notes}
          activeNoteId={activeNoteId}
        />
      ))}
    </div>
  )
}

function clampPopoverPos(rect: DOMRect): { x: number; y: number; below: boolean } {
  const centerX = rect.left + rect.width / 2
  const x = Math.max(150, Math.min(window.innerWidth - 150, centerX))
  const below = rect.top < 110
  const y = below ? Math.min(window.innerHeight - 60, rect.bottom + 10) : Math.max(16, rect.top - 10)
  return { x, y, below }
}

export default function Reader({
  entry,
  config,
  prefs,
  notesRefreshKey = 0,
  focusNoteId = null,
  onBack,
  onToggleRead,
  onToggleStar,
  onMakeVideo,
  onEnriched,
  onNotesChanged,
  onAskAI,
  onShowHelp,
}: Props) {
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

  // ---- 划线高亮与笔记状态 ---------------------------------------------------
  const [notes, setNotes] = useState<EntryNote[]>([])
  const [showNotesPanel, setShowNotesPanel] = useState(false)
  const [selDraft, setSelDraft] = useState<SelectionDraft | null>(null)
  const [activeHl, setActiveHl] = useState<ActiveHighlightPopover | null>(null)
  const [noteSaving, setNoteSaving] = useState(false)
  const [focusedNoteId, setFocusedNoteId] = useState<number | null>(focusNoteId)
  const paperRef = useRef<HTMLElement>(null)
  const popoverRef = useRef<HTMLDivElement>(null)

  const entryId = entry?.id
  const loadNotes = useCallback(async (id: number) => {
    try {
      const rows = await api.entryNotes(id)
      if (mounted.current && activeEntryId.current === id) setNotes(rows)
    } catch {
      /* 笔记拉取失败不影响正文阅读 */
    }
  }, [])

  useEffect(() => {
    if (entryId == null) {
      setNotes([])
      setSelDraft(null)
      setActiveHl(null)
      return
    }
    void loadNotes(entryId)
  }, [entryId, notesRefreshKey, loadNotes])

  useEffect(() => {
    setFocusedNoteId(focusNoteId)
    if (focusNoteId == null) return
    const timer = window.setTimeout(() => {
      const el = paperRef.current?.querySelector(`mark[data-note-id="${focusNoteId}"]`)
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }, 180)
    return () => window.clearTimeout(timer)
  }, [focusNoteId, notes.length])

  // 点到悬浮框外面时关闭悬浮框
  useEffect(() => {
    if (!selDraft && !activeHl) return
    const onDown = (ev: MouseEvent) => {
      const target = ev.target as HTMLElement | null
      if (target && popoverRef.current?.contains(target)) return
      if (target?.closest('mark[data-note-id]')) return
      setSelDraft(null)
      setActiveHl(null)
    }
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        setSelDraft(null)
        setActiveHl(null)
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [selDraft, activeHl])

  const html = useMemo(() => {
    if (!entry?.content_html) return ''
    const clean = safeBody(entry.content_html, entry.page_final_url || entry.url, entry.feed_kind === 'design')
    return applyHtmlHighlights(clean, notes, focusedNoteId)
  }, [entry?.content_html, entry?.url, entry?.page_final_url, entry?.feed_kind, notes, focusedNoteId])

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
  // 自动修复的修改报告（AutoFix）：正文换成逐个 issue 验收的看板。
  const isChangeReport = entry?.feed_kind === 'push' && entry?.author === 'AutoFix' && ChangeReviewBoard != null
  const dailyReport = isDailyReport(entry)
  const isOperationalReport = dailyReport || isToolTopics || isChangeReport
  useEffect(() => {
    aiAttempt.current = ''
    setError(null)
    setSelDraft(null)
    setActiveHl(null)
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
      } catch {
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

  // ---- 划词选中弹出高亮与批注悬浮框 ------------------------------------------
  const handleBodyMouseUp = useCallback(() => {
    if (!entry) return
    window.requestAnimationFrame(() => {
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return
      const range = sel.getRangeAt(0)
      const anchorEl = (range.commonAncestorContainer.nodeType === Node.TEXT_NODE
        ? range.commonAncestorContainer.parentElement
        : (range.commonAncestorContainer as HTMLElement))
      if (!anchorEl) return
      if (popoverRef.current?.contains(anchorEl)) return
      const bodyEl = anchorEl.closest('.article-body')
      if (!bodyEl || !paperRef.current?.contains(bodyEl)) return

      const quote = sel.toString().trim()
      if (!quote) return

      const rect = range.getBoundingClientRect()
      if (rect.width === 0 && rect.height === 0) return

      // 提取上下文前后缀用于同名片段消歧
      const blockText = (anchorEl.closest('p, li, h1, h2, h3, h4, blockquote, div')?.textContent || '')
      const idx = blockText.indexOf(quote)
      const prefix = idx > 0 ? blockText.slice(Math.max(0, idx - 48), idx) : ''
      const suffix = idx >= 0 ? blockText.slice(idx + quote.length, idx + quote.length + 48) : ''

      const pos = clampPopoverPos(rect)
      setActiveHl(null)
      setSelDraft({
        quote,
        prefix,
        suffix,
        ...pos,
        color: 'yellow',
        composing: false,
        note: '',
      })
    })
  }, [entry])

  const handleBodyClick = useCallback((ev: React.MouseEvent) => {
    const target = ev.target as HTMLElement | null
    const mark = target?.closest('mark[data-note-id]') as HTMLElement | null
    if (!mark) return
    const sel = window.getSelection()
    if (sel && !sel.isCollapsed) return
    const id = Number(mark.dataset.noteId)
    const found = notes.find((n) => n.id === id)
    if (!found) return
    ev.stopPropagation()
    const pos = clampPopoverPos(mark.getBoundingClientRect())
    setSelDraft(null)
    setFocusedNoteId(found.id)
    setActiveHl({
      note: found,
      ...pos,
      draftNote: found.note,
      draftColor: found.color,
    })
  }, [notes])

  const saveNewHighlight = useCallback(async (color: NoteColor, noteText: string) => {
    if (!entry || !selDraft || noteSaving) return
    setNoteSaving(true)
    try {
      const created = await api.createNote(entry.id, {
        quote: selDraft.quote,
        note: noteText.trim(),
        color,
        reading_mode: mode,
        context_prefix: selDraft.prefix,
        context_suffix: selDraft.suffix,
      })
      setNotes((prev) => [...prev, created])
      setFocusedNoteId(created.id)
      setSelDraft(null)
      window.getSelection()?.removeAllRanges()
      onNotesChanged?.()
    } catch (err) {
      setError(`保存笔记失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setNoteSaving(false)
    }
  }, [entry, selDraft, noteSaving, mode, onNotesChanged])

  const saveExistingHighlight = useCallback(async (nextColor?: NoteColor, nextNote?: string, closeAfter = true) => {
    if (!activeHl || noteSaving) return
    const color = nextColor ?? activeHl.draftColor
    const note = nextNote ?? activeHl.draftNote
    setNoteSaving(true)
    try {
      const updated = await api.updateNote(activeHl.note.id, { color, note })
      setNotes((prev) => prev.map((n) => (n.id === updated.id ? updated : n)))
      if (closeAfter) {
        setActiveHl(null)
      } else {
        setActiveHl((cur) => (cur ? { ...cur, note: updated, draftColor: updated.color, draftNote: updated.note } : null))
      }
      onNotesChanged?.()
    } catch (err) {
      setError(`更新笔记失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setNoteSaving(false)
    }
  }, [activeHl, noteSaving, onNotesChanged])

  const deleteExistingHighlight = useCallback(async (noteId: number) => {
    if (noteSaving) return
    setNoteSaving(true)
    try {
      await api.deleteNote(noteId)
      setNotes((prev) => prev.filter((n) => n.id !== noteId))
      if (activeHl?.note.id === noteId) setActiveHl(null)
      onNotesChanged?.()
    } catch (err) {
      setError(`删除笔记失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setNoteSaving(false)
    }
  }, [activeHl, noteSaving, onNotesChanged])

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
    : entry.content_text ? <div className="article-body whitespace-pre-wrap">{highlightPlainText(entry.content_text, notes, focusedNoteId)}</div>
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
          <button
            onClick={() => setShowNotesPanel((v) => !v)}
            className={`${button} ${notes.length > 0 || showNotesPanel ? 'text-accent' : ''}`}
            aria-pressed={showNotesPanel}
            title="查看本文划线高亮与笔记（选中正文即可高亮并写批注）"
          >
            <Icon name="note" size={14} />
            <span className="reader-optional-label">笔记{notes.length > 0 ? ` ${notes.length}` : ''}</span>
          </button>
          <button onClick={() => onToggleStar(entry)} className={`${button} ${entry.is_starred ? 'text-accent' : ''}`} aria-label={entry.is_starred ? '取消收藏' : '收藏文章'} aria-pressed={entry.is_starred}><Icon name="star" size={14} className={entry.is_starred ? 'fill-current' : ''} /><span className="reader-optional-label">{entry.is_starred ? '已收藏' : '收藏'}</span></button>
          <button onClick={() => onToggleRead(entry)} className={button} aria-label={entry.is_read ? '标为未读' : '标为已读'} title={entry.is_read ? '标为未读' : '标为已读'}><Icon name="check" size={14} /><span className="reader-optional-label">{entry.is_read ? '标为未读' : '标为已读'}</span></button>
        </div>
      </header>

      <div className="reader-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <article
          ref={paperRef}
          onMouseUp={handleBodyMouseUp}
          onTouchEnd={handleBodyMouseUp}
          onClick={handleBodyClick}
          className={`reader-paper mx-auto px-5 py-8 sm:px-8 ${shownMode === 'both' || isToolTopics ? 'max-w-6xl' : dailyReport ? 'max-w-4xl' : 'max-w-3xl'}`}
        >
          <p className="reader-source-label"><span />{entry.feed_title}</p>
          <h1 className="reader-title break-words text-2xl font-semibold leading-snug tracking-tight">{shownMode === 'ai' ? entry.ai_page?.title || entry.title_translated || entry.title : shownMode === 'original' ? entry.title : entry.title_translated || entry.title}</h1>
          {shownMode !== 'original' && entry.title_translated && entry.title_translated !== entry.title && <p className="mt-2 text-sm leading-relaxed text-ink-soft">{entry.title}</p>}
          <p className="reader-metadata mt-3 flex flex-wrap gap-x-2 gap-y-1 text-xs text-ink-soft">
            <time dateTime={entry.published_at}>{new Date(entry.published_at).toLocaleString('zh-CN')}</time>
            {entry.author && <span>· {entry.author}</span>}<span>· {entry.is_read ? '已读' : '未读'}</span>
            {url && <a href={url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-accent">打开原文 <Icon name="external" size={11} /></a>}
            <span className="inline-flex items-center gap-1 opacity-75">· 选中正文即可高亮与记笔记</span>
          </p>
          {pagePending && <p role="status" className="mt-4 rounded-lg bg-surface-alt p-3 text-sm text-ink-soft">正在读取原网页，完成后自动显示全文。你可以先阅读已有内容。</p>}
          {entry.page_status === 'failed' && entry.page_error && <p role="status" className="mt-4 rounded-lg border border-line bg-surface-alt p-3 text-sm text-ink-soft">{entry.page_error}。{entry.content_text ? '当前保留已有内容。' : ''}<button onClick={() => void fetchPage(entry.id, true)} disabled={pagePending} className="ml-2 text-accent underline">重新抓取</button></p>}
          {entry.page_fetched_at && !pagePending && <p className="mt-3 text-xs text-ink-soft">{entry.page_method === 'feed' ? '订阅源已提供完整正文' : '已载入网页正文'} · {new Date(entry.page_fetched_at).toLocaleString('zh-CN')}</p>}
          {error && <p role="alert" className="mt-4 rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm text-accent">{error} 可点击上方按钮重试。</p>}
          {busy && busy !== 'video' && <p role="status" className="mt-4 rounded-lg bg-surface-alt p-3 text-sm text-ink-soft">{busy === 'translation' ? '正在翻译全文，长文章需要稍等片刻…' : '正在生成摘要…'}</p>}
          {entry.pain && <PainCard verdict={entry.pain} score={entry.pain_score} />}
          {!isOperationalReport && shownMode !== 'ai' && entry.summary && <section className="summary-card mt-6 rounded-xl border border-line bg-surface-alt/60 p-5" aria-label="AI 摘要"><h2 className="mb-2 text-xs font-semibold text-ink-soft">AI 摘要</h2><div className="whitespace-pre-wrap text-sm leading-relaxed">{entry.summary}</div></section>}

          {showNotesPanel && (
            <section className="reader-notes-drawer mt-5 rounded-xl border border-line bg-surface-alt/60 p-4" aria-label="本文笔记">
              <div className="mb-2.5 flex items-center justify-between">
                <h2 className="flex items-center gap-1.5 text-xs font-semibold text-ink">
                  <Icon name="note" size={13} className="text-accent" />
                  本文笔记（{notes.length}）
                </h2>
                <button
                  onClick={() => setShowNotesPanel(false)}
                  className="rounded p-1 text-ink-soft hover:bg-surface hover:text-ink"
                  aria-label="收起本文笔记"
                >
                  <Icon name="close" size={13} />
                </button>
              </div>
              {notes.length === 0 ? (
                <p className="text-xs leading-relaxed text-ink-soft">
                  暂无笔记。直接用鼠标选中正文中的任意段落或句子，即可在悬浮栏中选择颜色高亮或写下自己的想法。
                </p>
              ) : (
                <ul className="space-y-2.5">
                  {notes.map((n) => (
                    <li
                      key={n.id}
                      onClick={() => {
                        setFocusedNoteId(n.id)
                        const mark = paperRef.current?.querySelector(`mark[data-note-id="${n.id}"]`)
                        if (mark) mark.scrollIntoView({ behavior: 'smooth', block: 'center' })
                      }}
                      className="cursor-pointer rounded-lg border border-line bg-surface p-3 transition-colors hover:border-accent/40"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <blockquote className={`note-card-quote hl-${n.color} flex-1`}>{n.quote}</blockquote>
                        <button
                          onClick={(ev) => {
                            ev.stopPropagation()
                            void deleteExistingHighlight(n.id)
                          }}
                          className="shrink-0 rounded p-1 text-ink-soft hover:bg-surface-alt hover:text-accent"
                          title="删除笔记"
                        >
                          <Icon name="trash" size={12} />
                        </button>
                      </div>
                      {n.note && <p className="mt-1.5 whitespace-pre-line text-xs leading-relaxed text-ink">{n.note}</p>}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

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
          {shownMode === 'translation' && <section className="min-w-0" aria-label="译文"><TextBody blocks={translationBlocks} lang={entry.translation_target_lang || target} code={sourceBlocks} notes={notes} activeNoteId={focusedNoteId} /></section>}
          {shownMode === 'original' && isToolTopics && ToolTopicBoard && <ToolTopicBoard entryId={entry.id} />}
          {shownMode === 'original' && isChangeReport && ChangeReviewBoard && <ChangeReviewBoard entryId={entry.id} />}
          {shownMode === 'original' && !isToolTopics && !isChangeReport && <section className="min-w-0" aria-label={isOperationalReport ? '报告正文' : '原文'} lang={translated ? 'en' : undefined}>{original}</section>}
          {shownMode === 'both' && (bilingualBlocks.length > 0
            ? <section className="bilingual" aria-label="逐段双语对照">
                <div className="bi-head" aria-hidden="true"><span>{translationLabel}</span><span>原文 · English</span></div>
                {bilingualBlocks.map((block, index) => <div key={index} className="bi-pair">
                  <TextBody blocks={block.translation ? [block.translation] : []} lang={entry.translation_target_lang || target} className="bi-zh" code={sourceBlocks} notes={notes} activeNoteId={focusedNoteId} />
                  <TextBody blocks={block.original ? [block.original] : []} lang="en" className="bi-en" code={sourceBlocks} notes={notes} activeNoteId={focusedNoteId} />
                </div>)}
              </section>
            : <section className="bilingual bi-columns" aria-label="双语对照">
                <div className="min-w-0"><h2 className="bi-col-title">{translationLabel}</h2><TextBody blocks={translationBlocks} lang={entry.translation_target_lang || target} code={sourceBlocks} notes={notes} activeNoteId={focusedNoteId} /></div>
                <div className="min-w-0 bi-en-col" lang="en"><h2 className="bi-col-title">原文 · English</h2>{original}</div>
              </section>)}
        </article>
      </div>

      {/* 划词悬浮栏：颜色高亮 + 写注释 + 问 AI */}
      {selDraft && (
        <div
          ref={popoverRef}
          className={`note-popover ${selDraft.below ? 'is-below' : ''} ${selDraft.composing ? 'is-composing' : ''}`}
          style={{ left: selDraft.x, top: selDraft.y }}
          role="dialog"
          aria-label="高亮与注释"
        >
          <div className="note-popover-bar">
            <div className="note-swatches" role="group" aria-label="选择高亮颜色">
              {NOTE_COLORS.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  disabled={noteSaving}
                  onMouseDown={(ev) => ev.preventDefault()}
                  onClick={() => {
                    if (selDraft.composing) {
                      setSelDraft((cur) => (cur ? { ...cur, color: c.id } : null))
                    } else {
                      void saveNewHighlight(c.id, '')
                    }
                  }}
                  className={`note-swatch-btn ${selDraft.color === c.id ? 'is-active' : ''}`}
                  style={{ '--hl-dot': c.dot } as React.CSSProperties}
                  title={selDraft.composing ? c.label : `${c.label}高亮`}
                  aria-label={`${c.label}高亮`}
                />
              ))}
            </div>
            <span className="note-popover-sep" />
            <button
              type="button"
              onMouseDown={(ev) => ev.preventDefault()}
              onClick={() => setSelDraft((cur) => (cur ? { ...cur, composing: !cur.composing } : null))}
              className={`note-popover-act ${selDraft.composing ? 'is-active' : ''}`}
            >
              <Icon name="edit" size={13} />
              <span>写注释</span>
            </button>
            {onAskAI && (
              <button
                type="button"
                onMouseDown={(ev) => ev.preventDefault()}
                onClick={() => {
                  const q = selDraft.quote
                  setSelDraft(null)
                  onAskAI(q)
                }}
                className="note-popover-act"
              >
                <Icon name="sparkles" size={13} />
                <span>问 AI</span>
              </button>
            )}
            <button
              type="button"
              onMouseDown={(ev) => ev.preventDefault()}
              onClick={() => {
                void navigator.clipboard?.writeText(selDraft.quote).catch(() => undefined)
                setSelDraft(null)
              }}
              className="note-popover-act"
              title="复制选中内容"
            >
              <Icon name="copy" size={13} />
            </button>
          </div>

          {selDraft.composing && (
            <form
              className="note-popover-editor"
              onSubmit={(ev) => {
                ev.preventDefault()
                void saveNewHighlight(selDraft.color, selDraft.note)
              }}
            >
              <p className={`note-popover-quote hl-${selDraft.color}`}>{selDraft.quote}</p>
              <textarea
                value={selDraft.note}
                onChange={(e) => setSelDraft((cur) => (cur ? { ...cur, note: e.target.value } : null))}
                onKeyDown={(e) => {
                  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                    e.preventDefault()
                    void saveNewHighlight(selDraft.color, selDraft.note)
                  }
                }}
                rows={3}
                placeholder="写下你对这段话的想法…（Ctrl/⌘+Enter 保存）"
                autoFocus
              />
              <div className="note-popover-footer">
                <button type="button" className="note-btn-ghost" onClick={() => setSelDraft(null)}>取消</button>
                <button type="submit" disabled={noteSaving} className="note-btn-primary">
                  {noteSaving ? '保存中…' : '保存高亮与注释'}
                </button>
              </div>
            </form>
          )}
        </div>
      )}

      {/* 点击已有高亮弹出的编辑/删除悬浮框 */}
      {activeHl && (
        <div
          ref={popoverRef}
          className={`note-popover is-composing ${activeHl.below ? 'is-below' : ''}`}
          style={{ left: activeHl.x, top: activeHl.y }}
          role="dialog"
          aria-label="编辑高亮与注释"
        >
          <div className="note-popover-bar">
            <div className="note-swatches" role="group" aria-label="修改高亮颜色">
              {NOTE_COLORS.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  disabled={noteSaving}
                  onClick={() => {
                    setActiveHl((cur) => (cur ? { ...cur, draftColor: c.id } : null))
                    void saveExistingHighlight(c.id, activeHl.draftNote, false)
                  }}
                  className={`note-swatch-btn ${activeHl.draftColor === c.id ? 'is-active' : ''}`}
                  style={{ '--hl-dot': c.dot } as React.CSSProperties}
                  title={`切换为${c.label}`}
                />
              ))}
            </div>
            <span className="note-popover-sep" />
            {onAskAI && (
              <button
                type="button"
                onClick={() => {
                  const q = activeHl.note.quote
                  setActiveHl(null)
                  onAskAI(q)
                }}
                className="note-popover-act"
              >
                <Icon name="sparkles" size={13} />
                <span>问 AI</span>
              </button>
            )}
            <button
              type="button"
              disabled={noteSaving}
              onClick={() => void deleteExistingHighlight(activeHl.note.id)}
              className="note-popover-act text-accent"
              title="删除这条高亮和笔记"
            >
              <Icon name="trash" size={13} />
              <span>删除</span>
            </button>
          </div>
          <form
            className="note-popover-editor"
            onSubmit={(ev) => {
              ev.preventDefault()
              void saveExistingHighlight(activeHl.draftColor, activeHl.draftNote, true)
            }}
          >
            <p className={`note-popover-quote hl-${activeHl.draftColor}`}>{activeHl.note.quote}</p>
            <textarea
              value={activeHl.draftNote}
              onChange={(e) => setActiveHl((cur) => (cur ? { ...cur, draftNote: e.target.value } : null))}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                  e.preventDefault()
                  void saveExistingHighlight(activeHl.draftColor, activeHl.draftNote, true)
                }
              }}
              rows={3}
              placeholder="添加或修改你的想法…（Ctrl/⌘+Enter 保存）"
              autoFocus
            />
            <div className="note-popover-footer">
              <button type="button" className="note-btn-ghost" onClick={() => setActiveHl(null)}>关闭</button>
              <button type="submit" disabled={noteSaving} className="note-btn-primary">
                {noteSaving ? '保存中…' : '保存注释'}
              </button>
            </div>
          </form>
        </div>
      )}
    </section>
  )
}
