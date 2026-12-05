import { useEffect, useState } from 'react'
import { api, CHANNEL_KINDS, KIND_LABEL, type ChannelKindGroup, type FeedKind, type Folder, type SourceModule } from '../lib/api'
import Modal from './Modal'
import Icon from './Icon'

/**
 * 按来源类型手动添加（原来在 Sidebar.tsx 里）。
 * - 设置中心的渠道页（RSS / 社交媒体 / 审美 / 自建模块）用弹窗版。
 * - 「添加订阅」对话框（AddSubscription.tsx）的「更多来源类型」用 embedded 版：没有弹窗外壳，
 *   没有「自动识别」（那边的智能输入已经做了），来源类型按套餐过滤（allowedKinds）。
 */
export function AddFeed({
  onDone, onCancel, telegramEnabled, xSearchEnabled, searchPlatforms, folders, initialFolder = '', module, sourceModule, designFirst = false,
  embedded = false, allowedKinds = null,
}: {
  onDone: () => void
  onCancel: () => void
  telegramEnabled: boolean
  xSearchEnabled: boolean
  /** 哪些平台有能拿来搜的号（小红书 / 抖音 / 快手要登录，B 站不用）。 */
  searchPlatforms: Record<string, boolean>
  initialFolder?: string
  /** 内置渠道页（RSS / 社交媒体 / 审美）：来源类型只给这一类的。 */
  module?: ChannelKindGroup
  /** 自建模块（2026-12-03）：只加网站类（网页 / RSS / 审美站点），加完属于这个模块。 */
  sourceModule?: SourceModule
  /** 自建模块里默认选「审美站点」（这个模块已经全是审美站点，比如内置的「审美网站」）。 */
  designFirst?: boolean
  folders: Folder[]
  /** 嵌在「添加订阅」对话框里：不套弹窗、不要标题和「自动识别」。 */
  embedded?: boolean
  /** 套餐允许的来源类型（me.limits.kinds）；null = 不限（管理员）。 */
  allowedKinds?: string[] | null
}) {
  const [kind, setKind] = useState<FeedKind>(designFirst ? 'design' : module ? CHANNEL_KINDS[module][0] : 'rss')
  const [autoDetect, setAutoDetect] = useState(!embedded && !designFirst && (!module || module === 'rss'))
  const allowed = (k: FeedKind) => !allowedKinds || allowedKinds.includes(k)
  const [title, setTitle] = useState('')
  const [discovery, setDiscovery] = useState<Awaited<ReturnType<typeof api.discoverFeed>> | null>(null)
  const [candidate, setCandidate] = useState('')
  const [discovering, setDiscovering] = useState(false)
  const [value, setValue] = useState('')
  const [folder, setFolder] = useState(initialFolder)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sites, setSites] = useState<Awaited<ReturnType<typeof api.designChannelOptions>> | null>(null)
  const [isActive, setIsActive] = useState(true)
  const [painScan, setPainScan] = useState<boolean | undefined>()
  const [aiPage, setAIPage] = useState<boolean | undefined>()

  const pickSite = module === 'design' || (!autoDetect && kind === 'design')
  useEffect(() => {
    if (pickSite && !sites) api.designChannelOptions().then(setSites).catch((err: Error) => setError(err.message))
  }, [pickSite, sites])

  const placeholder: Record<FeedKind, string> = {
    website: 'https://example.com/blog',
    rss: 'https://example.com/feed.xml',
    telegram: '-1001234567890 或 @频道名',
    github_trending: 'python:daily（留空 = 全部语言）',
    hackernews: 'front_page 或 story:100（按分数过滤）',
    twitter: '@账号 或 https://x.com/账号',
    reddit: 'SaaS 或 Entrepreneur:top:week 或 search:关键词',
    mediacrawler: '（已停用：MediaCrawler 换成了「国内平台搜索」）',
    social_search: 'bilibili:AI 剪辑（平台:搜索词，平台填 douyin / bilibili / kuaishou / xiaohongshu）',
    douyin_hot: 'hot（留空即可）',
    xhs_hot_60s: 'hot（留空即可）',
    push: '随便起个 ID，例如 my-collector',
    x_search: '"is there a tool" -filter:links lang:en（X 搜索语法）',
    xhs_search: '有没有工具能（搜索词）',
    v2ex: 'qna:ask 或 outsourcing 或 jobs:gig（节点名[:过滤]）',
    epwk: 'all 或 qtkf（任务大厅分类路径）',
    design: 'behance / dribbble / awwwards（三选一）',
  }

  const hint: Partial<Record<FeedKind, string>> = {
    website: '定期读取此网页。列表页会收集能识别的文章链接；单篇网页内容变化时保存新版本。',
    hackernews:
      'search:"短语" 搜全部帖子，ask:"短语" 只搜 Ask HN；短语要加英文引号，不加会按单词匹配、结果很杂。这两种默认开痛点扫描。',
    push: '不由服务器抓取：外部程序带 X-Push-Token 往 /api/feeds/{id}/entries 推条目（口令在 .env 的 INFOHUB_PUSH_TOKEN）。',
    x_search: xSearchEnabled
      ? '一个源 = 一个搜索词，默认一天搜一轮。引号里的短语会再核对一遍必须出现在正文里。'
      : '先在「设置 → 信息渠道 → 社交媒体」里登录 X 账号，关键词频道才能更新。',
    xhs_search: searchPlatforms.xiaohongshu
      ? '一个源 = 一个搜索词，按最新排取一页；标题像在求助的会开详情取正文。用小红书的搜索号（标识 radar）去搜。'
      : '还没有登录好的小红书号：在「设置 → 信息渠道 → 社交媒体 → 搜索号」登录小红书（专门拿来搜，不拿来发）。',
    social_search:
      '一个源 = 一个平台的一个搜索词，默认一天搜一轮。B 站不登录也能搜；抖音、快手、小红书要在「设置 → 信息渠道 → 社交媒体 → 搜索号」登录网页版。' +
      (['douyin', 'kuaishou', 'xiaohongshu'].filter((p) => !searchPlatforms[p]).length
        ? `现在还没号的：${['douyin', 'kuaishou', 'xiaohongshu'].filter((p) => !searchPlatforms[p]).map((p) => ({ douyin: '抖音', kuaishou: '快手', xiaohongshu: '小红书' })[p]).join('、')}。`
        : ''),
    v2ex: '过滤可选 ask（只留求工具 / 有偿类）、gig（只留外包兼职）或不填（全收）。',
    epwk: '外包悬赏任务，只能匿名看第一页，一天一轮；只留软件 / AI / 工具类。',
    design: '从支持的站点收集公开作品，封面会提前归档。',
    reddit:
      'Reddit 对这台机器限流很紧，一轮里每个版块之间会等一分多钟，版块越多一轮越久。',
    douyin_hot: '抖音网页热搜榜，每小时更新，临时连接失败会自动重试。',
    xhs_hot_60s:
      '⚠ 第三方来源：经公开接口 60s.viki.moe 获取小红书热榜，随时可能失效；失败会计入错误数。不想依赖它就停用这个源。',
  }

  const identify = async () => {
    setDiscovering(true)
    setError(null)
    try {
      const found = await api.discoverFeed(value.trim())
      const result = module === 'rss' ? { ...found, candidates: found.candidates.filter((c) => c.kind === 'rss') } : found
      if (!result.candidates.length) {
        setError('这个网址未找到 RSS 或 Atom。可以换一个网址，或切到「RSS 地址」手动填写。')
        return null
      }
      setDiscovery(result)
      setCandidate(result.candidates[0]?.external_id || '')
      return result
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      return null
    } finally {
      setDiscovering(false)
    }
  }

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const detected = autoDetect ? discovery || await identify() : null
      if (autoDetect && !detected) return
      const source = detected?.candidates.find((c) => c.external_id === candidate) || detected?.candidates[0]
      await api.addFeed({
        kind: source?.kind || kind,
        external_id: source?.external_id || value.trim() || (kind === 'douyin_hot' || kind === 'xhs_hot_60s' ? 'hot' : kind === 'github_trending' ? ':daily' : ''),
        title: title.trim() || source?.title || (kind === 'douyin_hot' ? '抖音热榜' : kind === 'xhs_hot_60s' ? '小红书热榜（第三方 60s 接口）' : undefined),
        folder: folder.trim() || undefined,
        is_active: isActive,
        pain_scan: painScan,
        ai_page_enabled: aiPage,
        module_id: sourceModule?.id,
      })
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const form = (
    <form onSubmit={submit} className={embedded ? 'space-y-4 text-sm' : 'space-y-5 p-6 text-sm'}>
      {!embedded && <header className="flex items-start gap-3">
        <span className="rounded-xl bg-surface-alt p-3 text-accent"><Icon name="rss" size={21} /></span>
        <div className="min-w-0 flex-1"><h2 id="add-feed-title" className="text-lg font-semibold">{sourceModule ? `添加网站到「${sourceModule.name}」` : module === 'rss' ? '添加 RSS 订阅' : module === 'social' ? '添加社交媒体渠道' : module === 'design' ? '添加审美网站' : '添加渠道'}</h2></div>
        <button type="button" onClick={onCancel} disabled={busy || discovering} className="tool-button" aria-label="关闭添加订阅源"><Icon name="close" size={18} /></button>
      </header>}
      {module !== 'design' && <label className="feed-dialog-field"><span>{module === 'rss' ? '添加方式' : '来源类型'}</span>
      <select
        value={autoDetect ? 'auto' : kind}
        onChange={(e) => { setAutoDetect(e.target.value === 'auto'); setKind(e.target.value === 'auto' ? 'rss' : e.target.value as FeedKind); setDiscovery(null); setError(null); if (module === 'social' || e.target.value === 'design' || kind === 'design') setValue(''); setPainScan(undefined) }}
        disabled={busy || discovering}
      >
        {module === 'rss' ? <><option value="auto">从网站查找 RSS</option><option value="rss">直接填写 RSS 地址</option></> : sourceModule ? <>
          <option value="auto">网站网址（自动识别 RSS）</option>
          <option value="rss">RSS / Atom 地址</option>
          <option value="website">网页订阅（没有 RSS）</option>
          <option value="design">审美站点（Behance / Dribbble / Awwwards）</option>
        </> : module === 'social' ? <>
          <option value="twitter">X：关注账号</option>
          <option value="x_search">X：跟踪关键词</option>
          <option value="social_search">抖音 / 小红书 / 快手 / B站：搜索关键词</option>
          <option value="xhs_search">小红书搜索（求助帖）</option>
          <option value="douyin_hot">抖音热榜</option>
          <option value="xhs_hot_60s">小红书热榜（第三方 60s 接口，可能失效）</option>
          <option value="reddit">Reddit</option>
          <option value="telegram" disabled={!telegramEnabled}>Telegram{telegramEnabled ? '' : '（未在 .env 中启用）'}</option>
        </> : <>
        {!embedded && <option value="auto">网站网址（自动识别）</option>}
        {GENERIC_KINDS.filter(([k]) => allowed(k)).map(([k, label]) => (
          <option key={k} value={k} disabled={k === 'telegram' && !telegramEnabled}>{label}{k === 'telegram' && !telegramEnabled ? '（未在 .env 中启用）' : ''}</option>
        ))}
        {SEARCH_KINDS.some(([k]) => allowed(k)) && <optgroup label="按关键词搜求助帖">
          {SEARCH_KINDS.filter(([k]) => allowed(k)).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </optgroup>}
        </>}
      </select>
      </label>}
      {pickSite ? <label className="feed-dialog-field"><span>网站</span>
        <select value={value} onChange={(e) => setValue(e.target.value)} disabled={busy || !sites} autoFocus>
          <option value="">{sites ? '选择网站' : '正在读取站点'}</option>
          {sites?.map((site) => <option key={site.id} value={site.id}>{site.title}</option>)}
        </select>
      </label> : <label className="feed-dialog-field"><span>{autoDetect || kind === 'rss' || kind === 'website' ? '网站或订阅地址' : kind === 'twitter' ? '账号' : kind === 'x_search' ? '搜索词' : '来源标识'}</span>
      <input
        value={value}
        onChange={(e) => { setValue(e.target.value); setDiscovery(null); setError(null) }}
        placeholder={autoDetect ? 'https://huggingface.co/blog 或任意网站网址' : placeholder[kind]}
        disabled={busy || discovering}
        autoFocus={!embedded}
      />
      </label>}
      {autoDetect && <div className="space-y-2"><p className="text-xs leading-relaxed text-ink-soft">粘贴普通网页或 RSS 地址，自动查找订阅；文章打开后会补全正文。</p><button type="button" onClick={() => void identify()} disabled={busy || discovering || !value.trim()} className="rounded-lg border border-line px-3 py-2 text-xs hover:bg-surface-alt disabled:opacity-40">{discovering ? '正在识别…' : '识别订阅地址'}</button></div>}
      {autoDetect && discovery && <div className="space-y-2 rounded-lg border border-line bg-surface-alt p-3"><p className="text-xs leading-relaxed text-ink-soft">{discovery.message}</p><label className="feed-dialog-field"><span>识别结果</span><select value={candidate} onChange={(e) => setCandidate(e.target.value)}>{discovery.candidates.map((c) => <option key={c.external_id} value={c.external_id}>{c.title} · {KIND_LABEL[c.kind]}</option>)}</select></label><p className="break-all text-[11px] text-ink-soft">{candidate}</p></div>}
      {!autoDetect && hint[kind] && <p className="text-xs leading-relaxed text-ink-soft">{hint[kind]}</p>}
      <label className="feed-dialog-field"><span>显示名称 <span className="text-ink-soft/70">（可选）</span></span><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="留空使用网站名称" maxLength={300} disabled={busy || discovering} /></label>
      <label className="feed-dialog-field"><span>添加到分组</span>
      <select
        value={folder}
        onChange={(e) => setFolder(e.target.value)}
        disabled={busy || discovering}
      >
        <option value="">未分组</option>
        {folders.map((f) => (
          <option key={f.id} value={f.name}>
            {f.name}
          </option>
        ))}
      </select>
      </label>
      {(module || sourceModule) && <details className="space-y-2">
        <summary className="cursor-pointer text-xs text-ink-soft">采集与处理选项</summary>
        <label className="flex items-center gap-2"><input type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />启用采集</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={painScan ?? kind === 'x_search'} onChange={(e) => setPainScan(e.target.checked)} />痛点扫描</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={aiPage ?? kind === 'github_trending'} onChange={(e) => setAIPage(e.target.checked)} />自动生成 AI 阅读页</label>
      </details>}
      {error && <p role="alert" className="rounded-lg bg-accent/5 p-3 text-xs text-accent">{error}</p>}
      <div className={`flex justify-end gap-2 ${embedded ? '' : 'border-t border-line pt-4'}`}>
      {!embedded && <button type="button" onClick={onCancel} disabled={busy || discovering} className="rounded-lg border border-line px-4 py-2 text-sm disabled:opacity-40">取消</button>}
      <button
        type="submit"
        disabled={busy || discovering || ((autoDetect || !['github_trending', 'douyin_hot', 'xhs_hot_60s'].includes(kind)) && !value.trim())}
        className="rounded-lg bg-accent px-4 py-2 font-medium text-white disabled:opacity-40"
      >
        {discovering ? '正在识别…' : busy ? '添加中…' : embedded ? '订阅' : '添加渠道'}
      </button>
      </div>
    </form>
  )
  if (embedded) return form
  return (
    <Modal labelId="add-feed-title" onClose={onCancel} canClose={!busy && !discovering}>
      {form}
    </Modal>
  )
}

/** 通用来源类型（不在某个渠道页里时）。 */
const GENERIC_KINDS: [FeedKind, string][] = [
  ['rss', 'RSS / Atom'],
  ['website', '网页订阅（无 RSS）'],
  ['github_trending', 'GitHub Trending'],
  ['hackernews', 'Hacker News'],
  ['reddit', 'Reddit'],
  ['v2ex', 'V2EX 节点'],
  ['douyin_hot', '抖音热榜'],
  ['xhs_hot_60s', '小红书热榜（第三方 60s 接口，可能失效）'],
  ['twitter', 'X (Twitter)'],
  ['design', '审美专栏（Behance / Dribbble / Awwwards）'],
  ['telegram', 'Telegram'],
]
const SEARCH_KINDS: [FeedKind, string][] = [
  ['x_search', 'X 搜索'],
  ['xhs_search', '小红书搜索'],
  ['social_search', '国内平台搜索（抖音 / B站 / 快手 / 小红书）'],
  ['epwk', '一品威客任务大厅'],
  ['push', '外部推送'],
]
