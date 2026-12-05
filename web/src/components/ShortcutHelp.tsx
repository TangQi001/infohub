import { formatHotkey } from '../lib/hotkey'

const SHORTCUTS: [string, string][] = [
  ['j / ↓', '下一篇'],
  ['k / ↑', '上一篇'],
  ['o', '在新标签页打开原文'],
  ['m', '切换已读 / 未读'],
  ['s', '收藏 / 取消收藏'],
  ['v', '做成视频（排进 CreateHub 队列）'],
  ['x', '勾选 / 取消勾选当前这条（✓ 只标勾选的）'],
  ['u', '切换「只看未读」'],
  ['r', '刷新'],
  [',', '打开设置中心'],
  ['?', '本帮助'],
  ['Esc', '关闭'],
]

export default function ShortcutHelp({ onClose, issueHotkey }: { onClose: () => void; issueHotkey?: string }) {
  const shortcuts: [string, string][] = issueHotkey ? [...SHORTCUTS.slice(0, -2), [formatHotkey(issueHotkey), '快速创建 GitHub Issue（可在设置里改）'], ...SHORTCUTS.slice(-2)] : SHORTCUTS
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onClick={onClose}
      role="presentation"
      data-shortcut-help
    >
      <div
        className="w-full max-w-sm rounded-xl border border-line bg-surface p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold">快捷键</h2>
          <button onClick={onClose} className="rounded px-2 text-ink-soft hover:bg-surface-alt">
            ✕
          </button>
        </div>
        <dl className="space-y-1.5 text-sm">
          {shortcuts.map(([key, label]) => (
            <div key={key} className="flex items-center justify-between gap-4">
              <dt className="text-ink-soft">{label}</dt>
              <dd>
                <kbd className="rounded border border-line bg-surface-alt px-1.5 py-0.5 font-mono text-xs">
                  {key}
                </kbd>
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  )
}
