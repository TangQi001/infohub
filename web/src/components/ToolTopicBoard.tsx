// 运营日报里的「热点工具选题」看板：筛选 → 看方案 → 选这个（可附补充要求）。
// 选中后本机 tool-scout 每 30 分钟取一次，用 Claude 生成工具并上架到 dbuddy工作台，状态回写到这里。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { toolTopicsApi, type Board, type Topic, type TopicStatus } from '../lib/toolTopicsApi'
import { usePlugins } from '../lib/plugins'

const SOURCE: Record<string, { label: string; tone: string }> = {
  douyin: { label: '抖音', tone: 'douyin' },
  xhs: { label: '小红书', tone: 'xhs' },
  github: { label: 'GitHub', tone: 'github' },
}
const PLACEMENT: Record<string, string> = { site: '网站工具', both: '网站→配置台', console: '配置台工具' }
const STATUS: Record<TopicStatus, string> = {
  proposed: '候选', selected: '排队中', building: '生成中', published: '已上线', failed: '没做成', skipped: '已跳过',
}
const SORTS = [
  { id: 'rank', label: '推荐顺序' },
  { id: 'heat', label: '最热' },
  { id: 'appeal', label: '最吸引人' },
  { id: 'feasibility', label: '最好做' },
] as const
type SortId = typeof SORTS[number]['id']

const score = (t: Topic, k: 'heat' | 'appeal' | 'feasibility') => Math.max(0, Math.min(5, Number(t.plan.scores?.[k]) || 0))
const total = (t: Topic) => score(t, 'heat') + score(t, 'appeal') + score(t, 'feasibility')
// 没有结果地址时，按插件配置里的 share_url_template（设置 → 系统 → 插件 → 工具选题 → 配置）拼，{slug} 换成选题 slug。
let shareTemplate = ''
const toolUrl = (t: Topic) => t.result?.webUrl || t.result?.url || (shareTemplate ? shareTemplate.replace('{slug}', encodeURIComponent(t.slug)) : '')

function Meter({ label, value }: { label: string; value: number }) {
  return <span className="tt-meter" title={`${label} ${value}/5`}>
    <span className="tt-meter-label">{label}</span>
    <span className="tt-meter-bar">{[1, 2, 3, 4, 5].map(i => <i key={i} className={i <= value ? 'on' : ''} />)}</span>
  </span>
}

function SourceBadge({ topic }: { topic: Topic }) {
  const s = SOURCE[topic.plan.hot?.source || ''] || { label: topic.plan.hot?.source || '热点', tone: 'other' }
  return <span className={`tt-src tt-src-${s.tone}`}>{s.label}</span>
}

function StatusPill({ status }: { status: TopicStatus }) {
  return <span className={`tt-status tt-status-${status}`}>{status === 'building' && <span className="tt-spin" aria-hidden />}{STATUS[status]}</span>
}

function Actions({ topic, busy, onAct, compact }: { topic: Topic; busy: boolean; onAct: (t: Topic, a: 'select' | 'unselect' | 'skip' | 'retry') => void; compact?: boolean }) {
  switch (topic.status) {
    case 'proposed':
      return <>{!compact && <button className="tt-btn ghost" disabled={busy} onClick={e => { e.stopPropagation(); onAct(topic, 'skip') }}>不做</button>}
        <button className="tt-btn primary" disabled={busy} onClick={e => { e.stopPropagation(); onAct(topic, 'select') }}>选这个</button></>
    case 'skipped':
      return <button className="tt-btn" disabled={busy} onClick={e => { e.stopPropagation(); onAct(topic, 'select') }}>改主意，选这个</button>
    case 'selected':
      return <button className="tt-btn" disabled={busy} onClick={e => { e.stopPropagation(); onAct(topic, 'unselect') }}>撤回</button>
    case 'building':
      return <span className="tt-hint">正在生成，做完自动上架</span>
    case 'published':
      return <a className="tt-btn primary" href={toolUrl(topic)} target="_blank" rel="noopener noreferrer" onClick={e => e.stopPropagation()}>打开工具 ↗</a>
    case 'failed':
      return <button className="tt-btn primary" disabled={busy} onClick={e => { e.stopPropagation(); onAct(topic, 'retry') }}>重做</button>
  }
}

function TopicCard({ topic, busy, onOpen, onAct }: { topic: Topic; busy: boolean; onOpen: () => void; onAct: (t: Topic, a: 'select' | 'unselect' | 'skip' | 'retry') => void }) {
  const p = topic.plan
  return <article className={`tt-card is-${topic.status}`} onClick={onOpen} tabIndex={0} onKeyDown={e => { if (e.key === 'Enter') onOpen() }}>
    <header className="tt-card-top">
      <span className="tt-rank">{String(topic.rank).padStart(2, '0')}</span>
      <SourceBadge topic={topic} />
      <span className="tt-hot" title={p.hot?.title}>{p.hot?.title || '热点'}</span>
      {topic.status !== 'proposed' && <StatusPill status={topic.status} />}
    </header>
    <h3 className="tt-title">{topic.title}</h3>
    {p.tagline && <p className="tt-tagline">{p.tagline}</p>}
    {p.audience && <p className="tt-aud"><span>给谁用</span>{p.audience}</p>}
    {!!p.modules?.length && <ul className="tt-mods">{p.modules.slice(0, 5).map(m => <li key={m.name}>{m.name}</li>)}</ul>}
    <footer className="tt-card-foot">
      <span className="tt-meters">
        <Meter label="热度" value={score(topic, 'heat')} />
        <Meter label="吸引" value={score(topic, 'appeal')} />
        <Meter label="好做" value={score(topic, 'feasibility')} />
      </span>
      <span className="tt-actions"><Actions topic={topic} busy={busy} onAct={onAct} compact /></span>
    </footer>
    {topic.status === 'failed' && topic.error && <p className="tt-error">{topic.error}</p>}
  </article>
}

function Detail({ topic, busy, onClose, onAct }: { topic: Topic; busy: boolean; onClose: () => void; onAct: (t: Topic, a: 'select' | 'unselect' | 'skip' | 'retry', note?: string) => void }) {
  const p = topic.plan
  const [note, setNote] = useState(topic.note)
  useEffect(() => setNote(topic.note), [topic.id, topic.note])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  const canNote = topic.status === 'proposed' || topic.status === 'skipped' || topic.status === 'failed'
  return <div className="tt-overlay" onMouseDown={onClose}>
    <aside className="tt-drawer" role="dialog" aria-label={topic.title} onMouseDown={e => e.stopPropagation()}>
      <button className="tt-close" onClick={onClose} aria-label="关闭">×</button>
      <div className="tt-drawer-head">
        <div className="tt-drawer-tags"><SourceBadge topic={topic} />{p.placement && <span className="tt-tag">{PLACEMENT[p.placement] || p.placement}</span>}{p.category && <span className="tt-tag">{p.category}</span>}<StatusPill status={topic.status} /></div>
        <h2>{topic.title}</h2>
        {p.tagline && <p className="tt-drawer-tagline">{p.tagline}</p>}
        {p.hot?.title && <p className="tt-drawer-hot">来自热点「{p.hot.url ? <a href={p.hot.url} target="_blank" rel="noopener noreferrer">{p.hot.title}</a> : p.hot.title}」{p.hot.heat ? ` · ${p.hot.heat}` : ''}</p>}
      </div>
      <div className="tt-drawer-body">
        <div className="tt-meters big"><Meter label="热度" value={score(topic, 'heat')} /><Meter label="吸引" value={score(topic, 'appeal')} /><Meter label="好做" value={score(topic, 'feasibility')} /></div>
        {p.pitch && <section><h4>做成什么</h4><p>{p.pitch}</p></section>}
        {(p.audience || p.pain) && <section className="tt-two">
          {p.audience && <div><h4>给谁用</h4><p>{p.audience}</p></div>}
          {p.pain && <div><h4>现在有多麻烦</h4><p>{p.pain}</p></div>}
        </section>}
        {!!p.modules?.length && <section><h4>系统里有哪些模块</h4><ol className="tt-mod-list">{p.modules.map(m => <li key={m.name}><b>{m.name}</b>{m.desc && <span>{m.desc}</span>}</li>)}</ol></section>}
        {p.showcase && <section><h4>打开第一眼</h4><p>{p.showcase}</p></section>}
        {p.sampleData && <section><h4>预置的示例数据</h4><p>{p.sampleData}</p></section>}
        {!!p.hooks?.length && <section><h4>为什么让人想用</h4><ul className="tt-hooks">{p.hooks.map(h => <li key={h}>{h}</li>)}</ul></section>}
        {p.risk && <section><h4>边界和风险</h4><p className="tt-soft">{p.risk}</p></section>}
        {topic.status === 'failed' && topic.error && <section><h4>上次没做成的原因</h4><p className="tt-error">{topic.error}</p></section>}
        {topic.status === 'published' && <section><h4>成品</h4><p><a href={toolUrl(topic)} target="_blank" rel="noopener noreferrer">{toolUrl(topic)}</a></p></section>}
        {(canNote || topic.note) && <section>
          <h4>给生成的补充要求</h4>
          {canNote
            ? <textarea className="tt-note" value={note} onChange={e => setNote(e.target.value)} maxLength={1000} rows={4} placeholder="可选。比如：重点做「库存预警」，配色用暖色，示例数据用小红书博主的场景。" />
            : <p className="tt-soft">{topic.note}</p>}
        </section>}
      </div>
      <footer className="tt-drawer-foot">
        {topic.status === 'proposed' && <button className="tt-btn ghost" disabled={busy} onClick={() => onAct(topic, 'skip')}>不做</button>}
        {canNote
          ? <button className="tt-btn primary lg" disabled={busy} onClick={() => onAct(topic, topic.status === 'failed' ? 'retry' : 'select', note)}>{topic.status === 'failed' ? '按这个要求重做' : '选这个，开始做'}</button>
          : <Actions topic={topic} busy={busy} onAct={onAct} />}
      </footer>
    </aside>
  </div>
}

export default function ToolTopicBoard({ entryId }: { entryId: number }) {
  const plugin = usePlugins()?.find((p) => p.id === 'tool_topics')
  shareTemplate = String(plugin?.config?.share_url_template ?? '')
  const [board, setBoard] = useState<Board | null>(null)
  const [day, setDay] = useState<string | undefined>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [source, setSource] = useState('all')
  const [placement, setPlacement] = useState('all')
  const [sort, setSort] = useState<SortId>('rank')
  const [hideSkipped, setHideSkipped] = useState(true)
  const [openId, setOpenId] = useState<number | null>(null)

  const load = useCallback(async () => {
    try {
      const next = await toolTopicsApi.board(day ? { day } : { entryId })
      setBoard(next); setError('')
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
  }, [day, entryId])
  useEffect(() => { void load() }, [load])
  // 有在排队 / 在做的就每 20 秒刷一次，做完自动变成「打开工具」。
  const live = Boolean(board && [...board.topics, ...board.queue].some(t => t.status === 'selected' || t.status === 'building'))
  useEffect(() => {
    if (!live) return
    const timer = window.setInterval(() => { void load() }, 20_000)
    return () => window.clearInterval(timer)
  }, [live, load])

  const act = useCallback(async (topic: Topic, action: 'select' | 'unselect' | 'skip' | 'retry', note?: string) => {
    setBusy(true)
    try {
      const updated = await toolTopicsApi.act(topic.id, action, note)
      setBoard(b => b && { ...b, topics: b.topics.map(t => t.id === updated.id ? updated : t) })
      if (action === 'select' || action === 'retry') setOpenId(null)
      void load()
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }, [load])

  const topics = board?.topics || []
  const sourceCounts = useMemo(() => topics.reduce<Record<string, number>>((acc, t) => { const s = t.plan.hot?.source || 'other'; acc[s] = (acc[s] || 0) + 1; return acc }, {}), [topics])
  const shown = useMemo(() => {
    const list = topics.filter(t => (source === 'all' || t.plan.hot?.source === source)
      && (placement === 'all' || t.plan.placement === placement)
      && (!hideSkipped || t.status !== 'skipped'))
    const key = (t: Topic) => sort === 'rank' ? -t.rank : sort === 'heat' ? score(t, 'heat') * 100 + total(t) : sort === 'appeal' ? score(t, 'appeal') * 100 + total(t) : score(t, 'feasibility') * 100 + total(t)
    return [...list].sort((a, b) => key(b) - key(a))
  }, [topics, source, placement, sort, hideSkipped])
  const open = topics.find(t => t.id === openId) || board?.queue.find(t => t.id === openId) || null
  const c = board?.counts

  if (!board && !error) return <div className="tt-board"><p className="tt-loading">正在载入选题…</p></div>
  return <div className="tt-board">
    <section className="tt-hero">
      <div>
        <p className="tt-eyebrow">热点工具选题 · {board?.day}</p>
        <h2>今天做哪个？</h2>
        <p className="tt-lead">从抖音、小红书热榜和 GitHub Trending 里挑出来的工具方案。点开看完整方案，选中后自动生成，上架到 dbuddy工作台。</p>
      </div>
      <div className="tt-hero-side">
        {board && board.days.length > 1 && <label className="tt-day">换一天
          <select value={board.day} onChange={e => setDay(e.target.value)}>{board.days.map(d => <option key={d} value={d}>{d}</option>)}</select>
        </label>}
        {c && <dl className="tt-counts">
          <div><dt>候选</dt><dd>{c.proposed}</dd></div>
          <div><dt>排队 / 生成</dt><dd>{c.selected + c.building}</dd></div>
          <div><dt>已上线</dt><dd>{c.published}</dd></div>
        </dl>}
      </div>
    </section>
    {error && <p className="tt-error-bar" role="alert">{error}<button onClick={() => { setError(''); void load() }}>重试</button></p>}
    {!!board?.queue.length && <section className="tt-queue">
      <b>其他日子还在做的</b>
      {board.queue.map(t => <button key={t.id} onClick={() => setOpenId(t.id)}><StatusPill status={t.status} />{t.title}<small>{t.day}</small></button>)}
    </section>}
    <section className="tt-filters">
      <div className="tt-chips" role="group" aria-label="来源">
        <button className={source === 'all' ? 'on' : ''} onClick={() => setSource('all')}>全部 <em>{topics.length}</em></button>
        {Object.entries(sourceCounts).map(([s, n]) => <button key={s} className={source === s ? 'on' : ''} onClick={() => setSource(s)}>{SOURCE[s]?.label || s} <em>{n}</em></button>)}
      </div>
      <div className="tt-chips" role="group" aria-label="用在哪">
        {['all', 'site', 'both', 'console'].map(p => <button key={p} className={placement === p ? 'on' : ''} onClick={() => setPlacement(p)}>{p === 'all' ? '不限' : PLACEMENT[p]}</button>)}
      </div>
      <div className="tt-filter-right">
        <label className="tt-check"><input type="checkbox" checked={hideSkipped} onChange={e => setHideSkipped(e.target.checked)} />隐藏不做的</label>
        <select value={sort} onChange={e => setSort(e.target.value as SortId)} aria-label="排序">{SORTS.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}</select>
      </div>
    </section>
    {shown.length
      ? <div className="tt-grid">{shown.map(t => <TopicCard key={t.id} topic={t} busy={busy} onOpen={() => setOpenId(t.id)} onAct={(tp, a) => void act(tp, a)} />)}</div>
      : <p className="tt-empty">这个筛选下没有选题。</p>}
    {board?.schedule && <p className="tt-foot">{board.schedule}</p>}
    {open && <Detail topic={open} busy={busy} onClose={() => setOpenId(null)} onAct={(tp, a, note) => void act(tp, a, note)} />}
  </div>
}
