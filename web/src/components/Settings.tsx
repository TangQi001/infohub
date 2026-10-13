import type { SettingField } from '../lib/api'

/**
 * 设置页的基础控件。原来的设置弹窗已经并进了「设置中心」（SettingsCenter），
 * 这里只留各页共用的排版和一个按字段类型渲染输入框的 FieldControl。
 */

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

function Toggle({ on, onChange, disabled = false }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      disabled={disabled}
      className={`relative h-6 w-11 shrink-0 rounded-full transition-colors ${on ? 'bg-accent' : 'bg-line'}`}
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

const numberClass =
  'w-24 rounded-md border border-line bg-surface px-2 py-1 text-sm outline-none focus:border-accent'

/** 一个服务端设置项的输入控件：开关、下拉、数字、文本或密钥。 */
function FieldControl({
  field, value, onChange,
}: {
  field: SettingField
  value: unknown
  onChange: (v: unknown) => void
}) {
  if (field.kind === 'bool') return <Toggle on={Boolean(value)} onChange={onChange} />
  if (field.kind === 'choice') {
    return (
      <select value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} className={inputClass}>
        {/* 当前值不在候选里时（比如手改过数据库）也要显示出来，别悄悄换成第一项。 */}
        {!field.choices.includes(String(value ?? '')) && <option value={String(value ?? '')}>{String(value ?? '')}</option>}
        {field.choices.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    )
  }
  return (
    <input
      type={field.kind === 'int' ? 'number' : field.kind === 'secret' ? 'password' : 'text'}
      value={String(value ?? '')}
      placeholder={field.kind === 'secret' && field.is_set ? '••••••••（已保存，留空不改）' : ''}
      onChange={(e) => onChange(field.kind === 'int' ? Number(e.target.value) : e.target.value)}
      className={field.kind === 'int' ? numberClass : inputClass}
    />
  )
}

export { Section, Row, Toggle, FieldControl, inputClass }
