import type { SystemModule } from './api'

/**
 * 节点式视频管线（docs/flows.md）的接口和改图的小工具。
 *
 * 产线流程图本身就是管线编辑器：管线的每个节点在 /api/system 里是一个 kind="flow" 的模块，
 * 图（节点 + 连线）以 GET /pipelines 为准；改完整张图 PUT 回去，再重新拉 /api/system 重画。
 *
 * 这个文件不在运行时引用 ./api（只有类型），改图的函数都是纯函数——拿 node 直接跑得动，方便单测。
 */

// import.meta.env 在 node 里跑单测时没有，用 ?. 兜住。
const BASE: string = import.meta.env?.VITE_API_BASE ?? '/api'

// ------------------------------------------------------------------ 类型

export type FlowStream = 'run' | 'items' | 'videos'

export type FieldKind = 'str' | 'text' | 'int' | 'bool' | 'choice' | 'time' | 'folder' | 'template' | 'platform_accounts' | 'article_accounts'

/** 下拉选项：后端可能给字符串、{value,label}，或 [value, label]，前端统一成 {value,label}。 */
export type RawChoice = string | { value: string; label?: string } | [string, string]

export interface NodeField {
  key: string
  kind: FieldKind
  label: string
  help?: string
  default?: unknown
  choices?: RawChoice[]
  /** 同一个节点里 field 那一项的值在 in 里才显示这一项（只管显示，藏起来的值照样存）。 */
  when?: { field: string; in: string[] }
}

export interface NodeType {
  type: string
  category: string
  label: string
  icon: string
  desc: string
  accepts: FlowStream[]
  emits: FlowStream | null
  fields: NodeField[]
}

export interface FlowNode {
  id: string
  type: string
  label: string
  config: Record<string, unknown>
}

export interface FlowEdge {
  from: string
  to: string
}

export interface FlowGraph {
  nodes: FlowNode[]
  edges: FlowEdge[]
}

export interface FlowPipeline {
  id: number
  name: string
  enabled: boolean
  /** 老的文件夹管线（还没迁移）没有图，这时只能看不能改。 */
  graph?: FlowGraph | null
  created_at?: string | null
  updated_at?: string | null
  last_run?: { id: number; at: string | null; status: string; summary: string } | null
  legacy?: boolean
}

/** 一个节点在一次运行里进了几条、出了几条、出错没有。 */
export interface NodeRunStat {
  in?: number
  out?: number
  msgs?: string[]
  error?: string | null
}

/**
 * 一次运行（services/flows.py 的 run_out）：status 是 pending / running / done / failed，
 * log 按节点 id 记进出条数。几个字段都当可选读，用 runNodeStat / runWhen / runText 兜一下。
 */
export interface PipelineRun {
  id: number
  pipeline_id?: number
  status: string
  summary?: string | null
  /** manual / schedule / report / star */
  trigger_kind?: string | null
  trigger_node?: string | null
  log?: Record<string, NodeRunStat> | null
  task_ids?: number[] | null
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
  // 下面几个是兜底：万一后端换了名字。
  at?: string | null
  nodes?: Record<string, NodeRunStat> | (NodeRunStat & { node?: string; id?: string })[] | null
  error?: string | null
}

export const TRIGGER_KIND_TEXT: Record<string, string> = {
  manual: '手动',
  schedule: '定时',
  report: '日报',
  star: '收藏',
}

export interface PipelineDraftGraph {
  name: string
  graph: FlowGraph
  reason: string
}

export interface GraphError {
  node?: string | null
  message: string
}

/** /api/system 里流程图节点带的那一段。 */
export interface FlowRef {
  pipeline_id: number
  node_id: string
  type: string
  config: Record<string, unknown>
  label: string
}

/** api.ts 的 SystemModule 还没有 flow 字段，先在这里补上。 */
export type FlowModule = SystemModule & { flow?: FlowRef | null; icon?: string | null }

/** PUT 图被打回（400）：带着每个节点的问题。 */
export class GraphSaveError extends Error {
  errors: GraphError[]
  constructor(message: string, errors: GraphError[]) {
    super(message)
    this.name = 'GraphSaveError'
    this.errors = errors
  }
}

// ------------------------------------------------------------------ 请求

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail: unknown = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* response had no JSON body; the status text will do */
    }
    // 校验不过：{message, errors: [{node, message}]}
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const d = detail as { message?: string; errors?: GraphError[] }
      const errors = Array.isArray(d.errors) ? d.errors : []
      const msg = d.message || errors.map((e) => e.message).join('；') || `${res.status} ${res.statusText}`
      throw new GraphSaveError(msg, errors)
    }
    // FastAPI 自己的参数校验错误 detail 是数组。
    if (Array.isArray(detail)) {
      detail = detail.map((d: { msg?: string }) => d?.msg ?? String(d)).join('；')
    }
    const err = new Error(String(detail)) as Error & { status?: number }
    err.status = res.status
    throw err
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

/** 接口不存在（后端还没上这个版本）。 */
export const isMissing = (err: unknown) => (err as { status?: number } | null)?.status === 404

export const flowsApi = {
  nodeTypes: () => request<NodeType[]>('/pipelines/node-types'),
  list: () => request<FlowPipeline[]>('/pipelines'),
  create: (body: { name: string; graph?: FlowGraph; enabled?: boolean }) =>
    request<FlowPipeline>('/pipelines', { method: 'POST', body: JSON.stringify(body) }),
  update: (id: number, body: { name?: string; enabled?: boolean }) =>
    request<FlowPipeline>(`/pipelines/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  saveGraph: (id: number, graph: FlowGraph) =>
    request<FlowPipeline>(`/pipelines/${id}/graph`, { method: 'PUT', body: JSON.stringify({ graph }) }),
  validate: (graph: FlowGraph) =>
    request<{ ok: boolean; errors: GraphError[] }>('/pipelines/validate', { method: 'POST', body: JSON.stringify({ graph }) }),
  remove: (id: number) => request<void>(`/pipelines/${id}`, { method: 'DELETE' }),
  run: (id: number) => request<PipelineRun>(`/pipelines/${id}/run`, { method: 'POST' }),
  runs: (id: number, limit = 5) => request<PipelineRun[]>(`/pipelines/${id}/runs?limit=${limit}`),
  draft: (description: string) =>
    request<PipelineDraftGraph>('/pipelines/draft', { method: 'POST', body: JSON.stringify({ description }) }),
}

// ------------------------------------------------------------------ 改图（纯函数）

export const CATEGORY_LABEL: Record<string, string> = {
  trigger: '触发',
  source: '取素材',
  filter: '筛选',
  generate: '出片',
  review: '确认',
  publish: '发布',
}
export const CATEGORY_ICON: Record<string, string> = {
  trigger: '⏰',
  source: '📥',
  filter: '🔍',
  generate: '🎬',
  review: '✅',
  publish: '📤',
}
const CATEGORY_ORDER = ['trigger', 'source', 'filter', 'generate', 'review', 'publish']
export const categoryRank = (c: string) => {
  const i = CATEGORY_ORDER.indexOf(c)
  return i < 0 ? CATEGORY_ORDER.length : i
}

/** 默认的平台名；拿到 /accounts 的平台表后用那份。 */
export const PLATFORM_LABEL: Record<string, string> = {
  douyin: '抖音',
  kuaishou: '快手',
  bilibili: 'B站',
  xiaohongshu: '小红书',
  shipinhao: '视频号',
}

/** 认得的选项值给个中文名；后端给了 label 就用后端的。 */
const CHOICE_TEXT: Record<string, string> = {
  follow: '跟设置里的出片引擎',
  legacy: 'pi 写稿 + tuoken',
  beatreel: 'beatreel',
  auto: '自动通过',
  manual: '停在稿件台等确认',
  daily: '每天',
  everyday: '每天',
  weekdays: '工作日',
  workdays: '工作日',
  weekends: '周末',
  '9:16': '竖屏 9:16',
  '16:9': '横屏 16:9',
}

export function choiceOptions(field: NodeField): { value: string; label: string }[] {
  return (field.choices ?? []).map((c) => {
    if (Array.isArray(c)) return { value: String(c[0]), label: String(c[1] ?? c[0]) }
    if (c && typeof c === 'object') return { value: String(c.value), label: String(c.label ?? CHOICE_TEXT[c.value] ?? c.value) }
    const v = String(c)
    return { value: v, label: v === '' ? '（留空：跟设置走）' : (CHOICE_TEXT[v] ?? v) }
  })
}

const choiceLabel = (field: NodeField | undefined, value: unknown) => {
  const v = String(value ?? '')
  if (!field) return CHOICE_TEXT[v] ?? v
  return choiceOptions(field).find((o) => o.value === v)?.label ?? CHOICE_TEXT[v] ?? v
}

/** 按 when 判断这一项现在显不显示。依赖的那一项还没值时按它的默认值算（新加的节点 engine 默认 follow）。 */
export function fieldVisible(field: NodeField, config: Record<string, unknown> | null | undefined, t?: NodeType): boolean {
  const w = field.when
  if (!w) return true
  let v = config?.[w.field]
  if (v === undefined || v === null) {
    const dep = t?.fields.find((f) => f.key === w.field)
    v = dep ? fieldDefault(dep) : ''
  }
  return w.in.includes(String(v))
}

/** 一个字段的默认值；没给 default 的按类型给个空的。 */
export function fieldDefault(f: NodeField): unknown {
  if (f.default !== undefined && f.default !== null) {
    return typeof f.default === 'object' ? JSON.parse(JSON.stringify(f.default)) : f.default
  }
  switch (f.kind) {
    case 'int':
      return 0
    case 'bool':
      return false
    case 'folder':
      return { root: '', path: '' }
    case 'platform_accounts':
    case 'article_accounts':
      return {}
    case 'choice':
      return choiceOptions(f)[0]?.value ?? ''
    default:
      return ''
  }
}

export function defaultConfig(t: NodeType | undefined): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const f of t?.fields ?? []) out[f.key] = fieldDefault(f)
  return out
}

/** 管线里还没用过的最小节点 id：n1、n2…（[a-z0-9]{1,12}）。 */
export function nextNodeId(graph: FlowGraph): string {
  const used = new Set(graph.nodes.map((n) => n.id))
  for (let i = 1; ; i++) if (!used.has(`n${i}`)) return `n${i}`
}

const cloneGraph = (g: FlowGraph): FlowGraph => ({
  nodes: g.nodes.map((n) => ({ ...n, config: { ...(n.config ?? {}) } })),
  edges: g.edges.map((e) => ({ ...e })),
})

/** 从 from 顺着连线能不能走到 to。 */
export function reaches(graph: FlowGraph, from: string, to: string): boolean {
  const seen = new Set<string>()
  const stack = [from]
  while (stack.length) {
    const cur = stack.pop()!
    if (cur === to) return true
    if (seen.has(cur)) continue
    seen.add(cur)
    for (const e of graph.edges) if (e.from === cur) stack.push(e.to)
  }
  return false
}

/** 连 from → to 行不行；行就返回 null，不行返回一句原因。 */
export function connectProblem(graph: FlowGraph, types: Map<string, NodeType>, from: string, to: string): string | null {
  if (from === to) return '不能连到自己'
  const a = graph.nodes.find((n) => n.id === from)
  const b = graph.nodes.find((n) => n.id === to)
  if (!a || !b) return '节点不在这条管线里'
  const ta = types.get(a.type)
  const tb = types.get(b.type)
  if (!ta || !tb) return '不认识的节点类型'
  if (!ta.emits) return `「${ta.label}」是最后一步，后面不能再接`
  if (!tb.accepts.includes(ta.emits)) return `「${tb.label}」不收「${ta.label}」的输出`
  if (graph.edges.some((e) => e.from === from && e.to === to)) return '已经连着了'
  if (reaches(graph, to, from)) return '会连成一个圈'
  return null
}

export function addEdge(graph: FlowGraph, from: string, to: string): FlowGraph {
  const g = cloneGraph(graph)
  g.edges.push({ from, to })
  return g
}

export function removeEdge(graph: FlowGraph, from: string, to: string): FlowGraph {
  const g = cloneGraph(graph)
  g.edges = g.edges.filter((e) => !(e.from === from && e.to === to))
  return g
}

/** 在 fromId 后面接一个新节点（默认设置），返回新图和新节点 id。 */
export function addNodeAfter(graph: FlowGraph, fromId: string | null, t: NodeType): { graph: FlowGraph; id: string } {
  const g = cloneGraph(graph)
  const id = nextNodeId(g)
  g.nodes.push({ id, type: t.type, label: '', config: defaultConfig(t) })
  if (fromId) g.edges.push({ from: fromId, to: id })
  return { graph: g, id }
}

export function removeNode(graph: FlowGraph, id: string): FlowGraph {
  const g = cloneGraph(graph)
  g.nodes = g.nodes.filter((n) => n.id !== id)
  g.edges = g.edges.filter((e) => e.from !== id && e.to !== id)
  return g
}

export function updateNode(graph: FlowGraph, id: string, patch: { label?: string; config?: Record<string, unknown> }): FlowGraph {
  const g = cloneGraph(graph)
  g.nodes = g.nodes.map((n) => (n.id === id ? { ...n, ...patch } : n))
  return g
}

/** 能接在这个节点后面的节点类型，按分类排好。 */
export function nextTypes(types: NodeType[], from: NodeType | undefined): NodeType[] {
  if (!from?.emits) return []
  return types
    .filter((t) => t.accepts.includes(from.emits!))
    .sort((a, b) => categoryRank(a.category) - categoryRank(b.category))
}

// ------------------------------------------------------------------ 显示

const n = (v: unknown, d = 0) => (typeof v === 'number' ? v : Number(v ?? d) || d)

/** 视频生成节点里的模型字段 → 方块上的简称，以及哪个引擎下它算数（follow 两边都算）。 */
const MODEL_HINTS: [string, string, string[]][] = [
  ['write_model', '写稿', ['follow', 'legacy']],
  ['render_model', '成稿', ['follow', 'legacy']],
  ['image_model', '讲解图', ['follow', 'legacy']],
  ['beatreel_llm', '分镜', ['follow', 'beatreel']],
  ['beatreel_image', '生图', ['follow', 'beatreel']],
  ['beatreel_voice', '音色', ['follow', 'beatreel']],
]

/** 方块上第二行的那句话：「每天 08:00」「前 2 条」「抖音·快手」。 */
export function configSummary(
  node: { type: string; config?: Record<string, unknown> | null },
  t: NodeType | undefined,
  platforms: Record<string, string> = PLATFORM_LABEL,
): string {
  const c = node.config ?? {}
  const field = (k: string) => t?.fields.find((f) => f.key === k)
  switch (node.type) {
    case 'trigger.schedule': {
      const days = c.days ? choiceLabel(field('days'), c.days) : '每天'
      return `${days} ${String(c.time ?? '') || '--:--'}`
    }
    case 'trigger.report':
      return '日报出来时'
    case 'trigger.star':
      return '收藏一篇时'
    case 'trigger.manual':
      return '手动点才跑'
    case 'source.starred':
      return `近 ${n(c.lookback_days, 3)} 天的收藏`
    case 'source.tutorial_topics':
      return c.use_drafts === false ? '只取选题池的新题' : '先用写好的稿，再取新题'
    case 'source.folder': {
      const f = (c.folder ?? {}) as { root?: string; path?: string }
      return f.root ? `${f.root}/${f.path || ''}` : '还没选文件夹'
    }
    case 'filter.keywords': {
      const inc = String(c.include ?? '').trim()
      const exc = String(c.exclude ?? '').trim()
      return [inc && `含 ${inc}`, exc && `不含 ${exc}`].filter(Boolean).join('，') || '没设关键词'
    }
    case 'filter.limit':
      return `前 ${n(c.count)} 条`
    case 'filter.daily_quota':
      return `每天最多 ${n(c.per_day)} 条`
    case 'filter.ai_pick':
      return `AI 挑 ${n(c.count)} 条`
    case 'generate.video': {
      const eng = String(c.engine ?? 'follow')
      const tpl = String(c.template ?? '')
      const e = eng === 'follow' ? '跟设置' : eng === 'legacy' ? '老引擎' : eng
      const head = tpl && tpl !== 'auto' && eng !== 'legacy' ? `${e} · ${tpl}` : e
      // 管线自己指定了模型就带一句，只说第一个（方块上放不下更多），还有别的写「等 N 项」。
      const picked = MODEL_HINTS.filter(([k, , engines]) => engines.includes(eng) && String(c[k] ?? '').trim())
      if (!picked.length) return head
      const [k, name] = picked[0]
      const more = picked.length > 1 ? ` 等 ${picked.length} 项` : ''
      return `${head} · ${name} ${String(c[k]).trim().split('/').pop()}${more}`
    }
    case 'review.gate':
      return String(c.mode ?? 'auto') === 'manual' ? '人工确认' : '自动通过'
    case 'publish.accounts': {
      const targets = (c.targets ?? {}) as Record<string, string>
      const keys = Object.keys(targets)
      return keys.length ? keys.map((k) => platforms[k] ?? k).join('·') : '还没选平台'
    }
    case 'publish.article': {
      const targets = (c.targets ?? {}) as Record<string, string>
      const keys = Object.keys(targets)
      const where = keys.length ? keys.map((k) => platforms[k] ?? k).join('·') : '还没选平台'
      const how = String(c.write ?? 'ai') === 'ai' ? 'AI 写' : '原样发'
      const mode = c.mode === 'publish' ? '直接发布' : c.mode === 'draft' ? '存草稿' : '跟设置'
      return ` →  · `
    }
  }
  // 不认识的类型：挑第一个有值的字段说一下。
  for (const f of t?.fields ?? []) {
    const v = c[f.key]
    if (v === undefined || v === null || v === '' || typeof v === 'object') continue
    return `${f.label} ${f.kind === 'choice' ? choiceLabel(f, v) : String(v)}`
  }
  return ''
}

/** 运行记录里某个节点的进出条数；后端给对象或数组都认。 */
export function runNodeStat(run: PipelineRun | null | undefined, nodeId: string): NodeRunStat | null {
  const log = run?.log
  if (log && typeof log === 'object' && !Array.isArray(log) && log[nodeId]) return log[nodeId]
  const nodes = run?.nodes
  if (!nodes) return null
  if (Array.isArray(nodes)) return nodes.find((x) => x.node === nodeId || x.id === nodeId) ?? null
  return nodes[nodeId] ?? null
}

export const runWhen = (run: PipelineRun) => run.at ?? run.finished_at ?? run.started_at ?? run.created_at ?? null

export function runText(run: PipelineRun): string {
  if (run.status === 'pending') return '已记下，worker 一分钟内跑（有 AI 挑选的要等一会儿）'
  if (run.status === 'running') return '正在跑'
  if (run.summary) return run.summary
  if (run.error) return run.error
  return Array.isArray(run.task_ids) ? `排了 ${run.task_ids.length} 条` : run.status
}

/** 流程图模块 → 它是哪条管线的哪个节点。优先看 flow 字段，没有就按 id「flow-<管线>-<节点>」认。 */
export function flowRefOf(m: FlowModule | undefined | null): { pid: number; nid: string } | null {
  if (!m) return null
  if (m.flow) return { pid: m.flow.pipeline_id, nid: m.flow.node_id }
  const hit = /^flow-(\d+)-([a-z0-9]+)$/.exec(m.id)
  return hit ? { pid: Number(hit[1]), nid: hit[2] } : null
}
