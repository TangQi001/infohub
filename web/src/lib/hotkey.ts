/**
 * 可自定义的全局快捷键。
 *
 * 存成 "Alt+Shift+KeyI" 这种串：修饰键 + KeyboardEvent.code。用 code 而不是 key，
 * 是因为 macOS 上 Alt+I 的 key 是 "ˆ"，Shift 也会改变 key，code 才稳定。
 * 空串表示关闭。
 */

export const DEFAULT_ISSUE_HOTKEY = 'Alt+KeyI'

const MODIFIER_CODES = /^(Control|Alt|Shift|Meta)(Left|Right)$/

/** 把一次按键转成快捷键串；只按了修饰键时返回 null（还没按完）。 */
export function eventToHotkey(ev: Pick<KeyboardEvent, 'code' | 'ctrlKey' | 'altKey' | 'shiftKey' | 'metaKey'>): string | null {
  if (!ev.code || MODIFIER_CODES.test(ev.code)) return null
  const parts: string[] = []
  if (ev.ctrlKey) parts.push('Ctrl')
  if (ev.altKey) parts.push('Alt')
  if (ev.shiftKey) parts.push('Shift')
  if (ev.metaKey) parts.push('Meta')
  parts.push(ev.code)
  return parts.join('+')
}

export function matchesHotkey(ev: KeyboardEvent, hotkey: string): boolean {
  return !ev.repeat && !ev.isComposing && hotkey !== '' && eventToHotkey(ev) === hotkey
}

/** 不带修饰键的单键（在输入框里打字时必须让路）。 */
export function isPlainHotkey(hotkey: string): boolean {
  return hotkey !== '' && !hotkey.includes('+')
}

export function formatHotkey(hotkey: string): string {
  if (!hotkey) return '未设置'
  return hotkey
    .split('+')
    .map((p) => p.replace(/^Key/, '').replace(/^Digit/, '').replace(/^Arrow/, ''))
    .join(' + ')
}

/** 录制时拒绝会和浏览器、系统冲突或根本没法用的组合。返回原因，可用则返回 null。 */
export function hotkeyProblem(hotkey: string): string | null {
  const parts = hotkey.split('+')
  const code = parts[parts.length - 1]
  const mods = parts.slice(0, -1)
  if (mods.length === 0 && /^(Key|Digit|Space|Enter|Tab|Backspace|Escape)/.test(code) && code !== 'Escape')
    return '单个字母、数字会和输入、阅读器的 j/k 等快捷键冲突，请加上 Alt、Ctrl 或 Shift 之一'
  if (mods.length === 0 && code === 'Escape') return 'Esc 用来关闭弹窗，不能作为快捷键'
  if (mods.length === 1 && mods[0] === 'Shift' && /^(Key|Digit)/.test(code)) return 'Shift + 字母会和大写输入冲突，请再加一个 Alt 或 Ctrl'
  const browserTaken = ['Ctrl+KeyT', 'Ctrl+KeyW', 'Ctrl+KeyN', 'Ctrl+KeyR', 'Ctrl+KeyL', 'Ctrl+KeyS', 'Ctrl+KeyP', 'Ctrl+KeyF', 'Ctrl+Shift+KeyT', 'Ctrl+Shift+KeyN', 'Ctrl+Shift+KeyW', 'Ctrl+Tab', 'Meta+KeyT', 'Meta+KeyW', 'Meta+KeyN', 'Meta+KeyR', 'Meta+KeyL']
  if (browserTaken.includes(hotkey)) return '这个组合被浏览器占用了，网页抢不到，换一个'
  return null
}
