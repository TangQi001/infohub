import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'

/**
 * 反馈 Issue 的后台发布（issue #6）：点「发布」后输入框立刻收起，上传截图、建 Issue 在后台做，
 * 这里只负责把结果通知出来——成功给链接，失败给原因和「重试」。
 */
export interface IssuePayload { title: string; body: string; screenshot?: string }

export interface IssueNotice {
  kind: 'running' | 'done' | 'failed'
  text: string
  url?: string
  /** 失败时留着原内容，点重试再发一次。 */
  payload?: IssuePayload
}

const POLL_MS = 1200
const GIVE_UP_MS = 3 * 60 * 1000

export function useIssueJobs() {
  const [notice, setNotice] = useState<IssueNotice | null>(null)
  const alive = useRef(true)
  const hideTimer = useRef<number | undefined>(undefined)
  useEffect(() => () => { alive.current = false; window.clearTimeout(hideTimer.current) }, [])

  const show = useCallback((n: IssueNotice | null) => {
    window.clearTimeout(hideTimer.current)
    setNotice(n)
    if (n && n.kind === 'done') hideTimer.current = window.setTimeout(() => setNotice(null), 12_000)
  }, [])

  const queue = useCallback(async (payload: IssuePayload) => {
    show({ kind: 'running', text: '已提交，正在后台创建 Issue…' })
    const fail = (why: string) => { if (alive.current) show({ kind: 'failed', text: `Issue 没创建成功：${why}`, payload }) }
    let job: { id: string; status: string }
    try {
      job = await api.createGithubIssueAsync(payload)
    } catch (e) {
      fail((e as Error).message)
      return
    }
    const started = Date.now()
    while (alive.current) {
      if (job.status === 'done') {
        const r = (job as unknown as { result: { number: number; url: string; screenshot_error?: string } }).result
        show({ kind: 'done', url: r.url, text: `已创建 Issue #${r.number}${r.screenshot_error ? `（截图没传上去：${r.screenshot_error}）` : ''}` })
        return
      }
      if (job.status === 'failed') { fail((job as unknown as { error: string }).error); return }
      if (Date.now() - started > GIVE_UP_MS) { fail('等了 3 分钟还没有结果，请到 GitHub 上看看是否已经建好'); return }
      await new Promise((r) => window.setTimeout(r, POLL_MS))
      try {
        job = await api.githubIssueJob(job.id)
      } catch (e) {
        fail((e as Error).message)
        return
      }
    }
  }, [show])

  return { notice, queue, dismiss: () => show(null) }
}
