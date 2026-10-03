import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import {
  api,
  waitOps,
  type ModuleState,
  type SettingField,
  type SystemEdge,
  type SystemModule,
  type SystemOverview as Overview,
} from '../lib/api'
import BeatreelModels from './BeatreelModels'
import { pipelinesApi } from '../lib/pipelinesApi'
import { Toggle } from './Settings'

/**
 * 产线流程图：一条线一行，行里按先后顺序摆模块，模块之间连线。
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

const NODE_W = 172
const NODE_H = 76
const GAP_X = 54
const GAP_Y = 30
const LANE_HEAD = 34
const LANE_PAD = 14
const PAD = 18

const MIN_K = 0.25
const MAX_K = 2.5
const DRAG_THRESHOLD = 4

const POLL_MS = 30_000

const STATE_STROKE: Record<ModuleState, string> = {
  ok: 'stroke-ok',
  warn: 'stroke-amber-500',
  error: 'stroke-accent',
  off: 'stroke-line',
  unknown: 'stroke-ink-soft/40',
}

const STATE_FILL: Record<ModuleState, string> = {
  ok: 'fill-ok',
  warn: 'fill-amber-500',
  error: 'fill-accent',
  off: 'fill-line',
  unknown: 'fill-ink-soft/40',
}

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

type Picked = { kind: 'module'; id: string } | { kind: 'edge'; edge: SystemEdge } | null
type View = { x: number; y: number; k: number }
type Save = (key: string, value: unknown) => Promise<void>

export default function PipelineMap() {
  const [data, setData] = useState<Overview | null>(null)
  const [fields, setFields] = useState<SettingField[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<Picked>(null)
  const [hovered, setHovered] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setData(await api.system())
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])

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

  const layout = useMemo(() => {
    const pos = new Map<string, { x: number; y: number }>()
    const bands: {
      id: string
      name: string
      desc: string
      top: number
      height: number
      sw?: string
      unit?: string
      pipeline?: { id: number; enabled: boolean }
      mods: string[]
    }[] = []
    const cols = Math.max(1, ...lanes.map((l) => l.mods.length))
    const width = PAD * 2 + cols * (NODE_W + GAP_X) - GAP_X
    let y = PAD
    for (const lane of lanes) {
      const height = LANE_HEAD + NODE_H + LANE_PAD
      bands.push({
        id: lane.id,
        name: lane.name,
        desc: lane.desc,
        top: y,
        height,
        sw: lane.switch,
        unit: lane.switch_unit,
        pipeline: lane.pipeline,
        mods: lane.mods.map((m) => m.id),
      })
      lane.mods.forEach((m, i) => pos.set(m.id, { x: PAD + i * (NODE_W + GAP_X), y: y + LANE_HEAD }))
      y += height + GAP_Y
    }
    return { pos, bands, width, height: y - GAP_Y + PAD }
  }, [lanes])

  const drawn = useMemo(() => {
    return (data?.edges ?? [])
      .filter((e) => layout.pos.has(e.from) && layout.pos.has(e.to))
      .map((e) => {
        const a = layout.pos.get(e.from)!
        const b = layout.pos.get(e.to)!
        const x1 = a.x + NODE_W
        const y1 = a.y + NODE_H / 2
        const x2 = b.x
        const y2 = b.y + NODE_H / 2
        let d: string
        let mid: { x: number; y: number }
        if (x2 >= x1) {
          // 往右走：同一行拉直线，跨行用一段平滑的曲线，免得和别的框打架。
          const dx = Math.min(70, (x2 - x1) / 2 + 24)
          d =
            Math.abs(y1 - y2) < 1
              ? `M ${x1} ${y1} H ${x2 - 7}`
              : `M ${x1} ${y1} C ${x1 + dx} ${y1} ${x2 - dx} ${y2} ${x2 - 7} ${y2}`
          mid = { x: (x1 + x2) / 2, y: (y1 + y2) / 2 }
        } else {
          // 往回走（比如成片从视频线交给上传线的第一格）：从行与行之间的空隙绕过去，进目标的上边。
          const sx = a.x + NODE_W / 2
          const tx = b.x + NODE_W / 2
          const lane = Math.max(a.y, b.y) + NODE_H + LANE_PAD + GAP_Y / 2
          d = `M ${sx} ${a.y + NODE_H} V ${lane} H ${tx} V ${b.y + NODE_H + 7}`
          mid = { x: (sx + tx) / 2, y: lane }
        }
        return { e, d, mid, on: edgeOn(e, settings) }
      })
  }, [data, layout, settings])

  // 悬停优先于选中：鼠标指到哪个模块就亮哪个和它的邻居，其余变淡。
  const focusId = hovered ?? (picked?.kind === 'module' ? picked.id : null)
  const related = useMemo(() => {
    if (!focusId) return null
    const s = new Set([focusId])
    for (const { e } of drawn) {
      if (e.from === focusId) s.add(e.to)
      if (e.to === focusId) s.add(e.from)
    }
    return s
  }, [focusId, drawn])

  // ------------------------------------------------------------------ 视角：缩放和平移
  const wrapRef = useRef<HTMLDivElement>(null)
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 })
  const [panning, setPanning] = useState(false)
  const touched = useRef(false)
  const fitted = useRef(false)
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
      if (fitted.current && !touched.current) initialView()
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [initialView])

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

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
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
    else if (e.key === 'Escape') setPicked(null)
    else return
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
      if (!on && !window.confirm(`打开「${band.name}」：到日报的钟点后，每天按顺序从它的文件夹里排几条进视频队列（出片总开关开着才会真的出片）。确定？`)) return
      setBusy(`pipe-${id}`)
      pipelinesApi
        .update(id, { enabled: !on })
        .then(() => load())
        .catch((err) => setError(err instanceof Error ? err.message : String(err)))
        .finally(() => setBusy(null))
      return
    }
    if (band.sw) void save(band.sw, !on)
    else if (band.unit) void setUnit(band.unit, !on)
  }

  const module = picked?.kind === 'module' ? (data?.modules ?? []).find((m) => m.id === picked.id) : undefined
  const nameOf = (id: string) => (data?.modules ?? []).find((m) => m.id === id)?.name ?? id

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-hidden">
      <header className="flex items-center gap-3 border-b border-line bg-surface px-5 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">🧭 产线流程图</h2>
          <p className="mt-0.5 truncate text-xs text-ink-soft">
            一条线一行，从左往右走。点方块看这一步在做什么、改它的开关和模型。滚轮缩放，拖动平移（右键在哪都能拖）。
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
      {error && <p className="px-5 py-2 text-sm text-accent">{error}</p>}
      {data?.problem && <p className="px-5 py-2 text-xs text-amber-600">{data.problem}</p>}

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
            if ((e.target as Element).closest('[data-node],[data-dot]')) return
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
              aria-label="产线流程图：每一行是一条线，方块是模块，箭头是数据流向。点方块看详情。"
              onClick={(e) => {
                if (!(e.target as Element).closest('[data-node],[data-dot]')) setPicked(null)
              }}
            >
              <defs>
                <pattern
                  id="pm-grid"
                  width={24 * view.k}
                  height={24 * view.k}
                  x={view.x}
                  y={view.y}
                  patternUnits="userSpaceOnUse"
                >
                  <circle cx={1} cy={1} r={0.9} className="fill-ink-soft/15" />
                </pattern>
                <marker id="pm-ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
                  <path d="M 0 0 L 10 5 L 0 10 z" className="fill-ink-soft" />
                </marker>
                <marker id="pm-ar-lit" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
                  <path d="M 0 0 L 10 5 L 0 10 z" className="fill-accent" />
                </marker>
                <marker
                  id="pm-ar-off"
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto"
                >
                  <path d="M 0 0 L 10 5 L 0 10 z" className="fill-line" />
                </marker>
              </defs>
              <rect width="100%" height="100%" fill="url(#pm-grid)" />

              <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
                {layout.bands.map((band) => {
                  const on = laneOn(band)
                  const busyLane =
                    (band.sw && busy === band.sw) ||
                    (band.unit && unitBusy === band.unit) ||
                    (band.pipeline && busy === `pipe-${band.pipeline.id}`)
                  const tx = on === null ? PAD + 2 : PAD + 74
                  return (
                    <g key={band.id}>
                      <rect
                        x={PAD / 2}
                        y={band.top}
                        width={layout.width - PAD}
                        height={band.height}
                        rx={14}
                        strokeDasharray={on === false ? '6 5' : undefined}
                        className={on === false ? 'fill-surface-alt/60 stroke-ink-soft/40' : 'fill-surface/70 stroke-line'}
                        strokeWidth={1}
                      />
                      {on !== null && (
                        <g
                          data-dot
                          className="cursor-pointer"
                          transform={`translate(${PAD + 2} ${band.top + 9})`}
                          onClick={() => toggleLane(band)}
                        >
                          <rect width={64} height={18} rx={9} className={on ? 'fill-ok' : 'fill-line'} />
                          <circle cx={on ? 55 : 9} cy={9} r={7} className="fill-white" />
                          <text
                            x={on ? 9 : 22}
                            y={13}
                            className={`text-[10.5px] font-medium ${on ? 'fill-white' : 'fill-ink-soft'}`}
                          >
                            {busyLane ? '…' : band.unit ? (on ? '在出片' : '停着') : on ? '开着' : '关着'}
                          </text>
                          <title>
                            {band.unit
                              ? `出片总开关（定时器 ${band.unit}）：点一下${on ? '停掉' : '打开'}`
                              : band.pipeline
                                ? `这条管线的开关：点一下${on ? '关掉' : '打开'}`
                                : `这条线的总开关：点一下${on ? '关掉' : '打开'}。手动排的不受它管。`}
                          </title>
                        </g>
                      )}
                      <text x={tx} y={band.top + 22} className="fill-ink text-[12.5px] font-semibold">
                        {band.name}
                        <tspan dx={10} className="fill-ink-soft text-[11px] font-normal">
                          {fitText(band.desc, Math.max(10, (layout.width - 200) / 12))}
                        </tspan>
                      </text>
                    </g>
                  )
                })}

                {drawn.map(({ e, d, mid, on }) => {
                  const lit = focusId !== null && (focusId === e.from || focusId === e.to)
                  const faded = related !== null && !lit
                  return (
                    <g key={edgeKey(e)} opacity={faded ? 0.25 : 1} data-edge>
                      <path
                        d={d}
                        fill="none"
                        strokeWidth={lit ? 2.2 : 1.4}
                        strokeDasharray={on ? undefined : '5 4'}
                        className={on ? (lit ? 'stroke-accent' : 'stroke-ink-soft/70') : 'stroke-line'}
                        markerEnd={`url(#${on ? (lit ? 'pm-ar-lit' : 'pm-ar') : 'pm-ar-off'})`}
                      />
                      {lit && (
                        <text
                          x={mid.x}
                          y={mid.y - 10}
                          textAnchor="middle"
                          className="fill-ink stroke-surface text-[10.5px]"
                          strokeWidth={3}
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
                          r={6}
                          className={`cursor-pointer ${on ? 'fill-ok stroke-surface' : 'fill-surface stroke-ink-soft/60'}`}
                          strokeWidth={2}
                          onClick={() => setPicked({ kind: 'edge', edge: e })}
                        >
                          <title>{`${e.label}（开关：${on ? '开' : '关'}，点一下改）`}</title>
                        </circle>
                      )}
                    </g>
                  )
                })}

                {lanes.flatMap((lane) =>
                  lane.mods.map((m) => {
                    const p = layout.pos.get(m.id)!
                    const state = stateOf(m)
                    const modelKey = modelKeyOf(m)
                    const model = modelKey ? String(settings[modelKey] ?? '') : ''
                    const selected = picked?.kind === 'module' && picked.id === m.id
                    const faded = (related !== null && !related.has(m.id)) || (related === null && laneOff.has(m.id))
                    const knobs = (m.settings?.length ?? 0) + (m.engine_config ? 1 : 0)
                    const foot = model
                      ? `🧠 ${model.split('/').pop()}`
                      : m.engine_config
                        ? '🧠 引擎模型可设'
                        : knobs
                          ? `⚙ ${knobs} 项设置`
                          : (m.schedule ?? '')
                    return (
                      <g
                        key={m.id}
                        data-node
                        transform={`translate(${p.x} ${p.y})`}
                        opacity={faded ? 0.38 : 1}
                        className="cursor-pointer"
                        onPointerEnter={() => setHovered(m.id)}
                        onPointerLeave={() => setHovered((h) => (h === m.id ? null : h))}
                        onClick={() => setPicked({ kind: 'module', id: m.id })}
                      >
                        <rect
                          width={NODE_W}
                          height={NODE_H}
                          rx={10}
                          strokeWidth={selected ? 2.5 : 1.3}
                          strokeDasharray={state === 'off' ? '5 4' : undefined}
                          className={`${state === 'off' ? 'fill-surface-alt' : 'fill-surface'} ${
                            selected ? 'stroke-accent' : STATE_STROKE[state]
                          }`}
                        />
                        <rect x={0} y={10} width={3.5} height={NODE_H - 20} rx={1.75} className={STATE_FILL[state]} />
                        <circle cx={NODE_W - 13} cy={14} r={4} className={STATE_FILL[state]}>
                          <title>{STATE_TEXT[state]}</title>
                        </circle>
                        <text x={13} y={22} className="fill-ink text-[12.5px] font-medium">
                          {fitText(m.name, 11.5)}
                        </text>
                        <text x={13} y={41} className="fill-ink-soft text-[10.5px]">
                          {KIND_TEXT[m.kind] ?? m.kind} · {STATE_TEXT[state]}
                        </text>
                        {foot && (
                          <text x={13} y={61} className="fill-ink-soft text-[10.5px]">
                            {fitText(foot, 15)}
                          </text>
                        )}
                        <title>{m.status?.text || m.desc || m.name}</title>
                      </g>
                    )
                  }),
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
            <li>方块 = 一个服务，左边色条是状态</li>
            <li>虚线 = 被开关断开的连接</li>
            <li>圆点 = 连接上的开关</li>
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

            {module && (
              <ModulePanel
                module={module}
                live={data?.live[module.id] ?? []}
                edges={drawn.filter(({ e }) => e.from === module.id || e.to === module.id).map(({ e }) => e)}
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

function PanelHead({ title, sub, onClose }: { title: string; sub: string; onClose: () => void }) {
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <h3 className="text-sm font-semibold">{title}</h3>
        <p className="mt-0.5 text-ink-soft">{sub}</p>
      </div>
      <button onClick={onClose} className="shrink-0 rounded px-1.5 text-base leading-none text-ink-soft hover:bg-surface-alt" title="关掉（Esc）">
        ×
      </button>
    </div>
  )
}

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <p className="text-[11px] font-semibold tracking-wide text-ink-soft">{title}</p>
      {children}
    </div>
  )
}

function ModulePanel({
  module, live, edges, byKey, settings, busy, save, unitBusy, setUnit, nameOf, onClose,
}: {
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
