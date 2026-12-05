import { useEffect, useMemo, useState } from 'react'
import { api, type HubTool, type IntegrationCatalog } from '../lib/api'
import Icon from './Icon'
import { Section } from './Settings'

/**
 * 设置 → 接口与 MCP（2026-12-03）。InfoHub 的全部接口都对外开放：
 * 外部 Agent 用 MCP（/api/mcp）或直接调 HTTP 接口，凭据都是「API 令牌」那一页发的令牌。
 */

function CopyBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="dev-copy">
      <div className="dev-copy-head">
        <span>{label}</span>
        <button type="button" onClick={() => void navigator.clipboard.writeText(text).then(() => {
          setCopied(true)
          window.setTimeout(() => setCopied(false), 1500)
        })}>
          <Icon name={copied ? 'check' : 'copy'} size={13} />{copied ? '已复制' : '复制'}
        </button>
      </div>
      <pre>{text}</pre>
    </div>
  )
}

export function McpSettings({ onGoTokens }: { onGoTokens: () => void }) {
  const [tools, setTools] = useState<HubTool[]>([])
  const [error, setError] = useState('')
  const endpoint = `${window.location.origin}/api/mcp`
  useEffect(() => {
    api.mcpTools().then((r) => setTools(r.tools)).catch((err) => setError(err instanceof Error ? err.message : String(err)))
  }, [])

  const claudeCode = `claude mcp add --transport http infohub ${endpoint} \\\n  --header "Authorization: Bearer ih_api_你的令牌"`
  const jsonHttp = JSON.stringify({ mcpServers: { infohub: { type: 'http', url: endpoint, headers: { Authorization: 'Bearer ih_api_你的令牌' } } } }, null, 2)
  const jsonStdio = JSON.stringify({
    mcpServers: { infohub: { command: 'npx', args: ['-y', 'mcp-remote', endpoint, '--header', 'Authorization:${AUTH}'], env: { AUTH: 'Bearer ih_api_你的令牌' } } },
  }, null, 2)
  const curl = `curl -s ${endpoint} \\\n  -H "Authorization: Bearer ih_api_你的令牌" \\\n  -H "Content-Type: application/json" \\\n  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'`

  return (
    <div className="space-y-5">
      <Section title="InfoHub 是一个 MCP 服务">
        <p className="text-sm text-ink-soft">
          任何支持 MCP 的 Agent（Claude Code、Cursor、Claude Desktop、Codex、自己写的程序）都能直接操作 InfoHub：找订阅源、订阅、分组、读文章、生成日报……
          工具清单和网页右侧的 AI 助手是同一份，按令牌的权限过滤。
        </p>
        <div className="dev-endpoint">
          <span className="dev-endpoint-label">MCP 地址</span>
          <code>{endpoint}</code>
          <span className="dev-endpoint-label">传输</span>
          <span>Streamable HTTP（JSON 响应）</span>
          <span className="dev-endpoint-label">认证</span>
          <span><code>Authorization: Bearer ih_api_…</code> · <button className="text-accent hover:underline" onClick={onGoTokens}>去发一个令牌 →</button></span>
        </div>
        <p className="text-xs text-ink-soft">建议给 Agent 发一个勾了「完全访问」的令牌，所有工具都能用；只想让它读，就只勾「读取内容」。</p>
      </Section>

      <Section title="接入配置">
        <CopyBlock label="Claude Code" text={claudeCode} />
        <CopyBlock label="Cursor / Windsurf / 支持 HTTP 的客户端（mcp.json）" text={jsonHttp} />
        <CopyBlock label="只支持 stdio 的客户端（Claude Desktop 等，经 mcp-remote 转接）" text={jsonStdio} />
        <CopyBlock label="命令行试一下" text={curl} />
      </Section>

      <Section title={`工具（${tools.length}）`}>
        {error && <p className="text-sm text-accent">{error}</p>}
        <ul className="dev-tools">
          {tools.map((t) => (
            <li key={t.name}>
              <div className="flex flex-wrap items-center gap-2">
                <code className="font-semibold">{t.name}</code>
                <span className="text-sm">{t.title}</span>
                {t.readOnly ? <span className="dev-badge">只读</span> : t.destructive ? <span className="dev-badge is-danger">可能不可撤销</span> : <span className="dev-badge is-write">会修改</span>}
              </div>
              <p className="mt-1 text-xs leading-relaxed text-ink-soft">{t.description}</p>
              {Object.keys(t.inputSchema.properties).length > 0 && (
                <p className="mt-1 flex flex-wrap gap-1.5 text-[11px]">
                  {Object.entries(t.inputSchema.properties).map(([k, v]) => (
                    <span key={k} className="dev-param" title={v.description}>{k}{t.inputSchema.required.includes(k) ? '*' : ''}<i>{v.type ?? 'any'}</i></span>
                  ))}
                </p>
              )}
            </li>
          ))}
        </ul>
      </Section>
    </div>
  )
}

const METHOD_CLASS: Record<string, string> = { GET: 'is-get', POST: 'is-post', PUT: 'is-put', PATCH: 'is-patch', DELETE: 'is-delete' }

export function ApiDocs() {
  const [catalog, setCatalog] = useState<IntegrationCatalog | null>(null)
  const [q, setQ] = useState('')
  const [error, setError] = useState('')
  useEffect(() => {
    api.integrationCatalog().then(setCatalog).catch((err) => setError(err instanceof Error ? err.message : String(err)))
  }, [])

  const groups = useMemo(() => {
    const needle = q.trim().toLowerCase()
    const map = new Map<string, IntegrationCatalog['endpoints']>()
    for (const e of catalog?.endpoints ?? []) {
      if (needle && !`${e.method} ${e.path} ${e.summary ?? ''} ${e.tag ?? ''}`.toLowerCase().includes(needle)) continue
      const tag = e.tag || 'other'
      map.set(tag, [...(map.get(tag) ?? []), e])
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  }, [catalog, q])
  const count = groups.reduce((n, [, rows]) => n + rows.length, 0)

  return (
    <div className="space-y-5">
      <Section title="HTTP 接口">
        <p className="text-sm text-ink-soft">
          网页上的每个功能背后都是这里的一个接口。外部程序带上 <code>Authorization: Bearer ih_api_…</code> 就能调用，
          能调哪些由令牌勾的权限决定（「完全访问」= 下面全部）。
        </p>
        <div className="flex flex-wrap gap-4 text-sm text-accent">
          <a href="/api/integrations/api/openapi.json" target="_blank" rel="noreferrer" className="hover:underline">OpenAPI 说明（JSON）</a>
          <a href="/api/integrations/api/catalog" target="_blank" rel="noreferrer" className="hover:underline">接口目录（JSON）</a>
        </div>
        <label className="channel-search mt-1"><Icon name="search" size={15} />
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索接口：feeds、report、publish、订阅…" aria-label="搜索接口" />
        </label>
        {error && <p className="text-sm text-accent">{error}</p>}
        <p className="text-xs text-ink-soft">{catalog ? `${count} 个接口` : '加载中…'}</p>
      </Section>
      {groups.map(([tag, rows]) => (
        <Section key={tag} title={`${tag}（${rows.length}）`}>
          <ul className="dev-endpoints">
            {rows.map((e) => (
              <li key={e.method + e.path}>
                <span className={`dev-method ${METHOD_CLASS[e.method] ?? ''}`}>{e.method}</span>
                <code>{e.path}</code>
                {e.summary && <span className="dev-summary">{e.summary}</span>}
              </li>
            ))}
          </ul>
        </Section>
      ))}
    </div>
  )
}
