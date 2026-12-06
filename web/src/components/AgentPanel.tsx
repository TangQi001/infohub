import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { agentChat, api, type AgentContext, type AgentEvent } from '../lib/api'
import Icon from './Icon'

/**
 * 右侧的全局 AI Agent 助手（2026-12-03；2026-12-06 升级为上下文感知 Agent）。
 * 后端是 api/agent.py（PydanticAI + 和 MCP 共用的 InfoHub 工具），默认知道用户当前打开的分组、
 * 订阅源、正在阅读的文章或日报，能够直接调用笔记、分组日报、订阅、视频制作、发布以及任意 InfoHub 接口。
 * 对话存在模块级变量里：切页面、收起再打开都还在，刷新网页才清空。
 */

interface Step {
  id: string
  title: string
  name: string
  args: Record<string, unknown>
  state: 'run' | 'ok' | 'fail'
  preview?: string
}

interface Turn {
  role: 'user' | 'assistant'
  content: string
  steps?: Step[]
  notes?: string[]
  error?: string
  pending?: boolean
}

let memory: Turn[] = []

const PAGE_SUGGESTIONS: Record<string, string[]> = {
  rss: [
    '推荐 10 个高质量的 AI 订阅源，先列给我看',
    '把未分组的订阅按主题自动分组',
    '找出抓取报错的订阅源，告诉我原因',
    '订阅 GitHub 上 Python 的每日趋势，放进「科技」',
  ],
  sources: [
    '整理一下我的分组：哪些分组太碎可以合并？',
    '把未分组的渠道按主题自动分组',
    '列出最近一周没有新内容的订阅源',
  ],
  starred_notes: [
    '帮我整理最近的划线笔记，提炼出 3 个可以写作的选题',
    '汇总我所有绿色和黄色高亮的核心想法',
    '按主题帮我归类最近的阅读笔记',
  ],
  default: [
    '今天有哪些值得看的重要内容？',
    '帮我找几个高质量的 AI / 技术订阅源并加入合适分组',
    '查看我最近的笔记和收藏，总结重点',
    '你都能帮我操作 InfoHub 的哪些功能？',
  ],
}

function argSummary(args: Record<string, unknown>): string {
  const pick = ['query', 'name', 'folder', 'url', 'entry_id', 'feed_id', 'folder_id', 'note_id', 'path', 'keyword', 'day', 'digest_date']
  const parts = pick.filter((k) => args[k] !== undefined && args[k] !== '').map((k) => String(args[k]))
  if (Array.isArray(args.feed_ids)) parts.push(`${args.feed_ids.length} 个渠道`)
  if (args.method) parts.unshift(String(args.method))
  return parts.join(' · ').slice(0, 80)
}

export default function AgentPanel({
  page,
  context,
  selectedQuote,
  onClearQuote,
  onMutated,
  onClose,
}: {
  page: string
  context?: AgentContext
  selectedQuote?: string | null
  onClearQuote?: () => void
  onMutated: () => void
  onClose: () => void
}) {
  const [turns, setTurns] = useState<Turn[]>(memory)
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<{ model: string; available: boolean; toolCount: number } | null>(null)
  const abort = useRef<AbortController | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => { memory = turns }, [turns])
  useEffect(() => {
    api.agentStatus()
      .then((s) => setStatus({ model: s.model, available: s.available, toolCount: s.tools?.length ?? 0 }))
      .catch(() => setStatus(null))
  }, [])
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: 'smooth' })
  }, [turns])
  useEffect(() => {
    if (selectedQuote) inputRef.current?.focus()
  }, [selectedQuote])

  const patchLast = (fn: (t: Turn) => Turn) =>
    setTurns((prev) => prev.map((t, i) => (i === prev.length - 1 ? fn(t) : t)))

  const send = async (text: string) => {
    const content = text.trim()
    if (!content || busy) return
    const quoteToSend = selectedQuote?.trim() || undefined
    const fullContext: AgentContext | undefined = context || quoteToSend
      ? { ...context, ...(quoteToSend ? { selected_quote: quoteToSend } : {}) }
      : undefined
    const displayContent = quoteToSend ? `> ${quoteToSend.slice(0, 160)}${quoteToSend.length > 160 ? '…' : ''}\n\n${content}` : content
    const history = [...turns.filter((t) => !t.pending), { role: 'user' as const, content: displayContent }]
    setTurns([...history, { role: 'assistant', content: '', steps: [], notes: [], pending: true }])
    setInput('')
    if (quoteToSend) onClearQuote?.()
    setBusy(true)
    const ctl = new AbortController()
    abort.current = ctl
    let mutated = false
    const onEvent = (ev: AgentEvent) => {
      if (ev.type === 'tool_call') {
        patchLast((t) => ({ ...t, steps: [...(t.steps ?? []), { id: ev.id, title: ev.title, name: ev.name, args: ev.args, state: 'run' }] }))
      } else if (ev.type === 'tool_result') {
        patchLast((t) => ({ ...t, steps: (t.steps ?? []).map((s) => (s.id === ev.id ? { ...s, state: ev.ok ? 'ok' : 'fail', preview: ev.preview } : s)) }))
      } else if (ev.type === 'note') {
        patchLast((t) => ({ ...t, notes: [...(t.notes ?? []), ev.content] }))
      } else if (ev.type === 'text') {
        patchLast((t) => ({ ...t, content: ev.content }))
      } else if (ev.type === 'error') {
        patchLast((t) => ({ ...t, error: ev.message }))
      } else if (ev.type === 'done') {
        mutated = ev.mutated
      }
    }
    try {
      await agentChat({
        page,
        context: fullContext,
        // 只把文字发回去：工具调用的细节不进历史，省 token。
        messages: history.slice(-20).map((t) => ({ role: t.role, content: t.content || (t.error ? `（上次出错：${t.error}）` : '') })),
      }, onEvent, ctl.signal)
    } catch (err) {
      if (!ctl.signal.aborted) patchLast((t) => ({ ...t, error: err instanceof Error ? err.message : String(err) }))
      else patchLast((t) => ({ ...t, error: '已停止' }))
    } finally {
      patchLast((t) => ({ ...t, pending: false, steps: (t.steps ?? []).map((s) => (s.state === 'run' ? { ...s, state: 'fail' } : s)) }))
      setBusy(false)
      abort.current = null
      if (mutated || ctl.signal.aborted) onMutated()
    }
  }

  const contextTags = useMemo(() => {
    const tags: { icon: 'folder' | 'rss' | 'file' | 'sparkles'; label: string }[] = []
    if (context?.folder_name) tags.push({ icon: 'folder', label: context.folder_name })
    if (context?.feed_title && !context.entry_title) tags.push({ icon: 'rss', label: context.feed_title })
    if (context?.digest_date) tags.push({ icon: 'sparkles', label: `分组日报 ${context.digest_date}` })
    if (context?.entry_title) tags.push({ icon: 'file', label: context.entry_title })
    return tags
  }, [context])

  const suggestions = useMemo(() => {
    if (context?.entry_id) {
      return [
        '用 3 条要点总结当前这篇文章的核心观点',
        '帮我把这篇文章最关键的一段记为高亮笔记并写上批注',
        '把这篇文章排进 CreateHub 做成视频',
        '这篇文章和本分组里的其他内容有什么关联？',
      ]
    }
    if (context?.digest_id) {
      return [
        '基于这篇分组日报，提炼最值得深挖的 2 个话题',
        '把日报里最重要的一条做成视频素材',
        '帮我给这个分组再找几个补充订阅源',
      ]
    }
    if (context?.folder_name) {
      return [
        `总结「${context.folder_name}」分组今天最重要的动态`,
        `帮我为「${context.folder_name}」开启并生成今日 AI 日报`,
        `帮我给「${context.folder_name}」推荐几个优质订阅源`,
        '查看我最近的划线笔记并整理要点',
      ]
    }
    return PAGE_SUGGESTIONS[page] ?? PAGE_SUGGESTIONS.default
  }, [context, page])

  return (
    <aside className="agent-panel" aria-label="AI 助手">
      <header className="agent-panel-head">
        <span className="agent-panel-mark"><Icon name="sparkles" size={15} /></span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold">InfoHub AI 助手</p>
          <p className="truncate text-[11px] text-ink-soft" title={status?.model}>
            {status
              ? (status.available
                ? `${status.model}${status.toolCount ? ` · ${status.toolCount} 项接口能力` : ''}`
                : '模型不可用')
              : '　'}
          </p>
        </div>
        {turns.length > 0 && <button className="agent-icon-btn" disabled={busy} onClick={() => setTurns([])} title="新对话" aria-label="新对话"><Icon name="refresh" size={15} /></button>}
        <button className="agent-icon-btn" onClick={onClose} title="收起" aria-label="收起 AI 助手"><Icon name="close" size={16} /></button>
      </header>

      {contextTags.length > 0 && (
        <div className="agent-context-bar" title="AI 助手已自动感知你当前打开的分组与内容">
          <span className="agent-context-label">当前感知</span>
          <div className="agent-context-tags">
            {contextTags.map((tag, idx) => (
              <span key={idx} className="agent-context-pill">
                <Icon name={tag.icon} size={11} />
                <span>{tag.label}</span>
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="agent-panel-body" ref={scroller}>
        {status && !status.available && (
          <p className="agent-warning">
            AI 助手的模型现在用不了（{status.model || '没选模型'}）。到「设置 → 接口与 MCP → AI 助手」选一个支持工具调用的模型，
            并确认它的供应商在「AI 供应商」里是启用的、填了 key。
          </p>
        )}
        {turns.length === 0 && (
          <div className="agent-empty">
            <p>
              我已自动感知你当前打开的分组和内容，可以直接帮你问答、记笔记、开关和生成分组日报、添加订阅、做成视频、发布稿件，以及调用 InfoHub 全部开放接口。
            </p>
            <div className="agent-suggestions">
              {suggestions.map((s) => <button key={s} onClick={() => void send(s)} disabled={busy}>{s}</button>)}
            </div>
          </div>
        )}
        {turns.map((t, i) => t.role === 'user' ? (
          <div key={i} className="agent-user">{t.content}</div>
        ) : (
          <div key={i} className="agent-reply">
            {t.notes?.map((n, j) => <p key={j} className="agent-note">{n}</p>)}
            {(t.steps?.length ?? 0) > 0 && (
              <ul className="agent-steps">
                {t.steps!.map((s) => (
                  <li key={s.id} className={`is-${s.state}`} title={s.preview}>
                    <Icon name={s.state === 'run' ? 'spinner' : s.state === 'ok' ? 'ok' : 'fail'} size={13} className={s.state === 'run' ? 'animate-spin' : ''} />
                    <span className="agent-step-title">{s.title}</span>
                    <span className="agent-step-arg">{argSummary(s.args)}</span>
                  </li>
                ))}
              </ul>
            )}
            {t.pending && !t.content && <p className="agent-thinking"><span /><span /><span /></p>}
            {t.content && <Markdown text={t.content} />}
            {t.error && <p className="agent-error">{t.error}</p>}
          </div>
        ))}
      </div>

      {selectedQuote && (
        <div className="agent-quote-chip">
          <span className="min-w-0 flex-1 truncate">引用：「{selectedQuote}」</span>
          {onClearQuote && (
            <button type="button" onClick={onClearQuote} aria-label="清除引用" title="清除引用">
              <Icon name="close" size={12} />
            </button>
          )}
        </div>
      )}

      <form className="agent-input" onSubmit={(e) => { e.preventDefault(); void send(input) }}>
        <textarea
          ref={inputRef}
          value={input}
          rows={2}
          placeholder={context?.entry_title ? '针对当前文章提问，或让 AI 记笔记、做视频…' : '向 AI 提问，或直接操作订阅、笔记、日报、视频与发布…'}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send(input)
            }
          }}
        />
        {busy ? (
          <button type="button" className="agent-send" onClick={() => abort.current?.abort()} title="停止" aria-label="停止"><Icon name="stop" size={14} /></button>
        ) : (
          <button type="submit" className="agent-send" disabled={!input.trim()} title="发送" aria-label="发送"><Icon name="send" size={15} /></button>
        )}
      </form>
    </aside>
  )
}

// ---------------------------------------------------------------- 极简 Markdown
// 只认模型常用的那几样：段落、列表、表格、粗体、行内代码、链接。不用 innerHTML，不担心注入。
function inline(text: string): ReactNode[] {
  const out: ReactNode[] = []
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\((https?:\/\/[^)\s]+)\))/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index))
    const tok = m[0]
    if (tok.startsWith('**')) out.push(<strong key={m.index}>{tok.slice(2, -2)}</strong>)
    else if (tok.startsWith('`')) out.push(<code key={m.index}>{tok.slice(1, -1)}</code>)
    else {
      const label = tok.slice(1, tok.indexOf(']'))
      out.push(<a key={m.index} href={m[2]} target="_blank" rel="noreferrer">{label}</a>)
    }
    last = m.index + tok.length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r/g, '').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    if (/^\s*\|.*\|\s*$/.test(line)) {
      const rows: string[][] = []
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        if (!/^\s*\|[\s:|-]+\|\s*$/.test(lines[i])) rows.push(lines[i].trim().slice(1, -1).split('|').map((c) => c.trim()))
        i++
      }
      const [head, ...body] = rows
      blocks.push(
        <div key={i} className="agent-table"><table>
          <thead><tr>{head?.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr></thead>
          <tbody>{body.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody>
        </table></div>,
      )
      continue
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line)
      const items: string[] = []
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*([-*]|\d+\.)\s+/, ''))
        i++
      }
      const L = ordered ? 'ol' : 'ul'
      blocks.push(<L key={i}>{items.map((it, j) => <li key={j}>{inline(it)}</li>)}</L>)
      continue
    }
    if (/^#{1,4}\s/.test(line)) {
      blocks.push(<p key={i} className="agent-h">{inline(line.replace(/^#+\s*/, ''))}</p>)
      i++
      continue
    }
    const para: string[] = [lines[i++]]
    while (i < lines.length && lines[i].trim() && !/^\s*(\||[-*]\s|\d+\.\s|#{1,4}\s)/.test(lines[i])) {
      para.push(lines[i])
      i++
    }
    blocks.push(<p key={i}>{para.map((p, j) => <Fragment key={j}>{j > 0 && <br />}{inline(p)}</Fragment>)}</p>)
  }
  return <div className="agent-md">{blocks}</div>
}
