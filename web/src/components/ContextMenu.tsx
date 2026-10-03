import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

/**
 * 右键菜单，滴答清单那种：在鼠标位置弹出，带分隔线、勾选态和二级菜单。
 *
 * 菜单项是纯数据（MenuItem[]），由调用方按对象现场拼出来——同一份「订阅源菜单」
 * 既能挂在侧栏的源上，也能作为条目菜单里的二级菜单，不用写两遍。
 */
export interface MenuItem {
  label?: string
  icon?: string
  /** 右侧的小字，比如当前值或快捷键。 */
  hint?: string
  onClick?: () => void
  danger?: boolean
  disabled?: boolean
  checked?: boolean
  children?: MenuItem[]
  separator?: boolean
}

interface MenuState {
  x: number
  y: number
  title?: string
  items: MenuItem[]
}

export function useContextMenu() {
  const [state, setState] = useState<MenuState | null>(null)

  const open = useCallback((ev: React.MouseEvent, items: MenuItem[], title?: string) => {
    ev.preventDefault()
    ev.stopPropagation()
    setState({ x: ev.clientX, y: ev.clientY, items, title })
  }, [])
  const close = useCallback(() => setState(null), [])

  const menu = state ? <ContextMenu {...state} onClose={close} /> : null
  return { open, close, menu }
}

function ContextMenu({ x, y, title, items, onClose }: MenuState & { onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: x, top: y })

  // 贴着鼠标出现，但不能出屏：量一下自己的尺寸，碰到右边 / 下边就往回收。
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const { width, height } = el.getBoundingClientRect()
    setPos({
      left: Math.max(4, Math.min(x, window.innerWidth - width - 4)),
      top: Math.max(4, Math.min(y, window.innerHeight - height - 4)),
    })
  }, [x, y])

  useEffect(() => {
    const onDown = (ev: MouseEvent) => {
      if (ref.current && !ref.current.contains(ev.target as Node)) onClose()
    }
    const onKey = (ev: KeyboardEvent) => ev.key === 'Escape' && onClose()
    // 列表一滚，菜单指着的东西就不在原地了，直接收起。
    const onScroll = (ev: Event) => {
      if (ref.current && ref.current.contains(ev.target as Node)) return
      onClose()
    }
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', onClose)
    window.addEventListener('blur', onClose)
    window.addEventListener('scroll', onScroll, true)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', onClose)
      window.removeEventListener('blur', onClose)
      window.removeEventListener('scroll', onScroll, true)
    }
  }, [onClose])

  return createPortal(
    <div
      ref={ref}
      style={{ left: pos.left, top: pos.top }}
      className="fixed z-[60]"
      onContextMenu={(ev) => ev.preventDefault()}
    >
      <Panel title={title} items={items} onClose={onClose} />
    </div>,
    document.body,
  )
}

function Panel({ title, items, onClose }: { title?: string; items: MenuItem[]; onClose: () => void }) {
  const [openIndex, setOpenIndex] = useState<number | null>(null)

  return (
    <div className="min-w-[12rem] max-w-[18rem] rounded-lg border border-line bg-surface py-1 text-[13px] shadow-xl">
      {title && (
        <p className="truncate border-b border-line px-3 pb-1.5 pt-1 text-[11px] font-medium text-ink-soft">{title}</p>
      )}
      {items.map((item, index) =>
        item.separator ? (
          <div key={`sep-${index}`} className="my-1 border-t border-line" />
        ) : (
          <div
            key={`${item.label}-${index}`}
            className="relative"
            onMouseEnter={() => setOpenIndex(item.children ? index : null)}
          >
            <button
              type="button"
              disabled={item.disabled}
              onClick={() => {
                if (item.children) {
                  setOpenIndex(openIndex === index ? null : index)
                  return
                }
                onClose()
                item.onClick?.()
              }}
              className={`flex w-full items-center gap-2 px-3 py-1.5 text-left disabled:opacity-40 ${
                item.danger ? 'text-accent hover:bg-accent/10' : 'hover:bg-surface-alt'
              } ${openIndex === index ? 'bg-surface-alt' : ''}`}
            >
              <span className="w-4 shrink-0 text-center text-xs">{item.checked ? '✓' : item.icon ?? ''}</span>
              <span className="min-w-0 flex-1 truncate">{item.label}</span>
              {item.hint && <span className="shrink-0 text-[11px] text-ink-soft">{item.hint}</span>}
              {item.children && <span className="shrink-0 text-[10px] text-ink-soft">▸</span>}
            </button>
            {item.children && openIndex === index && <Submenu items={item.children} onClose={onClose} />}
          </div>
        ),
      )}
    </div>
  )
}

/** 二级菜单默认开在右边，右边放不下就翻到左边；下边放不下就往上挪。 */
function Submenu({ items, onClose }: { items: MenuItem[]; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [flip, setFlip] = useState(false)
  const [shift, setShift] = useState(0)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    setFlip(rect.right > window.innerWidth - 4)
    setShift(Math.min(0, window.innerHeight - 4 - rect.bottom))
  }, [])

  return (
    <div
      ref={ref}
      style={{ top: -4 + shift }}
      className={`absolute z-10 max-h-[70vh] overflow-y-auto ${flip ? 'right-full mr-0.5' : 'left-full ml-0.5'}`}
    >
      <Panel items={items} onClose={onClose} />
    </div>
  )
}
