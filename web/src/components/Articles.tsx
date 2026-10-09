import { useCallback, useEffect, useMemo, useState } from 'react'
import { accountsApi, type Account } from '../lib/accountsApi'
import {
  articlesApi,
  type ArticleMode,
  type ArticleRow,
  type ArticleStatus,
  type ArticlesList,
} from '../lib/articlesApi'

/**
 * 图文发布（2026-10-09）：自己写的文章从这里发到知乎、CSDN 这类图文平台。
 *
 * 草稿还是直接发布：默认按「设置中心 → 日报与出片 → 图文发布」里的开关，这里可以单次改。
 * 发布由服务器上的工作台助手去做（要用账号的登录态），所以点下去是「已提交」，状态每几秒刷新一次。
 * 管线里的「图文发布」节点建出来的文章也会出现在下面的记录里（来源列）。
 */

const inputCls = 'w-full rounded-md border border-line bg-surface px-2 py-1.5 text-sm outline-none focus:border-accent'
const btn = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white hover:opacity-90 disabled:opacity-40'

const STATUS_LABEL: Record<ArticleStatus, string> = {
  pending: '排队中',
  running: '发布中…',
  done: '成功',
  partial: '部分成功',
  failed: '失败',
}
const STATUS_TONE: Record<ArticleStatus, string> = {
  pending: 'bg-surface-alt text-ink-soft',
  running: 'bg-blue-500/15 text-blue-600',
  done: 'bg-emerald-500/15 text-emerald-600',
  partial: 'bg-amber-500/15 text-amber-600',
  failed: 'bg-red-500/15 text-red-600',
}
const MODE_LABEL: Record<ArticleMode, string> = { draft: '存草稿', publish: '直接发布' }

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function when(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export default function ArticlesPage() {
  const [list, setList] = useState<ArticlesList | null>(null)
  const [accounts, setAccounts] = useState<Account[]>([])
  const [error, setError] = useState<string | null>(null)
  const [title, setTitle] = useState('')
  const [markdown, setMarkdown] = useState('')
  const [tags, setTags] = useState('')
  // 平台 → 选的账号（'default' | 'ai' | key）；不在里面 = 不发
  const [targets, setTargets] = useState<Record<string, string>>({})
  const [mode, setMode] = useState<'' | ArticleMode>('')
  const [aiGen, setAiGen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [sent, setSent] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [l, a] = await Promise.all([articlesApi.list(), accountsApi.list()])
      setList(l)
      setAccounts(a.accounts.filter((x) => l.platforms.some((p) => p.id === x.platform)))
      setError(null)
    } catch (err) {
      setError(errText(err))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // 有在排队、在发的就每 4 秒刷一次，否则 30 秒一次。
  const active = list?.articles.some((a) => a.status === 'pending' || a.status === 'running') ?? false
  useEffect(() => {
    const t = window.setInterval(() => void load(), active ? 4000 : 30000)
    return () => window.clearInterval(t)
  }, [active, load])

  const effectiveMode: ArticleMode = mode || list?.mode || 'draft'
  const chosen = Object.keys(targets)
  const canSend = !busy && markdown.trim().length > 0 && chosen.length > 0

  const send = async () => {
    setBusy(true)
    setError(null)
    setSent(null)
    try {
      const row = await articlesApi.create({
        title: title.trim(),
        markdown,
        tags: tags.split(/[,，、\s]+/).filter(Boolean),
        targets: chosen.map((p) => ({ platform: p, account: targets[p] })),
        mode: mode || undefined,
        ai_generated: aiGen,
      })
      setSent(`已提交（#${row.id}，${MODE_LABEL[row.mode]}）：下面的记录里看进度`)
      await load()
    } catch (err) {
      setError(errText(err))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (a: ArticleRow) => {
    if (!window.confirm(`删掉「${a.title}」这条记录？\n\n平台上已经存下的草稿、发出的文章不会被删。`)) return
    try {
      await articlesApi.remove(a.id)
      await load()
    } catch (err) {
      setError(errText(err))
    }
  }

  const retry = async (a: ArticleRow, m?: ArticleMode) => {
    try {
      await articlesApi.retry(a.id, m)
      await load()
    } catch (err) {
      setError(errText(err))
    }
  }

  const byPlatform = useMemo(() => {
    const m: Record<string, Account[]> = {}
    for (const a of accounts) (m[a.platform] ??= []).push(a)
    return m
  }, [accounts])

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-5">
      <header>
        <h2 className="text-sm font-semibold">📝 图文发布</h2>
        <p className="mt-1 text-xs text-ink-soft">
          写好 Markdown，选平台和账号，发到知乎、CSDN。默认发布方式：
          <b className="mx-1 text-ink">{list ? MODE_LABEL[list.mode] : '…'}</b>
          （在设置中心 → 日报与出片 → 图文发布里改）。图片请用网址，会自动转存到平台的图床。账号要先在
          设置中心 → 出片引擎与模型 → 自媒体账号里添加并扫码登录。
        </p>
      </header>

      {error && <p className="rounded-md bg-red-500/10 px-3 py-2 text-xs text-red-600">{error}</p>}
      {sent && <p className="rounded-md bg-emerald-500/10 px-3 py-2 text-xs text-emerald-600">{sent}</p>}

      <section className="space-y-3 rounded-lg border border-line bg-surface p-4">
        <input className={inputCls} placeholder="标题（不填就取正文开头的 # 标题）" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={100} />
        <textarea
          className={`${inputCls} h-64 font-mono text-[13px] leading-relaxed`}
          placeholder="正文（Markdown）。支持标题、列表、代码块、表格、图片网址。"
          value={markdown}
          onChange={(e) => setMarkdown(e.target.value)}
        />
        <input
          className={inputCls}
          placeholder={`标签，逗号分隔（最多 5 个）${list?.default_tags.length ? `；不填用默认：${list.default_tags.join('、')}` : ''}`}
          value={tags}
          onChange={(e) => setTags(e.target.value)}
        />

        <div className="space-y-1.5">
          {list?.platforms.map((p) => {
            const mine = byPlatform[p.id] ?? []
            const on = p.id in targets
            return (
              <div key={p.id} className="flex flex-wrap items-center gap-2 text-sm">
                <label className="flex w-24 items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={on}
                    disabled={mine.length === 0}
                    onChange={(e) => {
                      const next = { ...targets }
                      if (e.target.checked) next[p.id] = 'default'
                      else delete next[p.id]
                      setTargets(next)
                    }}
                  />
                  {p.label}
                </label>
                {mine.length === 0 ? (
                  <span className="text-xs text-ink-soft">还没有账号，先去添加并扫码登录</span>
                ) : (
                  <select
                    className="rounded-md border border-line bg-surface px-2 py-1 text-xs"
                    disabled={!on}
                    value={targets[p.id] ?? 'default'}
                    onChange={(e) => setTargets({ ...targets, [p.id]: e.target.value })}
                  >
                    <option value="default">默认号</option>
                    {mine.length > 1 && <option value="ai">AI 按定位挑</option>}
                    {mine.map((a) => (
                      <option key={a.key} value={a.key}>
                        {a.name}（{a.key}）{a.logged_in === false ? ' · 登录失效' : a.logged_in === null ? ' · 未检查' : ''}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            )
          })}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-1.5 text-xs text-ink-soft">
            发布方式
            <select className="rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink" value={mode} onChange={(e) => setMode(e.target.value as '' | ArticleMode)}>
              <option value="">跟随设置（{list ? MODE_LABEL[list.mode] : '…'}）</option>
              <option value="draft">存草稿</option>
              <option value="publish">直接发布</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5 text-xs text-ink-soft" title="知乎发布时会勾上「包含 AI 辅助创作」的创作声明">
            <input type="checkbox" checked={aiGen} onChange={(e) => setAiGen(e.target.checked)} />
            有 AI 参与创作
          </label>
          <button className={btnPrimary} disabled={!canSend} onClick={() => void send()}>
            {busy ? '提交中…' : effectiveMode === 'publish' ? '发布' : '存草稿'}
          </button>
          {effectiveMode === 'publish' && <span className="text-xs text-amber-600">会直接公开发布，发出去的文章不好撤回</span>}
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold">记录</h3>
        {list && list.articles.length === 0 && <p className="text-xs text-ink-soft">还没有发过。</p>}
        <ul className="space-y-2">
          {list?.articles.map((a) => (
            <li key={a.id} className="rounded-lg border border-line bg-surface p-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`rounded-full px-2 py-0.5 text-[11px] ${STATUS_TONE[a.status]}`}>{STATUS_LABEL[a.status]}</span>
                <span className="font-medium">{a.title}</span>
                <span className="text-[11px] text-ink-soft">
                  #{a.id} · {MODE_LABEL[a.mode]} · {a.origin === 'manual' ? '手写' : `管线 ${a.origin.replace('pipe:', '')}`} · 
                </span>
                <span className="flex-1" />
                {(a.status === 'failed' || a.status === 'partial' || a.status === 'done') && (
                  <>
                    <button className={btn} onClick={() => void retry(a)}>重发</button>
                    {a.mode === 'draft' && <button className={btn} title="把这篇直接发布出去" onClick={() => void retry(a, 'publish')}>改为直接发布</button>}
                  </>
                )}
                <button className={btn} disabled={a.status === 'running'} onClick={() => void remove(a)}>删除记录</button>
              </div>
              <ul className="mt-2 space-y-1 text-xs">
                {(a.results.length ? a.results : a.targets.map((t) => ({ ...t, ok: undefined, detail: '' }))).map((r, i) => (
                  <li key={i} className="flex flex-wrap gap-x-2 text-ink-soft">
                    <span className="w-20 text-ink">{list.platforms.find((p) => p.id === r.platform)?.label ?? r.platform}·{r.account}</span>
                    {r.ok === true && <span className="text-emerald-600">{r.status === 'published' ? '已发布' : '已存草稿'}</span>}
                    {r.ok === false && <span className="text-red-600">失败</span>}
                    <span>{r.detail}</span>
                    {'url' in r && r.url && (
                      <a className="text-accent underline" href={r.url} target="_blank" rel="noreferrer">打开</a>
                    )}
                    {'warnings' in r && r.warnings?.map((w, j) => <span key={j} className="text-amber-600">⚠ {w}</span>)}
                  </li>
                ))}
              </ul>
              {a.detail && <p className="mt-1 text-xs text-red-600">{a.detail}</p>}
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
