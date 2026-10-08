import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import {
  api,
  waitOps,
  type ModuleState,
  type SettingField,
  type SystemZone,
  type SystemEdge,
  type SystemModule,
  type SystemOverview as Overview,
} from '../lib/api'
import BeatreelModels from './BeatreelModels'
import {
  CATEGORY_ICON,
  GraphSaveError,
  PLATFORM_LABEL,
  addEdge,
  configSummary,
  connectProblem,
  flowRefOf,
  flowsApi,
  isMissing,
  type FlowGraph,
  type FlowModule,
  type FlowPipeline,
  type NodeType,
} from '../lib/flowsApi'
import { loadAccounts } from './FlowFields'
import { NewPipeline, PipelineMenu } from './FlowLegend'
import FlowNodePanel, { FlowEdgePanel, FlowRuns } from './FlowNodePanel'
import { Block, PanelHead } from './FlowPanelBits'
import { Toggle } from './Settings'

/**
 * 产线流程图：按数据实际怎么流来摆——来源在左，一步步流到右边的平台，不再一条线占一行。
 * 位置是自动排的（分层布局：每个模块放在「离源头最远的那条路」那一层，层内按邻居的位置排，
 * 减少交叉），颜色表示它属于哪条线。各条线的开关在画布上方的那一排线路标签里。
 *
 * 图**不认识任何具体服务**：行、模块、连线全部来自 /api/system（宿主机采集器按
 * pipeline/system/modules.json 每分钟探测一次）。画哪几条线、哪些模块不画，看 modules.json
 * 的 map 段——图是给人看流程的，43 个模块全塞进来就没人看了，剩下的留在「系统总览」列表里。
 *
 * 画布能缩放、能拖：滚轮以鼠标位置为中心缩放；左键在空白处拖、右键或中键在任何地方拖都是平移；
 * 触屏两指捏合缩放。视角放在组件状态里，30 秒一次的刷新不会把它打回原样。
 *
 * 点一个模块，右边出它的状态、说明和**能直接改的设置**：
 *   - 设置项来自 modules.json 里这个模块的 settings 列表，就是设置中心里的同名键，改一处两处都变。
 *   - 模型按约定找：模块的 model_channel 加前缀 `model_`、横杠换下划线，就是设置键。
 *   - engine_config: "beatreel" 的模块带上 beatreel 自己的模型设置（写分镜、生图、配音）。
 *   - 箭头上带开关的连线，也在两端模块的面板里列出来。
 */

const NODE_W = 184
const NODE_H = 60
const ROW_GAP = 24
const PAD = 48
/** 卡片里两层之间的空（卡片小，连线短，不用系统总图那么宽）。 */
const CARD_GAP_X = 64
const CARD_PAD = 18
const CARD_HEAD = 30
/** 卡片标题和节点之间给节点顶上的小标签（「← 📰 每日日报」）留的高度。 */
const CARD_TAG = 14
const CARD_MIN_W = 420
/** 区（竖着的带子）里左右留的边、区与区之间的空、区顶上标题占的高度；管线行与行之间的空。 */
const ZONE_PAD = 16
const ZONE_GAP = 28
const ZONE_HEAD = 58
const ROW_SPACE = 12
/** modules.json 没写 map.zones 时的默认分区。 */
const DEFAULT_ZONES: SystemZone[] = [
  { id: 'z-src', title: '① 素材', categories: ['trigger', 'source'], lines: ['info', 'v-manual', 'v-tutorial'] },
  { id: 'z-pick', title: '② 挑选', categories: ['filter'] },
  { id: 'z-make', title: '③ 出片引擎', categories: ['generate'], lines: ['video'] },
  { id: 'z-review', title: '④ 确认', categories: ['review'], modules: ['review-gate'] },
  { id: 'z-pub', title: '⑤ 发布', categories: ['publish'], lines: ['upload'] },
]
/** 大卡片（来源、出片、发布）的边框色；管线卡片用管线自己的颜色。 */
const GROUP_COLOR = '#94a3b8'

/** 每条线一个颜色。深浅两种主题下都看得清的中等饱和色；不认识的线（以后加的）用灰。 */
const LINE_COLOR: Record<string, string> = {
  info: '#3b82f6',
  'v-material': '#f59e0b',
  'v-daily': '#6366f1',
  'v-tutorial': '#10b981',
  'v-files': '#a855f7',
  video: '#f43f5e',
  upload: '#14b8a6',
  tutorial: '#84cc16',
  article: '#64748b',
}
/** 视频管线一条一个颜色，按管线 id 轮着取；和上面固定线的颜色错开。 */
const PIPE_COLORS = ['#c084fc', '#ec4899', '#0ea5e9', '#eab308', '#f97316', '#06b6d4', '#8b5cf6', '#22c55e']
const colorOf = (line: string) => {
  if (LINE_COLOR[line]) return LINE_COLOR[line]
  const pipe = /^pipe-(\d+)$/.exec(line)
  return pipe ? PIPE_COLORS[Number(pipe[1]) % PIPE_COLORS.length] : '#94a3b8'
}

/** 方块左边的小图标：认得的模块用专门的，别的按类型。 */
const MODULE_ICON: Record<string, string> = {
  rsshub: '𝕏',
  'infohub-collect': '📡',
  'daily-report': '📰',
  'infohub-web': '🖥️',
  'reader-pick': '👀',
  autoselect: '🤖',
  'daily-video': '🗞️',
  'web-tutorials': '🔎',
  'tutorial-backlog': '♻️',
  'tutorial-library': '📘',
  'file-pick': '📁',
  'createhub-queue': '📥',
  'create-runner': '🕹️',
  writer: '✍️',
  screenshots: '📸',
  'tuoken-render': '🎞️',
  beatreel: '🎬',
  'infohub-ops': '🧰',
  'content-factory': '🏭',
  'review-gate': '✅',
  dispatcher: '📤',
  'platform-douyin': '🎵',
  'platform-bilibili': '📺',
  'platform-kuaishou': '⚡',
  'platform-xiaohongshu': '📕',
  'tuoken-write': '✏️',
  'tuoken-board': '📋',
  'factory-daily': '📝',
}
const KIND_ICON: Record<string, string> = {
  docker: '🐳',
  timer: '⏱️',
  service: '⚙️',
  script: '📜',
  api: '🔌',
  external: '🌐',
}
const iconOf = (m: FlowModule, types: Map<string, NodeType>) => {
  if (m.flow) {
    const t = types.get(m.flow.type)
    return t?.icon || m.icon || CATEGORY_ICON[t?.category ?? m.flow.type.split('.')[0]] || '🧪'
  }
  return MODULE_ICON[m.id] ?? (m.id.startsWith('pipe-') ? '🧪' : (KIND_ICON[m.kind] ?? '◻️'))
}

const STATE_COLOR: Record<ModuleState, string> = {
  ok: '#22c55e',
  warn: '#f59e0b',
  error: '#ef4444',
  off: '#9ca3af',
  unknown: '#9ca3af',
}

const MIN_K = 0.25
const MAX_K = 2.5
const DRAG_THRESHOLD = 4

const POLL_MS = 30_000



const STATE_TEXT: Record<ModuleState, string> = {
  ok: '正常',
  warn: '留意',
  error: '出错',
  off: '关着',
  unknown: '未知',
}

const KIND_TEXT: Record<string, string> = {
  docker: '容器',
  timer: '定时',
  service: '常驻',
  script: '脚本',
  api: '接口',
  external: '外部',
}

/** 模块的模型设置键。约定见文件头；没配 model_channel 的模块不调模型。 */
const modelKeyOf = (m: SystemModule): string | null =>
  m.model_channel ? `model_${m.model_channel.replace(/-/g, '_')}` : null

const stateOf = (m: SystemModule): ModuleState => m.status?.state ?? 'unknown'

/** 连线通不通：带 setting 的看设置值，不带的是固定数据流，一直通。 */
const edgeOn = (e: SystemEdge, settings: Record<string, string | number | boolean>): boolean =>
  e.setting ? Boolean(settings[e.setting]) !== Boolean(e.invert) : true

const edgeKey = (e: SystemEdge) => `${e.from}>${e.to}:${e.label}`

const clampK = (k: number) => Math.min(MAX_K, Math.max(MIN_K, k))

/** 按显示宽度截断：汉字算 1，英文数字算 0.55。SVG 的 text 不会自己换行或省略。 */
function fitText(text: string, units: number): string {
  let used = 0
  for (let i = 0; i < text.length; i++) {
    used += /[\u0000-ÿ]/.test(text[i]) ? 0.55 : 1
    if (used > units) return `${text.slice(0, Math.max(0, i - 1))}…`
  }
  return text
}

/** 显示宽度，单位同 fitText：汉字和表情算 1，英文数字算 0.55。 */
function textUnits(text: string): number {
  let used = 0
  for (const ch of text) used += /[\u0000-ÿ]/.test(ch) ? 0.55 : 1
  return used
}

/**
 * 一张卡片里的分层布局（没用库，一张卡片十来个模块）。只看两头都在这张卡片里的连线：
 *   1. 每个模块的层 = 从源头到它最长的那条路有几步；纯来源往右挪到紧挨着它的下游，别孤零零吊在最左边。
 *   2. 层内的顺序按邻居的平均位置来回排几遍（barycenter），交叉少很多。
 *   3. 纵向位置先按顺序摞起来，再往邻居的平均高度拉几轮、撞了就推开——所以不是一格一格的表格。
 * 返回的位置从 (0, 0) 算起。一条直链（管线一般就是）排出来就是一行。
 */
function layerCard(
  ids: string[],
  allEdges: { from: string; to: string }[],
  gapX: number,
): { pos: Map<string, { x: number; y: number }>; w: number; h: number } {
  const inCard = new Set(ids)
  const seq = new Map(ids.map((id, i) => [id, i]))
  const preds = new Map<string, string[]>()
  const succs = new Map<string, string[]>()
  for (const e of allEdges) {
    if (!inCard.has(e.from) || !inCard.has(e.to) || e.from === e.to) continue
    preds.set(e.to, [...(preds.get(e.to) ?? []), e.from])
    succs.set(e.from, [...(succs.get(e.from) ?? []), e.to])
  }

  const rank = new Map<string, number>()
  const visiting = new Set<string>()
  const rankOf = (id: string): number => {
    const known = rank.get(id)
    if (known !== undefined) return known
    if (visiting.has(id)) return 0 // 有环就在这儿断开，不死循环
    visiting.add(id)
    const p = preds.get(id) ?? []
    const v = p.length ? Math.max(...p.map((x) => rankOf(x) + 1)) : 0
    visiting.delete(id)
    rank.set(id, v)
    return v
  }
  ids.forEach(rankOf)
  for (const id of ids) {
    const s = succs.get(id) ?? []
    if (!(preds.get(id) ?? []).length && s.length) {
      rank.set(id, Math.max(0, Math.min(...s.map((x) => rank.get(x) ?? 0)) - 1))
    }
  }

  const maxRank = Math.max(0, ...rank.values())
  const cols: string[][] = Array.from({ length: maxRank + 1 }, () => [])
  for (const id of ids) cols[rank.get(id) ?? 0].push(id)
  const bySeq = (a: string, b: string) => (seq.get(a) ?? 0) - (seq.get(b) ?? 0)
  cols.forEach((c) => c.sort(bySeq))

  const index = new Map<string, number>()
  const reindex = () => cols.forEach((c) => c.forEach((id, i) => index.set(id, i)))
  reindex()
  const bary = (id: string, nb: Map<string, string[]>) => {
    const n = (nb.get(id) ?? []).filter((x) => index.has(x))
    return n.length ? n.reduce((t, x) => t + (index.get(x) ?? 0), 0) / n.length : (index.get(id) ?? 0)
  }
  for (let pass = 0; pass < 6; pass++) {
    const order = pass % 2 === 0 ? cols : [...cols].reverse()
    for (const c of order) {
      const nb = pass % 2 === 0 ? preds : succs
      const score = new Map(c.map((id) => [id, bary(id, nb)]))
      c.sort((a, b) => (score.get(a) ?? 0) - (score.get(b) ?? 0) || bySeq(a, b))
      reindex()
    }
  }

  const step = NODE_H + ROW_GAP
  const y = new Map<string, number>()
  cols.forEach((c) => c.forEach((id, i) => y.set(id, i * step)))
  const settle = (c: string[]) => {
    for (let i = 1; i < c.length; i++) {
      const min = (y.get(c[i - 1]) ?? 0) + step
      if ((y.get(c[i]) ?? 0) < min) y.set(c[i], min)
    }
  }
  for (let pass = 0; pass < 8; pass++) {
    for (const c of cols) {
      const want = c.map((id) => {
        const n = [...(preds.get(id) ?? []), ...(succs.get(id) ?? [])]
        return n.length ? n.reduce((t, x) => t + (y.get(x) ?? 0), 0) / n.length : (y.get(id) ?? 0)
      })
      c.forEach((id, i) => y.set(id, ((y.get(id) ?? 0) + want[i]) / 2))
      settle(c)
    }
  }
  // 收掉大段空白：从上往下扫，两个方块之间空出来超过一行的，下面的整体往上提。
  const sorted = [...y.entries()].sort((p, q) => p[1] - q[1])
  let lift = 0
  for (let i = 1; i < sorted.length; i++) {
    const gap = sorted[i][1] - sorted[i - 1][1] - lift
    if (gap > step * 1.2) lift += gap - step * 1.2
    y.set(sorted[i][0], sorted[i][1] - lift)
  }
  cols.forEach(settle)

  const minY = y.size ? Math.min(...y.values()) : 0
  const pos = new Map<string, { x: number; y: number }>()
  for (const id of ids) pos.set(id, { x: (rank.get(id) ?? 0) * (NODE_W + gapX), y: (y.get(id) ?? 0) - minY })
  const w = (maxRank + 1) * (NODE_W + gapX) - gapX
  const h = Math.max(NODE_H, ...[...pos.values()].map((p) => p.y + NODE_H))
  return { pos, w, h }
}


/** 系统模块的开关是什么（见 controlOf）。 */
type Ctl =
  | { kind: 'setting'; key: string; invert: boolean; on: boolean; text?: string }
  | { kind: 'unit'; unit: string; on: boolean; text?: string }
  | { kind: 'follows'; id: string; text: string }
  | { kind: 'manual'; text: string }
  | { kind: 'always'; text: string }

/** 画在方块和卡片标题上的小开关。点它不会顺带选中方块。 */
function MiniToggle({
  x, y, on, color, busy, title, onToggle,
}: {
  x: number
  y: number
  on: boolean
  color: string
  busy: boolean
  title: string
  onToggle: () => void
}) {
  return (
    <g
      data-node
      className={busy ? 'cursor-wait' : 'cursor-pointer'}
      opacity={busy ? 0.5 : 1}
      onClick={(e) => {
        e.stopPropagation()
        if (!busy) onToggle()
      }}
    >
      <rect x={x - 4} y={y - 4} width={36} height={24} fill="transparent" />
      <rect x={x} y={y} width={28} height={16} rx={8} fill={on ? color : undefined} className={on ? '' : 'fill-ink-soft/30'} />
      <circle cx={on ? x + 20 : x + 8} cy={y + 8} r={6} className="fill-surface" />
      <title>{busy ? '切换中…' : title}</title>
    </g>
  )
}

type Picked =
  | { kind: 'module'; id: string }
  | { kind: 'edge'; edge: SystemEdge }
  /** 视频管线的一个节点 / 两个节点之间的一条线：按管线 id + 节点 id 记，存完重新拉数据也还认得。 */
  | { kind: 'flow'; pid: number; nid: string }
  | { kind: 'flowEdge'; pid: number; from: string; to: string }
  | null
type View = { x: number; y: number; k: number }
type Save = (key: string, value: unknown) => Promise<void>
/** 正在从一个管线节点右边的小圆点往外拖线。x/y 是指针在画布坐标里的位置。 */
type Connecting = { pid: number; from: string; moduleId: string; x: number; y: number; target: string | null; problem: string | null }

export default function PipelineMap() {
  const [data, setData] = useState<Overview | null>(null)
  const [fields, setFields] = useState<SettingField[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<Picked>(null)
  const [hovered, setHovered] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  // 视频管线：图以 GET /pipelines 为准（/api/system 里的 flow 模块只管画和状态）。
  // pipes 是 null = 接口读不到（后端还没这个版本），这时管线节点只能看。
  const [pipes, setPipes] = useState<FlowPipeline[] | null>(null)
  const [nodeTypes, setNodeTypes] = useState<NodeType[] | null>(null)
  const [typesError, setTypesError] = useState<string | null>(null)
  /** 服务端校验打回来的：管线 id → 节点 id → 问题。画布上给这些节点套红圈。 */
  const [flowErrors, setFlowErrors] = useState<Record<number, Record<string, string>>>({})
  const [flowBusy, setFlowBusy] = useState(false)
  const [flowMsg, setFlowMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [runsVersion, setRunsVersion] = useState(0)
  const [platformLabels, setPlatformLabels] = useState<Record<string, string>>(PLATFORM_LABEL)
  // 拖线状态放 ref 里（指针事件里读），另存一份 state 只为了画那条跟着指针的虚线。
  const connect = useRef<(Connecting & { pointer: number }) | null>(null)
  const [connecting, setConnecting] = useState<Connecting | null>(null)

  const load = useCallback(async () => {
    try {
      const [sys, list] = await Promise.all([api.system(), flowsApi.list().catch(() => null)])
      setData(sys)
      setPipes(Array.isArray(list) ? list : null)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])

  // 节点类型表和平台名只取一次。类型表拿不到（404：后端还没上）就只能看、不能改。
  useEffect(() => {
    flowsApi
      .nodeTypes()
      .then((t) => {
        setNodeTypes(Array.isArray(t) ? t : [])
        setTypesError(null)
      })
      .catch((err) =>
        setTypesError(
          isMissing(err)
            ? '后端还没有节点类型接口（/api/pipelines/node-types），管线节点先只能看、不能改。'
            : `节点类型读不到：${err instanceof Error ? err.message : String(err)}`,
        ),
      )
    loadAccounts()
      .then((a) => setPlatformLabels({ ...PLATFORM_LABEL, ...Object.fromEntries(a.platforms.map((p) => [p.id, p.label])) }))
      .catch(() => {})
  }, [])
  const typeMap = useMemo(() => new Map((nodeTypes ?? []).map((t) => [t.type, t])), [nodeTypes])
  const pipeOf = useCallback((pid: number) => (pipes ?? []).find((p) => p.id === pid), [pipes])
  /** 这条管线能不能在图上改：有图、有类型表。 */
  const editable = useCallback(
    (pid: number) => Boolean(nodeTypes && pipeOf(pid)?.graph),
    [nodeTypes, pipeOf],
  )
  const moduleIdOf = useCallback(
    (pid: number, nid: string) =>
      ((data?.modules ?? []) as FlowModule[]).find((m) => {
        const r = flowRefOf(m)
        return r?.pid === pid && r.nid === nid
      })?.id ?? `flow-${pid}-${nid}`,
    [data],
  )

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), POLL_MS)
    return () => window.clearInterval(timer)
  }, [load])

  // 选项（模型有哪些可选、开关叫什么）只取一次：它们跟着版本走，不会在页面开着时变。
  useEffect(() => {
    api
      .settings()
      .then(setFields)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
  }, [])

  const settings = useMemo(() => data?.settings ?? {}, [data])
  const byKey = useMemo(() => new Map((fields ?? []).map((f) => [f.key, f])), [fields])

  const lanes = useMemo(() => {
    const lines = data?.lines ?? []
    const order = data?.map?.lines?.length ? data.map.lines : lines.filter((l) => l.flow).map((l) => l.id)
    const hidden = new Set(data?.map?.hide ?? [])
    return order
      .map((id) => {
        const line = lines.find((l) => l.id === id)
        if (!line) return null
        const mods = (data?.modules ?? []).filter((m) => m.line === id && !hidden.has(m.id))
        return mods.length ? { ...line, mods } : null
      })
      .filter((l): l is NonNullable<typeof l> => Boolean(l))
  }, [data])

  /**
   * 整张图按「区」从左往右排：① 素材 → ② 挑选 → ③ 出片引擎 → ④ 确认 → ⑤ 发布（modules.json 的 map.zones）。
   * 每条视频管线是一横行，从左到右穿过这几个区：它的触发和素材节点落在 ①，筛选落在 ②，视频生成落在 ③，
   * 确认落在 ④，发布落在 ⑤——同一行里的线都是平的，管线之间一根都不交叉。
   * 每个区下面是这个区各条管线**共用**的部分（出片引擎那一溜：队列、出片调度、写稿、渲染……；
   * 发布那一溜：分发器、各平台），区就是一条竖着的带子，每条管线都从里面穿过去。
   * 管线自己的引擎、模型、发哪些平台，设在它在那个区里的节点上，不是全体一套。
   *
   * 区里共用模块的排法：按区里的连线分层（layerCard）。横着排太宽（出片引擎一串五层）就竖过来排，
   * 区别被一串模块撑得老宽、管线那一行在里面空着一大段。
   *
   * 管线节点和共用模块之间的线（日报 → 触发、视频生成 → 队列、发布 → 分发器……）平时不画，
   * 两头贴小标签；指着、选中一头，或点亮这条管线时画成虚线。不进任何区的老线（map.extras）在最下面单独一张卡片。
   */
  const layout = useMemo(() => {
    const isPipe = (line: string) => line.startsWith('pipe-')
    const mods = lanes.flatMap((l) => l.mods)
    const ids = new Set(mods.map((m) => m.id))
    const all = data?.edges ?? []
    const edges = all.filter((e) => ids.has(e.from) && ids.has(e.to) && e.from !== e.to)
    // 经过一个不画的模块（数据库、模型网关这些基础设施）的两段连线，合成一条画出来：
    // 不然「InfoHub 抓取 → 数据库 → 每日日报」断在中间，抓取那两格就孤零零吊在一边。
    const seen = new Set(edges.map((e) => `${e.from}>${e.to}`))
    for (const a of all) {
      if (!ids.has(a.from) || ids.has(a.to)) continue
      for (const b of all) {
        if (b.from !== a.to || !ids.has(b.to) || b.to === a.from || seen.has(`${a.from}>${b.to}`)) continue
        seen.add(`${a.from}>${b.to}`)
        edges.push({ ...b, from: a.from, label: `${a.label} → ${b.label}` })
      }
    }

    // ---- 区和归属
    const zones: SystemZone[] = data?.map?.zones?.length ? data.map.zones : DEFAULT_ZONES
    const sysLanes = lanes.filter((l) => !isPipe(l.id))
    const zoneOfMod = new Map<string, number>()
    zones.forEach((z, zi) => (z.modules ?? []).forEach((id) => zoneOfMod.set(id, zi)))
    zones.forEach((z, zi) =>
      sysLanes
        .filter((l) => (z.lines ?? []).includes(l.id))
        .forEach((l) => l.mods.forEach((m) => zoneOfMod.has(m.id) || zoneOfMod.set(m.id, zi))),
    )
    const extras = sysLanes.flatMap((l) => l.mods.map((m) => m.id)).filter((id) => !zoneOfMod.has(id))
    const catOf = (m: FlowModule) => {
      const ref = flowRefOf(m)
      const t = m.flow?.type ?? (ref ? pipes?.find((p) => p.id === ref.pid)?.graph?.nodes.find((n) => n.id === ref.nid)?.type : '')
      return String(t ?? '').split('.')[0]
    }
    const zoneOfCat = (cat: string) => {
      const i = zones.findIndex((z) => (z.categories ?? []).includes(cat))
      return i === -1 ? zones.length - 1 : i
    }

    // ---- 每条管线：节点按管线自己的连线分先后（最长路径），各进各的区
    const pipeLanes = lanes.filter((l) => isPipe(l.id))
    const pipeEdges = edges.filter((e) => e.from.startsWith('flow-') && e.to.startsWith('flow-'))
    const rowsOf = pipeLanes.map((lane) => {
      const nids = lane.mods.map((m) => m.id)
      const inLane = new Set(nids)
      const pre = new Map<string, string[]>()
      for (const e of pipeEdges) if (inLane.has(e.to) && inLane.has(e.from)) pre.set(e.to, [...(pre.get(e.to) ?? []), e.from])
      const rk = new Map<string, number>()
      const busyIds = new Set<string>()
      const rankIn = (id: string): number => {
        const known = rk.get(id)
        if (known !== undefined) return known
        if (busyIds.has(id)) return 0
        busyIds.add(id)
        const p = pre.get(id) ?? []
        const v = p.length ? Math.max(...p.map((x) => rankIn(x) + 1)) : 0
        busyIds.delete(id)
        rk.set(id, v)
        return v
      }
      nids.forEach(rankIn)
      const perZone: string[][] = zones.map(() => [])
      lane.mods
        .slice()
        .sort((a, b) => (rk.get(a.id) ?? 0) - (rk.get(b.id) ?? 0) || nids.indexOf(a.id) - nids.indexOf(b.id))
        .forEach((m) => perZone[zoneOfCat(catOf(m as FlowModule))].push(m.id))
      return { lane, perZone }
    })

    // ---- 区里共用的那部分：横排太宽就竖排
    const colW = NODE_W + CARD_GAP_X
    const shared = zones.map((_, zi) => {
      const sids = mods.filter((m) => zoneOfMod.get(m.id) === zi).map((m) => m.id)
      if (!sids.length) return { pos: new Map<string, { x: number; y: number }>(), cols: 0, h: 0 }
      const flat = layerCard(sids, edges, CARD_GAP_X)
      const flatCols = Math.round((flat.w + CARD_GAP_X) / colW)
      if (flatCols <= 2) return { pos: flat.pos, cols: flatCols, h: flat.h }
      // 竖过来：原来的层变成行，层里的先后变成列。
      const vstep = NODE_H + 72 // 比 NODE_H + 60 高：竖排的连线才走「从上面方块底下出、下面方块顶上进」那种画法
      const byRank = new Map<number, [string, number][]>()
      for (const [id, p] of flat.pos) {
        const r = Math.round(p.x / colW)
        byRank.set(r, [...(byRank.get(r) ?? []), [id, p.y]])
      }
      const tpos = new Map<string, { x: number; y: number }>()
      for (const [r, list] of byRank) {
        list.sort((p, q) => p[1] - q[1]).forEach(([id], i) => tpos.set(id, { x: i * colW, y: r * vstep }))
      }
      const tCols = Math.max(...[...byRank.values()].map((l) => l.length))
      if (tCols >= flatCols) return { pos: flat.pos, cols: flatCols, h: flat.h }
      return { pos: tpos, cols: tCols, h: Math.max(...[...tpos.values()].map((p) => p.y)) + NODE_H }
    })

    // ---- 区的宽度和位置
    const need = zones.map((_, zi) => Math.max(1, shared[zi].cols, ...rowsOf.map((r) => r.perZone[zi].length)))
    const zx: number[] = []
    let x = PAD
    for (let zi = 0; zi < zones.length; zi++) {
      zx.push(x)
      x += ZONE_PAD * 2 + need[zi] * colW - CARD_GAP_X + ZONE_GAP
    }
    const right = x - ZONE_GAP
    const zw = zones.map((_, zi) => ZONE_PAD * 2 + need[zi] * colW - CARD_GAP_X)

    type Card = {
      id: string
      kind: 'group' | 'pipe'
      title: string
      desc: string
      color: string
      pipeline?: { id: number; enabled: boolean }
      mods: string[]
      x: number
      y: number
      w: number
      h: number
    }
    const cards: Card[] = []
    const rows: { y: number; label: string }[] = []
    const pos = new Map<string, { x: number; y: number }>()

    // 一行管线：标题（名字、开关、上次运行）一行，下面一排节点。
    let y = PAD + ZONE_HEAD
    const rowH = CARD_HEAD + CARD_TAG + NODE_H + 14
    for (const { lane, perZone } of rowsOf) {
      perZone.forEach((list, zi) =>
        list.forEach((id, i) => pos.set(id, { x: zx[zi] + ZONE_PAD + i * colW, y: y + CARD_HEAD + CARD_TAG })),
      )
      cards.push({
        id: lane.id,
        kind: 'pipe',
        title: lane.name.replace(/^管线 · /, ''),
        desc: '',
        color: colorOf(lane.id),
        pipeline: lane.pipeline,
        mods: lane.mods.map((m) => m.id),
        x: PAD - 10,
        y,
        w: right - PAD + 20,
        h: rowH,
      })
      y += rowH + ROW_SPACE
    }

    // 各区共用的部分，并排放在所有管线下面。
    const sharedTop = y + (rowsOf.length ? 34 : 0)
    if (shared.some((s) => s.cols)) rows.push({ y: sharedTop - 10, label: '各条管线共用的部分（每个区一溜，管线都从这里过）' })
    let bottom = sharedTop
    shared.forEach((s, zi) => {
      for (const [id, p] of s.pos) pos.set(id, { x: zx[zi] + ZONE_PAD + p.x, y: sharedTop + CARD_TAG + p.y })
      if (s.cols) bottom = Math.max(bottom, sharedTop + CARD_TAG + s.h)
    })
    const zoneRects = zones.map((z, zi) => ({ ...z, x: zx[zi], y: PAD, w: zw[zi], h: bottom + 24 - PAD }))

    // 不进任何区的老线：最下面一张卡片。
    if (extras.length) {
      const lay = layerCard(extras, edges, CARD_GAP_X)
      const cy = bottom + 24 + 40
      const ex = data?.map?.extras
      for (const [id, p] of lay.pos) pos.set(id, { x: PAD + CARD_PAD + p.x, y: cy + CARD_HEAD + CARD_TAG + p.y })
      cards.push({
        id: 'extras',
        kind: 'group',
        title: ex?.title ?? '其他',
        desc: ex?.desc ?? '',
        color: GROUP_COLOR,
        mods: extras,
        x: PAD,
        y: cy,
        w: Math.max(CARD_MIN_W, CARD_PAD * 2 + lay.w),
        h: CARD_HEAD + CARD_TAG + lay.h + CARD_PAD,
      })
    }

    // 管线节点 ↔ 共用模块、老线卡片 ↔ 别处：收成标签。其余（同一行管线、共用部分之间）照画。
    const extraSet = new Set(extras)
    const isCross = (e: { from: string; to: string }) =>
      e.from.startsWith('flow-') !== e.to.startsWith('flow-') || extraSet.has(e.from) !== extraSet.has(e.to)
    const inner = edges.filter((e) => !isCross(e))
    const cross = edges.filter(isCross)

    const width = Math.max(right, ...cards.map((c) => c.x + c.w)) + PAD
    const height = Math.max(bottom + 24, ...cards.map((c) => c.y + c.h)) + PAD

    const bands = lanes.map((lane) => ({
      id: lane.id,
      name: lane.name,
      desc: lane.desc,
      color: colorOf(lane.id),
      sw: lane.switch,
      unit: lane.switch_unit,
      pipeline: lane.pipeline,
      mods: lane.mods.map((m) => m.id),
    }))
    return { pos, bands, width, height, edges: inner, cross, cards, rows, zones: zoneRects }
  }, [lanes, data, pipes])

  const drawn = useMemo(() => {
    const lineOf = new Map((data?.modules ?? []).map((m) => [m.id, m.line]))
    return layout.edges.map((e) => {
      const a = layout.pos.get(e.from)!
      const b = layout.pos.get(e.to)!
      let d: string
      let mid: { x: number; y: number }
      const x1 = a.x + NODE_W
      const y1 = a.y + NODE_H / 2
      const x2 = b.x
      const y2 = b.y + NODE_H / 2
      if (b.y > a.y + NODE_H + 60 && x2 <= x1 + 4) {
        // 折行：从上一行的方块底下出来，弯下去，从下一行方块的顶上进去。
        const sx = a.x + NODE_W / 2
        const sy = a.y + NODE_H
        const tx = b.x + NODE_W / 2
        const ty = b.y
        const bend = Math.max(60, (ty - sy) * 0.5)
        d = `M ${sx} ${sy} C ${sx} ${sy + bend} ${tx} ${ty - bend} ${tx} ${ty - 9}`
        mid = { x: (sx + 3 * sx + 3 * tx + tx) / 8, y: (sy + 3 * (sy + bend) + 3 * (ty - bend) + ty) / 8 }
      } else if (x2 > x1 + 4) {
        const dx = Math.max(46, (x2 - x1) * 0.45)
        const [c1x, c2x] = [x1 + dx, x2 - dx]
        d = `M ${x1} ${y1} C ${c1x} ${y1} ${c2x} ${y2} ${x2 - 9} ${y2}`
        // 三次贝塞尔 t=0.5 的点：(P0 + 3P1 + 3P2 + P3) / 8
        mid = { x: (x1 + 3 * c1x + 3 * c2x + x2) / 8, y: (y1 + 3 * y1 + 3 * y2 + y2) / 8 }
      } else {
        // 同一层或往回连（不多见）：从底下兜一个弯过去。
        const sx = a.x + NODE_W / 2
        const tx = b.x + NODE_W / 2
        const sy = a.y + NODE_H
        const ty = b.y + NODE_H
        const low = Math.max(sy, ty) + 46
        d = `M ${sx} ${sy} C ${sx} ${low} ${tx} ${low} ${tx} ${ty + 9}`
        mid = { x: (sx + tx) / 2, y: (sy + 3 * low + 3 * low + ty) / 8 }
      }
      return { e, d, mid, on: edgeOn(e, settings), color: colorOf(lineOf.get(e.from) ?? '') }
    })
  }, [data, layout, settings])

  // 悬停优先于选中：鼠标指到哪个模块就亮哪个和它的邻居，其余变淡。
  const pickedId =
    picked?.kind === 'module' ? picked.id : picked?.kind === 'flow' ? moduleIdOf(picked.pid, picked.nid) : null
  const focusId = connecting ? connecting.moduleId : (hovered ?? pickedId)
  // 点上方的线路标签：只亮这条线的模块和它们的连线。
  const [focusLine, setFocusLine] = useState<string | null>(null)
  const related = useMemo(() => {
    if (!focusId && focusLine) {
      const s = new Set(layout.bands.find((b) => b.id === focusLine)?.mods ?? [])
      // 点亮一条管线时，把它连到的系统模块（日报、队列、分发器）也亮着。
      for (const e of layout.cross) {
        if (s.has(e.from)) s.add(e.to)
        else if (s.has(e.to)) s.add(e.from)
      }
      return s
    }
    if (!focusId) return null
    const s = new Set([focusId])
    for (const e of [...drawn.map((x) => x.e), ...layout.cross]) {
      if (e.from === focusId) s.add(e.to)
      if (e.to === focusId) s.add(e.from)
    }
    return s
  }, [focusId, focusLine, drawn, layout])

  /**
   * 管线和系统之间的线：只画指着/选中的那头连出去的，或者点亮的那条管线的。
   * 两头一个在上面的卡片里、一个在下面，从起点右边出、终点左边进，弯一下。
   */
  const crossShown = useMemo(() => {
    const lineOf = new Map((data?.modules ?? []).map((m) => [m.id, m.line]))
    return layout.cross
      .filter((e) =>
        focusId
          ? e.from === focusId || e.to === focusId
          : focusLine !== null && (lineOf.get(e.from) === focusLine || lineOf.get(e.to) === focusLine),
      )
      .map((e) => {
        const a = layout.pos.get(e.from)
        const b = layout.pos.get(e.to)
        if (!a || !b) return null
        const x1 = a.x + NODE_W
        const y1 = a.y + NODE_H / 2
        const x2 = b.x
        const y2 = b.y + NODE_H / 2
        const dx = Math.max(90, Math.abs(x2 - x1) * 0.5)
        const pipeEnd = e.from.startsWith('flow-') ? e.from : e.to
        return {
          e,
          d: `M ${x1} ${y1} C ${x1 + dx} ${y1} ${x2 - dx} ${y2} ${x2 - 9} ${y2}`,
          color: colorOf(lineOf.get(pipeEnd) ?? ''),
        }
      })
      .filter((x): x is NonNullable<typeof x> => x !== null)
  }, [layout, data, focusId, focusLine])

  /**
   * 节点顶上的小标签，替代那些不画的线（两头不在同一张卡片里的）：写它连着卡片外的哪个方块，
   * 连着好几条管线的写「N 条管线」。
   */
  const tags = useMemo(() => {
    const mods = new Map(((data?.modules ?? []) as FlowModule[]).map((m) => [m.id, m]))
    const short = (id: string) => {
      const m = mods.get(id)
      return `${m ? iconOf(m, typeMap) : ''} ${fitText(m?.name ?? id, 7)}`.trim()
    }
    // 每个方块：从哪些卡片外的方块进来、往哪些出去。管线节点合并成「N 条管线」。
    const ends = new Map<string, { inn: string[]; out: string[] }>()
    const of = (id: string) => ends.get(id) ?? ends.set(id, { inn: [], out: [] }).get(id)!
    for (const e of layout.cross) {
      of(e.to).inn.push(e.from)
      of(e.from).out.push(e.to)
    }
    const say = (arrow: string, list: string[]) => {
      if (!list.length) return ''
      const pipes = new Set(list.filter((id) => id.startsWith('flow-')).map((id) => /^flow-(\d+)-/.exec(id)?.[1]))
      const others = list.filter((id) => !id.startsWith('flow-'))
      if (!pipes.size && others.length === 1) return `${arrow} ${short(others[0])}`
      if (pipes.size === 0) return `${arrow} ${others.length} 处`
      return `${arrow} ${pipes.size} 条管线${others.length ? ` 等 ${pipes.size + others.length} 处` : ''}`
    }
    return new Map(
      [...ends].map(([id, x]) => [id, [say('←', x.inn), say('→', x.out)].filter(Boolean).join('  ')] as const),
    )
  }, [layout, data, typeMap])

  // ------------------------------------------------------------------ 视角：缩放和平移
  const wrapRef = useRef<HTMLDivElement>(null)
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 })
  const [panning, setPanning] = useState(false)
  const touched = useRef(false)
  const fitted = useRef(false)
  const fitMode = useRef(false)
  const pointers = useRef(new Map<number, { x: number; y: number }>())
  const drag = useRef<{ id: number; sx: number; sy: number; vx: number; vy: number; moved: boolean } | null>(null)
  const pinch = useRef<{ dist: number; cx: number; cy: number; view: View } | null>(null)
  const suppressClick = useRef(false)

  const fit = useCallback(() => {
    const el = wrapRef.current
    if (!el || !layout.width) return
    const cw = el.clientWidth
    const ch = el.clientHeight
    const k = clampK(Math.min((cw - 40) / layout.width, (ch - 40) / layout.height, 1.2))
    setView({ k, x: (cw - layout.width * k) / 2, y: Math.max(16, (ch - layout.height * k) / 2) })
  }, [layout.width, layout.height])

  const zoomAt = useCallback((px: number, py: number, factor: number) => {
    touched.current = true
    setView((v) => {
      const k = clampK(v.k * factor)
      const f = k / v.k
      return { k, x: px - (px - v.x) * f, y: py - (py - v.y) * f }
    })
  }, [])

  const zoomCenter = (factor: number) => {
    const el = wrapRef.current
    if (el) zoomAt(el.clientWidth / 2, el.clientHeight / 2, factor)
  }

  /**
   * 刚打开时的视角：整张图放得下、字还看得清就整张放；放不下（视频线有十来步，
   * 整张塞进窗口只剩三成大小）就按看得清的大小从左上角开始，剩下的靠拖和滚轮。
   */
  const initialView = useCallback(() => {
    const el = wrapRef.current
    if (!el || !layout.width) return
    const cw = el.clientWidth
    const ch = el.clientHeight
    const all = Math.min((cw - 40) / layout.width, (ch - 40) / layout.height, 1.2)
    if (all >= 0.6) return fit()
    const k = clampK(Math.max(0.6, Math.min(0.85, (ch - 40) / layout.height)))
    setView({ k, x: 16, y: layout.height * k < ch ? (ch - layout.height * k) / 2 : 16 })
  }, [fit, layout.width, layout.height])

  // 第一次拿到数据时定一次视角；之后窗口变大变小，只要人还没动过视角就跟着重排。
  useEffect(() => {
    if (data && lanes.length && !fitted.current) {
      fitted.current = true
      initialView()
    }
  }, [data, lanes.length, initialView])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      // 点过「适应窗口」就一直按整张放，别被刚建的监听（数据一刷新就重建）打回初始视角。
      if (fitted.current && !touched.current) (fitMode.current ? fit : initialView)()
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [initialView, fit])

  // 滚轮缩放。React 的 onWheel 是 passive 的，preventDefault 拦不住页面滚动，只能自己挂原生监听。
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const rect = el.getBoundingClientRect()
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY
      zoomAt(e.clientX - rect.left, e.clientY - rect.top, Math.exp(-dy * 0.0015))
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  // ------------------------------------------------------------------ 拖线：从管线节点右边的小圆点拖到另一个节点
  const toCanvas = (cx: number, cy: number) => {
    const rect = wrapRef.current?.getBoundingClientRect()
    return { x: (cx - (rect?.left ?? 0) - view.x) / view.k, y: (cy - (rect?.top ?? 0) - view.y) / view.k }
  }
  const cancelConnect = () => {
    connect.current = null
    setConnecting(null)
  }
  const startConnect = (e: ReactPointerEvent<SVGElement>, m: FlowModule) => {
    if (e.button !== 0) return
    const ref = flowRefOf(m)
    if (!ref || !editable(ref.pid)) return
    // 不往外层传：外层的 pointerdown 会当成拖画布。
    e.stopPropagation()
    e.preventDefault()
    const p = toCanvas(e.clientX, e.clientY)
    connect.current = { pointer: e.pointerId, pid: ref.pid, from: ref.nid, moduleId: m.id, ...p, target: null, problem: null }
    setConnecting(connect.current)
    // 抓到外层：指针拖出画布再松手也收得到。抓住之后节点收不到 pointerenter，落点用 elementFromPoint 找。
    wrapRef.current?.setPointerCapture(e.pointerId)
  }
  const moveConnect = (cx: number, cy: number) => {
    const c = connect.current
    if (!c) return
    const p = toCanvas(cx, cy)
    const el = document.elementFromPoint(cx, cy)?.closest('[data-flow-node]')
    let target: string | null = null
    let problem: string | null = null
    if (el) {
      const pid = Number(el.getAttribute('data-flow-pid'))
      const nid = el.getAttribute('data-flow-node') ?? ''
      if (!(pid === c.pid && nid === c.from)) {
        target = `${pid}:${nid}`
        const graph = pipeOf(c.pid)?.graph
        problem =
          pid !== c.pid
            ? '只能连同一条管线里的节点'
            : graph
              ? connectProblem(graph, typeMap, c.from, nid)
              : '这条管线的图读不到'
      }
    }
    connect.current = { ...c, ...p, target, problem }
    setConnecting(connect.current)
  }
  const finishConnect = (cancelled: boolean) => {
    const c = connect.current
    cancelConnect()
    suppressClick.current = true
    window.setTimeout(() => {
      suppressClick.current = false
    }, 0)
    if (cancelled || !c?.target) return
    if (c.problem) {
      setFlowMsg({ ok: false, text: `连不上：${c.problem}` })
      return
    }
    const graph = pipeOf(c.pid)?.graph
    const to = c.target.split(':')[1]
    if (graph) void saveGraph(c.pid, addEdge(graph, c.from, to))
  }

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (connect.current) return
    if (e.pointerType === 'mouse' && e.button > 2) return
    // 中键默认是浏览器的自动滚动，拦掉。
    if (e.button === 1) e.preventDefault()
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (pointers.current.size === 2) {
      const [p, q] = [...pointers.current.values()]
      const rect = e.currentTarget.getBoundingClientRect()
      pinch.current = {
        dist: Math.hypot(p.x - q.x, p.y - q.y) || 1,
        cx: (p.x + q.x) / 2 - rect.left,
        cy: (p.y + q.y) / 2 - rect.top,
        view,
      }
      drag.current = null
      for (const id of pointers.current.keys()) e.currentTarget.setPointerCapture(id)
      return
    }
    // 在哪儿按下都先记着；挪过几个像素才算拖。没挪就松手，是模块或圆点自己的 click。
    drag.current = { id: e.pointerId, sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, moved: false }
  }

  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (connect.current?.pointer === e.pointerId) return moveConnect(e.clientX, e.clientY)
    if (!pointers.current.has(e.pointerId)) return
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    const pz = pinch.current
    if (pz && pointers.current.size >= 2) {
      const [p, q] = [...pointers.current.values()]
      const rect = e.currentTarget.getBoundingClientRect()
      const cx = (p.x + q.x) / 2 - rect.left
      const cy = (p.y + q.y) / 2 - rect.top
      const k = clampK(pz.view.k * (Math.hypot(p.x - q.x, p.y - q.y) / pz.dist))
      const f = k / pz.view.k
      touched.current = true
      setView({ k, x: cx - (pz.cx - pz.view.x) * f, y: cy - (pz.cy - pz.view.y) * f })
      return
    }
    const d = drag.current
    if (!d || d.id !== e.pointerId) return
    const dx = e.clientX - d.sx
    const dy = e.clientY - d.sy
    if (!d.moved) {
      if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return
      d.moved = true
      touched.current = true
      setPanning(true)
      // 真拖起来才抓指针：只是点一下的话不抓，模块自己的 click 才收得到。
      e.currentTarget.setPointerCapture(e.pointerId)
    }
    setView((v) => ({ ...v, x: d.vx + dx, y: d.vy + dy }))
  }

  const onPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (connect.current?.pointer === e.pointerId) {
      if (e.type !== 'pointercancel') moveConnect(e.clientX, e.clientY)
      return finishConnect(e.type === 'pointercancel')
    }
    pointers.current.delete(e.pointerId)
    if (pointers.current.size < 2) pinch.current = null
    if (drag.current?.id === e.pointerId) {
      if (drag.current.moved) {
        // 拖完松手时浏览器还会补一个 click，别让它选中或取消选中什么。
        suppressClick.current = true
        window.setTimeout(() => {
          suppressClick.current = false
        }, 0)
      }
      drag.current = null
      setPanning(false)
    }
  }

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const step = 60
    const move = (dx: number, dy: number) => {
      touched.current = true
      setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }))
    }
    if (e.key === '+' || e.key === '=') zoomCenter(1.2)
    else if (e.key === '-' || e.key === '_') zoomCenter(1 / 1.2)
    else if (e.key === '0') fit()
    else if (e.key === 'ArrowLeft') move(step, 0)
    else if (e.key === 'ArrowRight') move(-step, 0)
    else if (e.key === 'ArrowUp') move(0, step)
    else if (e.key === 'ArrowDown') move(0, -step)
    else if (e.key === 'Escape') {
      if (connect.current) cancelConnect()
      else setPicked(null)
    } else return
    e.preventDefault()
  }

  // ------------------------------------------------------------------ 保存
  const save: Save = async (key, value) => {
    if (
      key === 'createhub_auto_upload' &&
      value &&
      !window.confirm('打开自动上传后，新出的片子不经你确认就会直接发布，发出去就收不回。确定打开？')
    ) {
      return
    }
    if (
      key === 'createhub_tutorial_auto_upload' &&
      value &&
      !window.confirm('打开后教程片出完不经你确认就发出去。教程片用的是别人写的教程和截图，确定打开？')
    ) {
      return
    }
    setBusy(key)
    try {
      await api.saveSettings({ [key]: value })
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(null)
    }
  }

  // ------------------------------------------------------------------ 定时器开关
  const timerOf = useCallback(
    (unit: string) => {
      for (const m of data?.modules ?? []) {
        const t = m.timers?.find((x) => x.unit === unit)
        if (t) return t
      }
      return undefined
    },
    [data],
  )
  const [unitBusy, setUnitBusy] = useState<string | null>(null)
  const [unitMsg, setUnitMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const queued = (data?.live?.['createhub-queue'] ?? []).join('；')
  const setUnit = async (unit: string, on: boolean) => {
    if (
      on &&
      !window.confirm(
        unit === 'infohub-create.timer'
          ? `打开出片总开关：队列里排着的视频会开始一条条出片（每条几十分钟，花写稿、生图、配音的钱），开机也会自己起来。${queued ? `\n\n现在队列：${queued}` : ''}\n\n确定打开？`
          : `打开定时器 ${unit}：它会按自己的钟点开始跑（可能花钱），开机也会自己起来。确定？`,
      )
    ) {
      return
    }
    setUnitBusy(unit)
    setUnitMsg({ ok: true, text: `${on ? '打开' : '关掉'} ${unit}：已提交，等服务器上的助手…` })
    try {
      const r = await waitOps(await api.setUnit(unit, on))
      setUnitMsg({ ok: r.status === 'done', text: r.result || (r.status === 'done' ? '好了' : '没成功') })
      await load()
    } catch (err) {
      setUnitMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setUnitBusy(null)
    }
  }

  /** 一行的总开关现在是开是关；这一行没有总开关就是 null。 */
  const laneOn = (band: { sw?: string; unit?: string; pipeline?: { enabled: boolean } }): boolean | null =>
    band.pipeline
      ? band.pipeline.enabled
      : band.sw
        ? Boolean(settings[band.sw])
        : band.unit
          ? Boolean(timerOf(band.unit)?.active)
          : null
  const laneOff = new Set(
    layout.bands.filter((b) => laneOn(b) === false).flatMap((b) => b.mods),
  )
  const masterBand = layout.bands.find((b) => b.unit)
  const master = masterBand?.unit ? timerOf(masterBand.unit) : undefined
  const toggleLane = (band: { name: string; sw?: string; unit?: string; pipeline?: { id: number; enabled: boolean } }) => {
    const on = laneOn(band)
    if (on === null) return
    if (band.pipeline) {
      const id = band.pipeline.id
      if (!on && !window.confirm(`打开「${band.name}」：之后它按自己的触发节点（定时、日报出来、收藏）挑素材排进视频队列，出片总开关开着才会真的出片、花钱。确定？`)) return
      setBusy(`pipe-${id}`)
      flowsApi
        .update(id, { enabled: !on })
        .then(() => load())
        .catch((err) => setError(err instanceof Error ? err.message : String(err)))
        .finally(() => setBusy(null))
      return
    }
    if (band.sw) void save(band.sw, !on)
    else if (band.unit) void setUnit(band.unit, !on)
  }

  // ------------------------------------------------------------------ 视频管线：存图
  /** 整张图 PUT 回去；通过了重新拉数据，select 决定之后选中哪个节点（null 取消，undefined 不动）。 */
  const saveGraph = useCallback(
    async (pid: number, graph: FlowGraph, select?: string | null): Promise<boolean> => {
      setFlowBusy(true)
      try {
        await flowsApi.saveGraph(pid, graph)
        setFlowErrors((prev) => {
          const next = { ...prev }
          delete next[pid]
          return next
        })
        setFlowMsg(null)
        await load()
        setRunsVersion((v) => v + 1)
        if (select === null) setPicked(null)
        else if (select !== undefined) setPicked({ kind: 'flow', pid, nid: select })
        return true
      } catch (err) {
        if (err instanceof GraphSaveError) {
          const byNode = Object.fromEntries(err.errors.filter((x) => x.node).map((x) => [x.node!, x.message]))
          setFlowErrors((prev) => ({ ...prev, [pid]: byNode }))
          const label = (nid: string) => {
            const n = graph.nodes.find((x) => x.id === nid)
            return n ? n.label || typeMap.get(n.type)?.label || n.type : nid
          }
          const lines = err.errors.map((x) => (x.node ? `「${label(x.node)}」${x.message}` : x.message))
          setFlowMsg({ ok: false, text: `没存上：${[err.message, ...lines.filter((l) => l !== err.message)].join('；')}（标红圈的节点）` })
        } else {
          setFlowMsg({ ok: false, text: `没存上：${err instanceof Error ? err.message : String(err)}` })
        }
        return false
      } finally {
        setFlowBusy(false)
      }
    },
    [load, typeMap],
  )

  // 选中的管线节点被删了（别处改的、或者刚删的），面板跟着收起。
  useEffect(() => {
    if (!pipes || !picked) return
    if (picked.kind === 'flow') {
      const g = pipes.find((p) => p.id === picked.pid)?.graph
      if (g && !g.nodes.some((n) => n.id === picked.nid)) setPicked(null)
      if (!pipes.some((p) => p.id === picked.pid)) setPicked(null)
    } else if (picked.kind === 'flowEdge') {
      const g = pipes.find((p) => p.id === picked.pid)?.graph
      if (!g || !g.edges.some((e) => e.from === picked.from && e.to === picked.to)) setPicked(null)
    }
  }, [pipes, picked])

  const modById = useMemo(() => new Map(((data?.modules ?? []) as FlowModule[]).map((m) => [m.id, m])), [data])

  /**
   * 一个系统模块怎么开关。认的顺序：modules.json 的 control.setting（指定一个设置键，可反着用）→
   * enabled_setting → 背后的 .timer → control.follows（跟着谁跑）→ control.manual → 其余都算常驻。
   * 管线节点返回 null：它们的开关是整条管线的，在卡片标题上。
   */
  const controlOf = useCallback(
    (m: SystemModule): Ctl | null => {
      if (flowRefOf(m as FlowModule) || m.pipeline_id != null) return null
      const c = m.control ?? {}
      if (c.setting) {
        return { kind: 'setting', key: c.setting, invert: Boolean(c.invert), on: Boolean(settings[c.setting]) !== Boolean(c.invert), text: c.text }
      }
      if (m.enabled_setting) {
        return { kind: 'setting', key: m.enabled_setting, invert: false, on: Boolean(settings[m.enabled_setting]), text: c.text }
      }
      const t = m.timers?.[0]
      if (t) return { kind: 'unit', unit: t.unit, on: t.active, text: c.text }
      if (c.follows) return { kind: 'follows', id: c.follows, text: c.text ?? '' }
      if (c.manual) return { kind: 'manual', text: c.manual }
      return { kind: 'always', text: c.always ?? `${KIND_TEXT[m.kind] ?? '服务'}，一直开着，不用开关` }
    },
    [settings],
  )
  /** 跟着这个模块跑的那些（关它之前提醒一句）。 */
  const followersOf = (id: string) =>
    ((data?.modules ?? []) as SystemModule[]).filter((x) => x.control?.follows === id).map((x) => x.name)
  const ctlTitle = (m: SystemModule, ctl: Ctl): string => {
    switch (ctl.kind) {
      case 'setting':
        return ctl.text ?? `开关：设置里的「${byKey.get(ctl.key)?.label ?? ctl.key}」，现在${ctl.on ? '开着' : '关着'}`
      case 'unit':
        return ctl.text ?? `开关：定时器 ${ctl.unit}，现在${ctl.on ? '开着' : '停着'}`
      case 'follows':
        return `没有自己的开关，跟着「${modById.get(ctl.id)?.name ?? ctl.id}」跑${ctl.text ? `：${ctl.text}` : ''}（点「跟随」看它）`
      case 'manual':
        return `没有开关：${ctl.text}`
      default:
        return `没有开关：${ctl.text}`
    }
  }
  const toggleControl = (m: SystemModule, ctl: Ctl) => {
    if (ctl.kind === 'setting') {
      void save(ctl.key, !ctl.on !== ctl.invert)
    } else if (ctl.kind === 'unit') {
      if (ctl.on) {
        const deps = followersOf(m.id)
        if (
          !window.confirm(
            `关掉「${m.name}」（${ctl.unit}）：现在就停，开机也不会自己起来。${deps.length ? `\n\n跟着它跑的也会一起停：${deps.join('、')}` : ''}\n\n确定？`,
          )
        ) {
          return
        }
      }
      void setUnit(ctl.unit, !ctl.on)
    }
  }
  /** 两个同一条管线的节点之间的线：返回管线和两端节点 id；别的线返回 null。 */
  const flowEdgeOf = (e: SystemEdge) => {
    const a = flowRefOf(modById.get(e.from))
    const b = flowRefOf(modById.get(e.to))
    return a && b && a.pid === b.pid ? { pid: a.pid, from: a.nid, to: b.nid } : null
  }

  const module = picked?.kind === 'module' ? (data?.modules ?? []).find((m) => m.id === picked.id) : undefined
  const nameOf = (id: string) => (data?.modules ?? []).find((m) => m.id === id)?.name ?? id
  const flowPicked = picked?.kind === 'flow' ? picked : null
  const flowPipe = flowPicked ? pipeOf(flowPicked.pid) : undefined
  const flowModule = flowPicked ? modById.get(moduleIdOf(flowPicked.pid, flowPicked.nid)) : undefined
  const flowEdgePicked = picked?.kind === 'flowEdge' ? picked : null
  const flowEdgePipe = flowEdgePicked ? pipeOf(flowEdgePicked.pid) : undefined

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-hidden">
      <header className="flex items-center gap-3 border-b border-line bg-surface px-5 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">🧭 产线流程图</h2>
          <p className="mt-0.5 truncate text-xs text-ink-soft">
            从上往下：① 素材从哪来 → ② 视频管线 → ③ 出片 → ④ 确认和发布。方块右上角是它的开关；「跟随」= 跟着别的模块跑，「常驻」= 一直开着，「手动」= 你点了才动。卡片之间的线收成小标签，指着方块才画出来。
          </p>
        </div>
        {masterBand?.unit && (
          <div
            className={`flex shrink-0 items-center gap-2.5 rounded-lg border px-3 py-1.5 text-xs ${
              master?.active ? 'border-ok/50 bg-ok/5' : 'border-line bg-surface-alt/50'
            }`}
            title="出片调度定时器：每 2 分钟从队列里认领一条出片。关着的时候，各条线照样往队列里排，但一条都不会做。"
          >
            <span className="font-semibold">出片总开关</span>
            <span className={master?.active ? 'text-ok' : 'text-ink-soft'}>
              {unitBusy === masterBand.unit ? '切换中…' : master?.active ? '开着' : '停着'}
            </span>
            <Toggle on={Boolean(master?.active)} onChange={(v) => void setUnit(masterBand.unit!, v)} />
          </div>
        )}
        <button
          onClick={() => void load()}
          className="shrink-0 rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt"
        >
          刷新
        </button>
      </header>

      {unitMsg && (
        <p className={`px-5 py-1.5 text-xs ${unitMsg.ok ? 'text-ok' : 'text-accent'}`}>
          {unitMsg.text}
          <button onClick={() => setUnitMsg(null)} className="ml-2 text-ink-soft hover:text-ink">
            ×
          </button>
        </p>
      )}
      {flowMsg && (
        <p className={`px-5 py-1.5 text-xs ${flowMsg.ok ? 'text-ok' : 'text-accent'}`}>
          {flowMsg.text}
          <button onClick={() => setFlowMsg(null)} className="ml-2 text-ink-soft hover:text-ink">
            ×
          </button>
        </p>
      )}
      {error && <p className="px-5 py-2 text-sm text-accent">{error}</p>}
      {data?.problem && <p className="px-5 py-2 text-xs text-amber-600">{data.problem}</p>}

      {layout.bands.length > 0 && (
        <div className="flex gap-1.5 overflow-x-auto border-b border-line bg-surface px-5 py-2">
          {layout.bands.map((band) => {
            const on = laneOn(band)
            const lit = focusLine === band.id
            const busyLane =
              (band.sw && busy === band.sw) ||
              (band.unit && unitBusy === band.unit) ||
              (band.pipeline && busy === `pipe-${band.pipeline.id}`)
            return (
              <div
                key={band.id}
                className={`flex shrink-0 items-center gap-1.5 rounded-full border py-0.5 pr-1 pl-2.5 text-xs transition-colors ${
                  lit ? 'bg-surface-alt' : on === false ? 'opacity-55' : ''
                }`}
                style={{ borderColor: lit ? band.color : undefined }}
                title={band.desc}
              >
                <button
                  onClick={() => setFocusLine((cur) => (cur === band.id ? null : band.id))}
                  className="flex items-center gap-1.5 py-0.5"
                >
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: band.color }} />
                  <span className={lit ? 'font-semibold' : ''}>{band.name}</span>
                </button>
                {on !== null ? (
                  busyLane ? (
                    <span className="px-1 text-ink-soft">…</span>
                  ) : (
                    <span className="origin-right scale-[0.8]">
                      <Toggle on={on} onChange={() => toggleLane(band)} />
                    </span>
                  )
                ) : (
                  <span className="w-1" />
                )}
                {band.pipeline && pipes && (
                  <PipelineMenu
                    pipeline={band.pipeline}
                    name={pipeOf(band.pipeline.id)?.name ?? band.name}
                    onMsg={(ok, text) => setFlowMsg({ ok, text })}
                    onRan={() => setRunsVersion((v) => v + 1)}
                    onDone={(deleted) => {
                      if (deleted && (picked?.kind === 'flow' || picked?.kind === 'flowEdge') && picked.pid === band.pipeline!.id) {
                        setPicked(null)
                      }
                      if (deleted && focusLine === band.id) setFocusLine(null)
                      void load()
                    }}
                  />
                )}
              </div>
            )
          })}
          {pipes && (
            <NewPipeline
              types={nodeTypes}
              onMsg={(ok, text) => setFlowMsg({ ok, text })}
              onCreated={(p) => {
                void load()
                if (p) setFocusLine(`pipe-${p.id}`)
              }}
            />
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <div
          ref={wrapRef}
          tabIndex={0}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onContextMenu={(e) => e.preventDefault()}
          onClickCapture={(e) => {
            if (suppressClick.current) {
              e.stopPropagation()
              e.preventDefault()
            }
          }}
          onDoubleClick={(e) => {
            if ((e.target as Element).closest('[data-node],[data-dot],[data-handle]')) return
            const rect = e.currentTarget.getBoundingClientRect()
            zoomAt(e.clientX - rect.left, e.clientY - rect.top, 1.6)
          }}
          onKeyDown={onKeyDown}
          className={`relative min-w-0 flex-1 touch-none overflow-hidden bg-surface-alt/20 outline-none select-none ${
            panning ? 'cursor-grabbing' : 'cursor-grab'
          }`}
          aria-label="产线流程图画布：滚轮缩放，拖动平移，加号减号缩放，0 适应窗口，方向键平移"
        >
          {!data && !error && <p className="py-10 text-center text-sm text-ink-soft">加载中…</p>}
          {data && (
            <svg
              width="100%"
              height="100%"
              className="block"
              role="img"
              aria-label="产线流程图：从左往右是数据流向，颜色是线路。点方块看详情。"
              onClick={(e) => {
                if (!(e.target as Element).closest('[data-node],[data-dot],[data-handle]')) {
                  setPicked(null)
                  setFocusLine(null)
                }
              }}
            >
              <defs>
                <pattern
                  id="pm-grid"
                  width={28 * view.k}
                  height={28 * view.k}
                  x={view.x}
                  y={view.y}
                  patternUnits="userSpaceOnUse"
                >
                  <circle cx={1} cy={1} r={1} className="fill-ink-soft/15" />
                </pattern>
                <marker id="pm-ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="context-stroke" />
                </marker>
                <filter id="pm-shadow" x="-10%" y="-20%" width="120%" height="160%">
                  <feDropShadow dx="0" dy="2" stdDeviation="3" floodOpacity="0.10" />
                </filter>
                <style>{`
                  @keyframes pm-flow { to { stroke-dashoffset: -24; } }
                  .pm-flow { animation: pm-flow 1.4s linear infinite; }
                  @media (prefers-reduced-motion: reduce) { .pm-flow { animation: none; } }
                `}</style>
              </defs>
              <rect width="100%" height="100%" fill="url(#pm-grid)" />

              <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
                {layout.zones.map((z) => (
                  // 区：竖着的一条带子，管线行从里面横穿过去，下半截是这个区共用的模块。
                  <g key={z.id} pointerEvents="none">
                    <rect
                      x={z.x}
                      y={z.y}
                      width={z.w}
                      height={z.h}
                      rx={18}
                      fill={GROUP_COLOR}
                      fillOpacity={0.06}
                      stroke={GROUP_COLOR}
                      strokeOpacity={0.35}
                      strokeDasharray="5 5"
                    />
                    <text x={z.x + ZONE_PAD} y={z.y + 25} className="fill-ink text-[15px] font-semibold">
                      {z.title}
                    </text>
                    {z.desc && (
                      <text x={z.x + ZONE_PAD} y={z.y + 44} className="fill-ink-soft text-[11px]">
                        {fitText(z.desc, (z.w - 2 * ZONE_PAD) / 11)}
                      </text>
                    )}
                  </g>
                ))}
                {layout.rows.map((r) => (
                  <text key={r.label} x={PAD} y={r.y} className="fill-ink-soft text-[13px] font-semibold tracking-wide">
                    {r.label}
                  </text>
                ))}
                {layout.cards.map((c) => {
                  const pipe = c.kind === 'pipe'
                  const p = c.pipeline ? pipeOf(c.pipeline.id) : undefined
                  const on = c.pipeline?.enabled ?? true
                  const lit = focusLine === c.id
                  const faded = related !== null && !lit && !c.mods.some((id) => related.has(id))
                  const last = p?.last_run
                  const when = last?.at
                    ? new Date(last.at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Shanghai' })
                    : ''
                  const sub = pipe
                    ? [on ? '开着' : '关着', last ? `上次 ${when}${last.summary ? ` · ${last.summary}` : ''}` : '还没跑过'].join(' · ')
                    : c.desc
                  const titleX = c.x + CARD_PAD + (pipe ? 16 : 0)
                  const toggleX = titleX + textUnits(c.title) * (pipe ? 13 : 14) + 10
                  const subX = pipe && c.pipeline ? toggleX + 38 : toggleX
                  const band = pipe ? layout.bands.find((b) => b.id === c.id) : undefined
                  return (
                    <g key={c.id} opacity={faded ? 0.35 : 1}>
                      <rect
                        x={c.x}
                        y={c.y}
                        width={c.w}
                        height={c.h}
                        rx={20}
                        fill={c.color}
                        fillOpacity={lit ? 0.09 : pipe ? 0.045 : 0.03}
                        stroke={c.color}
                        strokeOpacity={lit ? 0.7 : pipe ? (on ? 0.3 : 0.2) : 0.35}
                        strokeWidth={lit ? 2 : 1.2}
                        strokeDasharray={on ? undefined : '6 5'}
                      />
                      <g
                        data-node
                        className={pipe ? 'cursor-pointer' : ''}
                        onClick={() => {
                          if (!pipe) return
                          setPicked(null)
                          setFocusLine((cur) => (cur === c.id ? null : c.id))
                        }}
                      >
                        {pipe && <circle cx={c.x + CARD_PAD + 5} cy={c.y + 19} r={5} fill={c.color} fillOpacity={on ? 1 : 0.4} />}
                        <text
                          x={titleX}
                          y={c.y + 23.5}
                          className={`${pipe ? 'text-[13px]' : 'text-[14px]'} font-semibold ${on ? 'fill-ink' : 'fill-ink-soft'}`}
                        >
                          {c.title}
                        </text>
                        <text x={subX} y={c.y + 23} className="fill-ink-soft text-[11px]">
                          {fitText(sub, Math.max(8, (c.x + c.w - subX - CARD_PAD) / 11))}
                        </text>
                        <title>{pipe ? '点一下：只看这条管线和它连着的模块（再点一下取消）' : c.desc}</title>
                      </g>
                      {pipe && band && c.pipeline && (
                        <MiniToggle
                          x={toggleX}
                          y={c.y + 11}
                          on={on}
                          color={c.color}
                          busy={busy === `pipe-${c.pipeline.id}`}
                          title={on ? '这条管线开着，点一下关掉' : '这条管线关着，点一下打开'}
                          onToggle={() => toggleLane(band)}
                        />
                      )}
                    </g>
                  )
                })}
                {drawn.map(({ e, d, mid, on, color }) => {
                  const lit = focusId !== null && (focusId === e.from || focusId === e.to)
                  const inLine = related !== null && related.has(e.from) && related.has(e.to)
                  const faded = related !== null && !lit && !inLine
                  const fe = flowEdgeOf(e)
                  const fePicked =
                    fe !== null && flowEdgePicked !== null && flowEdgePicked.pid === fe.pid &&
                    flowEdgePicked.from === fe.from && flowEdgePicked.to === fe.to
                  // 「视频生成」后面那根线不是直接连过去的：视频生成只是排进出片队列，片子在「③ 出片」里做好，
                  // 才回到这条管线的确认、发布。画成点线，上面写明。
                  const viaMake =
                    fe !== null && pipeOf(fe.pid)?.graph?.nodes.find((n) => n.id === fe.from)?.type === 'generate.video'
                  return (
                    <g key={edgeKey(e)} opacity={faded ? 0.15 : 1} data-edge>
                      <path
                        d={d}
                        fill="none"
                        stroke={on ? color : 'currentColor'}
                        strokeOpacity={on ? (lit ? 0.9 : 0.4) : 0.25}
                        strokeWidth={lit ? 3 : 2}
                        strokeDasharray={viaMake ? '2 6' : on ? undefined : '5 5'}
                        strokeLinecap="round"
                        markerEnd="url(#pm-ar)"
                        className={on ? '' : 'text-ink-soft'}
                      />
                      {viaMake && (
                        <text
                          x={mid.x}
                          y={mid.y - 10}
                          textAnchor="middle"
                          className="fill-ink-soft stroke-surface text-[10.5px] font-medium"
                          strokeWidth={3.5}
                          paintOrder="stroke"
                        >
                          出好片后
                          <title>视频生成只是把这条排进出片队列；片子由「③ 出片引擎」下面共用的出片调度和引擎做好，再到这条管线的确认、发布</title>
                        </text>
                      )}
                      {on && !viaMake && (
                        // 流动的小点：开着的连线上数据在走。
                        <path
                          d={d}
                          fill="none"
                          stroke={color}
                          strokeWidth={lit ? 3 : 2.2}
                          strokeDasharray="1.5 10.5"
                          strokeLinecap="round"
                          className="pm-flow"
                        />
                      )}
                      {(lit || inLine) && !viaMake && (
                        <text
                          x={mid.x}
                          y={mid.y - 9}
                          textAnchor="middle"
                          className="fill-ink stroke-surface text-[10.5px]"
                          strokeWidth={3.5}
                          paintOrder="stroke"
                        >
                          {e.label}
                        </text>
                      )}
                      {e.setting && (
                        <circle
                          data-dot
                          cx={mid.x}
                          cy={mid.y}
                          r={6.5}
                          fill={on ? color : undefined}
                          className={`cursor-pointer stroke-surface ${on ? '' : 'fill-surface-alt'}`}
                          strokeWidth={2.5}
                          onClick={() => setPicked({ kind: 'edge', edge: e })}
                        >
                          <title>{`${e.label}（开关：${on ? '开' : '关'}，点一下改）`}</title>
                        </circle>
                      )}
                      {!e.setting && fe && (
                        // 管线里两个节点之间的线：中间一个中性色的小圆点，点开能删。
                        <circle
                          data-dot
                          cx={mid.x}
                          cy={mid.y}
                          r={fePicked ? 6 : 4.5}
                          className={`cursor-pointer stroke-ink-soft ${fePicked ? 'fill-ink-soft' : 'fill-surface'}`}
                          strokeWidth={1.6}
                          onClick={() => setPicked({ kind: 'flowEdge', ...fe })}
                        >
                          <title>点一下：看这条连线、删掉它</title>
                        </circle>
                      )}
                    </g>
                  )
                })}

                {crossShown.map(({ e, d, color }) => (
                  <g key={`x:${edgeKey(e)}`} pointerEvents="none">
                    <path
                      d={d}
                      fill="none"
                      stroke={color}
                      strokeOpacity={0.75}
                      strokeWidth={2}
                      strokeDasharray="6 5"
                      strokeLinecap="round"
                      markerEnd="url(#pm-ar)"
                    />
                  </g>
                ))}

                {lanes.flatMap((lane) =>
                  lane.mods.map((mod) => {
                    const m = mod as FlowModule
                    const p = layout.pos.get(m.id)!
                    const color = colorOf(m.line)
                    const state = stateOf(m)
                    const modelKey = modelKeyOf(m)
                    const model = modelKey ? String(settings[modelKey] ?? '') : ''
                    const ref = flowRefOf(m)
                    const flowNode = ref ? pipeOf(ref.pid)?.graph?.nodes.find((n) => n.id === ref.nid) : undefined
                    const flowType = m.flow ? typeMap.get(m.flow.type) : flowNode ? typeMap.get(flowNode.type) : undefined
                    const selected = ref
                      ? picked?.kind === 'flow' && picked.pid === ref.pid && picked.nid === ref.nid
                      : picked?.kind === 'module' && picked.id === m.id
                    const faded = related !== null && !related.has(m.id)
                    const dim = related === null && laneOff.has(m.id)
                    const knobs = (m.settings?.length ?? 0) + (m.engine_config ? 1 : 0)
                    // 管线节点：名字是节点自己的名字（空就用类型名），第二行是类型 + 设置摘要。
                    const typeLabel = flowType?.label ?? m.flow?.type ?? flowNode?.type ?? ''
                    const name = ref ? (flowNode?.label || m.flow?.label || typeLabel || m.name) : m.name
                    const summary = ref
                      ? configSummary(flowNode ?? { type: m.flow?.type ?? '', config: m.flow?.config }, flowType, platformLabels)
                      : ''
                    const foot = ref
                      ? name === typeLabel
                        ? summary
                        : [typeLabel, summary].filter(Boolean).join(' · ')
                      : model
                        ? `🧠 ${model.split('/').pop()}`
                        : m.engine_config
                          ? '🧠 引擎模型可设'
                          : knobs
                            ? `⚙ ${knobs} 项设置`
                            : (m.schedule ?? '')
                    // 系统模块的开关：自己的开关（设置键 / 定时器），或者写明它听谁的（跟随 / 常驻 / 手动）。
                    const ctl = ref ? null : controlOf(m)
                    const leader = ctl?.kind === 'follows' ? modById.get(ctl.id) : undefined
                    const leaderCtl = leader ? controlOf(leader) : null
                    const leaderOff = leaderCtl !== null && (leaderCtl.kind === 'setting' || leaderCtl.kind === 'unit') && !leaderCtl.on
                    const switchable = ctl !== null && (ctl.kind === 'setting' || ctl.kind === 'unit')
                    const off = state === 'off' || (switchable && !(ctl as { on: boolean }).on) || leaderOff
                    const sysFoot = leaderOff ? `跟着「${leader?.name}」，它关着` : m.status?.text || foot || STATE_TEXT[state]
                    const flowErr = ref ? flowErrors[ref.pid]?.[ref.nid] : undefined
                    const canLink = Boolean(ref && editable(ref.pid) && flowType?.emits)
                    const showHandle = canLink && !connecting && (hovered === m.id || selected)
                    const dropKey = ref ? `${ref.pid}:${ref.nid}` : ''
                    const dropping = connecting !== null && connecting.target === dropKey
                    return (
                      <g
                        key={m.id}
                        data-node
                        data-flow-node={ref?.nid}
                        data-flow-pid={ref?.pid}
                        transform={`translate(${p.x} ${p.y})`}
                        opacity={faded ? 0.3 : dim ? 0.62 : 1}
                        className="cursor-pointer"
                        onPointerEnter={() => setHovered(m.id)}
                        onPointerLeave={() => setHovered((h) => (h === m.id ? null : h))}
                        onClick={() =>
                          setPicked(ref ? { kind: 'flow', pid: ref.pid, nid: ref.nid } : { kind: 'module', id: m.id })
                        }
                      >
                        {(flowErr || dropping) && (
                          // 红圈：服务端校验说这个节点有问题；拖线时落点上的圈：绿 = 能连，红 = 不能连。
                          <rect
                            x={-5}
                            y={-5}
                            width={NODE_W + 10}
                            height={NODE_H + 10}
                            rx={(NODE_H + 10) / 2}
                            fill="none"
                            stroke={dropping ? (connecting?.problem ? '#ef4444' : '#22c55e') : '#ef4444'}
                            strokeWidth={2.5}
                            strokeDasharray={dropping ? undefined : '6 3'}
                          >
                            {flowErr && <title>{flowErr}</title>}
                          </rect>
                        )}
                        <rect
                          width={NODE_W}
                          height={NODE_H}
                          rx={NODE_H / 2}
                          filter="url(#pm-shadow)"
                          className={off ? 'fill-surface-alt' : 'fill-surface'}
                          stroke={color}
                          strokeOpacity={selected ? 1 : off ? 0.35 : 0.55}
                          strokeWidth={selected ? 2.6 : 1.4}
                          strokeDasharray={off ? '5 4' : undefined}
                        />
                        <circle cx={NODE_H / 2} cy={NODE_H / 2} r={NODE_H / 2 - 7} fill={color} fillOpacity={off ? 0.08 : 0.16} />
                        <text
                          x={NODE_H / 2}
                          y={NODE_H / 2 + 6}
                          textAnchor="middle"
                          className="text-[17px]"
                          opacity={off ? 0.5 : 1}
                        >
                          {iconOf(m, typeMap)}
                        </text>
                        <text x={NODE_H + 2} y={25} className={`text-[12.5px] font-medium ${off ? 'fill-ink-soft' : 'fill-ink'}`}>
                          {fitText(name, ctl ? 7 : 10.5)}
                        </text>
                        <circle cx={NODE_H + 6} cy={39.5} r={3.2} fill={STATE_COLOR[state]} />
                        <text x={NODE_H + 13} y={43} className="fill-ink-soft text-[10.5px]">
                          {fitText(ref ? foot || STATE_TEXT[state] : sysFoot, 12.5)}
                        </text>
                        {ctl && switchable && (
                          <MiniToggle
                            x={NODE_W - 44}
                            y={12}
                            on={(ctl as { on: boolean }).on}
                            color={color}
                            busy={
                              (ctl.kind === 'setting' && busy === ctl.key) || (ctl.kind === 'unit' && unitBusy === ctl.unit)
                            }
                            title={`${ctlTitle(m, ctl)}（点一下${(ctl as { on: boolean }).on ? '关掉' : '打开'}）`}
                            onToggle={() => toggleControl(m, ctl)}
                          />
                        )}
                        {ctl && !switchable && (
                          <g
                            data-node
                            onClick={(e) => {
                              if (ctl.kind !== 'follows') return
                              e.stopPropagation()
                              setPicked({ kind: 'module', id: ctl.id })
                            }}
                          >
                            <rect
                              x={NODE_W - 46}
                              y={12}
                              width={32}
                              height={16}
                              rx={8}
                              className="fill-surface-alt stroke-line"
                              strokeWidth={1}
                            />
                            <text x={NODE_W - 30} y={23.5} textAnchor="middle" className="fill-ink-soft text-[10px]">
                              {ctl.kind === 'follows' ? '跟随' : ctl.kind === 'manual' ? '手动' : '常驻'}
                            </text>
                            <title>{ctlTitle(m, ctl)}</title>
                          </g>
                        )}
                        <title>
                          {ref
                            ? [flowErr && `⚠ ${flowErr}`, m.status?.text, flowType?.desc].filter(Boolean).join('\n') || name
                            : m.status?.text || m.desc || m.name}
                        </title>
                        {tags.get(m.id) && (
                          // 顶上的小标签：替代不画的那根线（管线 ↔ 系统）。指着这个方块时那根线才画出来。
                          <g pointerEvents="none">
                            <rect
                              x={NODE_H - 8}
                              y={-10}
                              width={Math.min(NODE_W - NODE_H + 4, textUnits(tags.get(m.id)!) * 10 + 16)}
                              height={18}
                              rx={9}
                              className="fill-surface"
                              stroke={color}
                              strokeOpacity={0.45}
                            />
                            <text x={NODE_H} y={3} className="fill-ink-soft text-[10px]">
                              {fitText(tags.get(m.id)!, (NODE_W - NODE_H - 12) / 10)}
                            </text>
                          </g>
                        )}
                        {showHandle && (
                          // 拖线的把手：从这儿按住拖到同一条管线的另一个方块上，松手就连上。
                          <g
                            data-handle
                            className="cursor-crosshair"
                            onPointerDown={(e) => startConnect(e, m)}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <circle cx={NODE_W} cy={NODE_H / 2} r={13} fill="transparent" />
                            <circle cx={NODE_W} cy={NODE_H / 2} r={6.5} fill={color} className="stroke-surface" strokeWidth={2.5} />
                            <title>按住拖到下一步的方块上，连一条线</title>
                          </g>
                        )}
                      </g>
                    )
                  }),
                )}

                {connecting && layout.pos.get(connecting.moduleId) && (
                  // 拖线时跟着指针的虚线。不接指针事件，免得 elementFromPoint 找落点时找到它自己。
                  <g pointerEvents="none">
                    <path
                      d={(() => {
                        const s = layout.pos.get(connecting.moduleId)!
                        const x1 = s.x + NODE_W
                        const y1 = s.y + NODE_H / 2
                        const dx = Math.max(30, Math.abs(connecting.x - x1) * 0.4)
                        return `M ${x1} ${y1} C ${x1 + dx} ${y1} ${connecting.x - dx} ${connecting.y} ${connecting.x} ${connecting.y}`
                      })()}
                      fill="none"
                      stroke={connecting.target ? (connecting.problem ? '#ef4444' : '#22c55e') : colorOf(`pipe-${connecting.pid}`)}
                      strokeWidth={2.2}
                      strokeDasharray="6 5"
                      strokeLinecap="round"
                    />
                    <circle cx={connecting.x} cy={connecting.y} r={4} fill={colorOf(`pipe-${connecting.pid}`)} />
                    {connecting.problem && (
                      <text
                        x={connecting.x + 10}
                        y={connecting.y - 10}
                        className="fill-accent stroke-surface text-[11px]"
                        strokeWidth={3.5}
                        paintOrder="stroke"
                      >
                        {connecting.problem}
                      </text>
                    )}
                  </g>
                )}
              </g>
            </svg>
          )}

          {/* 缩放按钮：放在画布右下角，pointerdown 不往下传，免得按按钮变成拖画布。 */}
          <div
            className="absolute right-3 bottom-3 flex items-center gap-0.5 rounded-lg border border-line bg-surface/95 p-0.5 text-xs shadow-sm"
            onPointerDown={(e) => e.stopPropagation()}
            onDoubleClick={(e) => e.stopPropagation()}
          >
            <button onClick={() => zoomCenter(1 / 1.25)} className="h-7 w-7 rounded hover:bg-surface-alt" title="缩小（-）">
              −
            </button>
            <button
              onClick={() => {
                const el = wrapRef.current
                if (el) zoomAt(el.clientWidth / 2, el.clientHeight / 2, 1 / view.k)
              }}
              className="h-7 min-w-[3.25rem] rounded px-1 tabular-nums hover:bg-surface-alt"
              title="还原到 100%"
            >
              {Math.round(view.k * 100)}%
            </button>
            <button onClick={() => zoomCenter(1.25)} className="h-7 w-7 rounded hover:bg-surface-alt" title="放大（+）">
              +
            </button>
            <button
              onClick={() => {
                touched.current = false
                fitMode.current = true
                fit()
              }}
              className="h-7 rounded px-2 hover:bg-surface-alt"
              title="整张图放进窗口（0）"
            >
              适应窗口
            </button>
          </div>

          <ul
            className="pointer-events-none absolute bottom-3 left-3 hidden max-w-[60%] flex-wrap gap-x-4 gap-y-0.5 rounded-lg bg-surface/90 px-3 py-1.5 text-[11px] text-ink-soft lg:flex"
          >
            <li>颜色 = 线路，小圆点 = 状态</li>
            <li>流动的线 = 开着的连接，虚线 = 断开的</li>
            <li>线上的圆点 = 这条连接的开关</li>
            <li>🧠 = 能换模型 · ⚙ = 能改设置</li>
          </ul>
        </div>

        <aside className="flex w-[22rem] shrink-0 flex-col border-l border-line bg-surface">
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 text-xs">
            {!picked && (
              <div className="space-y-2 text-ink-soft">
                <p className="text-sm font-semibold text-ink">点一个方块</p>
                <p className="leading-relaxed">
                  右边会列出这一步在做什么、现在的状态，以及能直接改的设置：开关、每天几条、用哪个模型。
                  改完立刻存，和设置中心里是同一份。
                </p>
                <p className="leading-relaxed">点箭头上的圆点，可以断开或接上那条连接。</p>
                <p className="leading-relaxed">
                  视频管线（上面一排里带 ⋯ 的线）就画在这张图上：点它的方块改这一步的设置、「＋ 接下一步」加节点；
                  鼠标指着方块时右边会冒出一个小圆点，按住拖到同一条管线的另一个方块上就连一条线；
                  管线里线中间的白点点开能删线。「＋ 新建管线」在那一排最后。
                </p>
                <p className="leading-relaxed">
                  画布：滚轮缩放（以鼠标为中心），空白处左键拖、或右键在任何地方拖来平移，双击放大；
                  键盘 + − 缩放、0 适应窗口、方向键平移。
                </p>
              </div>
            )}

            {picked?.kind === 'edge' && (
              <div className="space-y-3">
                <PanelHead title={picked.edge.label} sub={`${nameOf(picked.edge.from)} → ${nameOf(picked.edge.to)}`} onClose={() => setPicked(null)} />
                {picked.edge.setting && byKey.get(picked.edge.setting) && (
                  <EdgeSwitch edge={picked.edge} field={byKey.get(picked.edge.setting)!} settings={settings} busy={busy} save={save} />
                )}
              </div>
            )}

            {flowPicked && flowPipe && (
              <FlowNodePanel
                pipeline={flowPipe}
                nodeId={flowPicked.nid}
                module={flowModule}
                types={nodeTypes}
                typesError={typesError}
                error={flowErrors[flowPicked.pid]?.[flowPicked.nid]}
                busy={flowBusy}
                saveGraph={saveGraph}
                runsVersion={runsVersion}
                platformLabels={platformLabels}
                onClose={() => setPicked(null)}
              />
            )}
            {flowPicked && !flowPipe && (
              // 管线接口读不到（后端还没上），只能看 /api/system 给的那点东西。
              <div className="space-y-3">
                <PanelHead
                  title={flowModule?.name ?? flowPicked.nid}
                  sub={`视频管线 #${flowPicked.pid} 的一步`}
                  onClose={() => setPicked(null)}
                />
                {flowModule?.status?.text && <p className="leading-relaxed">{flowModule.status.text}</p>}
                <p className="leading-relaxed text-ink-soft">
                  {pipes ? '这条管线已经不在了。' : '管线接口（/api/pipelines）读不到，先只能看、不能改。'}
                </p>
                {pipes === null && <FlowRuns pid={flowPicked.pid} nodeId={flowPicked.nid} version={runsVersion} />}
              </div>
            )}

            {flowEdgePicked && flowEdgePipe && (
              <FlowEdgePanel
                pipeline={flowEdgePipe}
                from={flowEdgePicked.from}
                to={flowEdgePicked.to}
                types={nodeTypes}
                busy={flowBusy}
                saveGraph={saveGraph}
                onClose={() => setPicked(null)}
              />
            )}

            {module && (
              <ModulePanel
                module={module}
                live={data?.live[module.id] ?? []}
                edges={[...drawn.map(({ e }) => e), ...layout.cross].filter((e) => e.from === module.id || e.to === module.id)}
                control={controlOf(module)}
                controlText={(() => {
                  const c = controlOf(module)
                  return c ? ctlTitle(module, c) : ''
                })()}
                onToggleControl={() => {
                  const c = controlOf(module)
                  if (c) toggleControl(module, c)
                }}
                onPickModule={(id) => setPicked({ kind: 'module', id })}
                byKey={byKey}
                settings={settings}
                busy={busy}
                save={save}
                unitBusy={unitBusy}
                setUnit={setUnit}
                nameOf={nameOf}
                onClose={() => setPicked(null)}
              />
            )}
          </div>
        </aside>
      </div>
    </section>
  )
}

// ====================================================================== 右侧面板

function ModulePanel({
  module, live, edges, byKey, settings, busy, save, unitBusy, setUnit, nameOf, onClose,
  control, controlText, onToggleControl, onPickModule,
}: {
  control: Ctl | null
  controlText: string
  onToggleControl: () => void
  onPickModule: (id: string) => void
  module: SystemModule
  live: string[]
  edges: SystemEdge[]
  byKey: Map<string, SettingField>
  settings: Record<string, string | number | boolean>
  busy: string | null
  save: Save
  unitBusy: string | null
  setUnit: (unit: string, on: boolean) => Promise<void>
  nameOf: (id: string) => string
  onClose: () => void
}) {
  const state = stateOf(module)
  const modelKey = modelKeyOf(module)
  const keys = [...new Set([...(modelKey ? [modelKey] : []), ...(module.settings ?? [])])].filter((k) => byKey.has(k))
  const models = keys.filter((k) => k.startsWith('model_'))
  const others = keys.filter((k) => !k.startsWith('model_'))
  // 连线上的开关：上面已经列过的键不再列一遍。
  const switches = edges.filter((e) => e.setting && byKey.has(e.setting) && !keys.includes(e.setting))

  return (
    <div className="space-y-4">
      <PanelHead
        title={module.name}
        sub={`${KIND_TEXT[module.kind] ?? module.kind} · ${STATE_TEXT[state]}${module.schedule ? ` · ${module.schedule}` : ''}`}
        onClose={onClose}
      />
      <div className="space-y-1.5">
        {module.status?.text && <p className="leading-relaxed">{module.status.text}</p>}
        {module.desc && <p className="leading-relaxed text-ink-soft">{module.desc}</p>}
        {live.map((line) => (
          <p key={line} className="text-ink-soft">
            {line}
          </p>
        ))}
      </div>

      {control && (
        <Block title="🔌 开关">
          <div className="flex items-center gap-3 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
            <span className="min-w-0 flex-1 leading-relaxed">{controlText}</span>
            {(control.kind === 'setting' || control.kind === 'unit') &&
              (busy === (control.kind === 'setting' ? control.key : '') || unitBusy === (control.kind === 'unit' ? control.unit : '') ? (
                <span className="text-ink-soft">切换中…</span>
              ) : (
                <Toggle on={control.on} onChange={() => onToggleControl()} />
              ))}
            {control.kind === 'follows' && (
              <button
                onClick={() => onPickModule(control.id)}
                className="shrink-0 rounded-md border border-line px-2 py-1 hover:bg-surface-alt"
              >
                看「{nameOf(control.id)}」
              </button>
            )}
          </div>
        </Block>
      )}

      {module.pipeline_id != null && (
        <p className="rounded-md border border-line bg-surface-alt/40 px-3 py-2 leading-relaxed">
          这是一条视频管线：文件夹、每天几条、要求，在工作台「🧪 视频管线」里改；开关在这一行的行首。
        </p>
      )}

      {(module.timers ?? []).length > 0 && (
        <Block title="⏱ 定时器">
          {module.timers!.map((t) => (
            <div key={t.unit} className="space-y-1.5 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
              <div className="flex items-center gap-3">
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">{t.active ? '开着' : '停着'}</span>
                  <span className="block font-mono text-ink-soft">{t.unit}</span>
                </span>
                {unitBusy === t.unit ? (
                  <span className="text-ink-soft">切换中…</span>
                ) : (
                  <Toggle on={t.active} onChange={(v) => void setUnit(t.unit, v)} />
                )}
              </div>
              <p className="leading-relaxed text-ink-soft">
                {t.enabled === t.active
                  ? `开机后${t.enabled ? '会' : '不会'}自己起来。`
                  : t.enabled
                    ? '注意：现在停着，但服务器一重启它会自己起来（只 stop 没 disable）。在这里关一次就彻底关了。'
                    : '现在开着，但开机不会自己起来。'}
              </p>
            </div>
          ))}
        </Block>
      )}

      {models.length > 0 && (
        <Block title="🧠 模型">
          {models.map((k) => (
            <PanelField key={k} field={byKey.get(k)!} value={settings[k]} busy={busy === k} save={save} />
          ))}
          <p className="leading-relaxed text-ink-soft">
            服务器上的工作台助手每分钟同步一次，之后才开始跑的任务用新模型。
          </p>
        </Block>
      )}

      {others.length > 0 && (
        <Block title="⚙️ 设置">
          {others.map((k) => (
            <PanelField key={k} field={byKey.get(k)!} value={settings[k]} busy={busy === k} save={save} />
          ))}
        </Block>
      )}

      {switches.length > 0 && (
        <Block title="🔌 连接">
          {switches.map((e) => (
            <EdgeSwitch
              key={edgeKey(e)}
              edge={e}
              field={byKey.get(e.setting!)!}
              settings={settings}
              busy={busy}
              save={save}
              caption={`${nameOf(e.from)} → ${nameOf(e.to)}：${e.label}`}
            />
          ))}
        </Block>
      )}

      {module.engine_config === 'beatreel' && (
        <Block title="🧠 beatreel 用的模型">
          <BeatreelModels compact />
        </Block>
      )}

      {(module.entry || module.config?.length || module.status?.detail) && (
        <Block title="📄 在哪儿">
          {module.entry && (
            <p className="break-all text-ink-soft">
              入口：<span className="font-mono">{module.entry}</span>
            </p>
          )}
          {(module.config ?? []).map((c) => (
            <p key={c.label} className="break-all text-ink-soft">
              {c.label}：{c.path ? <span className="font-mono">{c.path}</span> : null}
              {c.note ? ` ${c.note}` : ''}
            </p>
          ))}
          {module.status?.detail && (
            <p className="whitespace-pre-wrap break-words font-mono text-[11px] text-ink-soft">{module.status.detail}</p>
          )}
        </Block>
      )}
    </div>
  )
}

function EdgeSwitch({
  edge, field, settings, busy, save, caption,
}: {
  edge: SystemEdge
  field: SettingField
  settings: Record<string, string | number | boolean>
  busy: string | null
  save: Save
  caption?: string
}) {
  const on = edgeOn(edge, settings)
  return (
    <div className="space-y-1.5 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
      <div className="flex items-center gap-3">
        <span className="min-w-0 flex-1">
          <span className="block font-medium">{field.label}</span>
          {caption && <span className="block text-ink-soft">{caption}</span>}
        </span>
        {busy === edge.setting ? (
          <span className="text-ink-soft">保存中…</span>
        ) : (
          <Toggle on={on} onChange={(v) => void save(edge.setting!, edge.invert ? !v : v)} />
        )}
      </div>
      {field.help && <p className="leading-relaxed text-ink-soft">{field.help}</p>}
    </div>
  )
}

const panelCtrl =
  'w-full min-w-0 rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent disabled:opacity-50'

/**
 * 面板里的一项设置。开关、下拉改了就存；文字和数字按回车或移开焦点才存，
 * 免得打一个字存一次。
 */
function PanelField({ field, value, busy, save }: { field: SettingField; value: unknown; busy: boolean; save: Save }) {
  const current = value ?? field.value
  const [text, setText] = useState(String(current ?? ''))
  useEffect(() => setText(String(current ?? '')), [current])
  const dirty = text !== String(current ?? '')
  const commit = () => {
    if (!dirty) return
    if (field.kind === 'int') {
      const n = Number(text)
      if (!Number.isFinite(n)) return setText(String(current ?? ''))
      void save(field.key, Math.trunc(n))
    } else {
      void save(field.key, text)
    }
  }

  return (
    <div className="space-y-1.5 rounded-md border border-line bg-surface-alt/40 px-3 py-2">
      {field.kind === 'bool' ? (
        <div className="flex items-center gap-3">
          <span className="min-w-0 flex-1 font-medium">{field.label}</span>
          {busy ? <span className="text-ink-soft">保存中…</span> : <Toggle on={Boolean(current)} onChange={(v) => void save(field.key, v)} />}
        </div>
      ) : (
        <>
          <p className="flex items-center gap-2 font-medium">
            <span className="flex-1">{field.label}</span>
            {busy && <span className="font-normal text-ink-soft">保存中…</span>}
            {!busy && dirty && <span className="font-normal text-accent">回车保存</span>}
          </p>
          {field.kind === 'choice' ? (
            <select
              value={String(current ?? '')}
              disabled={busy}
              onChange={(e) => void save(field.key, e.target.value)}
              className={panelCtrl}
            >
              {[...new Set([String(current ?? ''), ...field.choices])].map((c) => (
                <option key={c} value={c}>
                  {c === '' ? '（留空）' : c}
                </option>
              ))}
            </select>
          ) : (
            <input
              type={field.kind === 'int' ? 'number' : 'text'}
              value={text}
              disabled={busy}
              onChange={(e) => setText(e.target.value)}
              onBlur={commit}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commit()
                if (e.key === 'Escape') setText(String(current ?? ''))
              }}
              className={panelCtrl}
            />
          )}
        </>
      )}
      {field.help && <p className="leading-relaxed text-ink-soft">{field.help}</p>}
    </div>
  )
}
