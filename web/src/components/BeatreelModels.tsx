import { useCallback, useEffect, useState, type ReactNode } from 'react'
import {
  api,
  waitOps,
  type BeatreelModelConfig,
  type BeatreelSection,
  type BeatreelSectionConfig,
  type EngineInfo,
} from '../lib/api'

/**
 * beatreel 引擎用哪些模型：写分镜的大模型、生图、配音、AI 视频。
 *
 * beatreel 是独立的服务（TangQi001/beatreel），配置在它自己的 config.json 里，只听服务器的
 * 127.0.0.1——网页够不着它。所以这里**读**的是宿主机助手定时抄来的那份（/workbench/engine），
 * **改**和**列模型**都是记一条请求让助手转交，几秒后回话。
 *
 * 密钥不经过这里：只能选 `env:变量名`，指向 beatreel 自己 keys.env 里已有的变量。
 * 换服务商时自动换成那家的变量；keys.env 里没有就提示先去服务器上加。
 *
 * 只在设置中心「出片引擎与模型 → beatreel 引擎」编辑；流程图展示状态并链接到设置。
 */

type Beatreel = NonNullable<EngineInfo['beatreel']>
type Lists = Partial<Record<'llm' | 'image', { models: string[]; note: string }>>

const SECTIONS: { id: BeatreelSection; title: string; hint: string }[] = [
  {
    id: 'llm',
    title: '写分镜 · 大模型',
    hint: '读素材、挑模板、写口播和分镜。每条片子都要用，换它影响最大。',
  },
  {
    id: 'image',
    title: '生图',
    hint: '模板里要 AI 配图、讲解图的地方用它。留「不用 AI 生图」时，模板只用壁纸、素材里的图和图库。',
  },
  {
    id: 'tts',
    title: '配音',
    hint: '口播配音。现在用的是阿里云复刻音色（你自己的声音）；换别家就不是你的声音了。',
  },
  {
    id: 'video',
    title: 'AI 视频',
    hint: '配上之后，需要 AI 视频镜头的模板才会被选到，单条成本会明显上升。CreateHub 现在没用它。',
  },
]

const INLINE_KEY = '(已填，写在 beatreel 配置里)'

const ctrl =
  'w-full min-w-0 rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent disabled:opacity-50'
const btn = 'shrink-0 rounded-md border border-line px-2 py-1 text-xs hover:bg-surface-alt disabled:opacity-40'

/** 服务商对应 keys.env 里的哪个变量：LLM 预设自己写着；其余按「服务商名大写_」猜。 */
function guessKeyEnv(b: Beatreel, section: BeatreelSection, provider: string): string {
  const names = b.key_envs ?? []
  const preset = section === 'llm' ? b.presets?.llm?.[provider]?.keyEnv : ''
  if (preset && names.includes(preset)) return `env:${preset}`
  const alias: Record<string, string> = { qwen: 'DASHSCOPE', wan: 'DASHSCOPE', seedance: 'ARK' }
  const stem = (alias[provider] ?? provider).toUpperCase()
  const hit = stem ? names.find((n) => n.startsWith(`${stem}_`)) : undefined
  return hit ? `env:${hit}` : ''
}

// 放在组件外面：定义在组件里的话每次渲染都是一个新组件，输入框打一个字就丢焦点。
function Field({ compact, label, children }: { compact: boolean; label: string; children: ReactNode }) {
  return (
    <label className={compact ? 'block space-y-1' : 'grid grid-cols-[6.5rem_1fr] items-center gap-2'}>
      <span className="text-ink-soft">{label}</span>
      <span className="flex min-w-0 items-center gap-1.5">{children}</span>
    </label>
  )
}

export default function BeatreelModels({ compact = false }: { compact?: boolean }) {
  const [b, setB] = useState<Beatreel | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [draft, setDraft] = useState<BeatreelModelConfig>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [lists, setLists] = useState<Lists>({})

  const load = useCallback(async () => {
    try {
      const info = await api.engine()
      setB(info.beatreel)
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const saved = (s: BeatreelSection): BeatreelSectionConfig => b?.config?.[s] ?? {}
  const val = (s: BeatreelSection, k: keyof BeatreelSectionConfig): string => {
    const d = draft[s]
    const v = d && k in d ? d[k] : saved(s)[k]
    return v === undefined || v === null ? '' : String(v)
  }
  const dirty = (s: BeatreelSection) => Object.keys(draft[s] ?? {}).length > 0
  const set = (s: BeatreelSection, patch: BeatreelSectionConfig) =>
    setDraft((prev) => {
      const next = { ...(prev[s] ?? {}), ...patch }
      // 改回和已保存一样的值就不算改动。
      for (const k of Object.keys(next) as (keyof BeatreelSectionConfig)[]) {
        if (String(next[k] ?? '') === String(saved(s)[k] ?? '')) delete next[k]
      }
      return { ...prev, [s]: next }
    })

  const refresh = async () => {
    setBusy('refresh')
    setMsg(null)
    try {
      const r = await waitOps(await api.runOps('beatreel_status'))
      if (r.status === 'failed') setMsg({ ok: false, text: r.result || '检查失败' })
      await load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(null)
    }
  }

  const save = async (s: BeatreelSection) => {
    const patch = draft[s]
    if (!patch || !Object.keys(patch).length) return
    setBusy(`save-${s}`)
    setMsg({ ok: true, text: '已提交，等服务器上的助手转交给 beatreel…' })
    try {
      const r = await waitOps(await api.beatreelConfig({ [s]: patch }))
      setMsg({ ok: r.status === 'done', text: r.result || (r.status === 'done' ? '已保存' : '保存失败') })
      if (r.status === 'done') {
        setDraft((prev) => ({ ...prev, [s]: {} }))
        await load()
      }
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusy(null)
    }
  }

  const listModels = async (s: 'llm' | 'image') => {
    const cfg: BeatreelSectionConfig = { provider: val(s, 'provider'), baseUrl: val(s, 'baseUrl') }
    const key = val(s, 'apiKey')
    // 内联在 beatreel 配置里的密钥不经过网页：不传，beatreel 用它已保存的那份。
    if (key !== INLINE_KEY) cfg.apiKey = key
    setBusy(`list-${s}`)
    setLists((prev) => ({ ...prev, [s]: { models: prev[s]?.models ?? [], note: '正在问服务商…' } }))
    try {
      const r = await waitOps(await api.beatreelModels(s, cfg))
      let parsed: { models?: string[]; total?: number; filtered?: boolean; truncated?: boolean; error?: string } = {}
      try {
        parsed = JSON.parse(r.result || '{}')
      } catch {
        parsed = { error: r.result || '没有结果' }
      }
      if (r.status === 'done' && parsed.models) {
        const note = `${parsed.models.length} 个可选${parsed.filtered ? `（共 ${parsed.total} 个，只留了${s === 'image' ? '生图' : '文本'}模型）` : ''}${parsed.truncated ? '，列表太长截掉了一部分' : ''}`
        setLists((prev) => ({ ...prev, [s]: { models: parsed.models!, note } }))
      } else {
        setLists((prev) => ({ ...prev, [s]: { models: [], note: `列不出来：${parsed.error || r.result}` } }))
      }
    } catch (err) {
      setLists((prev) => ({ ...prev, [s]: { models: [], note: err instanceof Error ? err.message : String(err) } }))
    } finally {
      setBusy(null)
    }
  }

  const changeProvider = (s: BeatreelSection, provider: string) => {
    if (!b) return
    const patch: BeatreelSectionConfig = { provider, baseUrl: '', apiKey: guessKeyEnv(b, s, provider) }
    if (s === 'llm') patch.model = b.presets?.llm?.[provider]?.model ?? ''
    if (s === 'image') patch.model = b.presets?.imageDefaults?.[provider]?.model ?? ''
    if (s === 'tts') {
      const p = b.presets?.tts?.[provider]
      patch.model = p?.models?.[0] ?? ''
      patch.voice = p?.voices?.[0] ?? ''
      if (provider === 'edge') patch.apiKey = ''
    }
    if (s === 'video') patch.model = ''
    set(s, patch)
    setLists((prev) => ({ ...prev, [s]: undefined }))
  }

  if (!loaded) return <p className="text-xs text-ink-soft">加载中…</p>

  const head = (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <span className={b?.error ? 'text-accent' : 'text-ink-soft'}>
        {!b
          ? '还没有 beatreel 的状态。'
          : b.error
            ? b.error
            : `beatreel ${b.health?.version ?? ''} · 配置抄于 ${new Date(b.checked_at).toLocaleString('zh-CN', { hour12: false })}`}
      </span>
      <button disabled={!!busy} onClick={() => void refresh()} className={`${btn} ml-auto`}>
        {busy === 'refresh' ? '读取中…' : '重新读取'}
      </button>
    </div>
  )

  if (!b?.config || !b.presets) {
    return (
      <div className="space-y-2">
        {head}
        <p className="text-xs text-ink-soft">
          {b?.config_error ??
            '还没读到 beatreel 的模型配置：点「重新读取」。服务器上的工作台助手要是刚更新，第一次读要等它重启完。'}
        </p>
        {msg && <p className={`text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
      </div>
    )
  }

  const presets = b.presets
  const keyOptions = (s: BeatreelSection) => {
    const cur = val(s, 'apiKey')
    const names = (b.key_envs ?? []).map((n) => `env:${n}`)
    const opts: { value: string; label: string }[] = [
      {
        value: '',
        label:
          s === 'llm' && presets.llm?.[val(s, 'provider')]?.keyEnv
            ? `不指定（用 ${presets.llm[val(s, 'provider')].keyEnv}）`
            : '不填',
      },
      ...names.map((n) => ({ value: n, label: n })),
    ]
    if (cur && !opts.some((o) => o.value === cur)) {
      opts.push({ value: cur, label: cur === INLINE_KEY ? cur : `${cur}（keys.env 里没有这个变量）` })
    }
    return opts
  }
  const keyMissing = (s: BeatreelSection) => {
    const p = val(s, 'provider')
    if (!p || p === 'edge' || p === 'pollinations' || p === 'ollama') return false
    const cur = val(s, 'apiKey')
    if (cur === INLINE_KEY) return false
    if (cur) return !(b.key_envs ?? []).includes(cur.slice(4))
    const preset = s === 'llm' ? presets.llm?.[p]?.keyEnv : ''
    return !(preset && (b.key_envs ?? []).includes(preset))
  }

  const providerChoices = (s: BeatreelSection): [string, string][] => {
    if (s === 'llm') return Object.entries(presets.llm ?? {}).map(([id, p]) => [id, p.name])
    if (s === 'tts') return Object.entries(presets.tts ?? {}).map(([id, p]) => [id, p.name])
    if (s === 'image') return Object.entries(presets.image ?? {})
    return Object.entries(presets.video ?? {})
  }

  const datalist = (id: string, items: string[]) => (
    <datalist id={id}>
      {items.map((m) => (
        <option key={m} value={m} />
      ))}
    </datalist>
  )

  const section = (s: BeatreelSection) => {
    const meta = SECTIONS.find((x) => x.id === s)!
    const provider = val(s, 'provider')
    const choices = providerChoices(s)
    const off = (s === 'image' || s === 'video') && !provider
    const placeholderModel =
      s === 'llm'
        ? presets.llm?.[provider]?.model
        : s === 'image'
          ? presets.imageDefaults?.[provider]?.model
          : undefined
    const placeholderBase =
      s === 'llm' ? presets.llm?.[provider]?.baseUrl : s === 'image' ? presets.imageDefaults?.[provider]?.baseUrl : ''
    const listId = `br-${s}-models-${compact ? 'c' : 'f'}`
    const voiceId = `br-tts-voices-${compact ? 'c' : 'f'}`
    const modelItems =
      s === 'tts' ? (presets.tts?.[provider]?.models ?? []) : s === 'llm' || s === 'image' ? (lists[s]?.models ?? []) : []

    return (
      <div key={s} className="space-y-2 rounded-md border border-line bg-surface px-3 py-2.5 text-xs">
        <div>
          <p className="font-semibold">
            {meta.title}
            {dirty(s) && <span className="ml-1.5 text-accent">· 未保存</span>}
          </p>
          <p className="mt-0.5 leading-relaxed text-ink-soft">{meta.hint}</p>
        </div>

        <Field compact={compact} label="服务商">
          <select value={provider} onChange={(e) => changeProvider(s, e.target.value)} className={ctrl}>
            {!choices.some(([id]) => id === provider) && <option value={provider}>{provider || '（没配）'}</option>}
            {choices.map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </Field>

        {!off && (
          <>
            <Field compact={compact} label="模型">
              <input
                value={val(s, 'model')}
                placeholder={placeholderModel ? `留空用 ${placeholderModel}` : ''}
                onChange={(e) => set(s, { model: e.target.value })}
                list={modelItems.length ? listId : undefined}
                className={ctrl}
              />
              {modelItems.length > 0 && datalist(listId, modelItems)}
              {(s === 'llm' || s === 'image') && (
                <button
                  disabled={!!busy}
                  onClick={(e) => {
                    e.preventDefault()
                    void listModels(s)
                  }}
                  className={btn}
                  title="按上面的服务商、地址和密钥，问一下它有哪些模型"
                >
                  {busy === `list-${s}` ? '…' : '列出'}
                </button>
              )}
            </Field>
            {(s === 'llm' || s === 'image') && lists[s] && (
              <p className="text-ink-soft">
                {lists[s]!.note}
                {lists[s]!.models.length > 0 && '：点模型框选一个，或者直接打字。'}
              </p>
            )}

            {s === 'tts' && (
              <>
                <Field compact={compact} label="音色">
                  <input
                    value={val(s, 'voice')}
                    onChange={(e) => set(s, { voice: e.target.value })}
                    list={voiceId}
                    className={ctrl}
                  />
                  {datalist(voiceId, presets.tts?.[provider]?.voices ?? [])}
                </Field>
                <Field compact={compact} label="语速">
                  <input
                    type="number"
                    min={0.5}
                    max={2}
                    step={0.05}
                    value={val(s, 'rate')}
                    onChange={(e) => set(s, { rate: Number(e.target.value) })}
                    className={`${ctrl} max-w-24`}
                  />
                </Field>
                {saved('tts').provider === 'dashscope' && provider !== 'dashscope' && (
                  <p className="text-accent">换掉阿里云之后，配音就不是你的复刻音色了。</p>
                )}
              </>
            )}
            {s === 'image' && (
              <Field compact={compact} label="尺寸">
                <input
                  value={val(s, 'size')}
                  placeholder="auto"
                  onChange={(e) => set(s, { size: e.target.value })}
                  className={ctrl}
                />
              </Field>
            )}
            {s === 'video' && (
              <Field compact={compact} label="分辨率">
                <input
                  value={val(s, 'resolution')}
                  placeholder="留空用服务商默认"
                  onChange={(e) => set(s, { resolution: e.target.value })}
                  className={ctrl}
                />
              </Field>
            )}

            {provider !== 'edge' && (
              <>
                <Field compact={compact} label="Base URL">
                  <input
                    value={val(s, 'baseUrl')}
                    placeholder={placeholderBase ? `留空用 ${placeholderBase}` : '留空用服务商默认'}
                    onChange={(e) => set(s, { baseUrl: e.target.value })}
                    className={ctrl}
                  />
                </Field>
                <Field compact={compact} label="密钥">
                  <select value={val(s, 'apiKey')} onChange={(e) => set(s, { apiKey: e.target.value })} className={ctrl}>
                    {keyOptions(s).map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </Field>
                {keyMissing(s) && (
                  <p className="text-amber-600">
                    beatreel 的 keys.env 里没有这家的密钥。先在服务器 ~/.config/beatreel/keys.env 加一行，再点上面「重新读取」。
                  </p>
                )}
              </>
            )}
          </>
        )}

        {dirty(s) && (
          <div className="flex gap-2 pt-1">
            <button
              disabled={!!busy}
              onClick={() => void save(s)}
              className="rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40"
            >
              {busy === `save-${s}` ? '保存中…' : '保存这一项'}
            </button>
            <button disabled={!!busy} onClick={() => setDraft((prev) => ({ ...prev, [s]: {} }))} className={btn}>
              撤销
            </button>
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="space-y-2.5">
      {head}
      {msg && <p className={`whitespace-pre-wrap text-xs ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
      {SECTIONS.map((x) => section(x.id))}
      <p className="text-[11px] leading-relaxed text-ink-soft">
        改的是 beatreel 自己的配置（服务器 ~/Project/Store/beatreel/config.json），它自己的网页和命令行也读这一份。
        保存后从下一条 beatreel 任务开始生效，正在出的那条不受影响。
      </p>
    </div>
  )
}
