import { useEffect, useRef, useState, type FormEvent, type MouseEvent } from 'react'
import Modal from './Modal'
import { request } from '../lib/publishhubApi'

type Status = 'starting' | 'waiting' | 'scanned' | 'checking' | 'succeeded' | 'failed' | 'expired' | 'cancelled'
type LoginInput =
  | { type: 'click'; x: number; y: number }
  | { type: 'text'; text: string }
  | { type: 'key'; key: 'Tab' | 'Enter' | 'Backspace' }

export interface WorkBuddyLoginState {
  id: string
  status: Status
  expiresAt: number
  message?: string
  party?: { id: string; name: string }
  image?: string
  view?: 'wechat' | 'account'
}

const PATH = '/workbuddy/auth/browser-login'
const ACTIVE = new Set<Status>(['starting', 'waiting', 'scanned', 'checking'])
const errorText = (error: unknown) => error instanceof Error ? error.message : String(error)
const post = <T,>(path: string, body: unknown = {}) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) })

export const startWorkBuddyLogin = () => post<WorkBuddyLoginState>(PATH)

function cancelLogin(id: string) {
  void request(`${PATH}/${id}/cancel`, { method: 'POST', body: '{}', keepalive: true }).catch(() => undefined)
}

function headline(state: WorkBuddyLoginState) {
  switch (state.status) {
    case 'starting': return '正在打开 WorkBuddy 开放平台…'
    case 'waiting': return state.view === 'wechat' ? '等待扫码。请用微信扫一扫。' : '请按画面提示完成账号登录。'
    case 'scanned': return '已扫码，请在微信中确认登录。'
    case 'checking': return '正在校验 WorkBuddy 登录态…'
    case 'succeeded': return `登录成功 · ${state.party?.name ?? 'WorkBuddy 开放平台'}`
    default: return state.message ?? '登录已结束，请刷新后重试。'
  }
}

export default function WorkBuddyLogin({ initial, onClose, onSuccess }: {
  initial: WorkBuddyLoginState
  onClose: () => void
  onSuccess: (name: string) => void
}) {
  const [state, setState] = useState(initial)
  const [pollError, setPollError] = useState('')
  const [operationError, setOperationError] = useState('')
  const [sending, setSending] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const latest = useRef(state)
  latest.current = state
  const mounted = useRef(false)
  const active = ACTIVE.has(state.status)
  const interactive = !!state.image && state.status === 'waiting' && !pollError

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      // StrictMode 重新挂载时会立即恢复 mounted。离开页面时取消仍在运行的会话。
      queueMicrotask(() => {
        if (!mounted.current && ACTIVE.has(latest.current.status)) cancelLogin(latest.current.id)
      })
    }
  }, [])

  useEffect(() => {
    if (!active) return
    const abort = new AbortController()
    const { id, expiresAt } = state
    let timer: number | undefined
    const poll = async () => {
      try {
        const next = await request<WorkBuddyLoginState>(`${PATH}/${id}`, { signal: abort.signal, cache: 'no-store' })
        if (abort.signal.aborted) return
        setPollError('')
        setState(next)
        if (!ACTIVE.has(next.status)) {
          setOperationError('')
          if (next.status === 'succeeded' && next.party) onSuccess(next.party.name)
          return
        }
      } catch (error) {
        if (abort.signal.aborted) return
        if (Date.now() > expiresAt + 5_000) {
          cancelLogin(id)
          setPollError('')
          setOperationError('')
          setState({ id, expiresAt, status: 'failed', message: '无法读取登录结果，请刷新后重试。' })
          return
        }
        setPollError(errorText(error))
      }
      timer = window.setTimeout(() => void poll(), 1_200)
    }
    void poll()
    return () => {
      abort.abort()
      window.clearTimeout(timer)
    }
  }, [active, state.id, state.expiresAt, onSuccess])

  const refresh = async () => {
    setRefreshing(true)
    setOperationError('')
    try {
      const next = await startWorkBuddyLogin()
      if (mounted.current) setState(next)
      else cancelLogin(next.id)
    } catch (error) {
      if (mounted.current) setOperationError(errorText(error))
    } finally {
      if (mounted.current) setRefreshing(false)
    }
  }

  const send = async (input: LoginInput) => {
    if (!interactive || sending) return
    setSending(true)
    setOperationError('')
    try {
      await post(`${PATH}/${state.id}/input`, input)
    } catch (error) {
      if (mounted.current) setOperationError(errorText(error))
    } finally {
      if (mounted.current) setSending(false)
    }
  }

  const clickFrame = (event: MouseEvent<HTMLImageElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect()
    void send({
      type: 'click',
      x: (event.clientX - bounds.left) / bounds.width,
      y: (event.clientY - bounds.top) / bounds.height,
    })
  }

  const submitText = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget
    const text = String(new FormData(form).get('text') ?? '')
    form.reset()
    if (text) void send({ type: 'text', text })
  }

  return <Modal labelId="workbuddy-login-title" onClose={onClose} canClose={!refreshing}>
    <div className="space-y-3 p-4 sm:p-6">
      <div className="portal-card-heading">
        <h2 id="workbuddy-login-title">WorkBuddy 扫码登录</h2>
        <button className="ph-button" onClick={onClose} disabled={refreshing}>关闭</button>
      </div>
      <p className="ph-muted" role="status">{headline(state)}</p>
      {state.image && <img
        src={`data:image/png;base64,${state.image}`}
        alt="WorkBuddy 开放平台登录画面，可点击其中的登录选项"
        className={`mx-auto block h-auto w-full max-w-[400px] rounded-md border border-line bg-white ${interactive ? 'cursor-pointer' : ''}`}
        draggable={false}
        onClick={interactive ? clickFrame : undefined}
      />}
      {interactive && state.view === 'wechat' &&
        <p className="ph-muted">使用账号登录时，请点击画面中的其他登录方式。</p>}
      {interactive && state.view === 'account' && <form onSubmit={submitText} className="space-y-2">
        <label className="feed-dialog-field">
          先点击画面中的输入框，再输入
          <input name="text" type="password" autoComplete="off" maxLength={256} required />
        </label>
        <div className="ph-form-actions">
          <button className="ph-button primary" type="submit" disabled={sending}>输入到登录页</button>
          {([['Tab', '切换输入框'], ['Backspace', '退格'], ['Enter', '回车']] as const).map(([key, label]) =>
            <button key={key} className="ph-button" type="button" disabled={sending} onClick={() => void send({ type: 'key', key })}>{label}</button>
          )}
        </div>
      </form>}
      {(pollError || operationError) && <p className="ph-notice is-error" role="alert">{pollError || operationError}</p>}
      {!active && state.status !== 'succeeded' && <div className="ph-form-actions">
        <button className="ph-button primary" disabled={refreshing} onClick={() => void refresh()}>{refreshing ? '正在刷新…' : '刷新登录二维码'}</button>
      </div>}
    </div>
  </Modal>
}
