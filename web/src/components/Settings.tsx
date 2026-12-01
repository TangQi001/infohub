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

function Row({ label, help, children, stacked = false }: { label: string; help?: string; children: React.ReactNode; stacked?: boolean }) {
  return (
    <div className={`flex flex-wrap items-start justify-between gap-4 ${stacked ? 'flex-col sm:flex-row' : ''}`}>
      <div className={`min-w-0 ${stacked ? 'w-full sm:w-auto sm:flex-1' : 'flex-1'}`}>
        <p className="text-sm">{label}</p>
        {help && <p className="mt-0.5 text-xs leading-snug text-ink-soft">{help}</p>}
      </div>
      <div className={`shrink-0 ${stacked ? 'w-full sm:w-auto' : ''}`}>{children}</div>
    </div>
  )
}

function Toggle({ on, onChange, disabled = false, label }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; label?: string }) {
  return (
    <button
      role="switch"
      aria-label={label}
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
  'w-full max-w-full sm:w-56 rounded-md border border-line bg-surface px-2 py-1 text-sm outline-none focus:border-accent'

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
  if (field.kind === 'bool') return <Toggle label={field.label} on={Boolean(value)} onChange={onChange} />
  if (['ai_model', 'model_infohub_report', 'pain_model', 'translate_model', 'ai_page_model'].includes(field.key)) {
    const current = String(value ?? '')
    const specs = [...new Set([...field.choices.filter(Boolean), ...(current ? [current] : [])])]
    const split = (spec: string) => spec.indexOf('/')
    const provider = current.includes('/') ? current.slice(0, split(current)) : current
    const providers = [...new Set(specs.map(s => s.includes('/') ? s.slice(0, split(s)) : s))]
    const models = specs.filter(s => (s.includes('/') ? s.slice(0, split(s)) : s) === provider)
    return <div className="flex w-full max-w-full flex-col gap-2 sm:w-56">
      <select aria-label={`${field.label}渠道`} value={provider} onChange={e => onChange(e.target.value ? specs.find(s => s.startsWith(`${e.target.value}/`)) || e.target.value : '')} className={inputClass}>
        <option value="" disabled={field.key === 'ai_model' || field.key === 'model_infohub_report'}>{field.key === 'ai_model' || field.key === 'model_infohub_report' ? '请选择渠道' : '跟随默认模型'}</option>
        {providers.map(p => <option key={p} value={p}>{p}</option>)}
      </select>
      <select aria-label={`${field.label}名称`} value={current} disabled={!provider} onChange={e => onChange(e.target.value)} className={inputClass}>
        {!provider && <option value="">使用默认模型</option>}
        {models.map(s => <option key={s} value={s}>{s.includes('/') ? s.slice(split(s) + 1) : s}</option>)}
      </select>
      <span className="text-[11px] text-ink-soft">上方选择渠道，下方选择模型</span>
    </div>
  }
  if (field.key === 'ai_page_prompt') return <textarea aria-label={field.label} rows={5} value={String(value ?? '')} onChange={e => onChange(e.target.value)} className={inputClass} placeholder="填写希望 AI 如何整理页面…" />
  if (field.kind === 'choice') {
    return (
      <select value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} className={inputClass}>
        {/* 当前值不在候选里时（比如手改过数据库）也要显示出来，别悄悄换成第一项。 */}
        {!field.choices.includes(String(value ?? '')) && <option value={String(value ?? '')}>{String(value ?? '')}</option>}
        {field.choices.map((c) => (
          <option key={c} value={c}>
            {c || (field.key === 'ai_reasoning_effort' ? '渠道默认（不传）' : '跟随默认设置')}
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
