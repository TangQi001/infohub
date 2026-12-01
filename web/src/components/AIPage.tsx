import { useEffect, useState } from 'react'
import type { Entry } from '../lib/api'
import Icon from './Icon'
import RichAIPage from './RichAIPage'

export default function AIPage({ entry, enabled, waitingForSource, submitting, onGenerate }: {
  entry: Entry; enabled: boolean; waitingForSource: boolean; submitting: boolean; onGenerate: (prompt?: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [prompt, setPrompt] = useState(entry.ai_page_prompt || '')
  const [rich, setRich] = useState(true)
  useEffect(() => { setPrompt(entry.ai_page_prompt || ''); setEditing(false); setRich(true) }, [entry.id, entry.ai_page_prompt])
  const page = entry.ai_page
  const pending = submitting || entry.ai_page_status === 'pending' || entry.ai_page_status === 'running'
  const links = page?.links.filter(link => /^https?:\/\//i.test(link.url)) || []
  return <section aria-label="AI 页面版">
    <div className="mb-7 flex flex-wrap items-center justify-between gap-3 border-b border-line pb-4 text-xs text-ink-soft">
      <span className="inline-flex items-center gap-2 text-accent"><Icon name="sparkles" size={15} /> AI 页面版{page ? ' · 已整理' : ''}</span>
      <div className="flex flex-wrap items-center gap-2">
        <button aria-expanded={editing} onClick={() => setEditing(v => !v)} className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-ink hover:bg-surface-alt"><Icon name="sparkles" size={13} /> AI 提示词{entry.ai_page_prompt ? ' · 已自定义' : ''}</button>
        {enabled && <button disabled={pending || waitingForSource} onClick={() => onGenerate()} className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 hover:bg-surface-alt disabled:opacity-40"><Icon name="refresh" size={13} />{pending ? '生成中…' : page ? '重新转写' : '生成页面'}</button>}
      </div>
    </div>
    {editing && <form onSubmit={e => { e.preventDefault(); onGenerate(prompt) }} className="mb-6 rounded-lg border border-line bg-surface-alt/40 p-4">
      <label className="text-sm font-medium" htmlFor={`ai-prompt-${entry.id}`}>这篇内容希望 AI 怎么写</label>
      <p className="mb-3 mt-1 text-xs leading-relaxed text-ink-soft">可以指定阅读对象、内容详略、章节顺序、图文布局或表格。此提示词只应用于这篇；通用要求仍从信息源设置继承。</p>
      {entry.ai_page_feed_prompt && <p className="mb-3 whitespace-pre-wrap text-xs text-ink-soft">信息源提示词：{entry.ai_page_feed_prompt}</p>}
      <textarea id={`ai-prompt-${entry.id}`} value={prompt} onChange={e => setPrompt(e.target.value)} rows={5} maxLength={6000} placeholder="例如：写成面向新手的图文教程，保留完整的功能、安装命令和示例。用对照表解释适用场景，配上原文中的截图。" className="w-full rounded-md border border-line bg-surface p-3 text-sm leading-relaxed outline-none focus:border-accent" />
      <div className="mt-3 flex flex-wrap items-center gap-3"><button type="submit" disabled={!enabled || submitting} className="rounded-md bg-accent px-3 py-2 text-xs text-white disabled:opacity-40">保存并重新生成</button><button type="button" onClick={() => setPrompt('')} className="text-xs text-ink-soft hover:text-ink">清空，使用信息源要求</button><span className="ml-auto text-xs text-ink-soft">{prompt.length} / 6000</span></div>
    </form>}
    {(entry.source_text_chars || entry.content_text) && <p className="mb-5 text-xs text-ink-soft">来源正文 {(entry.source_text_chars || entry.content_text?.length || 0).toLocaleString()} 字{entry.source_image_count ? ` · ${entry.source_image_count} 张来源图片` : ''} · 保留榜单与项目正文</p>}
    {entry.source_excerpt && <details open={!page} className="mb-5 rounded-lg border border-line px-4 py-3"><summary className="cursor-pointer text-xs text-ink-soft">GitHub 榜单原始信息</summary><p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed">{entry.source_excerpt}</p></details>}
    {(pending || waitingForSource) && <p role="status" className="mb-6 rounded-lg bg-surface-alt p-4 text-sm leading-relaxed text-ink-soft">{waitingForSource ? '正在读取完整来源，完成后开始 AI 转写。' : entry.ai_page_status === 'running' ? '正在将来源整理为中文阅读页，完成后会自动显示。' : '已加入 AI 转写队列，完成后会自动显示。'}{page ? '下方保留上次生成的页面。' : '你可以先切换到原文阅读。'}</p>}
    {entry.ai_page_status === 'failed' && <p role="alert" className="mb-6 rounded-lg border border-accent/30 bg-accent/5 p-4 text-sm text-accent">{entry.ai_page_error || '本次转写失败，请重试。'}{page && '下方保留上次成功生成的页面。'}{enabled && <button onClick={() => onGenerate()} disabled={pending || waitingForSource} className="ml-2 underline">重试转写</button>}</p>}
    {!page && !pending && !waitingForSource && entry.ai_page_status !== 'failed' && <div className="py-10 text-center"><Icon name="sparkles" size={28} className="mx-auto mb-4 text-accent" /><h2 className="text-lg font-medium">把信息整理成更好读的页面</h2><p className="mx-auto mt-3 max-w-md text-sm leading-relaxed text-ink-soft">{enabled ? 'AI 会根据当前来源整理重点、章节与关键事实，并保留来源链接。点击「生成页面」开始。' : '请先在设置 → 内容处理 → AI 页面中启用功能，并选择可用渠道和模型。'}</p></div>}
    {page && <>
      {page.html && <div className="mb-6 flex items-center gap-1 text-xs" role="group" aria-label="AI 页面排版"><button aria-pressed={rich} onClick={() => setRich(true)} className={`rounded-md px-3 py-2 ${rich ? 'bg-accent/10 font-medium text-accent' : 'text-ink-soft'}`}>HTML 图文</button><button aria-pressed={!rich} onClick={() => setRich(false)} className={`rounded-md px-3 py-2 ${!rich ? 'bg-accent/10 font-medium text-accent' : 'text-ink-soft'}`}>文字排版</button></div>}
      {page.html && rich ? <RichAIPage html={page.html} onFallback={() => setRich(false)} /> : <>
      <p className="mb-8 whitespace-pre-wrap text-lg leading-loose">{page.lead}</p>
      {page.facts.length > 0 && <dl className="mb-9 grid grid-cols-2 gap-x-5 gap-y-4 border-y border-line py-5 sm:grid-cols-3">{page.facts.map((fact, i) => <div key={i} className="min-w-0"><dt className="mb-1 text-xs text-ink-soft">{fact.label}</dt><dd className="break-words text-sm font-medium leading-relaxed">{fact.value}</dd></div>)}</dl>}
      <div className="space-y-9">{page.sections.map((section, i) => <section key={i}><h2 className="mb-4 text-xl font-semibold tracking-tight">{section.heading}</h2><div className="space-y-4 text-[15px] leading-loose">{section.paragraphs.map((p, j) => <p className="whitespace-pre-wrap break-words" key={j}>{p}</p>)}{section.bullets.length > 0 && <ul className="list-disc space-y-2 pl-5 marker:text-accent">{section.bullets.map((b, j) => <li className="break-words pl-1" key={j}>{b}</li>)}</ul>}</div></section>)}</div>
      </>}
      {page.limitations.length > 0 && <aside className="mt-9 border-l-2 border-accent/40 pl-4 text-xs leading-relaxed text-ink-soft"><p className="mb-2 font-medium">信息边界</p>{page.limitations.map((s, i) => <p className="mt-1" key={i}>{s}</p>)}</aside>}
      {links.length > 0 && <section className="mt-9 border-t border-line pt-5"><h2 className="mb-3 text-xs font-semibold text-ink-soft">来源与继续阅读</h2><div className="flex flex-wrap gap-x-5 gap-y-3">{links.map((link, i) => <a key={i} href={link.url} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1 break-all text-sm text-accent underline decoration-accent/30 underline-offset-4">{link.label}<Icon name="external" size={12} className="shrink-0" /></a>)}</div></section>}
      <p className="mt-8 break-words text-[11px] leading-relaxed text-ink-soft">AI 根据已采集来源整理，请以原始来源为准。{entry.ai_page_generated_at && ` · ${new Date(entry.ai_page_generated_at).toLocaleString('zh-CN')}`}{entry.ai_page_model && ` · ${entry.ai_page_model}`}</p>
    </>}
    {!page && entry.content_text && <details open className="mt-6 border-t border-line pt-5"><summary className="mb-4 cursor-pointer text-xs font-medium text-ink-soft">来源预览 · AI 页面完成前可先阅读</summary><div className="article-body whitespace-pre-wrap">{entry.content_text}</div></details>}
  </section>
}
