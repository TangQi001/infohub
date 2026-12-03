import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import Icon, { type IconName } from './Icon'

/**
 * 右键菜单，滴答清单那种：在鼠标位置弹出，带分隔线、勾选态和二级菜单。
 *
 * 菜单项是纯数据（MenuItem[]），由调用方按对象现场拼出来——同一份「订阅源菜单」
 * 既能挂在侧栏的源上，也能作为条目菜单里的二级菜单，不用写两遍。
 */
export interface MenuItem {
  label?: string
  icon?: string
  glyph?: IconName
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
  anchor?: HTMLElement
}

export function useContextMenu() {
  const [state, setState] = useState<MenuState | null>(null)

  const open = useCallback((ev: React.MouseEvent, items: MenuItem[], title?: string) => {
    ev.preventDefault()
    ev.stopPropagation()
    const anchor = ev.type === 'click' ? ev.currentTarget as HTMLElement : undefined
    setState((current) => current?.anchor && current.anchor === anchor ? null : { x: ev.clientX, y: ev.clientY, items, title, anchor })
  }, [])
  const close = useCallback(() => setState(null), [])

  const menu = state ? <ContextMenu {...state} onClose={close} /> : null
  return { open, close, menu, anchor: state?.anchor }
}

function ContextMenu({ x, y, title, items, anchor, onClose }: MenuState & { onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: x, top: y })
  const [stack, setStack] = useState<{ label: string; items: MenuItem[] }[]>([])
  const level = stack.at(-1)

  useLayoutEffect(() => setStack([]), [items])

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const place = () => {
      const { width, height } = el.getBoundingClientRect()
      const box = anchor?.getBoundingClientRect()
      const left = box ? box.right - width : x
      const top = box ? (box.bottom + height + 12 > window.innerHeight ? box.top - height - 5 : box.bottom + 5) : y
      setPos({ left: Math.max(8, Math.min(left, window.innerWidth - width - 8)),
        top: Math.max(8, Math.min(top, window.innerHeight - height - 8)) })
    }
    place()
    const observer = new ResizeObserver(place)
    observer.observe(el)
    return () => observer.disconnect()
  }, [x, y, anchor])

  useLayoutEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({ preventScroll: true })
  }, [items, level])

  useEffect(() => {
    const onDown = (ev: PointerEvent) => {
      if (ref.current && !ref.current.contains(ev.target as Node) && !anchor?.contains(ev.target as Node)) onClose()
    }
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape') return
      ev.preventDefault()
      ev.stopPropagation()
      onClose()
      anchor?.focus({ preventScroll: true })
    }
    // 列表一滚，菜单指着的东西就不在原地了，直接收起。
    const onScroll = (ev: Event) => {
      if (ref.current && ref.current.contains(ev.target as Node)) return
      onClose()
    }
    window.addEventListener('pointerdown', onDown)
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('resize', onClose)
    window.addEventListener('blur', onClose)
    window.addEventListener('scroll', onScroll, true)
    return () => {
      window.removeEventListener('pointerdown', onDown)
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('resize', onClose)
      window.removeEventListener('blur', onClose)
      window.removeEventListener('scroll', onScroll, true)
    }
  }, [onClose, anchor])

  return createPortal(
    <div
      ref={ref}
      role="dialog"
      aria-label={level?.label || title || '操作'}
      style={{ left: pos.left, top: pos.top }}
      className="floating-actions"
      onContextMenu={(ev) => ev.preventDefault()}
    >
      {level ? <button type="button" className="floating-action floating-actions-heading" onClick={() => setStack((s) => s.slice(0, -1))}>
        <Icon name="back" size={15} /><span>{level.label}</span>
      </button> : title && <p className="floating-actions-heading truncate">{title}</p>}
      {(level?.items || items).map((item, index) =>
        item.separator ? (
          <hr key={`sep-${index}`} />
        ) : (
          <button
            key={`${item.label}-${index}`}
            type="button"
            disabled={item.disabled}
            className={`floating-action ${item.danger ? 'is-danger' : ''}`}
            onClick={() => {
              if (item.children) {
                setStack((s) => [...s, { label: item.label || '返回', items: item.children! }])
                return
              }
              anchor?.focus({ preventScroll: true })
              onClose()
              item.onClick?.()
            }}
          >
            <span className="floating-action-icon" aria-hidden="true">
              {item.checked ? <Icon name="check" size={15} /> : item.glyph ? <Icon name={item.glyph} size={15} /> : item.icon}
            </span>
            <span className="min-w-0 flex-1 truncate">{item.label}</span>
            {item.hint && <small className="truncate">{item.hint}</small>}
            {item.children && <Icon name="right" size={14} />}
          </button>
        ),
      )}
    </div>,
    document.body,
  )
}
