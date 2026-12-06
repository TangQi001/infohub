import { useCallback, useEffect, useId, useState } from 'react'
import { api, KIND_LABEL, type FeedKind, type HomeStats, type PainPick } from '../lib/api'
import FeedIcon from './FeedIcon'
import Icon, { SymbolIcon } from './Icon'
import { scoreClass } from './PainCard'
import type { Selection } from './Sidebar'
import { hasPublishHub } from '../lib/extensions'
import { useAuth } from './Auth'
import { isAdmin, isCreator } from '../lib/authApi'
import { usePlugins } from '../lib/plugins'

/**
 * 首页：顶栏切「概览 / 痛点推荐 / 渠道」，概览是一组卡片。
 *
 * 每张卡片都能点进去——数字只是入口，真正的内容还在原来的列表里。
 * 哪些卡片显示在 设置中心 → 界面模块 里开关，存在浏览器里。
 */

export const HOME_CARDS: { id: string; label: string; hint: string }[] = [
  { id: 'kpi', label: '今日数字', hint: '抓取、翻译、雷达、可用渠道、未读、视频队列' },
  { id: 'rhythm', label: '24 小时节奏', hint: '每小时进来多少条' },
  { id: 'report', label: '最新日报', hint: '标题、导语和栏目' },
  { id: 'pain', label: '雷达推荐', hint: '最近一周分数最高的痛点' },
  { id: 'sources', label: '今日活跃来源', hint: '今天进内容最多的源' },
  { id: 'kinds', label: '来源类型分布', hint: '各类型今天各进了多少' },
  { id: 'create', label: 'CreateHub 视频', hint: '队列和正在做的片子' },
  { id: 'lucky', label: '随手翻一条', hint: '过去 24 小时里随机挑一条' },
  { id: 'problems', label: '渠道告警', hint: '在报错的源（没有就不显示）' },
]

type Tab = 'overview' | 'pain' | 'channels'

const TABS: { id: Tab; label: string }[] = [
  { id: 'overview', label: '为你精选' },
  { id: 'pain', label: '痛点推荐' },
  { id: 'channels', label: '渠道' },
]

interface Props {
  hidden: string[]
  onSelect: (s: Selection) => void
  /** 打开一条内容；where 决定落在哪个列表里（雷达 / 它自己的源）。 */
  onOpenEntry: (id: number, where: 'pain' | 'feed') => void
  onOpenSettings: (module: string) => void
  onOpenCreate: () => void
}

function greeting(): string {
  const h = new Date().getHours()
  if (h < 6) return '夜深了'
  if (h < 11) return '早上好'
  if (h < 14) return '中午好'
  if (h < 18) return '下午好'
  return '晚上好'
}

function pct(part: number, whole: number): string {
  return whole > 0 ? `${Math.round((part / whole) * 100)}%` : '—'
}

const CARD = 'dashboard-card rounded-xl border border-line bg-surface p-4'
const CARD_TITLE = 'dashboard-card-title mb-4 flex items-center gap-2 text-[12px] font-semibold tracking-wide text-ink-soft'
const LINK = 'ml-auto text-[11px] font-normal normal-case tracking-normal text-accent hover:underline'

export default function Home({ hidden, onSelect, onOpenEntry, onOpenSettings, onOpenCreate }: Props) {
  const [data, setData] = useState<HomeStats | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [tab, setTab] = useState<Tab>('overview')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await api.home())
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // 和条目列表一样：标签页回到前台时刷新，开了一夜的首页不该还停在昨天的数字。
  useEffect(() => {
    const onFocus = () => {
      if (document.visibilityState === 'visible') void load()
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [load])

  const show = (id: string) => !hidden.includes(id)

  return (
    <section className="home-page flex min-w-0 flex-1 flex-col overflow-y-auto" aria-label="阅读概览">
      <header className="home-heading">
        <div className="flex items-end gap-3">
          <div className="min-w-0 flex-1">
            <p className="eyebrow mb-3">YOUR WORKSPACE, AT A GLANCE</p><h2 className="home-title">信息总览</h2>
            <p className="mt-0.5 text-xs text-ink-soft">
              {data
                ? `${greeting()} · ${data.today} · ${data.feeds.healthy} 个渠道正在为你收集信息`
                : '好信息，慢慢读。正在整理你的阅读空间…'}
            </p>
          </div>
          <button
            onClick={() => onOpenSettings('ui')}
            className="home-customize inline-flex items-center gap-2 rounded-md px-2 py-1.5 text-xs text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="选择首页显示哪些卡片"
          >
            <Icon name="sliders" size={15} /><span>自定义</span>
          </button>
          <button
            onClick={() => void load()}
            disabled={loading}
            className="rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink disabled:opacity-40"
            title="刷新"
          >
            <Icon name="refresh" size={16} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
        <nav className="home-tabs mt-6 flex gap-1" aria-label="概览分类">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`-mb-px border-b-2 px-3 pb-2 text-sm transition-colors ${
                tab === t.id ? 'border-accent font-medium text-ink' : 'border-transparent text-ink-soft hover:text-ink'
              }`}
            >
              {t.label}
              {t.id === 'pain' && data && data.pain_picks.length > 0 && (
                <span className="ml-1 text-[11px] text-ink-soft">{data.pain_picks.length}</span>
              )}
              {t.id === 'channels' && data && data.feeds.erroring > 0 && (
                <span className="ml-1 text-[11px] text-accent">{data.feeds.erroring}</span>
              )}
            </button>
          ))}
        </nav>
      </header>

      <div className="home-content mx-auto w-full max-w-[1440px]">
        {error && <p className="text-sm text-accent">首页数据拉不到：{error}</p>}
        {!data && !error && <p className="text-sm text-ink-soft">加载中…</p>}

        {data && tab === 'overview' && (
          <Overview data={data} show={show} onSelect={onSelect} onOpenEntry={onOpenEntry}
            onOpenCreate={onOpenCreate} onReroll={() => void load()} onTab={setTab} />
        )}
        {data && tab === 'pain' && <PainList data={data} onOpenEntry={onOpenEntry} onSelect={onSelect} />}
        {data && tab === 'channels' && (
          <Channels data={data} onSelect={onSelect} onOpenSettings={onOpenSettings} />
        )}
      </div>
    </section>
  )
}

// ------------------------------------------------------------------ 概览 ----
function Overview({
  data, show, onSelect, onOpenEntry, onOpenCreate, onReroll, onTab,
}: {
  data: HomeStats
  show: (id: string) => boolean
  onSelect: (s: Selection) => void
  onOpenEntry: (id: number, where: 'pain' | 'feed') => void
  onOpenCreate: () => void
  onReroll: () => void
  onTab: (t: Tab) => void
}) {
  const e = data.entries
  const f = data.feeds
  const c = data.create

  const { me } = useAuth()
  // 免费用户（2026-12-05）：雷达、日报、需求雷达、发布是管理员的，视频是创作者的——不给点了没反应的按钮。
  const admin = isAdmin(me)
  const plugins = usePlugins()
  const pluginOn = (id: string) => (plugins === null ? admin : plugins.some((p) => p.id === id))
  const creator = isCreator(me)
  const allKpis: { label: string; value: string; sub: string; icon: string; onClick?: () => void; warn?: boolean; only?: 'admin' | 'creator' }[] = [
    {
      icon: '📥', label: '今日抓取', value: String(e.today), sub: `近 24 小时 ${e.last_24h} 条`,
      onClick: () => onSelect({ type: 'all' }),
    },
    {
      icon: '🌐', label: '已翻译 / 提取', value: String(e.translated_today),
      sub: `占今日 ${pct(e.translated_today, e.today)}`, onClick: () => onSelect({ type: 'all' }),
    },
    {
      icon: '🎯', label: '雷达命中', value: String(e.pain_hits_today),
      sub: data.pain_enabled ? `今天打分 ${e.pain_scored_today} 条` : '痛点打分没开',
      onClick: () => onSelect({ type: 'pain' }), only: 'admin',
    },
    {
      icon: '📡', label: '可用渠道', value: `${f.healthy}/${f.total}`,
      sub: f.erroring ? `${f.erroring} 个在报错 · ${f.paused} 个暂停` : `${f.paused} 个暂停 · 无报错`,
      warn: f.erroring > 0, onClick: () => onTab('channels'),
    },
    {
      icon: '📬', label: '未读', value: String(e.unread), sub: `收藏 ${e.starred} 条`,
      onClick: () => onSelect({ type: 'all' }),
    },
    {
      icon: '🎬', label: '视频队列', value: String(c.pending),
      sub: `生成中 ${c.running} · 今日出片 ${c.ready_today}`, onClick: onOpenCreate, only: 'creator',
    },
  ]
  const kpis = allKpis.filter((k) => !k.only || (k.only === 'admin' ? admin : creator))

  return (
    <div className="overview-grid">
      <div className="portal-summary-grid">
        <section className="collection-summary" aria-label="今日信息采集">
          <div className="summary-heading"><span>今日信息采集</span><button onClick={() => onSelect({ type: 'all' })}><Icon name="plus" size={16} />查看内容</button></div>
          <div className="summary-total"><strong>{e.today.toLocaleString()}</strong><span className="summary-unit">条新内容</span><span className="summary-badge"><Icon name="check" size={13} />{f.healthy} 个在线渠道</span></div>
          <div className="summary-footer"><span><b>{e.translated_today.toLocaleString()}</b> 条已翻译与提取</span><span>更新于 {new Date(data.generated_at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}</span></div>
        </section>
        <section className="quick-actions" aria-label="常用操作">
          {([
            ['inbox', '阅读收件箱', () => onSelect({ type: 'all' })],
            ...(pluginOn('daily_report') ? [['book', '每日日报', () => onSelect({ type: 'report' })]] as const : []),
            ...(pluginOn('demand_radar') ? [['radar', '需求雷达', () => onSelect({ type: 'demand-radar' })]] as const : []),
            ['star', '我的收藏', () => onSelect({ type: 'starred' })],
            ['video', creator ? '视频制作' : '视频制作（会员）', onOpenCreate],
            ...(hasPublishHub && admin && pluginOn('publishhub') ? [['send', '发布与数据', () => onSelect({ type: 'publishhub' })]] as const : []),
          ] as const).map(([icon, label, action]) => <button key={label} onClick={action}><span><Icon name={icon} size={21} strokeWidth={1.6} /></span>{label}</button>)}
        </section>
      </div>

      {(show('rhythm') || show('kinds')) && <div className="portal-analysis-grid">
        {show('rhythm') && <Rhythm hourly={data.hourly} />}
        {show('kinds') && <SourceAllocation kinds={f.by_kind} onSelect={onSelect} />}
      </div>}

      {show('kpi') && (
        <div className="kpi-grid grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          {kpis.map((k) => (
            <button
              key={k.label}
              onClick={k.onClick}
              className={`${CARD} kpi-card text-left transition-shadow hover:shadow-md ${k.warn ? 'border-accent/50' : ''}`}
            >
              <p className="flex items-center gap-1.5 text-xs text-ink-soft">
                <span className="kpi-icon"><SymbolIcon symbol={k.icon} size={14} /></span>
                {k.label}
              </p>
              <p className={`mt-1.5 text-2xl font-semibold tabular-nums ${k.warn ? 'text-accent' : ''}`}>{k.value}</p>
              <p className="mt-0.5 truncate text-[11px] text-ink-soft">{k.sub}</p>
            </button>
          ))}
        </div>
      )}

      <div className="home-feature-grid">
        {show('report') && <section className="daily-feature">
          <div className="daily-feature-top"><span><Icon name="book" size={15} /> DAILY BRIEF</span><span>{data.report?.date || data.today}<span className="feature-dot" />为你整理</span></div>
          <div className="daily-feature-content">
            <p className="daily-feature-eyebrow">{data.report?.status === 'ready' ? '你的每日信息简报' : '保持好奇，保持更新'}</p>
            <h3>{data.report?.status === 'ready' ? data.report.headline : '把世界的更新，读成自己的见解。'}</h3>
            <p className="daily-feature-description">{data.report?.status === 'ready' && data.report.overview ? data.report.overview : '从订阅的每一个来源，发现值得关注的变化。让信息有条理，让阅读有收获。'}</p>
          </div>
          <div className="daily-feature-bottom"><button onClick={() => onSelect({ type: data.report ? 'report' : 'all' })}>{data.report ? '打开每日简报' : '开始阅读'}<Icon name="arrowUp" size={16} /></button><span>{data.report ? `从 ${data.report.entry_count.toLocaleString()} 篇内容中提炼` : `${e.unread.toLocaleString()} 篇文章，等待被发现`}</span></div>
          <Icon name="book" className="daily-feature-art" size={190} strokeWidth={0.6} />
        </section>}
        {show('lucky') && <section className="discovery-card">
          <div className="flex items-center justify-between"><span className="eyebrow">SERENDIPITY</span><button className="tool-button" onClick={onReroll} title="换一篇文章" aria-label="换一篇文章"><Icon name="refresh" size={15} /></button></div>
          <div className="discovery-symbol"><Icon name="compass" size={26} strokeWidth={1.4} /></div>
          <h3 className="mb-3 text-sm font-medium">偶遇一篇，发现新视角。</h3>
          {data.lucky ? <button className="discovery-article text-left" onClick={() => onOpenEntry(data.lucky!.id, 'feed')}><span className="line-clamp-3">{data.lucky.title_translated || data.lucky.title}</span><span className="mt-4 flex items-center gap-2 text-xs font-normal text-ink-soft"><FeedIcon kind={data.lucky.feed_kind} size={12} />{data.lucky.feed_title}<Icon name="arrowUp" className="ml-auto text-accent" size={16} /></span></button> : <p className="text-sm text-ink-soft">新内容抵达后，来这里发现一点惊喜。</p>}
        </section>}
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        {show('pain') && data.pain_enabled && (
          <div className={`${CARD} lg:col-span-2`}>
            <p className={CARD_TITLE}>
              <SymbolIcon symbol="🎯" size={15} /> 雷达推荐
              <button className={LINK} onClick={() => onTab('pain')}>
                全部 {data.pain_picks.length} 条 →
              </button>
            </p>
            {data.pain_picks.length === 0 && <p className="text-sm text-ink-soft">最近一周没有过线的痛点。</p>}
            <div className="space-y-2.5">
              {data.pain_picks.slice(0, 4).map((p) => (
                <PainRow key={p.id} pick={p} onOpen={() => onOpenEntry(p.id, 'pain')} />
              ))}
            </div>
          </div>
        )}

        {show('create') && (
          <button className={`${CARD} text-left hover:shadow-md`} onClick={onOpenCreate}>
            <p className={CARD_TITLE}><SymbolIcon symbol="🎬" size={15} /> CreateHub 视频</p>
            <div className="grid grid-cols-4 gap-2 text-center">
              {[
                ['排队', c.pending],
                ['生成中', c.running],
                ['完成', c.ready],
                ['失败', c.failed],
              ].map(([label, n]) => (
                <div key={label as string} className="rounded-lg bg-surface-alt/70 py-2">
                  <p className="text-lg font-semibold tabular-nums">{n}</p>
                  <p className="text-[11px] text-ink-soft">{label}</p>
                </div>
              ))}
            </div>
            {c.running_title && (
              <p className="mt-3 line-clamp-2 text-xs">
                <span className="text-ink-soft">正在做：</span>
                {c.running_title}
              </p>
            )}
            {c.last_ready && (
              <p className="mt-1.5 line-clamp-2 text-xs">
                <span className="text-ink-soft">最近完成：</span>
                {c.last_ready.title}
              </p>
            )}
          </button>
        )}
      </div>

      <div className="grid gap-4">
        {show('sources') && (
          <div className={CARD}>
            <p className={CARD_TITLE}><SymbolIcon symbol="🔥" size={15} /> 今日活跃来源</p>
            {f.top_today.length === 0 && <p className="text-sm text-ink-soft">今天还没有源进内容。</p>}
            <div className="space-y-1.5">
              {f.top_today.map((s) => (
                <button
                  key={s.id}
                  onClick={() => onSelect({ type: 'feed', feedId: s.id })}
                  className="flex w-full items-center gap-2 rounded-md px-1 py-1 text-left text-sm hover:bg-surface-alt"
                >
                  <FeedIcon kind={s.kind} size={14} />
                  <span className="w-28 min-w-0 shrink-0 truncate sm:w-40">{s.title}</span>
                  <Bar value={s.count} max={f.top_today[0]?.count || 1} />
                  <span className="w-12 shrink-0 text-right text-xs tabular-nums text-ink-soft">{s.count}</span>
                </button>
              ))}
            </div>
          </div>
        )}


      </div>

      {show('problems') && f.problems.length > 0 && <Problems problems={f.problems} onSelect={onSelect} />}
    </div>
  )
}

function Bar({ value, max }: { value: number; max: number }) {
  return (
    <span className="h-2 min-w-0 flex-1 rounded-full bg-surface-alt">
      <span className="block h-2 rounded-full bg-accent/70" style={{ width: `${Math.max(3, (value / max) * 100)}%` }} />
    </span>
  )
}

function SourceAllocation({ kinds, onSelect }: { kinds: HomeStats['feeds']['by_kind']; onSelect: (s: Selection) => void }) {
  const total = kinds.reduce((sum, k) => sum + k.today, 0)
  const sorted = [...kinds].sort((a, b) => b.today - a.today)
  return <section className="allocation-card dashboard-card">
    <div className="portal-card-heading"><h3>来源分布</h3><button onClick={() => onSelect({ type: 'kind', kind: sorted[0]?.kind ?? 'rss' })}>查看详情 <Icon name="arrowUp" size={14} /></button></div>
    <div className="allocation-strip" aria-label={`今日共 ${total} 条内容`}>
      {sorted.filter(k => k.today > 0).map((k, i) => <span key={k.kind} className={`allocation-color color-${i % 5}`} style={{flex: k.today}} title={`${KIND_LABEL[k.kind]}：${k.today} 条`} />)}
      {!total && <span className="allocation-empty">今天还没有新内容</span>}
    </div>
    <div className="allocation-list">{sorted.slice(0, 5).map((k, i) => <button key={k.kind} onClick={() => onSelect({ type: 'kind', kind: k.kind })}>
      <span className={`allocation-swatch color-${i % 5}`} /><span>{KIND_LABEL[k.kind] ?? k.kind}</span><small>{k.today.toLocaleString()} 条</small><b>{pct(k.today, total)}</b>
    </button>)}</div>
    {sorted.length > 5 && <p className="allocation-note">另有 {sorted.length - 5} 类来源，点击查看详情。</p>}
  </section>
}

/** Hourly intake uses actual counts; range controls never interpolate missing data. */
function Rhythm({ hourly }: { hourly: number[] }) {
  const [range, setRange] = useState(24)
  const [hovered, setHovered] = useState<number | null>(null)
  const gradientId = useId().replace(/:/g, '')
  const values = hourly.slice(-range)
  const max = Math.max(1, ...values)
  const total = values.reduce((a, b) => a + b, 0)
  const selected = hovered ?? Math.max(0, values.length - 1)
  const x = (i: number) => 20 + i / Math.max(1, values.length - 1) * 660
  const y = (v: number) => 190 - v / max * 140
  const points = values.map((v, i) => `${x(i)},${y(v)}`).join(' ')
  const now = new Date()
  const hourAt = (i: number) => (now.getHours() - (values.length - 1 - i) + 24) % 24
  const selectedX = x(selected)
  const selectedY = y(values[selected] ?? 0)
  return <section className="intake-chart dashboard-card">
    <div className="portal-card-heading"><h3>信息采集趋势</h3><div className="chart-ranges" aria-label="趋势时间范围">{[6, 12, 24].map(n => <button key={n} aria-pressed={range === n} className={range === n ? 'is-active' : ''} onClick={() => { setRange(n); setHovered(null) }}>{n}H</button>)}</div></div>
    <p className="chart-caption">近 {range} 小时 · 共 <b>{total.toLocaleString()}</b> 条</p>
    {values.length > 0 ? <div className="intake-plot" onMouseLeave={() => setHovered(null)}>
      <svg viewBox="0 0 700 235" role="img" aria-label={`近 ${range} 小时采集 ${total} 条，最高每小时 ${Math.max(0, ...values)} 条`}>
        <defs><linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#b4a2e9" stopOpacity=".25" /><stop offset="100%" stopColor="#b4a2e9" stopOpacity="0" /></linearGradient></defs>
        <path d={`M ${x(0)},200 L ${points} L ${x(values.length - 1)},200 Z`} fill={`url(#${gradientId})`} />
        <polyline points={points} fill="none" stroke="var(--chart-line)" strokeWidth="2" strokeLinejoin="round" />
        <line x1={selectedX} y1={selectedY} x2={selectedX} y2="200" stroke="var(--ink-soft)" strokeDasharray="4 5" strokeWidth=".7" />
        <circle cx={selectedX} cy={selectedY} r="4.5" fill="var(--ink)" />
        {values.map((v, i) => <rect key={i} x={x(i) - 330 / Math.max(1, values.length - 1)} y="5" width={660 / Math.max(1, values.length - 1)} height="200" fill="transparent" onMouseEnter={() => setHovered(i)}><title>{String(hourAt(i)).padStart(2, '0')}:00 · {v} 条</title></rect>)}
        {[0, Math.floor((values.length - 1) / 2), values.length - 1].map((i, index) => <text key={index} x={x(i)} y="228" textAnchor={index === 0 ? 'start' : index === 2 ? 'end' : 'middle'} fill="var(--ink-soft)" fontSize="11">{String(hourAt(i)).padStart(2, '0')}:00</text>)}
      </svg>
      <span className="chart-tooltip" style={{left: `${Math.min(88, Math.max(12, selectedX / 700 * 100))}%`, top: `${selectedY / 235 * 100}%`}}>{String(hourAt(selected)).padStart(2, '0')}:00 · {(values[selected] ?? 0).toLocaleString()} 条</span>
    </div> : <p className="chart-caption">暂无小时数据</p>}
  </section>
}


function PainRow({ pick, onOpen }: { pick: PainPick; onOpen: () => void }) {
  return (
    <button onClick={onOpen} className="flex w-full items-start gap-3 rounded-lg p-1.5 text-left hover:bg-surface-alt">
      <span className={`mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${scoreClass(pick.score)}`}>
        {pick.score}
      </span>
      <span className="min-w-0 flex-1">
        <span className="line-clamp-1 text-sm font-medium">{pick.one_liner || pick.title_translated || pick.title}</span>
        <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-ink-soft">
          <FeedIcon kind={pick.feed_kind} size={12} />
          <span className="truncate">{pick.feed_title}</span>
          {pick.who && <span className="truncate">· {pick.who}</span>}
        </span>
      </span>
    </button>
  )
}

function Problems({
  problems, onSelect,
}: {
  problems: HomeStats['feeds']['problems']
  onSelect: (s: Selection) => void
}) {
  return (
    <div className={`${CARD} border-accent/40`}>
      <p className={CARD_TITLE}>⚠️ 渠道告警</p>
      <div className="space-y-1.5">
        {problems.map((p) => (
          <button
            key={p.id}
            onClick={() => onSelect({ type: 'feed', feedId: p.id })}
            className="flex w-full items-start gap-2 rounded-md px-1 py-1 text-left text-sm hover:bg-surface-alt"
          >
            <FeedIcon kind={p.kind} size={14} />
            <span className="w-28 min-w-0 shrink-0 truncate sm:w-40">{p.title}</span>
            <span className="min-w-0 flex-1 truncate text-xs text-ink-soft" title={p.error}>
              {p.error || '未知错误'}
            </span>
            <span className="shrink-0 text-[11px] text-accent">连错 {p.error_count}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

// ------------------------------------------------------------- 痛点推荐 ----
function PainList({
  data, onOpenEntry, onSelect,
}: {
  data: HomeStats
  onOpenEntry: (id: number, where: 'pain' | 'feed') => void
  onSelect: (s: Selection) => void
}) {
  if (!data.pain_enabled) {
    return <p className="text-sm text-ink-soft">痛点打分没有开（设置中心 → 内容处理 → 痛点雷达）。</p>
  }
  return (
    <div className="space-y-3">
      <p className="flex items-center text-xs text-ink-soft">
        最近一周、分数不低于 {data.pain_min_score} 的前 {data.pain_picks.length} 条。
        <button className="ml-auto text-accent hover:underline" onClick={() => onSelect({ type: 'pain' })}>
          打开完整的痛点雷达 →
        </button>
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        {data.pain_picks.map((p) => (
          <button key={p.id} onClick={() => onOpenEntry(p.id, 'pain')} className={`${CARD} text-left hover:shadow-md`}>
            <div className="flex items-center gap-2 text-[11px] text-ink-soft">
              <span className={`rounded px-1.5 py-0.5 text-xs font-semibold tabular-nums ${scoreClass(p.score)}`}>{p.score}</span>
              <FeedIcon kind={p.feed_kind} size={12} />
              <span className="truncate">{p.feed_title}</span>
              {!p.is_read && <span className="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-accent" title="未读" />}
            </div>
            <p className="mt-2 text-sm font-semibold leading-snug">{p.one_liner || p.title_translated || p.title}</p>
            {p.who && <p className="mt-1.5 text-xs"><span className="text-ink-soft">谁在痛：</span>{p.who}</p>}
            {p.opportunity && (
              <p className="mt-1 line-clamp-3 text-xs leading-relaxed">
                <span className="text-ink-soft">机会：</span>
                {p.opportunity}
              </p>
            )}
            <p className="mt-2 line-clamp-1 text-[11px] text-ink-soft">{p.title_translated || p.title}</p>
          </button>
        ))}
      </div>
    </div>
  )
}

// ----------------------------------------------------------------- 渠道 ----
function Channels({
  data, onSelect, onOpenSettings,
}: {
  data: HomeStats
  onSelect: (s: Selection) => void
  onOpenSettings: (module: string) => void
}) {
  const f = data.feeds
  const max = Math.max(1, ...f.by_kind.map((k) => k.today))
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {[
          ['全部渠道', f.total, ''],
          ['可用', f.healthy, 'text-ok'],
          ['报错', f.erroring, f.erroring ? 'text-accent' : ''],
          ['暂停', f.paused, ''],
          ['今天没进新内容', f.silent_today, ''],
        ].map(([label, n, cls]) => (
          <div key={label as string} className={CARD}>
            <p className="text-xs text-ink-soft">{label}</p>
            <p className={`mt-1 text-2xl font-semibold tabular-nums ${cls}`}>{n}</p>
          </div>
        ))}
      </div>

      <div className={CARD}>
        <p className={CARD_TITLE}>
          按来源类型
          <button className={LINK} onClick={() => onOpenSettings('sources')}>
            管理渠道和分组 →
          </button>
        </p>
        <table className="w-full text-sm">
          <thead className="text-left text-[11px] text-ink-soft">
            <tr>
              <th className="pb-2 font-normal">类型</th>
              <th className="pb-2 text-right font-normal">源</th>
              <th className="pb-2 text-right font-normal">可用</th>
              <th className="pb-2 text-right font-normal">报错</th>
              <th className="w-1/3 pb-2 pl-4 font-normal">今日进入</th>
            </tr>
          </thead>
          <tbody>
            {f.by_kind.map((k) => (
              <tr
                key={k.kind}
                onClick={() => onSelect({ type: 'kind', kind: k.kind as FeedKind })}
                className="cursor-pointer border-t border-line/60 hover:bg-surface-alt/60"
              >
                <td className="py-2">
                  <span className="flex items-center gap-2">
                    <FeedIcon kind={k.kind} size={14} />
                    {KIND_LABEL[k.kind] ?? k.kind}
                  </span>
                </td>
                <td className="py-2 text-right tabular-nums">{k.feeds}</td>
                <td className="py-2 text-right tabular-nums text-ok">{k.healthy}</td>
                <td className={`py-2 text-right tabular-nums ${k.erroring ? 'text-accent' : 'text-ink-soft'}`}>{k.erroring}</td>
                <td className="py-2 pl-4">
                  <span className="flex items-center gap-2">
                    <Bar value={k.today} max={max} />
                    <span className="w-10 text-right text-xs tabular-nums text-ink-soft">{k.today}</span>
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {f.problems.length > 0 ? (
        <Problems problems={f.problems} onSelect={onSelect} />
      ) : (
        <p className="text-xs text-ink-soft">✅ 所有在抓的渠道最近一次都正常。</p>
      )}
    </div>
  )
}
