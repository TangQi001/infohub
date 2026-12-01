import { useEffect, useMemo, useState } from 'react'
import { api, GROUP_LABEL, KIND_LABEL, type Feed, type FeedKind, type Folder, type SettingField } from '../lib/api'
import type { Prefs, Theme } from '../lib/prefs'
import { useContextMenu } from './ContextMenu'
import { feedMenuItems } from '../lib/menus'
import { FieldControl, Row, Section, Toggle } from './Settings'
import FeedIcon from './FeedIcon'
import { SymbolIcon } from './Icon'
import BeatreelModels from './BeatreelModels'
import AIProviders from './AIProviders'
import Personal from './Personal'
import EngineSettings from './EngineSettings'
import AccountsPage from './Accounts'
import ModulesPage from './Modules'
import IntegrationSettings from './IntegrationSettings'
import { HOME_CARDS } from './Home'
import { SIDEBAR_MODULES } from './Sidebar'
import AIPageSources from './AIPageSources'

/**
 * 设置中心：左边一列模块，每个模块顶上一排标签页切换。
 *
 * 服务端的设置项（runtime_settings.EDITABLE）由后端定义，这里只决定它们排在哪一页。
 * 一页没认领的字段会自动落进「其他」模块——后端新加一个设置，网页上不会凭空消失。
 * 所有服务端设置共用一份草稿，顶上一个保存按钮把改过的键一次存掉。
 */

type Render =
  | 'fields' | 'feeds' | 'groups' | 'homecards' | 'sidebar' | 'look' | 'beatreel' | 'engine' | 'accounts' | 'aiproviders'
  | 'modules' | 'personal' | 'integrations'

interface TabDef {
  id: string
  label: string
  render?: Render
  /** 显式列出的键，按这个顺序排。 */
  keys?: string[]
  /** 整组放进来（减掉被别的页显式认领的键）。 */
  group?: string
  hint?: string
}

interface ModuleDef {
  id: string
  icon: string
  label: string
  desc: string
  tabs: TabDef[]
}

const MODULES: ModuleDef[] = [
  {
    id: 'sources',
    icon: '🗂️',
    label: '渠道与分组',
    desc: '每个信息源归哪个分组、开不开抓取和痛点扫描。表格里的行也能右键。',
    tabs: [
      { id: 'feeds', label: '渠道', render: 'feeds' },
      { id: 'groups', label: '分组', render: 'groups' },
    ],
  },
  {
    id: 'collect',
    icon: '📡',
    label: '信息采集',
    desc: '各类来源多久抓一轮、抓回来留多久，以及关键词搜索用的账号。',
    tabs: [
      { id: 'collection', label: '抓取频率', group: 'collection' },
      { id: 'radar', label: '搜索采集', group: 'radar' },
      { id: 'design', label: '审美专栏', group: 'design' },
    ],
  },
  {
    id: 'process',
    icon: '🧠',
    label: '内容处理',
    desc: '翻译、摘要、AI 页面转写与痛点打分，为每个环节选择渠道、模型和思考强度。',
    tabs: [
      { id: 'translation', label: '翻译', group: 'translation' },
      { id: 'ai', label: 'AI 摘要', group: 'ai', keys: ['ai_enabled', 'ai_model', 'ai_reasoning_effort'], hint: '选择摘要使用的渠道和模型。渠道在「出片引擎与模型 → AI 供应商」中管理。' },
      { id: 'ai_page', label: 'AI 页面', group: 'ai_page', hint: '将来源内容整理为完整的中文阅读页；下方可为每个信息源单独开启自动转写并补充展示要求。' },
      { id: 'pain', label: '痛点雷达', group: 'pain' },
    ],
  },
  {
    id: 'models',
    icon: '🛠️',
    label: '出片引擎与模型',
    desc: '配置默认模板、画面方向、模型和供应商。任务进度、成片预览与审核在「审核与成片」查看。',
    tabs: [
      {
        id: 'engine',
        label: '出片引擎',
        // 默认模板和画面方向使用设置中心统一草稿与保存按钮。
        // keys 只是认领这三个键，免得它们掉进「其他」。
        render: 'engine',
        keys: ['createhub_beatreel_template', 'createhub_beatreel_aspect'],
        hint: '出片引擎是 beatreel：这里选默认模板和画面方向，模型在「beatreel 引擎」那一页配。',
      },
      { id: 'beatreel', label: 'beatreel 引擎', render: 'beatreel' },
      // M4（2026-10-09）：模型网关和 key 在 InfoHub 里管，不再靠服务器上 pi 的 models.json。
      { id: 'aiproviders', label: 'AI 供应商', render: 'aiproviders' },
      { id: 'personal', label: '我的偏好', render: 'personal' },
      {
        id: 'info',
        label: '日报与 AI',
        keys: ['model_infohub_report'],
        hint: '日报、摘要、痛点打分、AI 挑选、写文章、挑号都由 InfoHub 的 AI 代理层（PydanticAI）调用，模型的网关和 key 在「AI 供应商」里，每次调用的用量也记在那一页。',
      },
    ],
  },
  {
    id: 'video',
    icon: '🎬',
    label: '日报与出片',
    desc: '日报几点出、自动挑几条、截不截网页、要不要自动上传。保存后从下一条开始生效。',
    tabs: [
      {
        id: 'report',
        label: '日报',
        group: 'report',
        hint: '到这个钟点为「前一天」生成日报，几分钟后出结果，然后按「自动出片」里的开关自动排视频。',
      },
      {
        id: 'auto',
        label: '自动出片',
        keys: [
          'createhub_line_material',
          'createhub_daily_auto',
          'createhub_autoselect_enabled',
          'createhub_autoselect_per_day',
          'createhub_autoselect_exclude',
          'createhub_material_on_star',
        ],
      },
    ],
  },
  {
    // 发布模块（M7，2026-10-10，app/modules/publish）：队列、账号、图文、记录都在这一处。
    id: 'publish',
    icon: '🚀',
    label: '发布',
    desc: '配置发布开关、时间窗口、间隔与平台账号。发布队列和结果在「发布记录」查看。',
    tabs: [
      {
        id: 'queue',
        label: '发布队列',
        group: 'publish',
        hint: '发布模块（browser 容器）每分钟看一次队列。第一次打开建议保留「测试模式」，看一条发出去没问题再关。',
      },
      // 自媒体账号（2026-10-05）：每个平台几个号、扫码登录、自动发布怎么挑号。挑号方式的设置在页面里改。
      { id: 'accounts', label: '自媒体账号', render: 'accounts', keys: ['createhub_account_route'] },
      {
        id: 'articles',
        label: '图文发布',
        group: 'articles',
        hint: '知乎、CSDN 等图文平台。账号在「自媒体账号」这一页添加、扫码登录。',
      },
    ],
  },
  {
    id: 'integrations',
    icon: '🔀',
    label: 'API 与令牌',
    desc: '为外部工具发放令牌，查看可调用的接口。',
    tabs: [{ id: 'tokens', label: '访问令牌', render: 'integrations' }],
  },
  {
    id: 'platform',
    icon: '🧱',
    label: '平台',
    desc: 'CreateHub 由哪些模块拼成、每个跑在哪、现在好不好。',
    tabs: [{ id: 'modules', label: '模块状态', render: 'modules' }],
  },
  {
    id: 'ui',
    icon: '🧩',
    label: '界面模块',
    desc: '首页显示哪些卡片、侧栏显示哪些模块，以及外观和阅读习惯。只存在这个浏览器里。',
    tabs: [
      { id: 'home', label: '首页卡片', render: 'homecards' },
      { id: 'sidebar', label: '侧栏模块', render: 'sidebar' },
      { id: 'look', label: '外观与阅读', render: 'look' },
    ],
  },
]

const THEMES: { value: Theme; label: string }[] = [
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
  { value: 'system', label: '跟随系统' },
]

const ICON_CHOICES = ['📁', '🤖', '🧪', '💡', '📈', '🛠️', '🎯', '📰', '🎬', '💰', '🌍', '🔥']

interface Props {
  initialModule?: string
  /** 打开时直接落在这个模块的哪一页（例如 models 模块的 accounts）。 */
  initialTab?: string
  /** 每次从侧栏点进来都是一个新对象：同一个模块再点一次，也要跳回那个模块。 */
  openRequest?: unknown
  feeds: Feed[]
  folders: Folder[]
  prefs: Prefs
  onPrefChange: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void
  /** 渠道 / 分组改了：让侧栏重新拉一遍。 */
  onFeedsChanged: () => void
  /** 服务端设置存了：/config 里的开关可能变了。 */
  onSaved: () => void
  /** 「现在挑一次」往视频队列里加了东西。 */
  onCreateChanged: () => void
}

export default function SettingsCenter({
  initialModule, initialTab, openRequest, feeds, folders, prefs, onPrefChange, onFeedsChanged, onSaved, onCreateChanged,
}: Props) {
  const [fields, setFields] = useState<SettingField[] | null>(null)
  const [draft, setDraft] = useState<Record<string, unknown>>({})
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [moduleId, setModuleId] = useState(initialModule ?? 'sources')
  const [tabByModule, setTabByModule] = useState<Record<string, string>>({})

  useEffect(() => {
    if (initialModule) setModuleId(initialModule)
    if (initialModule && initialTab) setTabByModule((prev) => ({ ...prev, [initialModule]: initialTab }))
  }, [initialModule, initialTab, openRequest])

  useEffect(() => {
    api
      .settings()
      .then((f) => {
        setFields(f)
        setDraft(Object.fromEntries(f.map((x) => [x.key, x.value])))
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
  }, [])

  const byKey = useMemo(() => new Map((fields ?? []).map((f) => [f.key, f])), [fields])

  // 后端新加的组 / 字段没人认领时，归到「其他」，按组分页。
  const modules = useMemo<ModuleDef[]>(() => {
    const claimed = new Set<string>()
    const groups = new Set<string>()
    for (const m of MODULES) {
      for (const t of m.tabs) {
        t.keys?.forEach((k) => claimed.add(k))
        if (t.group) groups.add(t.group)
      }
    }
    const leftover = (fields ?? []).filter((f) => !claimed.has(f.key) && !groups.has(f.group))
    if (!leftover.length) return MODULES
    const extraGroups = [...new Set(leftover.map((f) => f.group))]
    return [
      ...MODULES,
      {
        id: 'other',
        icon: '🗃️',
        label: '其他',
        desc: '后端有、但还没排进上面任何一页的设置。',
        tabs: extraGroups.map((g) => ({ id: g, label: GROUP_LABEL[g] ?? g, group: g })),
      },
    ]
  }, [fields])

  const claimedKeys = useMemo(() => {
    const s = new Set<string>()
    modules.forEach((m) => m.tabs.forEach((t) => t.keys?.forEach((k) => s.add(k))))
    return s
  }, [modules])

  const tabFields = (tab: TabDef): SettingField[] => {
    if (!fields) return []
    if (tab.keys) return tab.keys.map((k) => byKey.get(k)).filter((f): f is SettingField => Boolean(f))
    if (tab.group) return fields.filter((f) => f.group === tab.group && !claimedKeys.has(f.key))
    return []
  }

  const isDirty = (f: SettingField) =>
    f.kind === 'secret' ? String(draft[f.key] ?? '').trim() !== '' : draft[f.key] !== f.value
  const dirtyKeys = (fields ?? []).filter(isDirty).map((f) => f.key)
  const tabDirty = (tab: TabDef) => tabFields(tab).some(isDirty)

  const module = modules.find((m) => m.id === moduleId) ?? modules[0]
  const tab = module.tabs.find((t) => t.id === tabByModule[module.id]) ?? module.tabs[0]
  const setTab = (id: string) => setTabByModule((prev) => ({ ...prev, [module.id]: id }))

  const save = async () => {
    // 发布是这里唯一收不回的动作：打开发布队列、关掉测试模式，都要人再点一次头。
    const turningOn = (key: string) =>
      dirtyKeys.includes(key) && Boolean(draft[key]) && !byKey.get(key)?.value
    const turningOff = (key: string) =>
      dirtyKeys.includes(key) && !draft[key] && Boolean(byKey.get(key)?.value)
    if (
      turningOn('publish_enabled') &&
      !window.confirm(
        `打开发布队列后，审核与成片里排进队列的片子会按节奏真的发到平台上${draft.publish_private ? '（测试模式：仅自己可见）' : '，公开可见'}。确定打开？`,
      )
    ) {
      return
    }
    if (
      turningOff('publish_private') &&
      !window.confirm('关掉测试模式后，发出去的视频所有人都看得到，发出去就收不回。确定关掉？')
    ) {
      return
    }
    setSaving(true)
    setError(null)
    try {
      const fresh = await api.saveSettings(Object.fromEntries(dirtyKeys.map((k) => [k, draft[k]])))
      setFields(fresh)
      setDraft(Object.fromEntries(fresh.map((x) => [x.key, x.value])))
      setSaved(true)
      window.setTimeout(() => setSaved(false), 2000)
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  const serverModule = (m: ModuleDef) => m.tabs.some((t) => !t.render || t.render === 'fields')
  const render = tab.render ?? 'fields'

  return (
    <section className="settings-page flex min-w-0 flex-1 overflow-hidden">
      {/* ---- 侧栏：模块 ---- */}
      <aside className="settings-navigation flex w-52 shrink-0 flex-col border-r border-line bg-surface-alt/30 py-3">
        <p className="px-4 pb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-soft">设置中心</p>
        {modules.map((m) => {
          const dirty = serverModule(m) && m.tabs.some(tabDirty)
          return (
            <button
              key={m.id}
              onClick={() => setModuleId(m.id)}
              className={`mx-2 flex items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm transition-colors ${
                m.id === module.id ? 'bg-accent/12 font-medium text-accent' : 'hover:bg-surface-alt'
              }`}
            >
              <SymbolIcon symbol={m.icon} size={16} />
              <span className="flex-1">{m.label}</span>
              {dirty && <span className="h-1.5 w-1.5 rounded-full bg-accent" title="有没保存的改动" />}
            </button>
          )
        })}
        <p className="mt-auto px-4 pt-4 text-[11px] leading-relaxed text-ink-soft">
          「我的偏好」只影响自己，「界面模块」只影响当前浏览器；其余配置对全局生效。
        </p>
      </aside>

      {/* ---- 右边：顶栏标签 + 内容 ---- */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="border-b border-line bg-surface px-6 pt-3.5">
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold">
                <span className="inline-flex items-center gap-2"><SymbolIcon symbol={module.icon} size={17} />{module.label}</span>
              </h2>
              <p className="mt-0.5 truncate text-xs text-ink-soft">{module.desc}</p>
            </div>
            {saved && <span className="text-xs text-ok">已保存</span>}
            {dirtyKeys.length > 0 && !saved && (
              <span className="text-xs text-ink-soft">{dirtyKeys.length} 项未保存</span>
            )}
            <button
              onClick={() => void save()}
              disabled={saving || dirtyKeys.length === 0}
              className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
            >
              {saving ? '保存中…' : '保存'}
            </button>
          </div>
          <nav className="mt-2.5 flex gap-1 overflow-x-auto">
            {module.tabs.map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-3 pb-2 text-sm transition-colors ${
                  t.id === tab.id ? 'border-accent font-medium text-ink' : 'border-transparent text-ink-soft hover:text-ink'
                }`}
              >
                {t.label}
                {(!t.render || t.render === 'fields') && tabDirty(t) && (
                  <span className="h-1.5 w-1.5 rounded-full bg-accent" />
                )}
              </button>
            ))}
          </nav>
        </header>

        <div className="flex-1 overflow-y-auto">
          {error && <p className="px-6 py-3 text-sm text-accent">{error}</p>}

          {render === 'fields' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              {!fields && !error && <p className="px-5 py-6 text-sm text-ink-soft">加载中…</p>}
              {fields && (
                <Section title={tab.label}>
                  {tab.hint && <p className="-mt-1 text-xs leading-snug text-ink-soft">{tab.hint}</p>}
                  {tabFields(tab).length === 0 && <p className="text-sm text-ink-soft">这一页没有设置项。</p>}
                  {tabFields(tab).map((f) => (
                    <div key={f.key}>
                      <Row
                        label={f.label}
                        stacked={f.kind !== 'bool' && f.kind !== 'int'}
                        help={f.kind === 'secret' && f.is_set ? `${f.help} （已保存密钥，留空则不改动）` : f.help}
                      >
                        <FieldControl
                          field={f}
                          value={draft[f.key]}
                          onChange={(v) => setDraft((d) => ({ ...d, [f.key]: v }))}
                        />
                      </Row>
                    </div>
                  ))}
                  {tab.id === 'auto' && <PickNow onChanged={onCreateChanged} />}
                  {tab.id === 'queue' && Boolean(draft.publish_enabled) && !draft.publish_private && (
                    <p className="rounded-md border border-accent/40 bg-accent/5 p-2.5 text-xs text-accent">
                      发布队列开着、测试模式关着：排进队列的片子会公开发出去，发出去就收不回。
                    </p>
                  )}
                  {tab.group === 'radar' && (
                    <p className="text-xs leading-relaxed text-ink-soft">
                      小红书、抖音、快手搜索用的是「搜索号」：在「发布 → 自媒体账号」里给那个平台加一个标识为 radar 的号并扫码（登录的是网页版，专门拿来搜、不拿来发）。B 站不登录也能搜。
                    </p>
                  )}
                </Section>
              )}
              {tab.id === 'ai_page' && <AIPageSources feeds={feeds} onChanged={onFeedsChanged} />}
            </div>
          )}

          {render === 'engine' && (
            <div className="flex min-h-full">
              <EngineSettings template={String(draft.createhub_beatreel_template ?? 'auto')}
                aspect={String(draft.createhub_beatreel_aspect ?? '')}
                onChange={(key, value) => setDraft((d) => ({ ...d, [key]: value }))} />
            </div>
          )}

          {render === 'accounts' && <AccountsPage />}
          {render === 'integrations' && <IntegrationSettings />}

          {render === 'modules' && (
            <ModulesPage
              onOpenSettings={(m, t) => {
                setModuleId(m)
                setTabByModule((prev) => ({ ...prev, [m]: t }))
              }}
            />
          )}

          {render === 'aiproviders' && <AIProviders />}
          {render === 'personal' && <Personal />}

          {render === 'beatreel' && (
            <div className="mx-auto w-full max-w-2xl px-5 py-4 pb-10">
              <p className="mb-3 text-xs leading-relaxed text-ink-soft">
                以下模型按环节保存；默认模板和画面方向使用设置中心顶部的保存按钮。改动从下一条任务开始生效。
              </p>
              <BeatreelModels />
            </div>
          )}

          {render === 'feeds' && <FeedTable feeds={feeds} folders={folders} onChanged={onFeedsChanged} />}
          {render === 'groups' && <GroupManager feeds={feeds} folders={folders} onChanged={onFeedsChanged} />}

          {render === 'homecards' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              <Section title="首页显示的卡片">
                {HOME_CARDS.map((c) => (
                  <Row key={c.id} label={c.label} help={c.hint}>
                    <Toggle
                      on={!prefs.homeHidden.includes(c.id)}
                      onChange={(on) =>
                        onPrefChange(
                          'homeHidden',
                          on ? prefs.homeHidden.filter((x) => x !== c.id) : [...prefs.homeHidden, c.id],
                        )
                      }
                    />
                  </Row>
                ))}
              </Section>
            </div>
          )}

          {render === 'sidebar' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
              <Section title="InfoHub 侧栏显示的模块">
                {SIDEBAR_MODULES.map((c) => (
                  <Row key={c.id} label={`${c.icon} ${c.label}`} help={c.hint}>
                    <Toggle
                      on={!prefs.sidebarHidden.includes(c.id)}
                      onChange={(on) =>
                        onPrefChange(
                          'sidebarHidden',
                          on ? prefs.sidebarHidden.filter((x) => x !== c.id) : [...prefs.sidebarHidden, c.id],
                        )
                      }
                    />
                  </Row>
                ))}
                <p className="text-xs text-ink-soft">首页、全部和分组列表一直显示。</p>
              </Section>
            </div>
          )}

          {render === 'look' && (
            <div className="mx-auto w-full max-w-2xl pb-10">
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
              </Section>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}

/** 按最新一份日报、用已保存的设置现在就挑一次选题。 */
function PickNow({ onChanged }: { onChanged: () => void }) {
  const [picking, setPicking] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const pick = async () => {
    setPicking(true)
    setMsg(null)
    try {
      const res = await api.autoselect()
      setMsg(
        res.picked.length
          ? { ok: true, text: `按 ${res.report_date} 的日报挑了 ${res.picked.length} 条：${res.picked.map((t) => t.title).join('；')}` }
          : {
              ok: true,
              text: `${res.report_date} 的日报没有可再挑的了：这份日报的额度是 ${res.limit} 条，已经挑满，或者剩下的都被排除了。`,
            },
      )
      onChanged()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setPicking(false)
    }
  }

  return (
    <div className="rounded-md border border-line bg-surface-alt/40 p-3 text-xs">
      <div className="flex items-center gap-3">
        <p className="flex-1 text-ink-soft">不想等明天：按最新一份日报、用已保存的设置现在就挑一次，不会超过上面的条数。</p>
        <button
          onClick={() => void pick()}
          disabled={picking}
          className="shrink-0 rounded-md border border-line px-2.5 py-1.5 hover:bg-surface-alt disabled:opacity-40"
        >
          {picking ? '挑选中…' : '现在挑一次'}
        </button>
      </div>
      {msg && <p className={`mt-2 ${msg.ok ? 'text-ok' : 'text-accent'}`}>{msg.text}</p>}
    </div>
  )
}

// ---------------------------------------------------------------- 渠道表 ----
const SELECT = 'rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent'

function FeedTable({ feeds, folders, onChanged }: { feeds: Feed[]; folders: Folder[]; onChanged: () => void }) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<'' | FeedKind>('')
  const [group, setGroup] = useState<string>('*')
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const ctx = useContextMenu()

  const visible = useMemo(() => feeds.filter((f) => f.external_id !== '__seeded__'), [feeds])
  const kinds = useMemo(() => [...new Set(visible.map((f) => f.kind))], [visible])
  const sortedFolders = useMemo(
    () => [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id),
    [folders],
  )
  const folderRank = useMemo(() => new Map(sortedFolders.map((f, i) => [f.name, i])), [sortedFolders])

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return visible
      .filter((f) => !kind || f.kind === kind)
      .filter((f) => group === '*' || (group === '' ? !f.folder : f.folder === group))
      .filter((f) => !q || f.title.toLowerCase().includes(q) || f.external_id.toLowerCase().includes(q))
      .sort(
        (a, b) =>
          (folderRank.get(a.folder ?? '') ?? 999) - (folderRank.get(b.folder ?? '') ?? 999) ||
          a.sort_order - b.sort_order ||
          a.title.localeCompare(b.title),
      )
  }, [visible, kind, group, query, folderRank])

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    try {
      await fn()
    } catch (err) {
      window.alert(`操作失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  const patch = (feed: Feed, body: Parameters<typeof api.updateFeed>[1]) => run(() => api.updateFeed(feed.id, body))

  const bulkMove = (folder: string) => {
    const ids = [...selected]
    if (!ids.length) return
    // 逐个 PATCH：后端按目标分组排在末尾，和侧栏拖进去的效果一样。
    void run(async () => {
      for (const id of ids) await api.updateFeed(id, { folder })
    }).then(() => setSelected(new Set()))
  }

  const allChecked = rows.length > 0 && rows.every((r) => selected.has(r.id))

  return (
    <div className="px-6 py-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索源名称或地址…"
          className="w-56 rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-accent"
        />
        <select value={kind} onChange={(e) => setKind(e.target.value as '' | FeedKind)} className={SELECT}>
          <option value="">全部类型</option>
          {kinds.map((k) => (
            <option key={k} value={k}>
              {KIND_LABEL[k]}
            </option>
          ))}
        </select>
        <select value={group} onChange={(e) => setGroup(e.target.value)} className={SELECT}>
          <option value="*">全部分组</option>
          <option value="">未分组</option>
          {sortedFolders.map((f) => (
            <option key={f.id} value={f.name}>
              {f.icon} {f.name}
            </option>
          ))}
        </select>
        <span className="text-xs text-ink-soft">{rows.length} 个源</span>
        {selected.size > 0 && (
          <span className="ml-auto flex items-center gap-2 rounded-md bg-accent/10 px-2 py-1 text-xs">
            已选 {selected.size} 个，移到
            <select
              value="__"
              disabled={busy}
              onChange={(e) => {
                const v = e.target.value
                if (v === '__new') {
                  const name = window.prompt('新分组的名字')?.trim()
                  if (name) bulkMove(name)
                } else if (v !== '__') bulkMove(v)
              }}
              className={SELECT}
            >
              <option value="__">选择分组…</option>
              <option value="">未分组</option>
              {sortedFolders.map((f) => (
                <option key={f.id} value={f.name}>
                  {f.icon} {f.name}
                </option>
              ))}
              <option value="__new">＋ 新建分组…</option>
            </select>
            <button className="text-ink-soft hover:text-ink" onClick={() => setSelected(new Set())}>
              取消
            </button>
          </span>
        )}
      </div>

      <div className="overflow-hidden rounded-lg border border-line">
        <table className="w-full text-sm">
          <thead className="bg-surface-alt/60 text-left text-[11px] text-ink-soft">
            <tr>
              <th className="w-8 px-2 py-2">
                <input
                  type="checkbox"
                  checked={allChecked}
                  onChange={(e) => setSelected(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())}
                />
              </th>
              <th className="py-2 font-normal">源</th>
              <th className="py-2 font-normal">分组</th>
              <th className="py-2 text-center font-normal" title="常用源钉在侧栏最上面">常用</th>
              <th className="py-2 text-center font-normal">抓取</th>
              <th className="py-2 text-center font-normal">痛点扫描</th>
              <th className="py-2 font-normal">状态</th>
              <th className="w-8 py-2" />
            </tr>
          </thead>
          <tbody>
            {rows.map((feed) => (
              <tr
                key={feed.id}
                onContextMenu={(ev) => ctx.open(ev, feedMenuItems(feed, { folders, onChanged }), feed.title)}
                className={`border-t border-line/60 ${selected.has(feed.id) ? 'bg-accent/5' : 'hover:bg-surface-alt/50'}`}
              >
                <td className="px-2 py-1.5">
                  <input
                    type="checkbox"
                    checked={selected.has(feed.id)}
                    onChange={(e) =>
                      setSelected((prev) => {
                        const next = new Set(prev)
                        if (e.target.checked) next.add(feed.id)
                        else next.delete(feed.id)
                        return next
                      })
                    }
                  />
                </td>
                <td className="max-w-[18rem] py-1.5 pr-3">
                  <span className="flex items-center gap-2">
                    <FeedIcon kind={feed.kind} siteUrl={feed.site_url} icon={feed.icon} size={14} />
                    <span className="min-w-0">
                      <span className={`block truncate ${feed.is_active ? '' : 'text-ink-soft line-through'}`}>
                        {feed.title}
                      </span>
                      <span className="block truncate text-[11px] text-ink-soft">
                        {KIND_LABEL[feed.kind]} · {feed.external_id}
                      </span>
                    </span>
                  </span>
                </td>
                <td className="py-1.5 pr-3">
                  <select
                    value={feed.folder ?? ''}
                    disabled={busy}
                    onChange={(e) => {
                      const v = e.target.value
                      if (v === '__new') {
                        const name = window.prompt('新分组的名字')?.trim()
                        if (name) void patch(feed, { folder: name })
                      } else void patch(feed, { folder: v })
                    }}
                    className={SELECT}
                  >
                    <option value="">未分组</option>
                    {sortedFolders.map((f) => (
                      <option key={f.id} value={f.name}>
                        {f.icon} {f.name}
                      </option>
                    ))}
                    <option value="__new">＋ 新建分组…</option>
                  </select>
                </td>
                <td className="py-1.5 text-center">
                  <button
                    onClick={() => void patch(feed, { is_favorite: !feed.is_favorite })}
                    className={feed.is_favorite ? 'text-amber-500' : 'text-ink-soft opacity-50 hover:opacity-100'}
                    title={feed.is_favorite ? '取消常用' : '设为常用'}
                  >
                    {feed.is_favorite ? '★' : '☆'}
                  </button>
                </td>
                <td className="py-1.5">
                  <span className="flex justify-center">
                    <Toggle on={feed.is_active} onChange={(v) => void patch(feed, { is_active: v })} />
                  </span>
                </td>
                <td className="py-1.5">
                  <span className="flex justify-center">
                    <Toggle on={feed.pain_scan} onChange={(v) => void patch(feed, { pain_scan: v })} />
                  </span>
                </td>
                <td className="max-w-[12rem] py-1.5 pr-2 text-xs">
                  {feed.last_error ? (
                    <span className="block truncate text-accent" title={feed.last_error}>
                      ⚠ {feed.last_error}
                    </span>
                  ) : !feed.is_active ? (
                    <span className="text-ink-soft">已暂停</span>
                  ) : (
                    <span className="text-ok">正常{feed.unread ? <span className="text-ink-soft"> · {feed.unread} 未读</span> : ''}</span>
                  )}
                </td>
                <td className="py-1.5 pr-2">
                  <button
                    onClick={(ev) => ctx.open(ev, feedMenuItems(feed, { folders, onChanged }), feed.title)}
                    className="rounded px-1.5 text-ink-soft hover:bg-surface-alt hover:text-ink"
                    title="更多操作（也可以右键这一行）"
                  >
                    ⋯
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <p className="px-4 py-8 text-center text-sm text-ink-soft">没有符合条件的源。</p>}
      </div>
      {ctx.menu}
    </div>
  )
}

// -------------------------------------------------------------- 分组管理 ----
function GroupManager({ feeds, folders, onChanged }: { feeds: Feed[]; folders: Folder[]; onChanged: () => void }) {
  const sorted = useMemo(() => [...folders].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id), [folders])
  const counts = useMemo(() => {
    const m = new Map<string, number>()
    for (const f of feeds) if (f.folder && f.external_id !== '__seeded__') m.set(f.folder, (m.get(f.folder) ?? 0) + 1)
    return m
  }, [feeds])
  const loose = feeds.filter((f) => !f.folder && f.external_id !== '__seeded__').length
  const [name, setName] = useState('')
  const [icon, setIcon] = useState('📁')
  const [busy, setBusy] = useState(false)

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    try {
      await fn()
    } catch (err) {
      window.alert(`操作失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  const move = (index: number, delta: number) => {
    const next = [...sorted]
    const [it] = next.splice(index, 1)
    next.splice(index + delta, 0, it)
    void run(() => api.reorderFolders(next.map((f) => f.id)))
  }

  return (
    <div className="mx-auto w-full max-w-2xl px-6 py-4">
      <form
        onSubmit={(ev) => {
          ev.preventDefault()
          if (!name.trim()) return
          void run(() => api.addFolder({ name: name.trim(), icon })).then(() => setName(''))
        }}
        className="mb-4 flex items-center gap-2 rounded-lg border border-line p-2.5"
      >
        <select value={icon} onChange={(e) => setIcon(e.target.value)} className={SELECT}>
          {ICON_CHOICES.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="新分组名称"
          className="min-w-0 flex-1 rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-accent"
        />
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
        >
          新建分组
        </button>
      </form>

      <div className="overflow-hidden rounded-lg border border-line">
        {sorted.map((folder, index) => (
          <GroupRow
            key={folder.id}
            folder={folder}
            count={counts.get(folder.name) ?? 0}
            busy={busy}
            first={index === 0}
            last={index === sorted.length - 1}
            onMove={(d) => move(index, d)}
            run={run}
          />
        ))}
        <div className="flex items-center gap-3 border-t border-line/60 px-3 py-2.5 text-sm text-ink-soft first:border-t-0">
          <span className="w-8 text-center">·</span>
          <span className="flex-1">未分组</span>
          <span className="text-xs">{loose} 个源</span>
        </div>
      </div>
      <p className="mt-3 text-xs text-ink-soft">
        顺序就是侧栏里的顺序。侧栏里也可以直接拖动分组和源，或者右键快速换分组。
      </p>
    </div>
  )
}

function GroupRow({
  folder, count, busy, first, last, onMove, run,
}: {
  folder: Folder
  count: number
  busy: boolean
  first: boolean
  last: boolean
  onMove: (delta: number) => void
  run: (fn: () => Promise<unknown>) => Promise<void>
}) {
  const [name, setName] = useState(folder.name)
  useEffect(() => setName(folder.name), [folder.name])
  const changed = name.trim() !== folder.name && name.trim() !== ''

  return (
    <div className="flex items-center gap-2 border-t border-line/60 px-3 py-2 first:border-t-0">
      <select
        value={folder.icon || '📁'}
        disabled={busy}
        onChange={(e) => void run(() => api.updateFolder(folder.id, { icon: e.target.value }))}
        className={SELECT}
      >
        {[...new Set([folder.icon || '📁', ...ICON_CHOICES])].map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && changed && void run(() => api.updateFolder(folder.id, { name: name.trim() }))}
        className="min-w-0 flex-1 rounded-md border border-transparent bg-transparent px-2 py-1 text-sm outline-none hover:border-line focus:border-accent"
      />
      {changed && (
        <button
          disabled={busy}
          onClick={() => void run(() => api.updateFolder(folder.id, { name: name.trim() }))}
          className="rounded-md bg-accent px-2 py-1 text-xs text-white"
        >
          保存
        </button>
      )}
      <span className="w-14 text-right text-xs text-ink-soft">{count} 个源</span>
      <button
        disabled={busy || first}
        onClick={() => onMove(-1)}
        className="rounded px-1.5 py-1 text-ink-soft hover:bg-surface-alt disabled:opacity-30"
        title="上移"
      >
        ↑
      </button>
      <button
        disabled={busy || last}
        onClick={() => onMove(1)}
        className="rounded px-1.5 py-1 text-ink-soft hover:bg-surface-alt disabled:opacity-30"
        title="下移"
      >
        ↓
      </button>
      <button
        disabled={busy}
        onClick={() => {
          if (window.confirm(`删除分组「${folder.name}」？里面的 ${count} 个源会移到「未分组」，不会被删。`)) {
            void run(() => api.deleteFolder(folder.id, false))
          }
        }}
        className="rounded px-1.5 py-1 text-accent hover:bg-accent/10"
        title="删除分组（源移到未分组）"
      >
        🗑
      </button>
    </div>
  )
}
