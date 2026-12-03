import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import Modal from './Modal'

/**
 * 按快捷键弹出的「新建 GitHub Issue」。token 在服务端设置里，这里只管填标题和正文。
 * Ctrl/⌘ + Enter 提交；Esc 关闭（Modal 自带）。
 */
export default function IssueQuickCreate({ context, onClose, onOpenSettings }: {
  /** 当前页面和正在看的条目，勾选「附上当前页面」时拼进正文末尾。 */
  context: string
  onClose: () => void
  onOpenSettings: () => void
}) {
  const [info, setInfo] = useState<{ configured: boolean; repo: string } | null>(null)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [withContext, setWithContext] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<{ number: number; url: string } | null>(null)
  const titleRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    api.githubIssueStatus().then(setInfo).catch((e: Error) => setError(e.message))
  }, [])
  useEffect(() => { if (info?.configured) titleRef.current?.focus() }, [info])

  const submit = async () => {
    if (busy || !title.trim()) return
    setBusy(true)
    setError(null)
    try {
      const text = withContext && context ? `${body.trimEnd()}\n\n---\n${context}` : body
      setDone(await api.createGithubIssue({ title: title.trim(), body: text.trim() }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const reset = () => { setDone(null); setTitle(''); setBody(''); setError(null) }

  return (
    <Modal labelId="issue-quick-title" onClose={onClose}>
      <div className="grid gap-4 p-6">
        <div className="flex items-center justify-between gap-3">
          <h2 id="issue-quick-title" className="text-base font-semibold">新建 GitHub Issue</h2>
          {info?.repo && <span className="truncate rounded-full border border-line px-2 py-0.5 text-xs text-ink-soft">{info.repo}</span>}
        </div>

        {!info && !error && <p className="text-sm text-ink-soft">加载中…</p>}

        {info && !info.configured && (
          <div className="grid gap-3 text-sm">
            <p>还没有填写 GitHub Access Token（或仓库格式不对），填好后才能直接发布 Issue。</p>
            <div className="flex gap-2">
              <button className="rounded-md bg-accent px-3 py-1.5 text-white" onClick={() => { onClose(); onOpenSettings() }}>去设置</button>
              <button className="rounded-md border border-line px-3 py-1.5" onClick={onClose}>取消</button>
            </div>
          </div>
        )}

        {info?.configured && done && (
          <div className="grid gap-3 text-sm">
            <p>已创建 Issue <a className="text-accent underline" href={done.url} target="_blank" rel="noopener noreferrer">#{done.number}</a></p>
            <div className="flex gap-2">
              <button className="rounded-md bg-accent px-3 py-1.5 text-white" onClick={onClose}>完成</button>
              <button className="rounded-md border border-line px-3 py-1.5" onClick={reset}>再建一个</button>
            </div>
          </div>
        )}

        {info?.configured && !done && (
          <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); void submit() }}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void submit() } }}>
            <label className="feed-dialog-field">标题
              <input ref={titleRef} value={title} maxLength={256} onChange={(e) => setTitle(e.target.value)} placeholder="一句话说清问题或想法" />
            </label>
            <label className="feed-dialog-field">内容（可选，支持 Markdown）
              <textarea rows={7} value={body} onChange={(e) => setBody(e.target.value)}
                className="w-full resize-y rounded-lg border border-line bg-surface px-3 py-2.5 text-[13px] text-ink" />
            </label>
            {context && (
              <label className="flex items-start gap-2 text-xs text-ink-soft">
                <input type="checkbox" className="mt-0.5" checked={withContext} onChange={(e) => setWithContext(e.target.checked)} />
                <span className="min-w-0 break-all">附上当前页面信息：{context.replace(/\n/g, ' · ')}</span>
              </label>
            )}
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs text-ink-soft">Ctrl / ⌘ + Enter 发布</span>
              <div className="flex gap-2">
                <button type="button" className="rounded-md border border-line px-3 py-1.5 text-sm" onClick={onClose}>取消</button>
                <button type="submit" disabled={busy || !title.trim()} className="rounded-md bg-accent px-3 py-1.5 text-sm text-white disabled:opacity-50">{busy ? '发布中…' : '发布 Issue'}</button>
              </div>
            </div>
          </form>
        )}

        {error && <p role="alert" className="text-sm text-accent">{error}</p>}
      </div>
    </Modal>
  )
}
