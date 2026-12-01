import { useEffect, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

/** Native dialog supplies focus trapping, Escape handling and an inert backdrop. */
export default function Modal({ children, labelId, onClose, canClose = true, className = "" }: {
  children: ReactNode
  labelId: string
  onClose: () => void
  canClose?: boolean
  className?: string
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    const previous = document.activeElement as HTMLElement | null
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    dialog.showModal()
    return () => {
      dialog.close()
      document.body.style.overflow = overflow
      previous?.focus()
    }
  }, [])
  return createPortal(
    <dialog ref={ref} aria-labelledby={labelId} className={`feed-dialog ${className}`} onCancel={(e) => { e.preventDefault(); if (canClose) onClose() }} onMouseDown={(e) => {
      if (e.target !== e.currentTarget || !canClose) return
      const bounds = e.currentTarget.getBoundingClientRect()
      if (e.clientX < bounds.left || e.clientX > bounds.right || e.clientY < bounds.top || e.clientY > bounds.bottom) onClose()
    }}>{children}</dialog>,
    document.body,
  )
}
