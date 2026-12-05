import { useEffect, useRef, useState } from 'react'
import { waitOps } from '../../lib/api'
import { accountsApi, type Account, type LoginInput, type LoginState } from '../../lib/accountsApi'

/**
 * 远程登录弹窗（2026-12-05 从 Accounts.tsx 搬出来，账号连接页和自媒体账号页共用）。
 *
 * 服务器上开一个浏览器到平台登录页（browser 容器，modules/browser/login.py）。默认只给一张大二维码（扫码优先）；
 * 扫完要验证、或者平台不扫码（X），切到「完整画面」：服务器浏览器的实时截图（约每秒一帧），点画面、在下面输入，
 * 都会照着做到那个浏览器上。同时登录的人多时先排队（显示第几位）。
 */

const ctrl =
  'w-full min-w-0 rounded-md border border-line bg-surface px-2 py-1 text-xs outline-none focus:border-accent disabled:opacity-50'
const btn = 'shrink-0 rounded-md border border-line px-2 py-1 text-xs hover:bg-surface-alt disabled:opacity-40'
const primary = 'shrink-0 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40'
const errText = (err: unknown) => (err instanceof Error ? err.message : String(err))

const ACTIVE = new Set(['queued', 'starting', 'waiting', 'checking'])
const POLL_MS = 1200

export default function RemoteLoginModal({
  account,
  onClose,
  onDone,
}: {
  account: Account
  onClose: () => void
  onDone: () => Promise<void> | void
}) {
  const [st, setSt] = useState<LoginState | null>(null)
  /** 这次登录的状态到了没有（之前那次留下的 done/failed 不算）。 */
  const [fresh, setFresh] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [cancelling, setCancelling] = useState(false)
  /** 用户点了「打开完整画面」。 */
  const [full, setFull] = useState(false)
  const activeRef = useRef(false)
  const onDoneRef = useRef(onDone)
  onDoneRef.current = onDone

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    let closeTimer: number | undefined
    let seenFresh = false
    setSt(null)
    setFresh(false)
    setErr(null)
    setCancelling(false)
    setFull(false)
    activeRef.current = true

    const run = async () => {
      // 先记下上一次登录留下的状态，免得把旧的「已完成」当成这次的。
      let before: string | null = null
      try {
        const s0 = await accountsApi.loginState(account.id)
        before = s0.started_at ?? s0.updated_at ?? null
      } catch {
        /* 拿不到就算了 */
      }
      if (!alive) return

      try {
        const req = await accountsApi.startLogin(account.id)
        // 助手没领活 / 没起来浏览器时，这条请求会报失败；这时候状态文件不会动。
        waitOps(req, 90_000)
          .then((r) => {
            if (alive && r.status === 'failed' && !seenFresh) {
              activeRef.current = false
              setErr(r.result || '服务器上的助手没能打开登录页')
            }
          })
          .catch((e) => {
            if (alive && !seenFresh) {
              activeRef.current = false
              setErr(errText(e))
            }
          })
      } catch (e) {
        if (alive) {
          activeRef.current = false
          setErr(`没能开始：${errText(e)}`)
        }
        return
      }

      const poll = async () => {
        if (!alive) return
        try {
          const s = await accountsApi.loginState(account.id)
          if (!alive) return
          const stamp = s.started_at ?? s.updated_at ?? null
          if (!seenFresh && (ACTIVE.has(s.state) || (stamp !== null && stamp !== before))) {
            seenFresh = true
            setFresh(true)
            setErr(null)
          }
          setSt(s)
          if (seenFresh && !ACTIVE.has(s.state) && s.state !== 'idle') {
            activeRef.current = false
            if (s.state === 'done') closeTimer = window.setTimeout(() => void onDoneRef.current(), 2000)
            return // 到头了，不再轮询
          }
        } catch {
          /* 下一轮再看 */
        }
        timer = window.setTimeout(() => void poll(), POLL_MS)
      }
      void poll()
    }
    void run()

    return () => {
      alive = false
      window.clearTimeout(timer)
      window.clearTimeout(closeTimer)
    }
  }, [account.id, attempt])

  // 对画面的操作：发出去不等结果（助手一秒内就照做，下一帧就能看到）。
  const [typed, setTyped] = useState('')
  const [hideTyped, setHideTyped] = useState(false)
  const [pulse, setPulse] = useState<{ x: number; y: number; n: number } | null>(null)
  const send = (input: LoginInput) => {
    void accountsApi.loginInput(account.id, input).catch((e) => setErr(`操作没发出去：${errText(e)}`))
  }
  const clickFrame = (e: React.MouseEvent<HTMLImageElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const x = (e.clientX - r.left) / r.width
    const y = (e.clientY - r.top) / r.height
    setPulse({ x, y, n: Date.now() })
    send({ type: 'click', x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)) })
  }
  const sendText = () => {
    if (!typed) return
    send({ type: 'type', text: typed })
    setTyped('')
  }

  const cancel = async () => {
    setCancelling(true)
    try {
      // 状态会变成「已取消」，轮询那边接着看；助手那边取消失败才在这里报。
      const r = await waitOps(await accountsApi.cancelLogin(account.id), 60_000)
      if (r.status === 'failed') {
        setErr(`没取消成：${r.result || '服务器上的助手报错了'}`)
        setCancelling(false)
      }
    } catch (e) {
      setErr(`取消没发出去：${errText(e)}`)
      setCancelling(false)
    }
  }

  const close = () => {
    // 还在等扫码就顺手取消，别让服务器上的浏览器一直开着。
    if (activeRef.current) void accountsApi.cancelLogin(account.id).catch(() => undefined)
    onClose()
  }

  const state = fresh ? st?.state ?? 'starting' : 'starting'
  const ended = !!err || (fresh && (state === 'failed' || state === 'cancelled'))
  const plat = account.platform_label
  // X 不扫码：在画面里点输入框，下面输账号、密码。
  const isX = account.platform === 'x'
  const qrReady = fresh && state === 'waiting' && !!st?.qr
  const qrMode = qrReady && !full

  let headline: string
  let tone = 'text-ink'
  if (err) {
    headline = err
    tone = 'text-accent'
  } else if (state === 'done') {
    headline = `登录好了${st?.message ? `：${st.message}` : ''}。马上关掉这个窗口…`
    tone = 'text-ok'
  } else if (state === 'failed') {
    headline = `没登录上${st?.message ? `：${st.message}` : ''}`
    tone = 'text-accent'
  } else if (state === 'cancelled') {
    headline = `已取消${st?.message ? `：${st.message}` : ''}`
    tone = 'text-ink-soft'
  } else if (state === 'queued') {
    headline = `排队中${st?.position ? `，前面还有 ${Math.max(0, st.position - 1)} 个` : ''}：同时登录的人有点多，轮到你会自动打开登录页`
  } else if (state === 'checking') {
    headline = '页面显示已经登录，正在检查…'
  } else if (qrMode) {
    headline = `打开${plat} App 扫一扫`
  } else if (state === 'waiting') {
    headline = isX
      ? '点画面里的输入框，在下面输入 X 的账号、密码，按「回车」；要验证码就照样输'
      : `用${plat} App 扫画面里的二维码；扫完要验证就在画面上操作`
  } else {
    headline = '正在打开登录页…'
  }

  const showImage = fresh && !!st?.image
  const imgUrl = showImage ? accountsApi.loginImageUrl(account.id, st?.image_mtime) : ''

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && close()}
    >
      <div
        role="dialog"
        aria-label={`${isX ? '登录' : '扫码登录'} ${plat}`}
        className={`flex max-h-[96vh] w-full flex-col gap-3 overflow-y-auto rounded-xl border border-line bg-surface p-4 text-xs shadow-xl ${
          qrMode || state === 'queued' || (!showImage && !ended) ? 'max-w-md' : 'max-w-4xl'
        }`}
      >
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-semibold">
              {isX ? '登录' : '扫码登录'} · {plat} · {account.name}
            </h3>
            <p className={`mt-1 whitespace-pre-wrap leading-relaxed ${tone}`}>{headline}</p>
            {!err && state === 'waiting' && !qrMode && st?.page?.url && (
              <p className="mt-0.5 truncate font-mono text-[11px] text-ink-soft" title={st.page.url}>
                {st.page.title} · {st.page.url}
              </p>
            )}
          </div>
          <button onClick={close} className="text-base leading-none text-ink-soft hover:text-ink" aria-label="关闭">
            ×
          </button>
        </div>

        {qrMode ? (
          <div className="flex flex-col items-center gap-3 py-1">
            <img
              src={accountsApi.loginQrUrl(account.id, st?.qr_mtime)}
              alt={`${plat}登录二维码`}
              className="aspect-square w-full max-w-[280px] rounded-lg border border-line bg-white object-contain p-2"
            />
            <p className="text-center leading-relaxed text-ink-soft">
              扫完在手机上点「确认登录」。二维码过期会自动刷新。
            </p>
            <button onClick={() => setFull(true)} className="text-accent underline-offset-2 hover:underline">
              需要验证？打开完整画面
            </button>
          </div>
        ) : (
          <div className="relative w-full">
            {showImage ? (
              <>
                <img
                  src={imgUrl}
                  alt={`服务器上${plat}登录页的实时画面`}
                  onClick={state === 'waiting' ? clickFrame : undefined}
                  className={`aspect-[16/10] w-full rounded-md border border-line bg-white object-contain ${
                    state === 'waiting' ? 'cursor-pointer' : ''
                  }`}
                />
                {pulse && Date.now() - pulse.n < 1500 && (
                  <span
                    key={pulse.n}
                    className="pointer-events-none absolute h-6 w-6 -translate-x-1/2 -translate-y-1/2 animate-ping rounded-full bg-accent/60"
                    style={{ left: `${pulse.x * 100}%`, top: `${pulse.y * 100}%` }}
                  />
                )}
              </>
            ) : (
              <div className="flex aspect-[16/10] max-h-64 w-full items-center justify-center rounded-md border border-dashed border-line bg-surface-alt px-4 text-center text-ink-soft">
                {ended ? '没有画面' : state === 'queued' ? '排队中…' : '等服务器上的浏览器打开登录页，一般要十几秒…'}
              </div>
            )}
          </div>
        )}

        {!qrMode && qrReady && (
          <button onClick={() => setFull(false)} className="self-start text-accent underline-offset-2 hover:underline">
            ← 回到二维码
          </button>
        )}

        {state === 'waiting' && showImage && !qrMode && (
          <div className="space-y-2 rounded-md border border-line bg-surface-alt/40 p-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <input
                type={hideTyped ? 'password' : 'text'}
                autoComplete="off"
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && sendText()}
                maxLength={64}
                placeholder="要输入的内容：验证码、手机号……（先点一下画面里的输入框）"
                className={`${ctrl} min-w-[12rem] flex-1`}
              />
              <button onClick={sendText} disabled={!typed} className={primary}>
                输入
              </button>
              <button onClick={() => send({ type: 'key', key: 'Enter' })} className={btn}>
                回车
              </button>
              <button onClick={() => send({ type: 'key', key: 'Backspace' })} className={btn}>
                退格
              </button>
              <label className="flex items-center gap-1 text-ink-soft">
                <input type="checkbox" checked={hideTyped} onChange={(e) => setHideTyped(e.target.checked)} />
                输密码时隐藏
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-ink-soft">画面：</span>
              <button onClick={() => send({ type: 'scroll', dy: -400 })} className={btn}>↑ 上</button>
              <button onClick={() => send({ type: 'scroll', dy: 400 })} className={btn}>↓ 下</button>
              <button onClick={() => send({ type: 'scroll', dx: -500 })} className={btn}>← 左</button>
              <button onClick={() => send({ type: 'scroll', dx: 500 })} className={btn}>→ 右</button>
              <button onClick={() => send({ type: 'reload' })} className={btn}>刷新页面</button>
            </div>
          </div>
        )}

        {!qrMode && state !== 'queued' && (isX ? <p className="leading-relaxed text-[11px] text-ink-soft">
          画面是服务器上那个浏览器的实时截图（约每秒一张），在画面上点哪儿就点到哪儿。先点画面里的「手机号码、邮件地址或用户名」输入框，
          在上面输入后按「回车」，再输入密码。登录成功后，采集用的令牌会自动保存；密码不保存。也可以关掉窗口，用「导入 Cookie」贴 auth_token。
          没人操作的话 5 分钟后自动结束。
        </p> : <p className="leading-relaxed text-[11px] text-ink-soft">
          画面是服务器上那个浏览器的实时截图（约每秒一张），在画面上点哪儿就点到哪儿。
          扫完如果要短信验证码、要点「确认」，先点画面里的输入框或按钮，再在上面输入。也可以直接用画面里的手机号 + 验证码登录。
          没人操作的话 5 分钟后自动结束；登录结束后服务器上的截图会删掉。
        </p>)}

        <div className="flex gap-2">
          {ended && (
            <button onClick={() => setAttempt((n) => n + 1)} className={primary}>
              重试
            </button>
          )}
          {!ended && state !== 'done' && (
            <button disabled={cancelling} onClick={() => void cancel()} className={btn}>
              {cancelling ? '取消中…' : '取消登录'}
            </button>
          )}
          <button onClick={close} className={`${btn} ml-auto`}>
            关闭
          </button>
        </div>
      </div>
    </div>
  )
}
