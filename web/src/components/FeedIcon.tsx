import { useEffect, useState } from 'react'
import type { FeedKind } from '../lib/api'
import Icon, { type IconName } from './Icon'

/** Per-kind fallback, used when a feed has no site of its own to ask. */
export const KIND_EMOJI: Record<FeedKind, string> = {
  website: '🌐',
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
  social_search: '🔎',
  v2ex: '💬',
  epwk: '💼',
  design: '🎨',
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
  /** 自己设的图标（emoji 或图片地址），优先于 favicon 和默认图标。 */
  icon?: string | null
  size?: number
  className?: string
}

export default function FeedIcon({ kind, siteUrl, icon, size = 16, className = '' }: Props) {
  const custom = icon?.trim() || null
  const customUrl = custom && /^https?:\/\//i.test(custom) ? custom : null
  const src = customUrl ?? (custom ? null : kind === 'rss' || kind === 'website' ? faviconFor(siteUrl) : null)
  const [broken, setBroken] = useState(false)
  // 换了图标地址要重新试一次，不能沿用上一张图坏掉的状态。
  useEffect(() => setBroken(false), [src])

  if (custom && !customUrl) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center ${className}`}
        style={{ width: size, height: size, fontSize: size * 0.85, lineHeight: 1 }}
        aria-hidden
      >
        {custom}
      </span>
    )
  }

  if (!src || broken) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center ${className}`}
        style={{ width: size, height: size, fontSize: size * 0.85, lineHeight: 1 }}
        aria-hidden
      >
        <Icon name={kind === 'github_trending' ? 'github' : kind === 'telegram' ? 'send' : kind === 'rss' ? 'rss' : kind.endsWith('search') ? 'search' : kind === 'push' ? 'inbox' : kind === 'design' ? 'panels' : 'globe' satisfies IconName} size={size} />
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
