import { useEffect, useState } from 'react'
import { api, type IntegrationCatalog, type IntegrationToken } from '../lib/api'
import { Section } from './Settings'

export default function IntegrationSettings() {
  const [catalog, setCatalog] = useState<IntegrationCatalog | null>(null)
  const [tokens, setTokens] = useState<IntegrationToken[]>([])
  const [name, setName] = useState('')
  const [days, setDays] = useState(90)
  const [scopes, setScopes] = useState<string[]>(['read'])
  const [secret, setSecret] = useState('')
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let open = true
    Promise.all([api.integrationTokens(), api.integrationCatalog()]).then(([list, docs]) => {
      if (!open) return
      setTokens(list.tokens)
      setCatalog(docs)
    }).catch(err => {
      if (open) setError(err instanceof Error ? err.message : String(err))
    })
    return () => { open = false }
  }, [])

  async function create() {
    setBusy(true)
    setError('')
    try {
      const { token, ...record } = await api.createIntegrationToken({ name: name.trim(), days, scopes })
      setTokens(current => [record, ...current])
      setSecret(token)
      setName('')
      setCopied(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  async function revoke(token: IntegrationToken) {
    if (!window.confirm(`撤销「${token.name}」？使用此令牌的工具将失去访问权限。`)) return
    setBusy(true)
    setError('')
    try {
      await api.revokeIntegrationToken(token.id)
      setTokens(current => current.filter(item => item.id !== token.id))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      <Section title="创建 API 令牌">
        <p className="text-sm text-ink-soft">为外部工具选择它需要的权限。令牌原文仅在创建后显示一次。</p>
        <form className="space-y-3" onSubmit={event => { event.preventDefault(); void create() }}>
          <div className="flex flex-wrap gap-3">
            <label className="flex flex-1 flex-col gap-1 text-sm">
              工具名称
              <input required maxLength={80} value={name} onChange={event => setName(event.target.value)}
                className="rounded-md border border-line bg-surface-alt px-3 py-2" placeholder="例如，资料归档助手" />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              有效天数
              <input required type="number" min={1} max={365} value={days} onChange={event => setDays(event.target.valueAsNumber || 0)}
                className="w-28 rounded-md border border-line bg-surface-alt px-3 py-2" />
            </label>
          </div>
          <fieldset className="grid gap-2 sm:grid-cols-2">
            <legend className="mb-2 text-sm font-medium">权限</legend>
            <div className="flex flex-wrap gap-3 text-sm text-accent sm:col-span-2">
              {catalog?.scopes.some(scope => scope.id === 'full') && <button type="button" onClick={() => setScopes(['full'])}>给 Agent / MCP 用（完全访问）</button>}
              {catalog?.scopes.some(scope => scope.id === 'channels') && <button type="button" onClick={() => setScopes(['channels'])}>只授权管理渠道</button>}
              <button type="button" onClick={() => setScopes(['read'])}>只读</button>
            </div>
            {catalog?.scopes.map(scope => (
              <label key={scope.id} className="flex items-start gap-2 rounded-lg border border-line p-3">
                <input type="checkbox" className="mt-1 accent-accent" checked={scopes.includes(scope.id)}
                  onChange={event => setScopes(current => event.target.checked ? [...current, scope.id] : current.filter(id => id !== scope.id))} />
                <span><span className="block text-sm font-medium">{scope.label}</span><span className="text-xs text-ink-soft">{scope.description}</span></span>
              </label>
            ))}
          </fieldset>
          {scopes.includes('full') && <p className="rounded-lg bg-accent/10 px-3 py-2 text-xs text-ink">
            「完全访问」能调用管理员能用的全部接口（包括删除渠道、提交发布），只是不能再发令牌、不能管用户。只交给你信得过的 Agent，到期或不用了就撤销。
          </p>}
          <button type="submit" disabled={!catalog || busy || !name.trim() || !scopes.length}
            className="rounded-lg bg-accent px-4 py-2 font-medium text-white disabled:opacity-50">生成令牌</button>
        </form>
        {secret && <div className="space-y-2 rounded-lg border border-line bg-surface-alt p-3">
          <label htmlFor="infohub-api-token" className="text-sm font-medium">新令牌</label>
          <div className="flex flex-wrap gap-2">
            <input id="infohub-api-token" readOnly value={secret} onFocus={event => event.target.select()}
              className="min-w-0 flex-1 rounded border border-line bg-surface px-2 py-1 font-mono text-sm" />
            <button type="button" className="rounded border border-line px-3 py-1 text-sm"
              onClick={() => void navigator.clipboard.writeText(secret).then(() => setCopied(true)).catch(() => document.getElementById('infohub-api-token')?.focus())}>
              {copied ? '已复制' : '复制'}
            </button>
            <button type="button" className="rounded border border-line px-3 py-1 text-sm" onClick={() => setSecret('')}>隐藏</button>
          </div>
        </div>}
      </Section>

      <Section title="已发放的令牌">
        {tokens.length === 0 && <p className="text-sm text-ink-soft">暂无令牌。</p>}
        {tokens.map(token => (
          <div key={token.id} className="flex items-center justify-between gap-3 border-b border-line py-2 last:border-b-0">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium">{token.name}</p>
              <p className="text-xs text-ink-soft">
                {token.scopes.map(id => catalog?.scopes.find(item => item.id === id)?.label || id).join('、')}
                {' · '}{new Date(token.expires_at).getTime() <= Date.now() ? '已过期' : `${new Date(token.expires_at).toLocaleDateString('zh-CN')} 到期`}
              </p>
            </div>
            <button type="button" disabled={busy} onClick={() => void revoke(token)} className="shrink-0 rounded px-2 py-1 text-sm text-red-600 hover:bg-red-500/10 disabled:opacity-50">撤销</button>
          </div>
        ))}
      </Section>

    </div>
  )
}
