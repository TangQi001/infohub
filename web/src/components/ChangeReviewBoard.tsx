// 运营日报里的「修改报告」看板：自动修复流程每发一个版本放一篇，逐个 issue 看效果、点验收或打回。
// 验收 / 打回的结论由自动修复流程下一轮同步回 GitHub（关 issue / 按意见返工）。
import { useCallback, useEffect, useState } from 'react'
import { changeReviewsApi, type Review, type ReviewBoard, type ReviewStatus } from '../lib/changeReviewsApi'

const STATUS: Record<ReviewStatus, string> = { pending: '待验收', accepted: '已验收', rejected: '已打回', superseded: '已有新版本' }
const TONE: Record<ReviewStatus, string> = { pending: 'selected', accepted: 'published', rejected: 'failed', superseded: 'skipped' }

function ReviewCard({ review, busy, onAct }: { review: Review; busy: boolean; onAct: (r: Review, a: 'accept' | 'reject' | 'undo', note?: string) => Promise<boolean> }) {
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const locked = review.synced_at != null
  return <article className={`tt-card cr-card is-${review.status}`}>
    <header className="tt-card-top">
      <span className="tt-rank">#{review.issue}</span>
      <span className="tt-hot">{review.release}</span>
      <span className={`tt-status tt-status-${TONE[review.status]}`}>{STATUS[review.status]}{locked && review.status === 'accepted' ? ' · issue 已关闭' : ''}{locked && review.status === 'rejected' ? ' · 返工中' : ''}</span>
    </header>
    <h3 className="tt-title">{review.url ? <a href={review.url} target="_blank" rel="noopener noreferrer">{review.title}</a> : review.title}</h3>
    {review.summary && <section className="cr-sec"><h4>改了什么</h4><p>{review.summary}</p></section>}
    {review.understanding && <section className="cr-sec"><h4>我是这样理解需求的</h4><p>{review.understanding}</p></section>}
    {(review.verify || review.verify_url) && <section className="cr-sec cr-verify"><h4>去哪看效果</h4>
      <p>{review.verify}{review.verify_url && <> <a href={review.verify_url} target="_blank" rel="noopener noreferrer">打开 ↗</a></>}</p></section>}
    {review.note && <p className={review.status === 'rejected' ? 'tt-error' : 'tt-soft'}>{review.status === 'rejected' ? '打回意见：' : '备注：'}{review.note}</p>}
    {rejecting && <div className="cr-reject">
      <textarea value={note} onChange={e => setNote(e.target.value)} rows={3} placeholder="哪里不对、想要什么效果（会作为返工要求）" autoFocus />
    </div>}
    {!locked && <footer className="tt-card-foot cr-foot">
      {review.status === 'pending' && !rejecting && <>
        <button className="tt-btn ghost" disabled={busy} onClick={() => setRejecting(true)}>打回</button>
        <button className="tt-btn primary" disabled={busy} onClick={() => void onAct(review, 'accept')}>验收</button>
      </>}
      {rejecting && <>
        <button className="tt-btn ghost" disabled={busy} onClick={() => { setRejecting(false); setNote('') }}>取消</button>
        <button className="tt-btn primary" disabled={busy || !note.trim()} onClick={() => void onAct(review, 'reject', note).then(ok => { if (ok) { setRejecting(false); setNote('') } })}>提交打回</button>
      </>}
      {(review.status === 'accepted' || review.status === 'rejected') && <button className="tt-btn" disabled={busy} onClick={() => void onAct(review, 'undo')}>撤回结论</button>}
    </footer>}
  </article>
}

export default function ChangeReviewBoard({ entryId }: { entryId: number }) {
  const [board, setBoard] = useState<ReviewBoard>()
  const [release, setRelease] = useState<string>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState<number>()

  const load = useCallback(async () => {
    try {
      setBoard(await changeReviewsApi.board(release ? { release } : { entryId }))
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [entryId, release])
  useEffect(() => { void load() }, [load])
  useEffect(() => { setRelease(undefined) }, [entryId])

  const act = async (r: Review, action: 'accept' | 'reject' | 'undo', note?: string) => {
    setBusy(r.id)
    try {
      await changeReviewsApi.act(r.id, action, note)
      await load()
      return true
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      return false
    } finally {
      setBusy(undefined)
    }
  }

  if (!board && !error) return <div className="tt-board"><p className="tt-loading">正在载入修改报告…</p></div>
  return <div className="tt-board">
    {board && <section className="cr-head">
      <div>
        <h2>{board.release} · {board.items.length} 个修改</h2>
        <p className="tt-soft">待验收 {board.counts.pending} · 已验收 {board.counts.accepted} · 已打回 {board.counts.rejected}。{board.flow}</p>
      </div>
      {board.releases.length > 1 && <label className="cr-pick">版本
        <select value={board.release} onChange={e => setRelease(e.target.value)}>
          {board.releases.map(r => <option key={r} value={r}>{r}</option>)}
        </select>
      </label>}
    </section>}
    {error && <p className="tt-error-bar" role="alert">{error}<button onClick={() => { setError(''); void load() }}>重试</button></p>}
    {board && <div className="cr-list">{board.items.map(r => <ReviewCard key={r.id} review={r} busy={busy === r.id} onAct={act} />)}</div>}
    {!!board?.queue.length && <section className="cr-queue">
      <h3>其他版本里还没验收的</h3>
      <div className="cr-list">{board.queue.map(r => <ReviewCard key={r.id} review={r} busy={busy === r.id} onAct={act} />)}</div>
    </section>}
  </div>
}
