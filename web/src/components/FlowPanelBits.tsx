import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

/** 流程图右侧面板的标题行和小节，模块面板和管线节点面板共用。 */
export function PanelHead({ title, sub, onClose }: { title: string; sub: string; onClose: () => void }) {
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

export function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="space-y-2">
      <p className="text-[11px] font-semibold tracking-wide text-ink-soft">{title}</p>
      {children}
    </div>
  )
}

export const flowBtn = 'rounded-md border border-line px-2.5 py-1 text-xs hover:bg-surface-alt disabled:opacity-50'
export const flowBtnPrimary =
  'rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50'

/**
 * 贴着一个按钮弹出来的小浮层。用 fixed 定位：线路标签那一排是横向滚动的，
 * 绝对定位的浮层会被它裁掉。点外面或按 Esc 关。
 */
export function FlowPopover({
  anchor, onClose, children, width = 280,
}: {
  anchor: HTMLElement | null
  onClose: () => void
  children: ReactNode
  width?: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)

  useLayoutEffect(() => {
    if (!anchor) return
    const r = anchor.getBoundingClientRect()
    const left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8))
    setPos({ left, top: r.bottom + 6 })
  }, [anchor, width])

  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node
      if (ref.current?.contains(t) || anchor?.contains(t)) return
      onClose()
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('pointerdown', onDown)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointerdown', onDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [anchor, onClose])

  if (!pos) return null
  return (
    <div
      ref={ref}
      style={{ left: pos.left, top: pos.top, width }}
      className="fixed z-50 rounded-lg border border-line bg-surface p-2.5 text-xs shadow-lg"
    >
      {children}
    </div>
  )
}
