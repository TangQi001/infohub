import { useEffect, useState } from 'react'
import { api, type DeskList, type HomeStats } from '../lib/api'
import type { Selection } from './Sidebar'

/**
 * CreateHub 总览（2026-10-10）：一条内容从「素材」走到「发布」的四个阶段，每个阶段现在有多少、卡在哪。
 * 只读现成的两个接口（/home 的抓取和队列统计、/desk 的审核和发布计数），点哪一格就去哪一页。
 */

interface Cell {
  label: string
  value: number | string
  hint?: string
  tone?: 'warn' | 'bad'
  go: Selection
}

interface Stage {
  no: string
  title: string
  desc: string
  cells: Cell[]
}

export default function StageOverview({ onSelect }: { onSelect: (s: Selection) => void }) {
  const [home, setHome] = useState<HomeStats | null>(null)
  const [desk, setDesk] = useState<DeskList | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const load = () =>
      Promise.all([api.home(), api.desk('review')])
        .then(([h, d]) => {
          setHome(h)
          setDesk(d)
          setError(null)
        })
        .catch((err) => setError(err instanceof Error ? err.message : String(err)))
    void load()
    const t = window.setInterval(() => void load(), 60_000)
    return () => window.clearInterval(t)
  }, [])

  const count = (id: string) => desk?.views.find((v) => v.id === id)?.count ?? 0
  const e = home?.entries
  const r = home?.report
  const c = home?.create

  const stages: Stage[] = [
    {
      no: '①',
      title: '素材',
      desc: '信息源每天抓进来的内容，加上你自己上传、放进文件里的料。',
      cells: [
        { label: '今天抓到', value: e?.today ?? '—', hint: e ? `近 24 小时 ${e.last_24h}` : undefined, go: { type: 'all' } },
        { label: '收藏', value: e?.starred ?? '—', go: { type: 'starred' } },
        {
          label: '渠道异常',
          value: home?.feeds.erroring ?? '—',
          tone: (home?.feeds.erroring ?? 0) > 0 ? 'warn' : undefined,
          go: { type: 'create-settings', module: 'sources' },
        },
        { label: '资料（文件 / 上传）', value: '打开', go: { type: 'workbench', page: 'files' } },
      ],
    },
    {
      no: '②',
      title: '处理',
      desc: 'AI 把素材整理成日报、给社区帖子打痛点分、从里面挑选题。',
      cells: [
        {
          label: r ? `日报 ${r.date.slice(5)}` : '日报',
          value: !r ? '还没有' : r.status === 'ready' ? '已生成' : r.status === 'failed' ? '失败' : '生成中',
          tone: r?.status === 'failed' ? 'bad' : undefined,
          hint: r?.headline ?? undefined,
          go: { type: 'report' },
        },
        {
          label: '痛点命中（今天）',
          value: home?.pain_enabled ? e?.pain_hits_today ?? 0 : '没开',
          go: { type: 'pain' },
        },
        { label: '视频管线', value: '打开', hint: '自动挑选、定时出片都在这里搭', go: { type: 'pipeline' } },
      ],
    },
    {
      no: '③',
      title: '制作',
      desc: '排进队列的素材交给 beatreel 写分镜、配音、渲染。',
      cells: [
        { label: '排队中', value: c?.pending ?? '—', go: { type: 'videos' } },
        { label: '出片中', value: c?.running ?? '—', go: { type: 'videos' } },
        {
          label: '出片失败',
          value: c?.failed ?? '—',
          tone: (c?.failed ?? 0) > 0 ? 'warn' : undefined,
          go: { type: 'workbench', page: 'factory' },
        },
        { label: '出片引擎', value: 'beatreel', go: { type: 'create-settings', module: 'models' } },
      ],
    },
    {
      no: '④',
      title: '发布',
      desc: '出好的片子在稿件台过一眼，通过后发到各平台；图文发到知乎、CSDN。',
      cells: [
        {
          label: '待确认',
          value: count('review'),
          tone: count('review') > 0 ? 'warn' : undefined,
          go: { type: 'workbench', page: 'factory' },
        },
        { label: '已通过 · 待发布', value: count('approved'), hint: '发布模块（M7）上线前先停在这里', go: { type: 'workbench', page: 'factory' } },
        { label: '已发布', value: count('published'), go: { type: 'workbench', page: 'factory' } },
        { label: '图文发布', value: '打开', go: { type: 'workbench', page: 'articles' } },
      ],
    },
  ]

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-y-auto">
      <header className="sticky top-0 z-10 border-b border-line bg-surface/95 px-5 py-3">
        <h2 className="text-sm font-semibold">🧭 CreateHub 总览</h2>
        <p className="mt-0.5 text-xs text-ink-soft">素材 → 处理 → 制作 → 发布。点任何一格进到那一步。</p>
      </header>
      <div className="space-y-3 px-5 py-4">
        {error && <p className="text-xs text-accent">{error}</p>}
        {stages.map((s, i) => (
          <div key={s.title}>
            <div className="rounded-xl border border-line bg-surface p-4">
              <div className="flex items-baseline gap-2">
                <span className="text-base font-semibold text-accent">{s.no}</span>
                <h3 className="text-sm font-semibold">{s.title}</h3>
                <p className="text-xs text-ink-soft">{s.desc}</p>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {s.cells.map((cell) => (
                  <button
                    key={cell.label}
                    onClick={() => onSelect(cell.go)}
                    className={`rounded-lg border p-3 text-left transition-colors hover:bg-surface-alt ${
                      cell.tone === 'bad' ? 'border-accent/60' : cell.tone === 'warn' ? 'border-amber-500/50' : 'border-line'
                    }`}
                  >
                    <p className="text-[11px] text-ink-soft">{cell.label}</p>
                    <p className={`mt-0.5 text-lg font-semibold ${cell.tone === 'bad' ? 'text-accent' : ''}`}>{cell.value}</p>
                    {cell.hint && <p className="mt-0.5 truncate text-[11px] text-ink-soft" title={cell.hint}>{cell.hint}</p>}
                  </button>
                ))}
              </div>
            </div>
            {i < stages.length - 1 && <p className="py-1 text-center text-ink-soft">↓</p>}
          </div>
        ))}
      </div>
    </section>
  )
}
