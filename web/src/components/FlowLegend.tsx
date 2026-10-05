import { useRef, useState } from 'react'
import { flowsApi, runText, type FlowPipeline, type NodeType, type PipelineDraftGraph } from '../lib/flowsApi'
import { FlowPopover, flowBtn, flowBtnPrimary } from './FlowPanelBits'

/**
 * 线路标签那一排里管线专用的两样东西：每条管线标签上的「⋯」菜单（重命名 / 现在跑一次 / 删除），
 * 和最后的「＋ 新建管线」。
 */

type Msg = (ok: boolean, text: string) => void

export function PipelineMenu({
  pipeline, name, onDone, onMsg, onRan,
}: {
  pipeline: { id: number; enabled: boolean }
  name: string
  /** 改完了，重新拉数据。deleted = 这条管线没了。 */
  onDone: (deleted?: boolean) => void
  onMsg: Msg
  onRan: () => void
}) {
  const btnRef = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'menu' | 'rename'>('menu')
  const [text, setText] = useState(name)
  const [busy, setBusy] = useState(false)

  const close = () => {
    setOpen(false)
    setMode('menu')
  }
  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
    } catch (err) {
      onMsg(false, err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const rename = () =>
    act(async () => {
      const v = text.trim()
      if (!v || v === name) return close()
      await flowsApi.update(pipeline.id, { name: v })
      close()
      onDone()
    })

  const run = () =>
    act(async () => {
      if (
        !window.confirm(
          `现在按「${name}」跑一次：从它的每个触发节点出发挑素材、排进视频队列（出片总开关开着才会真的出片、花钱）。确定？`,
        )
      )
        return
      close()
      onMsg(true, `「${name}」在跑…`)
      const r = await flowsApi.run(pipeline.id)
      const pending = r?.status === 'pending' || r?.status === 'running'
      onMsg(!/fail|error/.test(r?.status ?? ''), `「${name}」${pending ? '' : '跑完了'}：${r ? runText(r) : '没有返回运行记录'}`)
      onRan()
      onDone()
    })

  const remove = () =>
    act(async () => {
      if (!window.confirm(`删除管线「${name}」？已经排进队列、出过的视频都留着，只是这条管线不再自己跑。`)) return
      close()
      await flowsApi.remove(pipeline.id)
      onMsg(true, `管线「${name}」删掉了。`)
      onDone(true)
    })

  return (
    <>
      <button
        ref={btnRef}
        onClick={() => {
          setText(name)
          setMode('menu')
          setOpen((o) => !o)
        }}
        className="rounded-full px-1 leading-none text-ink-soft hover:bg-surface-alt hover:text-ink"
        title="这条管线：重命名、现在跑一次、删除"
      >
        ⋯
      </button>
      {open && (
        <FlowPopover anchor={btnRef.current} onClose={close} width={220}>
          {mode === 'menu' ? (
            <div className="flex flex-col">
              <button disabled={busy} onClick={() => setMode('rename')} className="rounded px-2 py-1.5 text-left hover:bg-surface-alt">
                ✏️ 重命名
              </button>
              <button disabled={busy} onClick={() => void run()} className="rounded px-2 py-1.5 text-left hover:bg-surface-alt">
                ▶️ 现在跑一次
              </button>
              <button disabled={busy} onClick={() => void remove()} className="rounded px-2 py-1.5 text-left text-accent hover:bg-surface-alt">
                🗑 删除
              </button>
            </div>
          ) : (
            <div className="space-y-2">
              <input
                autoFocus
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void rename()
                }}
                className="w-full rounded-md border border-line bg-surface px-2 py-1 outline-none focus:border-accent"
              />
              <div className="flex gap-2">
                <button disabled={busy || !text.trim()} onClick={() => void rename()} className={flowBtnPrimary}>
                  {busy ? '保存中…' : '改名'}
                </button>
                <button onClick={close} className={flowBtn}>
                  取消
                </button>
              </div>
            </div>
          )}
        </FlowPopover>
      )}
    </>
  )
}

export function NewPipeline({
  types, onCreated, onMsg,
}: {
  types: NodeType[] | null
  onCreated: (p: FlowPipeline | null) => void
  onMsg: Msg
}) {
  const btnRef = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [draft, setDraft] = useState<PipelineDraftGraph | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const reset = () => {
    setOpen(false)
    setName('')
    setDesc('')
    setDraft(null)
    setError(null)
  }
  const typeLabel = (type: string) => types?.find((t) => t.type === type)?.label ?? type

  const askAi = async () => {
    setBusy('draft')
    setError(null)
    try {
      setDraft(await flowsApi.draft(desc.trim()))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(null)
    }
  }

  const create = async (withDraft: boolean) => {
    setBusy('create')
    setError(null)
    try {
      const p = await flowsApi.create({
        name: name.trim() || (withDraft && draft?.name) || '新管线',
        ...(withDraft && draft ? { graph: draft.graph } : {}),
        enabled: false,
      })
      onMsg(true, `管线「${p?.name ?? name}」建好了，先关着：在上面这一排打开它的开关才会自己跑；也可以点它的 ⋯ →「现在跑一次」试一下。`)
      reset()
      onCreated(p ?? null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <button
        ref={btnRef}
        onClick={() => setOpen((o) => !o)}
        className="flex shrink-0 items-center rounded-full border border-dashed border-line px-2.5 py-0.5 text-xs text-ink-soft hover:border-accent hover:text-ink"
      >
        ＋ 新建管线
      </button>
      {open && (
        <FlowPopover anchor={btnRef.current} onClose={() => !busy && reset()} width={320}>
          <div className="space-y-2.5">
            <p className="font-semibold">新建一条视频管线</p>
            <input
              autoFocus
              value={name}
              placeholder="名字，比如「每天两条教程片」"
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border border-line bg-surface px-2 py-1 outline-none focus:border-accent"
            />
            <textarea
              rows={3}
              value={desc}
              placeholder="（可选）用一句话说要什么，让 AI 配一条：比如「每天早上 8 点从教程库挑 2 条，出完发抖音快手」"
              onChange={(e) => {
                setDesc(e.target.value)
                setDraft(null)
              }}
              className="w-full resize-y rounded-md border border-line bg-surface px-2 py-1 leading-relaxed outline-none focus:border-accent"
            />
            {draft && (
              <div className="space-y-1 rounded-md border border-line bg-surface-alt/40 px-2.5 py-2">
                <p className="font-medium">🤖 {draft.name}</p>
                <p className="leading-relaxed text-ink-soft">{draft.reason}</p>
                <p className="leading-relaxed">
                  {(draft.graph?.nodes ?? []).map((n) => n.label || typeLabel(n.type)).join(' → ')}
                </p>
              </div>
            )}
            {error && <p className="text-accent">{error}</p>}
            <div className="flex flex-wrap gap-2">
              {draft ? (
                <button disabled={!!busy} onClick={() => void create(true)} className={flowBtnPrimary}>
                  {busy === 'create' ? '建…' : '就用这条'}
                </button>
              ) : (
                <button disabled={!!busy || !desc.trim()} onClick={() => void askAi()} className={flowBtnPrimary}>
                  {busy === 'draft' ? 'AI 在配…' : '🤖 让 AI 配一条'}
                </button>
              )}
              {draft && (
                <button disabled={!!busy} onClick={() => void askAi()} className={flowBtn}>
                  重新配
                </button>
              )}
              <button disabled={!!busy} onClick={() => void create(false)} className={flowBtn}>
                {busy === 'create' && !draft ? '建…' : '空白起步'}
              </button>
            </div>
            <p className="leading-relaxed text-ink-soft">
              空白起步是「手动触发 → 视频生成 → 确认 → 发布」四步，之后在图上点方块改、接下一步。新管线一律先关着。
            </p>
          </div>
        </FlowPopover>
      )}
    </>
  )
}
