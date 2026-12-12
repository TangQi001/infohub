import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import IssueQuickCreate from './IssueQuickCreate'

/** 截图最长边（像素）。超过会按比例缩小，控制上传大小。 */
const MAX_EDGE = 1600

interface Shot {
  /** 截图（已缩放）。 */
  canvas: HTMLCanvasElement
  /** 截图宽度 / 页面可视宽度。 */
  ratio: number
  url: string
}

interface Pin {
  x: number
  y: number
  target: string
}

/** 描述点中的元素：标签、id、文字摘要，再往上两层的 data-entry / aria-label，够人和 Claude 定位。 */
function describeTarget(el: Element | null): string {
  if (!el) return '（未识别）'
  const parts: string[] = []
  let node: Element | null = el
  for (let depth = 0; node && depth < 3 && node !== document.body; depth++, node = node.parentElement) {
    let part = node.tagName.toLowerCase()
    if (node.id) part += `#${node.id}`
    const label = node.getAttribute('aria-label')
    if (label) part += `[${label.slice(0, 30)}]`
    const entry = node.getAttribute('data-entry')
    if (entry) part += `[entry ${entry}]`
    parts.unshift(part)
  }
  const text = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 80)
  return `${parts.join(' > ')}${text ? `「${text}」` : ''}`
}

function drawMarker(ctx: CanvasRenderingContext2D, x: number, y: number, scale: number) {
  ctx.save()
  ctx.lineWidth = 4 * scale
  ctx.strokeStyle = '#e5322d'
  ctx.fillStyle = 'rgba(229,50,45,0.18)'
  ctx.beginPath()
  ctx.arc(x, y, 18 * scale, 0, Math.PI * 2)
  ctx.fill()
  ctx.stroke()
  ctx.restore()
}

/**
 * 反馈入口：先给当前页面截一张图，在截图上点一下标出位置，就地弹出输入框，
 * 确认后截图（带红圈）、文字和位置信息一起发成 Issue。截不了图时退回原来的文字表单。
 */
export default function IssueSnap({ context, onClose, onOpenSettings }: {
  context: string
  onClose: () => void
  onOpenSettings: () => void
}) {
  const [info, setInfo] = useState<{ configured: boolean; repo: string } | null>(null)
  const [shot, setShot] = useState<Shot | null>(null)
  const [fallback, setFallback] = useState(false)
  const [pin, setPin] = useState<Pin | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<{ number: number; url: string; screenshot_error?: string } | null>(null)
  const overlayRef = useRef<HTMLDivElement>(null)
  const areaRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    let cancelled = false
    api.githubIssueStatus().then(setInfo).catch((e: Error) => { if (!cancelled) setError(e.message) })
    ;(async () => {
      try {
        // html2canvas-pro：原版 html2canvas 1.4 解析不了 color-mix() 这类现代颜色函数，本站样式里到处都是，
        // 截图一律失败、退回文字表单（issue #1 验收时发现）。modern-screenshot 能画但整页要 15 秒以上。
        // 屏幕外的元素和跨域图片（侧栏里各个源的 favicon，没有 CORS 头，取不到只会等到超时）直接跳过，
        // 实测从 8 秒降到 0.5 秒。
        const { default: html2canvas } = await import('html2canvas-pro')
        const w = window.innerWidth
        const h = window.innerHeight
        const scale = Math.min(1, MAX_EDGE / Math.max(w, h))
        const crossOrigin = (src: string) => { try { return new URL(src, location.href).origin !== location.origin } catch { return true } }
        const ignoreElements = (el: Element) => {
          if (el.classList.contains('issue-snap-wait')) return true
          if (el instanceof HTMLImageElement && crossOrigin(el.currentSrc || el.src)) return true
          const r = el.getBoundingClientRect()
          return (r.width > 0 || r.height > 0) && (r.bottom < 0 || r.top > h || r.right < 0 || r.left > w)
        }
        const canvas = await html2canvas(document.documentElement, {
          x: window.scrollX, y: window.scrollY, width: w, height: h, windowWidth: w, windowHeight: h,
          scale, useCORS: true, logging: false, backgroundColor: null, imageTimeout: 3000, ignoreElements,
        })
        if (!cancelled) setShot({ canvas, ratio: canvas.width / w, url: canvas.toDataURL('image/jpeg', 0.8) })
      } catch {
        if (!cancelled) setFallback(true)
      }
    })()
    return () => { cancelled = true }
  }, [])

  useEffect(() => { if (pin) areaRef.current?.focus() }, [pin])

  const close = useCallback(() => onClose(), [onClose])
  useEffect(() => {
    if (!shot || done) return
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') { ev.preventDefault(); if (pin) setPin(null); else close() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [shot, pin, done, close])

  if (fallback || (info && !info.configured)) {
    return <IssueQuickCreate context={context} onClose={onClose} onOpenSettings={onOpenSettings} />
  }
  if (!shot) {
    return error
      ? <IssueQuickCreate context={context} onClose={onClose} onOpenSettings={onOpenSettings} />
      : <div className="issue-snap-wait" role="status">正在截取当前页面…</div>
  }

  const place = (ev: React.MouseEvent) => {
    if (pin || done) return
    const overlay = overlayRef.current
    const stack = document.elementsFromPoint(ev.clientX, ev.clientY)
    const target = stack.find((el) => !overlay?.contains(el)) ?? null
    setPin({ x: ev.clientX, y: ev.clientY, target: describeTarget(target) })
  }

  const submit = async () => {
    if (!pin || busy || !text.trim()) return
    setBusy(true)
    setError(null)
    try {
      const marked = document.createElement('canvas')
      marked.width = shot.canvas.width
      marked.height = shot.canvas.height
      const ctx = marked.getContext('2d')!
      ctx.drawImage(shot.canvas, 0, 0)
      drawMarker(ctx, pin.x * shot.ratio, pin.y * shot.ratio, Math.max(1, shot.ratio))
      const first = text.trim().split('\n')[0]
      const title = first.length > 60 ? `${first.slice(0, 60)}…` : first
      const where = [
        `位置：页面 (${Math.round(pin.x)}, ${Math.round(pin.y)})，窗口 ${window.innerWidth}×${window.innerHeight}`,
        `点中的元素：${pin.target}`,
      ].join('\n')
      const body = `${text.trim()}\n\n---\n${where}${context ? `\n${context}` : ''}`
      setDone(await api.createGithubIssue({ title, body, screenshot: marked.toDataURL('image/jpeg', 0.8) }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // 输入框放在点击处旁边，靠右 / 靠下时翻到另一侧，别出屏。
  const boxW = 320
  const boxH = 190
  const left = pin ? (pin.x + 24 + boxW > window.innerWidth ? Math.max(8, pin.x - 24 - boxW) : pin.x + 24) : 0
  const top = pin ? Math.min(Math.max(8, pin.y - 20), Math.max(8, window.innerHeight - boxH - 8)) : 0

  return (
    <div ref={overlayRef} className="issue-snap" role="dialog" aria-label="截图反馈" onClick={place}>
      <img src={shot.url} alt="" draggable={false} />
      {!pin && !done && (
        <div className="issue-snap-hint" onClick={(e) => e.stopPropagation()}>
          <span>点一下页面上有问题的位置，然后写下想说的</span>
          <button className="underline" onClick={() => setFallback(true)}>改用文字表单</button>
          <button className="underline" onClick={close}>取消（Esc）</button>
        </div>
      )}
      {pin && (
        <>
          <span className="issue-snap-pin" style={{ left: pin.x, top: pin.y }} />
          <div className="issue-snap-box" style={{ left, top, width: boxW }} onClick={(e) => e.stopPropagation()}>
            {done ? (
              <div className="grid gap-2 text-sm">
                <p>已创建 Issue <a className="text-accent underline" href={done.url} target="_blank" rel="noopener noreferrer">#{done.number}</a></p>
                {done.screenshot_error && <p className="text-xs text-ink-soft">截图没传上去：{done.screenshot_error}</p>}
                <button className="justify-self-start rounded-md bg-accent px-3 py-1.5 text-white" onClick={close}>完成</button>
              </div>
            ) : (
              <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); void submit() }}
                onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void submit() } }}>
                <textarea ref={areaRef} rows={4} value={text} maxLength={4000} onChange={(e) => setText(e.target.value)}
                  placeholder="这里怎么了？第一行会作为 Issue 标题"
                  className="w-full resize-none rounded-lg border border-line bg-surface px-3 py-2 text-[13px] text-ink" />
                {error && <p role="alert" className="text-xs text-accent">{error}</p>}
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-ink-soft">Ctrl / ⌘ + Enter 发布</span>
                  <div className="flex gap-2">
                    <button type="button" className="rounded-md border border-line px-3 py-1 text-sm" onClick={() => setPin(null)}>重选位置</button>
                    <button type="submit" disabled={busy || !text.trim()} className="rounded-md bg-accent px-3 py-1 text-sm text-white disabled:opacity-50">{busy ? '发布中…' : '发布'}</button>
                  </div>
                </div>
              </form>
            )}
          </div>
        </>
      )}
    </div>
  )
}
