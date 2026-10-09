import { useAuth, AccountButton } from './Auth'
import { UploadsPage } from './Workbench'

/**
 * 成员看到的界面（多用户，2026-10-09）：只有「传素材 → 出片 → 看 / 下载成片」这一条路。
 * 接口层面成员也只调得到这几个（services/auth.py 的 MEMBER_ROUTES），这里不是唯一的闸门。
 */
export default function MemberApp() {
  const { me, refresh } = useAuth()
  const left = me.video_quota !== undefined ? Math.max(0, me.video_quota - (me.videos_today ?? 0)) : null
  return (
    <div className="flex h-full flex-col text-[15px]">
      <header className="flex shrink-0 items-center gap-3 border-b border-line bg-surface px-5 py-2.5">
        <h1 className="text-sm font-semibold">CreateHub</h1>
        {left !== null && (
          <span className="rounded-full bg-surface-alt px-2.5 py-0.5 text-xs text-ink-soft" title="北京时间 0 点清零">
            今天还能出片 {left} 条（{me.videos_today ?? 0}/{me.video_quota}）
          </span>
        )}
        <span className="ml-auto text-xs text-ink-soft">{me.display_name}</span>
        <AccountButton />
      </header>
      <div className="flex min-h-0 flex-1">
        <UploadsPage
          onQueued={() => void refresh()}
          hint="传一份图文素材（Markdown / 文本 + 截图），做成一条视频。文字当正文，图片按说明配到讲它的那几句。出片要几十分钟，好了这里会显示「已完成」，点「观看成片」就能看和下载。"
        />
      </div>
    </div>
  )
}
