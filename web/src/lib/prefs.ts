import { useCallback, useEffect, useState } from 'react'

export type Theme = 'light' | 'dark' | 'system'

/** Top-level app mode. InfoHub is the reader; CreateHub is the video queue. */
export type Mode = 'infohub' | 'createhub'

export interface Prefs {
  mode: Mode
  theme: Theme
  /** Mark an article read as soon as it is opened. */
  markReadOnOpen: boolean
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
}

export const DEFAULT_PREFS: Prefs = {
  mode: 'infohub',
  theme: 'light',
  markReadOnOpen: true,
  autoTranslate: false,
  autoSummarise: false,
  articleScale: 1,
  collapsedFolders: [],
}

const KEY = 'infohub.prefs'

function read(): Prefs {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return DEFAULT_PREFS
    // Merge so a preference added in a later version still gets its default.
    return { ...DEFAULT_PREFS, ...(JSON.parse(raw) as Partial<Prefs>) }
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
