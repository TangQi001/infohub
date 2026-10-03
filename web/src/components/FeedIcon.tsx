import { useState } from 'react'
import type { FeedKind } from '../lib/api'

/** Per-kind fallback, used when a feed has no site of its own to ask. */
export const KIND_EMOJI: Record<FeedKind, string> = {
  rss: '📡',
  telegram: '✈️',
  github_trending: '🐙',
  hackernews: '🟠',
  twitter: '𝕏',
  reddit: '👽',
  mediacrawler: '📕',
  douyin_hot: '🎵',
  xhs_hot_60s: '📒',
  push: '📥',
  x_search: '🔎',
  xhs_search: '📕',
  v2ex: '💬',
  epwk: '💼',
}

function faviconFor(siteUrl: string | null | undefined): string | null {
  if (!siteUrl) return null
  try {
    // The site's own icon, fetched by the browser directly -- no third-party
    // favicon service, which would leak the subscription list and is blocked in
    // some regions anyway.
    return new URL('/favicon.ico', siteUrl).href
  } catch {
    return null
  }
}

interface Props {
  kind: FeedKind
  siteUrl?: string | null
  size?: number
  className?: string
}

export default function FeedIcon({ kind, siteUrl, size = 16, className = '' }: Props) {
  const src = kind === 'rss' ? faviconFor(siteUrl) : null
  const [broken, setBroken] = useState(false)

  if (!src || broken) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center ${className}`}
        style={{ width: size, height: size, fontSize: size * 0.85, lineHeight: 1 }}
        aria-hidden
      >
        {KIND_EMOJI[kind]}
      </span>
    )
  }

  return (
    <img
      src={src}
      alt=""
      width={size}
      height={size}
      loading="lazy"
      onError={() => setBroken(true)}
      className={`shrink-0 rounded-[3px] object-contain ${className}`}
      style={{ width: size, height: size }}
    />
  )
}
