import { useEffect, useMemo, useState } from 'react'
import {
  CATEGORY_ICON,
  CATEGORY_LABEL,
  TRIGGER_KIND_TEXT,
  addNodeAfter,
  defaultConfig,
  categoryRank,
  configSummary,
  flowsApi,
  nextTypes,
  removeEdge,
  removeNode,
  runNodeStat,
  runText,
  runWhen,
  updateNode,
  type FlowGraph,
  type FlowModule,
  type FlowPipeline,
  type NodeType,
  type PipelineRun,
} from '../lib/flowsApi'
import { FlowField } from './FlowFields'
import { Block, PanelHead, flowBtn, flowBtnPrimary } from './FlowPanelBits'

/**
 * 点流程图上一个管线节点时右边的面板：按节点类型生成的表单（改完点「保存」才存）、
 * 「＋ 接下一步」、删节点，最底下是这条管线最近几次运行。
 */

/** 存整张图；select = 存好后选中哪个节点（null 取消选中，undefined 不动）。存成功返回 true。 */
export type SaveGraph = (pid: number, graph: FlowGraph, select?: string | null) => Promise<boolean>

const fmtTime = (s: string | null) => {
  if (!s) return ''
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

const RUN_STATUS: Record<string, string> = {
  ok: '成功',
  done: '成功',
  success: '成功',
  failed: '失败',
  error: '失败',
  running: '在跑',
  pending: '等着跑',
  partial: '部分成功',
}

export function FlowRuns({ pid, nodeId, version }: { pid: number; nodeId?: string; version: number }) {
  const [runs, setRuns] = useState<PipelineRun[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    flowsApi
      .runs(pid, 5)
      .then((r) => {
        if (!alive) return
        setRuns(Array.isArray(r) ? r : [])
        setError(null)
      })
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)))
    return () => {
      alive = false
    }
  }, [pid, version])

  const stat = nodeId ? runNodeStat(runs?.[0], nodeId) : null
  return (
    <Block title="🕘 最近的运行">
      {error && <p className="text-ink-soft">运行记录读不到：{error}</p>}
      {!error && !runs && <p className="text-ink-soft">读取中…</p>}
      {runs && runs.length === 0 && <p className="text-ink-soft">还没跑过。</p>}
      {stat && (
        <p className="rounded-md border border-line bg-surface-alt/40 px-3 py-2">
          上一次这个节点：进 <b>{stat.in ?? '–'}</b> 条，出 <b>{stat.out ?? '–'}</b> 条
          {stat.error ? <span className="block text-accent">出错：{stat.error}</span> : null}
        </p>
      )}
      {runs && runs.length > 0 && (
        <ul className="space-y-1">
          {runs.map((r) => (
            <li key={r.id} className="flex gap-2 leading-relaxed">
              <span className="shrink-0 tabular-nums text-ink-soft">{fmtTime(runWhen(r))}</span>
              <span className={`shrink-0 ${/fail|error/.test(r.status) ? 'text-accent' : ''}`}>{RUN_STATUS[r.status] ?? r.status}</span>
              <span className="min-w-0 flex-1 break-words text-ink-soft">
                {r.trigger_kind ? `${TRIGGER_KIND_TEXT[r.trigger_kind] ?? r.trigger_kind} · ` : ''}
                {runText(r)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Block>
  )
}

export default function FlowNodePanel({
  pipeline, nodeId, module, types, typesError, error, busy, saveGraph, runsVersion, platformLabels, onClose,
}: {
  pipeline: FlowPipeline
  nodeId: string
  module?: FlowModule
  /** 节点类型表；null = 还没拿到（或接口没有）。 */
  types: NodeType[] | null
  typesError: string | null
  /** 服务端上次校验时这个节点的问题。 */
  error?: string
  busy: boolean
  saveGraph: SaveGraph
  runsVersion: number
  platformLabels: Record<string, string>
  onClose: () => void
}) {
  const graph = pipeline.graph
  const node = graph?.nodes.find((n) => n.id === nodeId)
  const typeMap = useMemo(() => new Map((types ?? []).map((t) => [t.type, t])), [types])
  const t = node ? typeMap.get(node.type) : undefined
  const editable = Boolean(graph && node && types && t)

  // 表单是本地草稿：换了节点、或者没改过时服务端的值变了，才跟着重置——30 秒一次的刷新不会冲掉没保存的改动。
  const serverKey = JSON.stringify([node?.label ?? '', node?.config ?? {}])
  const [draft, setDraft] = useState<{ label: string; config: Record<string, unknown> }>({ label: '', config: {} })
  const [base, setBase] = useState<{ node: string; key: string } | null>(null)
  const dirty = base !== null && JSON.stringify([draft.label, draft.config]) !== base.key
  useEffect(() => {
    if (!node) return
    if (base && base.node === `${pipeline.id}/${nodeId}` && (dirty || base.key === serverKey)) return
    setDraft({ label: node.label ?? '', config: { ...(node.config ?? {}) } })
    setBase({ node: `${pipeline.id}/${nodeId}`, key: serverKey })
  }, [pipeline.id, nodeId, serverKey, base])

  const [adding, setAdding] = useState(false)
  /** 「接下一步」选了一个得先填设置的节点（文件夹），在这里填好再加。 */
  const [pending, setPending] = useState<{ type: NodeType; config: Record<string, unknown> } | null>(null)
  useEffect(() => {
    setAdding(false)
    setPending(null)
  }, [pipeline.id, nodeId])

  if (!graph || !node) {
    return (
      <div className="space-y-3">
        <PanelHead title={module?.name ?? nodeId} sub={`管线「${pipeline.name}」`} onClose={onClose} />
        <p className="text-ink-soft">
          {graph ? '这个节点已经不在管线里了（可能刚被删掉）。' : '这条管线还是老格式（没有节点图），先只能看。'}
        </p>
      </div>
    )
  }

  const typeLabel = t?.label ?? (module?.flow && !module.flow.label ? module.name : node.type)
  const save = async () => {
    const ok = await saveGraph(pipeline.id, updateNode(graph, node.id, { label: draft.label.trim(), config: draft.config }))
    // 存好后按服务端规范化过的值重新填表（base 置空，上面的 effect 会重新同步）。
    if (ok) setBase(null)
  }
  const options = nextTypes(types ?? [], t)
  const groups = [...new Set(options.map((o) => o.category))].sort((a, b) => categoryRank(a) - categoryRank(b))
  const ins = graph.edges.filter((e) => e.to === node.id).map((e) => e.from)
  const outs = graph.edges.filter((e) => e.from === node.id).map((e) => e.to)
  const nodeName = (id: string) => {
    const n = graph.nodes.find((x) => x.id === id)
    return n ? n.label || typeMap.get(n.type)?.label || n.type : id
  }

  return (
    <div className="space-y-4">
      <PanelHead
        title={`${t?.icon ?? module?.icon ?? CATEGORY_ICON[t?.category ?? node.type.split('.')[0]] ?? '◻️'} ${node.label || typeLabel}`}
        sub={[
          `管线「${pipeline.name}」`,
          CATEGORY_LABEL[t?.category ?? node.type.split('.')[0]],
          typeLabel,
          pipeline.enabled ? '' : '管线关着',
        ]
          .filter(Boolean)
          .join(' · ')}
        onClose={onClose}
      />
      <div className="space-y-1.5">
        {t?.desc && <p className="leading-relaxed text-ink-soft">{t.desc}</p>}
        {module?.status?.text && <p className="leading-relaxed">{module.status.text}</p>}
        <p className="text-ink-soft">现在：{configSummary(node, t, platformLabels) || typeLabel}</p>
        {(ins.length > 0 || outs.length > 0) && (
          // 连线也能在这里删：画布上跨列的线中间那个小白点可能被方块挡住。
          <ul className="space-y-0.5">
            {[...ins.map((id) => ({ from: id, to: node.id, other: id, dir: '← 上游' })),
              ...outs.map((id) => ({ from: node.id, to: id, other: id, dir: '→ 下游' }))].map((l) => (
              <li key={`${l.from}>${l.to}`} className="flex items-center gap-2">
                <span className="shrink-0 text-ink-soft">{l.dir}</span>
                <span className="min-w-0 flex-1 truncate">{nodeName(l.other)}</span>
                {editable && (
                  <button
                    disabled={busy}
                    onClick={() => {
                      if (!window.confirm(`删掉「${nodeName(l.from)} → ${nodeName(l.to)}」这条连线？`)) return
                      void saveGraph(pipeline.id, removeEdge(graph, l.from, l.to))
                    }}
                    className="shrink-0 rounded px-1 text-ink-soft hover:bg-surface-alt hover:text-accent disabled:opacity-50"
                    title="删掉这条连线"
                  >
                    ✕
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        {error && <p className="rounded-md border border-accent/50 bg-accent/5 px-3 py-2 text-accent">⚠ {error}</p>}
      </div>

      {!types && (
        <p className="rounded-md border border-line bg-surface-alt/40 px-3 py-2 leading-relaxed text-ink-soft">
          {typesError ?? '读节点类型…'}
        </p>
      )}

      {editable && (
        <Block title="⚙️ 这一步的设置">
          <div className="space-y-1.5 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
            <p className="font-medium">名字（可空）</p>
            <input
              type="text"
              value={draft.label}
              placeholder={typeLabel}
              onChange={(e) => setDraft((d) => ({ ...d, label: e.target.value }))}
              className="w-full min-w-0 rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent"
            />
          </div>
          {t!.fields.map((f) => (
            <FlowField
              key={f.key}
              field={f}
              value={draft.config[f.key]}
              config={draft.config}
              type={t}
              onChange={(v) => setDraft((d) => ({ ...d, config: { ...d.config, [f.key]: v } }))}
            />
          ))}
          {t!.fields.length === 0 && <p className="text-ink-soft">这一步没有要设的。</p>}
          <div className="flex items-center gap-2">
            <button disabled={!dirty || busy} onClick={() => void save()} className={flowBtnPrimary}>
              {busy ? '保存中…' : '保存'}
            </button>
            {dirty && (
              <>
                <span className="text-accent">● 改了还没保存</span>
                <button
                  onClick={() => setDraft({ label: node.label ?? '', config: { ...(node.config ?? {}) } })}
                  className="ml-auto text-ink-soft hover:text-ink"
                >
                  撤销
                </button>
              </>
            )}
          </div>
        </Block>
      )}

      {editable && (
        <Block title="🧩 结构">
          {t!.emits ? (
            <>
              <button disabled={busy} onClick={() => setAdding((a) => !a)} className={flowBtn}>
                ＋ 接下一步
              </button>
              {adding && pending && (
                <div className="space-y-2 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
                  <p className="font-medium">
                    {pending.type.icon} 加一个「{pending.type.label}」，先设好：
                  </p>
                  {pending.type.fields.map((f) => (
                    <FlowField
                      key={f.key}
                      field={f}
                      value={pending.config[f.key]}
                      config={pending.config}
                      type={pending.type}
                      onChange={(v) => setPending((p) => (p ? { ...p, config: { ...p.config, [f.key]: v } } : p))}
                    />
                  ))}
                  <div className="flex gap-2">
                    <button
                      disabled={busy}
                      onClick={async () => {
                        const { graph: g2, id } = addNodeAfter(graph, node.id, pending.type)
                        const g3 = updateNode(g2, id, { config: pending.config })
                        if (await saveGraph(pipeline.id, g3, id)) {
                          setPending(null)
                          setAdding(false)
                        }
                      }}
                      className={flowBtnPrimary}
                    >
                      {busy ? '保存中…' : '加上这一步'}
                    </button>
                    <button onClick={() => setPending(null)} className={flowBtn}>
                      返回
                    </button>
                  </div>
                </div>
              )}
              {adding && !pending && (
                <div className="space-y-2 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
                  {options.length === 0 && <p className="text-ink-soft">没有能接在这一步后面的节点。</p>}
                  {groups.map((g) => (
                    <div key={g} className="space-y-1">
                      <p className="text-[11px] font-semibold text-ink-soft">
                        {CATEGORY_ICON[g] ?? ''} {CATEGORY_LABEL[g] ?? g}
                      </p>
                      {options
                        .filter((o) => o.category === g)
                        .map((o) => (
                          <button
                            key={o.type}
                            disabled={busy}
                            onClick={async () => {
                              if (dirty && !window.confirm('这一步的设置改了还没保存，接下一步会丢掉这些改动。继续？')) return
                              // 要选文件夹的节点，默认值（空文件夹）存不进去：先在这里填好再加。
                              if (o.fields.some((f) => f.kind === 'folder')) {
                                setPending({ type: o, config: defaultConfig(o) })
                                return
                              }
                              const { graph: g2, id } = addNodeAfter(graph, node.id, o)
                              if (await saveGraph(pipeline.id, g2, id)) setAdding(false)
                            }}
                            className="flex w-full items-start gap-2 rounded px-1.5 py-1 text-left hover:bg-surface disabled:opacity-50"
                          >
                            <span>{o.icon}</span>
                            <span className="min-w-0 flex-1">
                              <span className="block font-medium">{o.label}</span>
                              {o.desc && <span className="block text-ink-soft">{o.desc}</span>}
                            </span>
                          </button>
                        ))}
                    </div>
                  ))}
                </div>
              )}
              <p className="leading-relaxed text-ink-soft">
                也可以在画布上从这个方块右边的小圆点拖一条线，放到同一条管线的另一个方块上。
              </p>
            </>
          ) : (
            <p className="text-ink-soft">这是最后一步，后面不能再接。</p>
          )}
          <button
            disabled={busy}
            onClick={() => {
              if (!window.confirm(`删掉「${node.label || typeLabel}」这个节点和连着它的线？`)) return
              void saveGraph(pipeline.id, removeNode(graph, node.id), null)
            }}
            className={`${flowBtn} text-accent`}
          >
            删除这个节点
          </button>
        </Block>
      )}

      <FlowRuns pid={pipeline.id} nodeId={node.id} version={runsVersion} />
    </div>
  )
}

/** 点两个管线节点之间那条线中间的小圆点：看它、删它。 */
export function FlowEdgePanel({
  pipeline, from, to, types, busy, saveGraph, onClose,
}: {
  pipeline: FlowPipeline
  from: string
  to: string
  types: NodeType[] | null
  busy: boolean
  saveGraph: SaveGraph
  onClose: () => void
}) {
  const graph = pipeline.graph
  const typeMap = new Map((types ?? []).map((t) => [t.type, t]))
  const name = (id: string) => {
    const n = graph?.nodes.find((x) => x.id === id)
    return n ? n.label || typeMap.get(n.type)?.label || n.type : id
  }
  const exists = Boolean(graph?.edges.some((e) => e.from === from && e.to === to))
  return (
    <div className="space-y-3">
      <PanelHead title="连线" sub={`管线「${pipeline.name}」：${name(from)} → ${name(to)}`} onClose={onClose} />
      <p className="leading-relaxed text-ink-soft">上一步出来的东西沿这条线交给下一步。删掉后下一步就不再从这里拿。</p>
      {exists && graph && types ? (
        <button
          disabled={busy}
          onClick={() => void saveGraph(pipeline.id, removeEdge(graph, from, to), null)}
          className={`${flowBtn} text-accent`}
        >
          {busy ? '保存中…' : '删除这条连线'}
        </button>
      ) : (
        <p className="text-ink-soft">{exists ? '节点类型表没拿到，先只能看。' : '这条线已经不在了。'}</p>
      )}
    </div>
  )
}
