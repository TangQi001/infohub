import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api,
  type ModuleState,
  type SettingField,
  type SystemEdge,
  type SystemModule,
  type SystemOverview as Overview,
} from '../lib/api'
import { Toggle } from './Settings'

/**
 * 产线流程图：一条线一行，行里按先后顺序摆模块，模块之间连线。
 *
 * 图**不认识任何具体服务**：行、模块、连线全部来自 /api/system（宿主机采集器按
 * tools/system/modules.json 每分钟探测一次）。画哪几条线、哪些模块不画，看 modules.json
 * 的 map 段——图是给人看流程的，43 个模块全塞进来就没人看了，剩下的留在「系统总览」列表里。
 *
 * 点一个模块，右边出它的状态、说明、开关和模型：
 *   - 开关就是设置里的同名键，和系统总览、设置中心读写的是同一份。
 *   - 模型按约定找：模块的 model_channel 加前缀 `model_`、横杠换下划线，就是设置键。
 *     这样加一个「这一步也调模型」的模块，只改 modules.json 一处。
 */

const NODE_W = 156
const NODE_H = 68
const GAP_X = 46
const GAP_Y = 34
const LANE_HEAD = 24
const PAD_L = 14
const PAD_T = 10

const POLL_MS = 30_000

const STATE_STROKE: Record<ModuleState, string> = {
  ok: 'stroke-ok',
  warn: 'stroke-amber-500',
  error: 'stroke-accent',
  off: 'stroke-line',
  unknown: 'stroke-ink-soft/40',
}

const STATE_FILL: Record<ModuleState, string> = {
  ok: 'fill-ok/10',
  warn: 'fill-amber-500/10',
  error: 'fill-accent/10',
  off: 'fill-surface-alt',
  unknown: 'fill-surface-alt',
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

type Picked = { kind: 'module'; id: string } | { kind: 'edge'; edge: SystemEdge } | null

export default function PipelineMap() {
  const [data, setData] = useState<Overview | null>(null)
  const [fields, setFields] = useState<SettingField[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<Picked>(null)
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

  const settings = data?.settings ?? {}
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
    const laneY: { id: string; name: string; desc: string; y: number }[] = []
    let y = PAD_T
    for (const lane of lanes) {
      y += LANE_HEAD
      laneY.push({ id: lane.id, name: lane.name, desc: lane.desc, y })
      lane.mods.forEach((m, i) => pos.set(m.id, { x: PAD_L + i * (NODE_W + GAP_X), y }))
      y += NODE_H + GAP_Y
    }
    const cols = Math.max(1, ...lanes.map((l) => l.mods.length))
    return {
      pos,
      laneY,
      width: PAD_L * 2 + cols * (NODE_W + GAP_X) - GAP_X,
      height: y - GAP_Y + PAD_T,
    }
  }, [lanes])

  const drawn = useMemo(() => {
    const modules = new Map((data?.modules ?? []).map((m) => [m.id, m]))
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
          // 往回走（比如成片从视频线交给上传线的第一格）：从底下绕过去，进目标的上边。
          const sx = a.x + NODE_W / 2
          const tx = b.x + NODE_W / 2
          const lane = Math.max(a.y, b.y) + NODE_H + GAP_Y / 2
          d = `M ${sx} ${a.y + NODE_H} V ${lane} H ${tx} V ${b.y + NODE_H + 7}`
          mid = { x: (sx + tx) / 2, y: lane }
        }
        return { e, d, mid, on: edgeOn(e, settings), from: modules.get(e.from), to: modules.get(e.to) }
      })
  }, [data, layout, settings])

  const save = async (key: string, value: unknown) => {
    if (
      key === 'createhub_auto_upload' &&
      value &&
      !window.confirm('打开自动上传后，新出的片子不经你确认就会直接发布，发出去就收不回。确定打开？')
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

  const module = picked?.kind === 'module' ? (data?.modules ?? []).find((m) => m.id === picked.id) : undefined
  const highlight = picked?.kind === 'module' ? picked.id : null

  return (
    <section className="flex min-w-[24rem] flex-1 flex-col overflow-hidden">
      <header className="flex items-center gap-3 border-b border-line bg-surface px-5 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">🧭 产线流程图</h2>
          <p className="mt-0.5 text-xs text-ink-soft">
            一条线一行，从左往右走。点方块看这一步是什么、开关在哪、用的哪个模型。
          </p>
        </div>
        <button
          onClick={() => void load()}
          className="shrink-0 rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface-alt"
        >
          刷新
        </button>
      </header>

      {error && <p className="px-5 py-2 text-sm text-accent">{error}</p>}
      {data?.problem && <p className="px-5 py-2 text-xs text-amber-600">{data.problem}</p>}

      <div className="flex min-h-0 flex-1">
        <div className="min-w-0 flex-1 overflow-auto px-5 py-4">
          {!data && !error && <p className="py-10 text-center text-sm text-ink-soft">加载中…</p>}
          {data && (
            <svg
              width={layout.width}
              height={layout.height}
              viewBox={`0 0 ${layout.width} ${layout.height}`}
              className="max-w-none"
              role="img"
              aria-label="产线流程图：每一行是一条线，方块是模块，箭头是数据流向。点方块看详情。"
            >
              <defs>
                <marker id="pm-ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
                  <path d="M 0 0 L 10 5 L 0 10 z" className="fill-ink-soft" />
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

              {layout.laneY.map((lane) => (
                <text key={lane.id} x={PAD_L} y={lane.y - 9} className="fill-ink-soft text-[11px]">
                  {lane.name}
                </text>
              ))}

              {drawn.map(({ e, d, mid, on }) => {
                const lit = highlight === e.from || highlight === e.to
                return (
                  <g key={`${e.from}>${e.to}:${e.label}`}>
                    <path
                      d={d}
                      fill="none"
                      strokeWidth={lit ? 2 : 1.3}
                      strokeDasharray={on ? undefined : '4 3'}
                      className={on ? (lit ? 'stroke-accent' : 'stroke-ink-soft/70') : 'stroke-line'}
                      markerEnd={`url(#${on ? 'pm-ar' : 'pm-ar-off'})`}
                    />
                    {e.setting && (
                      <circle
                        cx={mid.x}
                        cy={mid.y}
                        r={5}
                        className={`cursor-pointer ${on ? 'fill-ok stroke-ok' : 'fill-surface stroke-line'}`}
                        strokeWidth={1.5}
                        onClick={() => setPicked({ kind: 'edge', edge: e })}
                      >
                        <title>{`${e.label}（开关：${on ? '开' : '关'}）`}</title>
                      </circle>
                    )}
                    {lit && (
                      <text x={mid.x} y={mid.y - 9} textAnchor="middle" className="fill-ink-soft text-[10px]">
                        {e.label}
                      </text>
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
                  const selected = highlight === m.id
                  return (
                    <g key={m.id} className="cursor-pointer" onClick={() => setPicked({ kind: 'module', id: m.id })}>
                      <rect
                        x={p.x}
                        y={p.y}
                        width={NODE_W}
                        height={NODE_H}
                        rx={6}
                        strokeWidth={selected ? 2.5 : 1.5}
                        strokeDasharray={state === 'off' ? '5 4' : undefined}
                        className={`${STATE_FILL[state]} ${selected ? 'stroke-accent' : STATE_STROKE[state]}`}
                      />
                      <text x={p.x + 11} y={p.y + 22} className="fill-ink text-[12.5px] font-medium">
                        {m.name.length > 11 ? `${m.name.slice(0, 11)}…` : m.name}
                      </text>
                      <text x={p.x + 11} y={p.y + 40} className="fill-ink-soft text-[10.5px]">
                        {KIND_TEXT[m.kind] ?? m.kind} · {STATE_TEXT[state]}
                      </text>
                      {model && (
                        <text x={p.x + 11} y={p.y + 57} className="fill-ink-soft text-[10.5px]">
                          🧠 {model.split('/').pop()}
                        </text>
                      )}
                      <title>{m.status?.text || m.desc || m.name}</title>
                    </g>
                  )
                }),
              )}
            </svg>
          )}

          <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-ink-soft">
            <li>方块 = 一个服务，颜色是它现在的状态</li>
            <li>箭头 = 数据往哪走，虚线是被开关断开的</li>
            <li>箭头上的圆点 = 可以关掉这条连接</li>
            <li>🧠 = 这一步调模型，点开可以换</li>
          </ul>
        </div>

        <aside className="w-80 shrink-0 overflow-y-auto border-l border-line bg-surface-alt/30 px-4 py-4 text-xs">
          {!picked && (
            <p className="text-ink-soft">
              点图上的方块看这一步在做什么；点箭头上的圆点可以断开那条连接。
              带 🧠 的方块能直接换模型，换完两分钟内生效。
            </p>
          )}

          {picked?.kind === 'edge' && (
            <div className="space-y-2">
              <h3 className="text-sm font-semibold">{picked.edge.label}</h3>
              <p className="text-ink-soft">
                {(data?.modules ?? []).find((m) => m.id === picked.edge.from)?.name ?? picked.edge.from} →{' '}
                {(data?.modules ?? []).find((m) => m.id === picked.edge.to)?.name ?? picked.edge.to}
              </p>
              {picked.edge.setting && (
                <div className="flex items-center gap-3 rounded-md border border-line bg-surface px-3 py-2">
                  <span className="flex-1">{byKey.get(picked.edge.setting)?.label ?? picked.edge.setting}</span>
                  {busy === picked.edge.setting ? (
                    <span className="text-ink-soft">保存中…</span>
                  ) : (
                    <Toggle
                      on={edgeOn(picked.edge, settings)}
                      onChange={(v) => void save(picked.edge.setting!, picked.edge.invert ? !v : v)}
                    />
                  )}
                </div>
              )}
              {picked.edge.setting && byKey.get(picked.edge.setting)?.help && (
                <p className="leading-relaxed text-ink-soft">{byKey.get(picked.edge.setting)!.help}</p>
              )}
            </div>
          )}

          {module && (
            <div className="space-y-3">
              <div>
                <h3 className="text-sm font-semibold">{module.name}</h3>
                <p className="mt-0.5 text-ink-soft">
                  {KIND_TEXT[module.kind] ?? module.kind} · {STATE_TEXT[stateOf(module)]}
                  {module.schedule ? ` · ${module.schedule}` : ''}
                </p>
              </div>
              {module.status?.text && <p className="leading-relaxed">{module.status.text}</p>}
              {module.desc && <p className="leading-relaxed text-ink-soft">{module.desc}</p>}
              {(data?.live[module.id] ?? []).map((line) => (
                <p key={line} className="text-ink-soft">
                  {line}
                </p>
              ))}

              {(() => {
                const key = modelKeyOf(module)
                const field = key ? byKey.get(key) : undefined
                if (!key || !field) return null
                const value = String(settings[key] ?? field.value ?? '')
                return (
                  <div className="space-y-1.5 rounded-md border border-line bg-surface px-3 py-2.5">
                    <p className="font-semibold">🧠 {field.label}</p>
                    <select
                      value={value}
                      disabled={busy === key}
                      onChange={(e) => void save(key, e.target.value)}
                      className="w-full rounded-md border border-line bg-surface px-2 py-1 outline-none focus:border-accent"
                    >
                      {[...new Set([value, ...field.choices])].filter(Boolean).map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                    <p className="leading-relaxed text-ink-soft">{field.help}</p>
                    <p className="text-ink-soft">
                      改完约两分钟内写进服务器的 models.env，那之后开始跑的任务才用新模型。
                    </p>
                  </div>
                )
              })()}

              {drawn
                .filter(({ e }) => e.setting && (e.from === module.id || e.to === module.id))
                .map(({ e, on }) => (
                  <div
                    key={`${e.from}>${e.to}:${e.label}`}
                    className="flex items-center gap-3 rounded-md border border-line bg-surface px-3 py-2"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block">{byKey.get(e.setting!)?.label ?? e.setting}</span>
                      <span className="block text-ink-soft">{e.label}</span>
                    </span>
                    {busy === e.setting ? (
                      <span className="text-ink-soft">保存中…</span>
                    ) : (
                      <Toggle on={on} onChange={(v) => void save(e.setting!, e.invert ? !v : v)} />
                    )}
                  </div>
                ))}

              {module.entry && (
                <p className="break-all text-ink-soft">
                  入口：<span className="font-mono">{module.entry}</span>
                </p>
              )}
              {module.status?.detail && (
                <p className="whitespace-pre-wrap break-words font-mono text-[11px] text-ink-soft">
                  {module.status.detail}
                </p>
              )}
            </div>
          )}
        </aside>
      </div>
    </section>
  )
}
