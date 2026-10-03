import { useCallback, useEffect, useState } from 'react'
import { api, KIND_LABEL, type FeedKind, type HomeStats, type PainPick } from '../lib/api'
import FeedIcon from './FeedIcon'
import { scoreClass } from './PainCard'
import type { Selection } from './Sidebar'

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
  { id: 'overview', label: '概览' },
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

const CARD = 'rounded-xl border border-line bg-surface p-4'
const CARD_TITLE = 'mb-3 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-ink-soft'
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
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-y-auto bg-surface-alt/30">
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-6 pt-4 backdrop-blur">
        <div className="flex items-end gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-semibold tracking-tight">{greeting()} 👋</h2>
            <p className="mt-0.5 text-xs text-ink-soft">
              {data
                ? `${data.today} · 今天已进 ${data.entries.today} 条，${data.feeds.healthy} 个渠道在正常抓取`
                : '正在汇总今天的数字…'}
            </p>
          </div>
          <button
            onClick={() => onOpenSettings('ui')}
            className="rounded-md px-2 py-1.5 text-xs text-ink-soft hover:bg-surface-alt hover:text-ink"
            title="选择首页显示哪些卡片"
          >
            🧩 卡片
          </button>
          <button
            onClick={() => void load()}
            disabled={loading}
            className="rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-surface-alt hover:text-ink disabled:opacity-40"
            title="刷新"
          >
            {loading ? '…' : '↻'}
          </button>
        </div>
        <nav className="mt-3 flex gap-1">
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

      <div className="mx-auto w-full max-w-6xl px-6 py-5">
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

  const kpis: { label: string; value: string; sub: string; icon: string; onClick?: () => void; warn?: boolean }[] = [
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
      onClick: () => onSelect({ type: 'pain' }),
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
      sub: `生成中 ${c.running} · 今日出片 ${c.ready_today}`, onClick: onOpenCreate,
    },
  ]

  return (
    <div className="space-y-4">
      {show('kpi') && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          {kpis.map((k) => (
            <button
              key={k.label}
              onClick={k.onClick}
              className={`${CARD} text-left transition-shadow hover:shadow-md ${k.warn ? 'border-accent/50' : ''}`}
            >
              <p className="flex items-center gap-1.5 text-xs text-ink-soft">
                <span>{k.icon}</span>
                {k.label}
              </p>
              <p className={`mt-1.5 text-2xl font-semibold tabular-nums ${k.warn ? 'text-accent' : ''}`}>{k.value}</p>
              <p className="mt-0.5 truncate text-[11px] text-ink-soft">{k.sub}</p>
            </button>
          ))}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        {show('report') && data.report && (
          <div className={`${CARD} lg:col-span-2`}>
            <p className={CARD_TITLE}>
              📰 最新日报 · {data.report.date}
              <button className={LINK} onClick={() => onSelect({ type: 'report' })}>
                读日报 →
              </button>
            </p>
            {data.report.status === 'ready' ? (
              <>
                <h3 className="text-base font-semibold leading-snug">{data.report.headline}</h3>
                {data.report.overview && (
                  <p className="mt-2 line-clamp-4 text-sm leading-relaxed text-ink-soft">{data.report.overview}</p>
                )}
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {data.report.sections.map((s) => (
                    <span key={s.category} className="rounded-full bg-surface-alt px-2.5 py-1 text-[11px]">
                      {s.category} <span className="text-ink-soft">{s.count}</span>
                    </span>
                  ))}
                </div>
                <p className="mt-2 text-[11px] text-ink-soft">从 {data.report.entry_count} 条里读出来的</p>
              </>
            ) : (
              <p className="text-sm text-ink-soft">
                {{ pending: '排队中，几分钟后出结果。', running: '正在生成…', failed: '这一份生成失败了，去日报页可以重试。' }[
                  data.report.status as 'pending' | 'running' | 'failed'
                ] ?? data.report.status}
              </p>
            )}
          </div>
        )}

        {show('lucky') && (
          <div className={CARD}>
            <p className={CARD_TITLE}>
              🎲 随手翻一条
              <button className={LINK} onClick={onReroll}>
                换一条
              </button>
            </p>
            {data.lucky ? (
              <button className="block w-full text-left" onClick={() => onOpenEntry(data.lucky!.id, 'feed')}>
                <p className="flex items-center gap-1.5 text-[11px] text-ink-soft">
                  <FeedIcon kind={data.lucky.feed_kind} size={13} />
                  {data.lucky.feed_title}
                </p>
                <p className="mt-1.5 text-[15px] font-medium leading-snug hover:text-accent">
                  {data.lucky.title_translated || data.lucky.title}
                </p>
                {data.lucky.title_translated && (
                  <p className="mt-1 line-clamp-2 text-xs text-ink-soft">{data.lucky.title}</p>
                )}
              </button>
            ) : (
              <p className="text-sm text-ink-soft">过去 24 小时还没有新内容。</p>
            )}
          </div>
        )}
      </div>

      {show('rhythm') && <Rhythm hourly={data.hourly} />}

      <div className="grid gap-4 lg:grid-cols-3">
        {show('pain') && data.pain_enabled && (
          <div className={`${CARD} lg:col-span-2`}>
            <p className={CARD_TITLE}>
              🎯 雷达推荐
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
            <p className={CARD_TITLE}>🎬 CreateHub 视频</p>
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

      <div className="grid gap-4 lg:grid-cols-2">
        {show('sources') && (
          <div className={CARD}>
            <p className={CARD_TITLE}>🔥 今日活跃来源</p>
            {f.top_today.length === 0 && <p className="text-sm text-ink-soft">今天还没有源进内容。</p>}
            <div className="space-y-1.5">
              {f.top_today.map((s) => (
                <button
                  key={s.id}
                  onClick={() => onSelect({ type: 'feed', feedId: s.id })}
                  className="flex w-full items-center gap-2 rounded-md px-1 py-1 text-left text-sm hover:bg-surface-alt"
                >
                  <FeedIcon kind={s.kind} size={14} />
                  <span className="w-40 shrink-0 truncate">{s.title}</span>
                  <Bar value={s.count} max={f.top_today[0]?.count || 1} />
                  <span className="w-12 shrink-0 text-right text-xs tabular-nums text-ink-soft">{s.count}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {show('kinds') && (
          <div className={CARD}>
            <p className={CARD_TITLE}>
              🧩 来源类型分布
              <button className={LINK} onClick={() => onSelect({ type: 'kind', kind: f.by_kind[0]?.kind ?? 'rss' })}>
                按类型浏览 →
              </button>
            </p>
            <div className="flex flex-wrap gap-2">
              {f.by_kind.map((k) => (
                <button
                  key={k.kind}
                  onClick={() => onSelect({ type: 'kind', kind: k.kind })}
                  className="flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-xs hover:border-accent/50 hover:bg-surface-alt"
                  title={`${k.feeds} 个源，${k.healthy} 个正常${k.erroring ? `，${k.erroring} 个报错` : ''}`}
                >
                  <FeedIcon kind={k.kind} size={13} />
                  <span>{KIND_LABEL[k.kind] ?? k.kind}</span>
                  <span className="font-semibold tabular-nums">{k.today}</span>
                  {k.erroring > 0 && <span className="text-accent">⚠</span>}
                </button>
              ))}
            </div>
            <p className="mt-3 text-[11px] text-ink-soft">数字是今天进来的条数。有 {f.silent_today} 个在抓的源今天还没进新内容。</p>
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

/** 24 小时柱状图，一小时一根，悬停看数。
 *
 *  新加源时的批量回填会一下子灌进来上千条，那一根能比其他小时高几十倍，按它定比例
 *  其余 23 根全贴地。所以当最高的一根超过第二高的 3 倍时，刻度按第二高定，那一根
 *  顶到头、打上斜纹并直接标出数字——数没被藏起来，只是不让它把日常节奏压扁。 */
function Rhythm({ hourly }: { hourly: number[] }) {
  const max = Math.max(1, ...hourly)
  const total = hourly.reduce((a, b) => a + b, 0)
  const peak = hourly.indexOf(max)
  const second = Math.max(0, ...hourly.filter((_, i) => i !== peak))
  const clipped = second > 0 && max > second * 3
  const scale = clipped ? second * 1.3 : max
  const now = new Date()
  const hourAt = (i: number) => (now.getHours() - (23 - i) + 24) % 24

  return (
    <div className={CARD}>
      <p className={CARD_TITLE}>
        ⏱ 24 小时节奏
        <span className="ml-auto font-normal normal-case tracking-normal">
          共 {total} 条 · 高峰 {String(hourAt(peak)).padStart(2, '0')}:00（{max} 条{clipped ? '，柱子已截断' : ''}）
        </span>
      </p>
      <div className="flex h-28 items-end gap-[3px] pt-4">
        {hourly.map((n, i) => {
          const over = clipped && i === peak
          return (
            <div
              key={i}
              className="group relative flex h-full flex-1 items-end"
              title={`${String(hourAt(i)).padStart(2, '0')}:00 · ${n} 条`}
            >
              {over && (
                <span className="absolute -top-4 left-1/2 -translate-x-1/2 whitespace-nowrap text-[10px] font-semibold tabular-nums text-accent">
                  ↑{n}
                </span>
              )}
              <div
                className={`w-full rounded-t-[3px] ${i === 23 ? 'bg-accent' : 'bg-accent/45 group-hover:bg-accent/70'}`}
                style={{
                  height: `${n ? Math.max(3, Math.min(100, (n / scale) * 100)) : 0}%`,
                  backgroundImage: over
                    ? 'repeating-linear-gradient(135deg, transparent 0 4px, rgb(255 255 255 / 0.45) 4px 6px)'
                    : undefined,
                }}
              />
            </div>
          )
        })}
      </div>
      <div className="mt-1.5 flex justify-between text-[10px] tabular-nums text-ink-soft">
        <span>{String(hourAt(0)).padStart(2, '0')}:00</span>
        <span>{String(hourAt(12)).padStart(2, '0')}:00</span>
        <span>现在</span>
      </div>
    </div>
  )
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
            <span className="w-40 shrink-0 truncate">{p.title}</span>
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
