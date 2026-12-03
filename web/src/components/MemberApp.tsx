import { useState } from 'react'
import { useAuth, AccountButton } from './Auth'
import AccountsPage from './Accounts'
import Personal, { type PersonalSection } from './Personal'
import MemberPipelines from './MemberPipelines'
import DeskPage from './Desk'
import PublishLogPage from './PublishLog'
import { UploadsPage } from './Workbench'

/**
 * 成员看到的界面（多用户，2026-10-09）：和管理员一样按「素材 → 制作 → 审核 → 发布」走，只是入口少：
 * 上传素材（素材）→ 我的稿件（出片进度、看片、通过、退回、重做）→ 我的账号（扫码登录自己的平台号）→ 发布记录。
 * 通过时选的号只会是自己的号（2026-10-10，发布模块按内容主人选号）。
 * 接口层面成员也只调得到这几个（services/auth.py 的 MEMBER_ROUTES），这里不是唯一的闸门。
 */
type Tab = 'uploads' | 'desk' | 'accounts' | 'published' | 'pipelines' | 'personal' | 'settings'

export default function MemberApp() {
  const { me, refresh } = useAuth()
  const [tab, setTab] = useState<Tab>('uploads')
  const [settingsTab, setSettingsTab] = useState<'accounts' | PersonalSection>('profile')
  const left = me.video_quota !== undefined ? Math.max(0, me.video_quota - (me.videos_today ?? 0)) : null
  return (
    <div className="flex h-full flex-col text-[15px]">
      <header className="flex shrink-0 items-center gap-3 border-b border-line bg-surface px-5 py-2.5">
        <h1 className="text-sm font-semibold">CreateHub</h1>
        <nav className="flex min-w-0 flex-1 gap-1 overflow-x-auto text-sm">
          {(
            [
              ['uploads', '① 上传素材'],
              ['pipelines', '② 我的管线'],
              ['desk', '③ 审核与成片'],
              ['published', '④ 发布记录'],
              ['settings', '设置'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className={`shrink-0 rounded-md px-2.5 py-1 ${tab === id ? 'bg-accent/12 font-medium text-accent' : 'text-ink-soft hover:bg-surface-alt hover:text-ink'}`}
            >
              {label}
            </button>
          ))}
        </nav>
        {left !== null && (
          <span className="rounded-full bg-surface-alt px-2.5 py-0.5 text-xs text-ink-soft" title="北京时间 0 点清零">
            今天还能出片 {left} 条（{me.videos_today ?? 0}/{me.video_quota}）
          </span>
        )}
        <span className="ml-auto text-xs text-ink-soft">{me.display_name}</span>
        <AccountButton />
      </header>
      <div className="flex min-h-0 flex-1">
        {tab === 'uploads' ? (
          <UploadsPage
            onQueued={() => void refresh()}
            hint="传一份图文素材（Markdown / 文本 + 截图），做成一条视频。文字当正文，图片按说明配到讲它的那几句。出片要几十分钟，好了到「审核与成片」里看、改标题话题、通过或重做。"
          />
        ) : tab === 'desk' ? (
          <DeskPage />
        ) : (
          <div className="min-w-0 flex-1 overflow-y-auto">{tab === 'settings' ? (
            <section>
              <header className="sticky top-0 z-10 border-b border-line bg-surface px-5 py-3">
                <h2 className="text-sm font-semibold">设置</h2>
                <nav className="mt-3 flex flex-wrap gap-3 text-sm">
                  {([['profile', '个人与用量'], ['video', '视频生成'], ['source', '信息源提取'], ['creative', '内容创作'],
                    ['publish', '发布节奏'], ['accounts', '平台账号']] as const).map(([id, label]) =>
                    <button key={id} className={settingsTab === id ? 'font-medium text-accent' : 'text-ink-soft'}
                      onClick={() => setSettingsTab(id)}>{label}</button>)}
                </nav>
              </header>
              {settingsTab === 'accounts' ? <AccountsPage member /> : <Personal key={settingsTab} section={settingsTab} />}
            </section>
          ) : tab === 'pipelines' ? <MemberPipelines /> : <PublishLogPage />}</div>
        )}
      </div>
    </div>
  )
}
