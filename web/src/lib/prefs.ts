import { useCallback, useEffect, useState } from 'react'

import { DEFAULT_ISSUE_HOTKEY } from './hotkey'
import { hasPublishHub } from './extensions'

export type Theme = 'light' | 'dark' | 'system'

/** Top-level app mode. InfoHub is the reader; CreateHub is the video queue. */
export type Mode = 'infohub' | 'createhub' | 'publishhub'

export interface Prefs {
  mode: Mode
  theme: Theme
  /** Mark an article read as soon as it is opened. */
  markReadOnOpen: boolean
  /** 在文章列表里向下滚动时，把滚出可视区上沿的未读文章自动标为已读。默认关。 */
  markReadOnScroll: boolean
  /** Translate automatically when an article is opened. */
  autoTranslate: boolean
  /** Summarise automatically when an article is opened. */
  autoSummarise: boolean
  /** Multiplier on the article body font size. */
  articleScale: number
  /** Names of sidebar groups the user has collapsed. Per browser, not per
   *  account: which groups you fold away is a property of the window you are
   *  looking at, not of the subscription. */
  collapsedFolders: string[]
  /** 首页上隐藏的卡片 id（设置中心 → 界面模块）。存「隐藏的」而不是「显示的」，
   *  以后加的新卡片默认就会出现。 */
  homeHidden: string[]
  /** 侧栏里隐藏的模块 id，同上。 */
  sidebarHidden: string[]
  /** 「来源类型」上次看的那个类型，再点进来接着看。 */
  lastKind: string | null
  /** 「快速创建 GitHub Issue」的快捷键（见 lib/hotkey.ts）；空串 = 关闭。 */
  issueHotkey: string
  /** 偏好结构的版本号，用来给老浏览器里存的设置做一次性迁移。 */
  prefsVersion: number
}

/** 2：英文内容打开即翻译（2026-11-24，阅读器默认中文）。 */
const PREFS_VERSION = 2

export const DEFAULT_PREFS: Prefs = {
  mode: 'infohub',
  theme: 'light',
  markReadOnOpen: true,
  markReadOnScroll: false,
  autoTranslate: true,
  autoSummarise: false,
  articleScale: 1,
  collapsedFolders: [],
  homeHidden: [],
  sidebarHidden: [],
  lastKind: null,
  issueHotkey: DEFAULT_ISSUE_HOTKEY,
  prefsVersion: PREFS_VERSION,
}

const KEY = 'infohub.prefs'

function read(): Prefs {
  try {
    const raw = localStorage.getItem(KEY)
    const params = new URLSearchParams(window.location.search)
    const routeMode = params.get('workspace') || (params.get('view') === 'publish' ? 'publishhub' : null)
    // PublishHub 是可选模块，没装就不认这个工作区。
    const modes = hasPublishHub ? ['infohub','createhub','publishhub'] : ['infohub','createhub']
    const fromRoute = {mode: (modes.includes(routeMode || '') ? routeMode : 'infohub') as Mode}
    if (!raw) return {...DEFAULT_PREFS, ...fromRoute}
    // Merge so a preference added in a later version still gets its default.
    const stored = JSON.parse(raw) as Partial<Prefs>
    // 老版本默认不自动翻译，而且这个默认值已经写进了 localStorage：升到 2 时打开一次。
    // 之后用户在设置里关掉，版本号已经是 2，不会再被改回来。
    const migrated = (stored.prefsVersion ?? 1) < 2 ? { autoTranslate: true } : {}
    return { ...DEFAULT_PREFS, ...stored, ...migrated, prefsVersion: PREFS_VERSION, ...fromRoute }
  } catch {
    // Private windows, cleared site data, or a browser blocking storage.
    return DEFAULT_PREFS
  }
}

function write(prefs: Prefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(prefs))
  } catch {
    /* Preferences are a convenience; failing to persist must not break the app. */
  }
}

/** Applies the theme to <html> so CSS can switch on it, before paint. */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement
  if (theme === 'system') root.removeAttribute('data-theme')
  else root.setAttribute('data-theme', theme)
}

export function usePrefs() {
  const [prefs, setPrefs] = useState<Prefs>(read)

  useEffect(() => {
    applyTheme(prefs.theme)
    document.documentElement.style.setProperty('--article-scale', String(prefs.articleScale))
    write(prefs)
  }, [prefs])

  const update = useCallback(<K extends keyof Prefs>(key: K, value: Prefs[K]) => {
    setPrefs((p) => ({ ...p, [key]: value }))
  }, [])

  return { prefs, update }
}

