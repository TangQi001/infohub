import { useEffect, useRef, type CSSProperties, type ReactNode } from 'react'
import { PANEL_LIMITS, type PanelId } from '../lib/panels'
import Icon from './Icon'

export default function ResizablePanel({ id, label, width, collapsed, onWidth, onExpand, children }: {
  id: PanelId; label: string; width: number; collapsed: boolean
  onWidth: (width: number) => void; onExpand: () => void; children: ReactNode
}) {
  const element = useRef<HTMLDivElement>(null)
  const drag = useRef<{ x: number; width: number } | null>(null)
  const limits = PANEL_LIMITS[id]
  const finish = () => { drag.current = null; document.documentElement.classList.remove('is-resizing-panels') }
  useEffect(() => () => document.documentElement.classList.remove('is-resizing-panels'), [])
  const resize = (value: number) => onWidth(Math.max(limits.min, Math.min(limits.max, Math.round(value))))
  return <div ref={element} className={`resizable-panel ${collapsed ? 'is-collapsed' : ''}`} data-panel={id} style={{ '--panel-width': `${width}px` } as CSSProperties}>
    <div id={`panel-${id}`} className="resizable-panel-content">{children}</div>
    <button className="panel-edge-tab" onClick={onExpand} aria-label={`展开${label}`} aria-expanded="false" title={`展开${label}`}><Icon name="right" size={14} /><span>{Array.from(label).map((char, index) => <span key={index}>{char}</span>)}</span></button>
    <div className="panel-resizer" role="separator" aria-label={`调整${label}宽度`} aria-orientation="vertical" aria-controls={`panel-${id}`} aria-valuemin={limits.min} aria-valuemax={limits.max} aria-valuenow={Math.round(width)} tabIndex={collapsed ? -1 : 0}
      title="左右拖动调宽；双击恢复默认宽度；方向键微调"
      onDoubleClick={() => resize(limits.initial)}
      onKeyDown={event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
        event.preventDefault()
        resize(event.key === 'Home' ? limits.initial : event.key === 'End' ? limits.max : width + (event.key === 'ArrowLeft' ? -16 : 16))
      }}
      onPointerDown={event => {
        if (event.button !== 0) return
        event.preventDefault()
        drag.current = { x: event.clientX, width: element.current?.getBoundingClientRect().width || width }
        event.currentTarget.setPointerCapture(event.pointerId)
        document.documentElement.classList.add('is-resizing-panels')
      }}
      onPointerMove={event => { if (drag.current) resize(drag.current.width + event.clientX - drag.current.x) }}
      onPointerUp={event => { finish(); if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId) }}
      onPointerCancel={finish} onLostPointerCapture={finish}
    ><span /></div>
  </div>
}
