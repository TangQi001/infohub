import { useCallback, useEffect, useState } from 'react'

export type PanelId = 'navigation' | 'articles'
export const PANEL_LIMITS = {
  navigation: { min: 200, max: 400, initial: 248 },
  articles: { min: 270, max: 640, initial: 360 },
}
interface PanelState { width: number; collapsed: boolean }
type Layout = Record<PanelId, PanelState>
const KEY = 'infohub.panels.v1'
const defaults = (): Layout => ({ navigation: { width: 248, collapsed: false }, articles: { width: 360, collapsed: false } })

function read(): Layout {
  const result = defaults()
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || '{}')
    for (const id of ['navigation', 'articles'] as const) {
      const value = saved?.[id]
      if (typeof value?.width === 'number' && Number.isFinite(value.width)) result[id].width = Math.max(PANEL_LIMITS[id].min, Math.min(PANEL_LIMITS[id].max, value.width))
      result[id].collapsed = value?.collapsed === true
    }
  } catch { /* A missing or invalid browser preference uses the standard layout. */ }
  return result
}

export function usePanels() {
  const [layout, setLayout] = useState<Layout>(read)
  const [viewport, setViewport] = useState(window.innerWidth)
  useEffect(() => {
    const resize = () => setViewport(window.innerWidth)
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  useEffect(() => {
    const timer = window.setTimeout(() => { try { localStorage.setItem(KEY, JSON.stringify(layout)) } catch { /* Browser storage may be unavailable. */ } }, 150)
    return () => window.clearTimeout(timer)
  }, [layout])
  const update = useCallback((id: PanelId, changes: Partial<PanelState>) => {
    setLayout(prev => ({ ...prev, [id]: { ...prev[id], ...changes } }))
  }, [])
  const toggle = useCallback((id: PanelId) => {
    setLayout(prev => ({ ...prev, [id]: { ...prev[id], collapsed: !prev[id].collapsed } }))
  }, [])
  // Saved widths remain intact when a smaller window temporarily needs more reading space.
  const nav = layout.navigation.collapsed ? 30 : Math.min(layout.navigation.width, Math.max(200, viewport - (layout.articles.collapsed ? 30 : 270) - 360))
  const articles = Math.min(layout.articles.width, Math.max(270, viewport - (viewport >= 1024 ? nav : 0) - 360))
  return { layout, update, toggle, widths: { navigation: nav, articles } }
}
