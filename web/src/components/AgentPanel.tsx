import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { agentChat, api, type AgentEvent } from '../lib/api'
import Icon from './Icon'

/**
 * 右侧的 AI 助手（2026-12-03）。后端是 api/agent.py（PydanticAI + 和 MCP 共用的 InfoHub 工具），
 * 能找订阅源、订阅、建分组、自动分组、读文章、调任意接口。每一步工具调用边做边显示。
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

const SUGGESTIONS: Record<string, string[]> = {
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
  default: [
    '今天有哪些值得看的 AI 新闻？',
    '帮我找几个中文的前端技术博客并订阅',
    'InfoHub 有哪些接口可以调用？',
  ],
}

function argSummary(args: Record<string, unknown>): string {
  const pick = ['query', 'name', 'folder', 'url', 'entry_id', 'feed_id', 'path', 'keyword', 'day']
  const parts = pick.filter((k) => args[k] !== undefined && args[k] !== '').map((k) => String(args[k]))
  if (Array.isArray(args.feed_ids)) parts.push(`${args.feed_ids.length} 个渠道`)
  if (args.method) parts.unshift(String(args.method))
  return parts.join(' · ').slice(0, 80)
}

export default function AgentPanel({ page, onMutated, onClose }: {
  page: string
  onMutated: () => void
  onClose: () => void
}) {
  const [turns, setTurns] = useState<Turn[]>(memory)
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<{ model: string; available: boolean } | null>(null)
  const abort = useRef<AbortController | null>(null)
  const scroller = useRef<HTMLDivElement>(null)

  useEffect(() => { memory = turns }, [turns])
  useEffect(() => {
    api.agentStatus().then((s) => setStatus({ model: s.model, available: s.available })).catch(() => setStatus(null))
  }, [])
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: 'smooth' })
  }, [turns])

  const patchLast = (fn: (t: Turn) => Turn) =>
    setTurns((prev) => prev.map((t, i) => (i === prev.length - 1 ? fn(t) : t)))

  const send = async (text: string) => {
    const content = text.trim()
    if (!content || busy) return
    const history = [...turns.filter((t) => !t.pending), { role: 'user' as const, content }]
    setTurns([...history, { role: 'assistant', content: '', steps: [], notes: [], pending: true }])
    setInput('')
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
      // 停掉了也可能已经改了一部分，刷新一下不亏。
      if (mutated || ctl.signal.aborted) onMutated()
    }
  }

  const suggestions = SUGGESTIONS[page] ?? SUGGESTIONS.default
  return (
    <aside className="agent-panel" aria-label="AI 助手">
      <header className="agent-panel-head">
        <span className="agent-panel-mark"><Icon name="sparkles" size={15} /></span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold">AI 助手</p>
          <p className="truncate text-[11px] text-ink-soft" title={status?.model}>
            {status ? (status.available ? status.model : '模型不可用') : '　'}
          </p>
        </div>
        {turns.length > 0 && <button className="agent-icon-btn" disabled={busy} onClick={() => setTurns([])} title="新对话" aria-label="新对话"><Icon name="refresh" size={15} /></button>}
        <button className="agent-icon-btn" onClick={onClose} title="收起" aria-label="收起 AI 助手"><Icon name="close" size={16} /></button>
      </header>

      <div className="agent-panel-body" ref={scroller}>
        {status && !status.available && (
          <p className="agent-warning">
            AI 助手的模型现在用不了（{status.model || '没选模型'}）。到「设置 → 接口与 MCP → AI 助手」选一个支持工具调用的模型，
            并确认它的供应商在「AI 供应商」里是启用的、填了 key。
          </p>
        )}
        {turns.length === 0 && (
          <div className="agent-empty">
            <p>我可以直接帮你操作 InfoHub：从 8000+ 订阅源里挑源、订阅、建分组、自动分组、读文章、调用任意接口。</p>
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

      <form className="agent-input" onSubmit={(e) => { e.preventDefault(); void send(input) }}>
        <textarea
          value={input}
          rows={2}
          placeholder="让 AI 帮你找源、订阅、分组…（Enter 发送，Shift+Enter 换行）"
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
    // 第一行无条件收进来：否则一行「| 半截表格」既不算表格也进不了段落，会死循环。
    const para: string[] = [lines[i++]]
    while (i < lines.length && lines[i].trim() && !/^\s*(\||[-*]\s|\d+\.\s|#{1,4}\s)/.test(lines[i])) {
      para.push(lines[i])
      i++
    }
    blocks.push(<p key={i}>{para.map((p, j) => <Fragment key={j}>{j > 0 && <br />}{inline(p)}</Fragment>)}</p>)
  }
  return <div className="agent-md">{blocks}</div>
}
