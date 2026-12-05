import { useState } from 'react'

/** 导入 Cookie 的对话框：贴进来，交给 onSubmit（建号、上传、排检查都在页面里做）。 */

const SITE: Record<string, string> = {
  x: 'x.com', douyin: 'douyin.com', xiaohongshu: 'xiaohongshu.com', kuaishou: 'kuaishou.com', bilibili: 'bilibili.com',
  zhihu: 'zhihu.com', csdn: 'csdn.net', weibo: 'weibo.com', channels: 'channels.weixin.qq.com',
}

export default function CookieImportDialog({
  platform,
  label,
  onClose,
  onSubmit,
}: {
  platform: string
  label: string
  onClose: () => void
  /** 出错时抛 Error，消息显示在框里。 */
  onSubmit: (text: string, ct0?: string) => Promise<void>
}) {
  const [text, setText] = useState('')
  const [ct0, setCt0] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const isX = platform === 'x'
  const site = SITE[platform] ?? '平台网站'

  const submit = async () => {
    if (!text.trim()) return
    setBusy(true)
    setErr(null)
    try {
      await onSubmit(text.trim(), isX ? ct0.trim() : undefined)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div role="dialog" aria-label={`导入 ${label} Cookie`} className="flex max-h-[94vh] w-full max-w-lg flex-col gap-3 overflow-y-auto rounded-xl border border-line bg-surface p-4 text-xs shadow-xl">
        <div className="flex items-start gap-2">
          <h3 className="flex-1 text-sm font-semibold">导入 Cookie · {label}</h3>
          <button onClick={onClose} disabled={busy} className="text-base leading-none text-ink-soft hover:text-ink" aria-label="关闭">×</button>
        </div>
        <ol className="list-decimal space-y-1 pl-4 leading-relaxed text-ink-soft">
          <li>在自己电脑的浏览器里登录 <span className="font-mono text-ink">{site}</span>。</li>
          <li>装 Cookie-Editor（或 EditThisCookie）扩展，在这个网站上点它 →「Export」→ JSON；也可以导出 cookies.txt。</li>
          <li>把导出的内容整段粘贴到下面。只会保留 {site} 的 Cookie，别的网站的会丢掉。</li>
          {isX && <li>X 也可以只贴 <span className="font-mono text-ink">auth_token</span>：F12 → 应用 / Application → Cookie → x.com，复制它的值。</li>}
        </ol>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={8}
          spellCheck={false}
          autoComplete="off"
          placeholder={isX ? '[{"name":"auth_token","value":"…","domain":".x.com"}, …]  或者只贴 40 位的 auth_token' : '[{"name":"…","value":"…","domain":".' + site + '"}, …]'}
          className="w-full resize-y rounded-md border border-line bg-surface px-2 py-1.5 font-mono text-[11px] leading-relaxed outline-none focus:border-accent"
        />
        {isX && (
          <input
            value={ct0}
            onChange={(e) => setCt0(e.target.value)}
            autoComplete="off"
            placeholder="ct0（可选，一般不用填）"
            className="w-full rounded-md border border-line bg-surface px-2 py-1 font-mono text-[11px] outline-none focus:border-accent"
          />
        )}
        <p className="leading-relaxed text-[11px] text-ink-soft">Cookie 等同于登录凭据：服务器加密保存，不会再显示出来。导入后会自动检查一次能不能用。</p>
        {err && <p role="alert" className="whitespace-pre-wrap text-accent">{err}</p>}
        <div className="flex gap-2">
          <button className="channel-primary" disabled={busy || !text.trim()} onClick={() => void submit()}>
            {busy ? '导入中…' : '导入并检查'}
          </button>
          <button className="channel-secondary ml-auto" disabled={busy} onClick={onClose}>取消</button>
        </div>
      </div>
    </div>
  )
}
