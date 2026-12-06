import { useEffect, useState } from 'react'

/**
 * 插件（2026-12-06，后端 app/plugins）：需求雷达、自动化、日报等信息工具，以及管理员建的数据插件。
 * 侧栏、启动器、设置里的「侧栏模块」都从这里取「当前用户能用的插件」，开关一改全站跟着变。
 */
const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export interface PluginInfo {
  id: string
  name: string
  description: string
  icon: string
  level: 'user' | 'creator' | 'admin'
  custom: boolean
  page: string | null
  settings: [string, string] | null
  requires: { id: string; label: string; ok: boolean | null }[]
  installed: boolean
  read_path: string | null
  actions: Record<string, { method: string; path: string; description: string }>
  usage: string
  enabled: boolean
  exposed: boolean
  config?: Record<string, unknown>
  html?: string
}

export interface PluginItem { key: string; title: string; data: unknown; created_at: string; updated_at: string }
export interface PluginRequest { id: number; action: string; payload: unknown; status: string; result: string; created_at: string; finished_at: string | null }

export async function pluginReq<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { credentials: 'include', headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* no body */
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

let cache: PluginInfo[] | null = null
let inflight: Promise<void> | null = null
const listeners = new Set<(p: PluginInfo[] | null) => void>()

/** 重新拉一次「我能用的插件」，通知所有用到的组件。开关、增删插件后调。 */
export function refreshPlugins(): Promise<void> {
  if (inflight) return inflight
  inflight = pluginReq<{ plugins: PluginInfo[] }>('/plugins')
    .then((r) => { cache = r.plugins })
    .catch(() => { cache = cache ?? [] })
    .finally(() => {
      inflight = null
      listeners.forEach((fn) => fn(cache))
    })
  return inflight
}

/** 当前用户能用（已启用、有权限）的插件；还没拉到时是 null。 */
export function usePlugins(): PluginInfo[] | null {
  const [plugins, setPlugins] = useState<PluginInfo[] | null>(cache)
  useEffect(() => {
    listeners.add(setPlugins)
    if (cache === null) void refreshPlugins()
    else setPlugins(cache)
    return () => { listeners.delete(setPlugins) }
  }, [])
  return plugins
}
