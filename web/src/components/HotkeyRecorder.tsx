import { useState } from 'react'
import { DEFAULT_ISSUE_HOTKEY, eventToHotkey, formatHotkey, hotkeyProblem } from '../lib/hotkey'

/** 点一下进入录制，按下想用的组合键即保存；Backspace 清除（关闭快捷键）。 */
export default function HotkeyRecorder({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [recording, setRecording] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  const onKeyDown = (ev: React.KeyboardEvent<HTMLButtonElement>) => {
    if (!recording) return
    ev.preventDefault()
    ev.stopPropagation()
    if (ev.key === 'Escape') { setRecording(false); setProblem(null); return }
    if (ev.key === 'Backspace' && !ev.ctrlKey && !ev.altKey && !ev.metaKey) { onChange(''); setRecording(false); setProblem(null); return }
    const hotkey = eventToHotkey(ev.nativeEvent)
    if (!hotkey) return
    const bad = hotkeyProblem(hotkey)
    setProblem(bad)
    if (bad) return
    onChange(hotkey)
    setRecording(false)
  }

  return (
    <div className="grid gap-1.5 sm:justify-items-end">
      <div className="flex items-center gap-2">
        <button type="button" onClick={() => { setRecording(true); setProblem(null) }} onKeyDown={onKeyDown} onBlur={() => setRecording(false)}
          className={`min-w-32 rounded-md border px-3 py-1.5 text-sm ${recording ? 'border-accent text-accent' : 'border-line'}`}>
          {recording ? '请按下组合键…' : <kbd className="font-mono text-xs">{formatHotkey(value)}</kbd>}
        </button>
        {value !== DEFAULT_ISSUE_HOTKEY && (
          <button type="button" className="text-xs text-ink-soft underline" onClick={() => { onChange(DEFAULT_ISSUE_HOTKEY); setProblem(null) }}>恢复默认</button>
        )}
      </div>
      {recording && <p className="text-xs text-ink-soft">Esc 取消 · Backspace 关闭快捷键</p>}
      {problem && <p role="alert" className="max-w-72 text-xs text-accent">{problem}</p>}
    </div>
  )
}
