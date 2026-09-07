import { useEffect, useState } from 'react'
import { api, GROUP_LABEL, type SettingField } from '../lib/api'
import type { Prefs, Theme } from '../lib/prefs'

interface Props {
  prefs: Prefs
  onPrefChange: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void
  onClose: () => void
  onSaved: () => void
}

const THEMES: { value: Theme; label: string }[] = [
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
  { value: 'system', label: '跟随系统' },
]

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-line px-5 py-4 first:border-t-0">
      <h3 className="mb-3 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">{title}</h3>
      <div className="space-y-3">{children}</div>
    </section>
  )
}

function Row({ label, help, children }: { label: string; help?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0 flex-1">
        <p className="text-sm">{label}</p>
        {help && <p className="mt-0.5 text-xs leading-snug text-ink-soft">{help}</p>}
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  )
}

function Toggle({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      className={`relative h-6 w-11 rounded-full transition-colors ${on ? 'bg-accent' : 'bg-line'}`}
    >
      <span
        className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
          on ? 'left-[1.375rem]' : 'left-0.5'
        }`}
      />
    </button>
  )
}

const inputClass =
  'w-56 rounded-md border border-line bg-surface px-2 py-1 text-sm outline-none focus:border-accent'

export default function Settings({ prefs, onPrefChange, onClose, onSaved }: Props) {
  const [fields, setFields] = useState<SettingField[] | null>(null)
  const [draft, setDraft] = useState<Record<string, unknown>>({})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    api
      .settings()
      .then((f) => {
        setFields(f)
        setDraft(Object.fromEntries(f.map((x) => [x.key, x.value])))
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const fresh = await api.saveSettings(draft)
      setFields(fresh)
      setDraft(Object.fromEntries(fresh.map((x) => [x.key, x.value])))
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  const groups = [...new Set((fields ?? []).map((f) => f.group))]

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-6"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="my-auto w-full max-w-xl rounded-xl border border-line bg-surface shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-center justify-between border-b border-line px-5 py-3.5">
          <h2 className="text-base font-semibold">设置</h2>
          <button onClick={onClose} className="rounded px-2 py-1 text-ink-soft hover:bg-surface-alt">
            ✕
          </button>
        </header>

        {/* ---- stored in this browser ---- */}
        <Section title="外观">
          <Row label="主题">
            <div className="flex rounded-md border border-line p-0.5">
              {THEMES.map((t) => (
                <button
                  key={t.value}
                  onClick={() => onPrefChange('theme', t.value)}
                  className={`rounded px-2.5 py-1 text-xs ${
                    prefs.theme === t.value ? 'bg-accent text-white' : 'text-ink-soft hover:text-ink'
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </Row>
          <Row label="正文字号" help={`${Math.round(prefs.articleScale * 100)}%`}>
            <input
              type="range"
              min={0.85}
              max={1.4}
              step={0.05}
              value={prefs.articleScale}
              onChange={(e) => onPrefChange('articleScale', Number(e.target.value))}
              className="w-40 accent-accent"
            />
          </Row>
        </Section>

        <Section title="阅读">
          <Row label="打开后自动标为已读">
            <Toggle on={prefs.markReadOnOpen} onChange={(v) => onPrefChange('markReadOnOpen', v)} />
          </Row>
          <Row label="自动翻译" help="每打开一篇文章就自动翻译一次。">
            <Toggle on={prefs.autoTranslate} onChange={(v) => onPrefChange('autoTranslate', v)} />
          </Row>
          <Row label="自动生成摘要" help="每打开一篇都会消耗一次 AI 调用。">
            <Toggle on={prefs.autoSummarise} onChange={(v) => onPrefChange('autoSummarise', v)} />
          </Row>
          <p className="pt-1 text-xs text-ink-soft">
            以上偏好只保存在当前浏览器；下面的设置对整个服务端生效。
          </p>
        </Section>

        {/* ---- stored on the server ---- */}
        {error && <p className="px-5 py-3 text-sm text-accent">{error}</p>}
        {!fields && !error && <p className="px-5 py-6 text-sm text-ink-soft">加载中…</p>}

        {groups.map((group) => (
          <Section key={group} title={GROUP_LABEL[group] ?? group}>
            {fields!
              .filter((f) => f.group === group)
              .map((f) => (
                <Row
                  key={f.key}
                  label={f.label}
                  help={f.kind === 'secret' && f.is_set ? `${f.help} （已保存密钥，留空则不改动）` : f.help}
                >
                  {f.kind === 'bool' ? (
                    <Toggle
                      on={Boolean(draft[f.key])}
                      onChange={(v) => setDraft((d) => ({ ...d, [f.key]: v }))}
                    />
                  ) : f.kind === 'choice' ? (
                    <select
                      value={String(draft[f.key] ?? '')}
                      onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value }))}
                      className={inputClass}
                    >
                      {f.choices.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type={f.kind === 'int' ? 'number' : f.kind === 'secret' ? 'password' : 'text'}
                      value={String(draft[f.key] ?? '')}
                      placeholder={f.kind === 'secret' && f.is_set ? '••••••••' : ''}
                      onChange={(e) =>
                        setDraft((d) => ({
                          ...d,
                          [f.key]: f.kind === 'int' ? Number(e.target.value) : e.target.value,
                        }))
                      }
                      className={inputClass}
                    />
                  )}
                </Row>
              ))}
          </Section>
        ))}

        <footer className="flex items-center justify-end gap-3 border-t border-line px-5 py-3.5">
          {saved && <span className="text-xs text-ink-soft">已保存</span>}
          <button onClick={onClose} className="rounded-md px-3 py-1.5 text-sm text-ink-soft hover:bg-surface-alt">
            关闭
          </button>
          <button
            onClick={save}
            disabled={saving || !fields}
            className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </footer>
      </div>
    </div>
  )
}
