import type { IssueNotice as Notice, IssuePayload } from '../lib/issueJobs'

/** 反馈 Issue 后台发布的进度 / 结果提示（右下角）。成功给链接，失败给原因和「重试」。 */
export default function IssueNotice({ notice, onRetry, onDismiss }: {
  notice: Notice | null
  onRetry: (payload: IssuePayload) => void
  onDismiss: () => void
}) {
  if (!notice) return null
  return (
    <div role="status" aria-live="polite" data-issue-notice={notice.kind}
      className="fixed bottom-6 right-6 z-50 flex max-w-[min(360px,calc(100vw-28px))] items-start gap-3 rounded-xl border border-line bg-surface px-4 py-3 text-sm text-ink shadow-lg">
      <div className="min-w-0 flex-1">
        <p className={notice.kind === 'failed' ? 'text-accent' : ''}>{notice.text}</p>
        {notice.url && <a className="text-accent underline" href={notice.url} target="_blank" rel="noopener noreferrer">打开 Issue</a>}
        {notice.kind === 'failed' && notice.payload && (
          <button className="mt-1 underline" onClick={() => onRetry(notice.payload!)}>重试</button>
        )}
      </div>
      {notice.kind !== 'running' && <button aria-label="关闭" className="text-ink-soft" onClick={onDismiss}>×</button>}
    </div>
  )
}
