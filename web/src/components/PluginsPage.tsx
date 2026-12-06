import { useCallback, useEffect, useState } from 'react'
import { pluginReq, refreshPlugins, type PluginInfo, type PluginItem } from '../lib/plugins'

/**
 * 设置 → 系统 → 插件（2026-12-06，管理员）：每个信息工具一张卡片，两个开关——
 * 启用（关掉后接口 404、后台任务停、侧栏消失）和对外开放（API 令牌 / MCP 能不能碰）。
 * 下面可以新建「数据插件」：一个 HTML 页面 + 外部工具推进来的数据条目，不用写后端代码。
 */
const input = 'w-full rounded-md border border-line bg-surface px-2 py-1.5 text-xs'
const btn = 'rounded-md border border-line px-2.5 py-1 text-xs hover:bg-surface-alt disabled:opacity-40'
const btnPrimary = 'rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40'

const LEVEL: Record<string, string> = { user: '所有用户', creator: '创作者', admin: '仅管理员' }

const SAMPLE_HTML = `<style>
  body { font: 14px system-ui, sans-serif; margin: 16px; color: #222 }
  .card { border: 1px solid #ddd; border-radius: 8px; padding: 10px; margin: 8px 0 }
  button { padding: 4px 10px }
</style>
<button onclick="InfoHub.trigger('refresh')">让外部工具刷新一次</button>
<div id="list"></div>
<script>
  InfoHub.onData(function (d) {
    var list = document.getElementById('list')
    list.innerHTML = ''
    d.items.forEach(function (item) {
      var card = document.createElement('div')
      card.className = 'card'
      card.textContent = (item.title || item.key) + '：' + JSON.stringify(item.data)
      list.appendChild(card)
    })
  })
</script>`

function Toggle({ on, onChange, disabled }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <button
      type="button" role="switch" aria-checked={on} disabled={disabled}
      onClick={() => onChange(!on)}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-40 ${on ? 'bg-accent' : 'bg-line'}`}
    >
      <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${on ? 'left-[18px]' : 'left-0.5'}`} />
    </button>
  )
}

export default function PluginsPage({ onGo }: { onGo: (module: string, tab?: string) => void }) {
  const [rows, setRows] = useState<PluginInfo[] | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [editing, setEditing] = useState<PluginInfo | 'new' | null>(null)

  const load = useCallback(async () => {
    try {
      setRows((await pluginReq<{ plugins: PluginInfo[] }>('/plugins?all=1')).plugins)
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
    }
  }, [])
  useEffect(() => void load(), [load])

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try {
      await fn()
      setMsg({ ok: true, text: ok })
      await load()
      void refreshPlugins()
      return true
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : String(err) })
      return false
    }
  }
  const put = (p: PluginInfo, body: Record<string, unknown>, ok: string) =>
    act(() => pluginReq(`/plugins/${p.id}`, { method: 'PUT', body: JSON.stringify(body) }), ok)

  const builtin = (rows ?? []).filter((p) => !p.custom)
  const custom = (rows ?? []).filter((p) => p.custom)

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 px-5 py-4 pb-10 text-xs">
      <p className="leading-relaxed text-ink-soft">
        信息工具都做成了插件。<b>启用</b>：关掉后它的接口、后台任务、侧栏入口一起停掉，不用重启。
        <b>对外开放</b>：打开后外部 Agent 才能用 API 令牌 / MCP（<code>list_plugins</code>、<code>plugin_read</code>、<code>plugin_action</code>）读它的数据、触发它；
        网页上登录的人只看「启用」。
      </p>
      {msg && <p className={msg.ok ? 'text-ok' : 'text-accent'}>{msg.text}</p>}

      <div className="space-y-2">
        {builtin.map((p) => (
          <PluginCard key={p.id} p={p} onPut={put} onGo={onGo} />
        ))}
      </div>

      <section className="space-y-2 pt-2">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold">数据插件</h3>
          <span className="text-ink-soft">一个 HTML 页面 + 外部工具推进来的数据，不用写后端代码。</span>
          <button className={`${btn} ml-auto`} onClick={() => setEditing('new')}>新建数据插件</button>
        </div>
        {editing === 'new' && (
          <CustomForm
            onCancel={() => setEditing(null)}
            onSave={(body) => act(() => pluginReq('/plugins', { method: 'POST', body: JSON.stringify(body) }), '已新建，侧栏里会出现它的入口')
              .then((ok) => ok && setEditing(null))}
          />
        )}
        {custom.map((p) =>
          editing !== 'new' && editing?.id === p.id ? (
            <CustomForm
              key={p.id}
              initial={p}
              onCancel={() => setEditing(null)}
              onSave={(body) => act(() => pluginReq(`/plugins/${p.id}/custom`, { method: 'PATCH', body: JSON.stringify(body) }), '已保存')
                .then((ok) => ok && setEditing(null))}
            />
          ) : (
            <PluginCard key={p.id} p={p} onPut={put} onGo={onGo}
              onEdit={async () => setEditing(await pluginReq<PluginInfo>(`/plugins/${p.id}`).catch(() => p))}
              onDelete={() => {
                if (window.confirm(`删除数据插件「${p.name}」和它的全部数据？`))
                  void act(() => pluginReq(`/plugins/${p.id}`, { method: 'DELETE' }), '已删除')
              }}
            />
          ),
        )}
        {!custom.length && editing !== 'new' && <p className="text-ink-soft">还没有数据插件。</p>}
      </section>
    </div>
  )
}

function PluginCard({ p, onPut, onGo, onEdit, onDelete }: {
  p: PluginInfo
  onPut: (p: PluginInfo, body: Record<string, unknown>, ok: string) => void
  onGo: (module: string, tab?: string) => void
  onEdit?: () => void
  onDelete?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<PluginItem[] | null>(null)
  const [configText, setConfigText] = useState<string | null>(null)
  const [configError, setConfigError] = useState('')
  const saveConfig = () => {
    try {
      const value = JSON.parse(configText || '{}')
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('要写成一个 JSON 对象')
      setConfigError('')
      onPut(p, { config: value }, `${p.name}的配置已保存`)
      setConfigText(null)
    } catch (err) {
      setConfigError(err instanceof Error ? err.message : String(err))
    }
  }
  useEffect(() => {
    if (open && p.custom && items === null)
      void pluginReq<{ items: PluginItem[] }>(`/plugins/${p.id}/items?limit=5`).then((r) => setItems(r.items)).catch(() => setItems([]))
  }, [open, p.custom, p.id, items])
  const origin = window.location.origin
  return (
    <article className={`rounded-lg border border-line p-3 ${p.enabled ? '' : 'opacity-70'}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-base">{p.icon}</span>
        <b className="text-sm">{p.name}</b>
        <span className="rounded bg-surface-alt px-1.5 py-0.5 text-ink-soft">{LEVEL[p.level] ?? p.level}</span>
        {!p.installed && <span className="rounded bg-surface-alt px-1.5 py-0.5 text-accent">未安装</span>}
        {p.requires.map((r) => (
          <span key={r.id} className={`rounded px-1.5 py-0.5 ${r.ok === false ? 'bg-rose-500/10 text-rose-600' : 'bg-surface-alt text-ink-soft'}`}>
            需要{r.label}{r.ok === false ? '（还没配）' : ''}
          </span>
        ))}
        <span className="ml-auto flex items-center gap-3">
          <label className="flex items-center gap-1.5 text-ink-soft">启用
            <Toggle on={p.enabled} disabled={!p.installed} onChange={(v) => onPut(p, { enabled: v }, `${p.name}已${v ? '启用' : '关闭'}`)} />
          </label>
          <label className="flex items-center gap-1.5 text-ink-soft">对外开放
            <Toggle on={p.exposed} disabled={!p.enabled} onChange={(v) => onPut(p, { exposed: v }, `${p.name}${v ? '已对外开放' : '不再对外开放'}`)} />
          </label>
        </span>
      </div>
      <p className="mt-1 leading-relaxed text-ink-soft">{p.description}</p>
      <div className="mt-2 flex flex-wrap gap-1">
        {p.settings && <button className={btn} onClick={() => onGo(p.settings![0], p.settings![1])}>设置</button>}
        <button className={btn} onClick={() => setOpen((v) => !v)}>{open ? '收起' : '接口与 MCP'}</button>
        <button className={btn} onClick={() => setConfigText(configText === null ? JSON.stringify(p.config ?? {}, null, 2) : null)}>
          {configText === null ? '高级配置' : '收起配置'}
        </button>
        {onEdit && <button className={btn} onClick={onEdit}>编辑页面</button>}
        {onDelete && <button className={btn} onClick={onDelete}>删除</button>}
      </div>
      {configText !== null && (
        <div className="mt-2 space-y-1.5">
          <p className="text-ink-soft">插件自己的配置（JSON 对象），例如工具选题的 <code>{'{"share_url_template": "https://example.com/t/{slug}"}'}</code>。</p>
          <textarea className={input + ' h-28 font-mono'} value={configText} onChange={(e) => setConfigText(e.target.value)} spellCheck={false} />
          {configError && <p className="text-accent">{configError}</p>}
          <button className={btnPrimary} onClick={saveConfig}>保存配置</button>
        </div>
      )}
      {open && (
        <div className="mt-2 space-y-1.5 rounded-md bg-surface-alt p-2 leading-relaxed">
          {p.usage && <p>{p.usage}</p>}
          {p.read_path && <p>读数据：<code>GET {p.read_path}</code></p>}
          {Object.entries(p.actions).map(([k, a]) => (
            <p key={k}>动作 <b>{k}</b>：<code>{a.method} {a.path}</code> — {a.description}</p>
          ))}
          {p.custom && (
            <>
              <p className="pt-1 text-ink-soft">外部工具用管理员的 API 令牌（权限勾「插件」）推数据、领触发请求：</p>
              <pre className="overflow-x-auto whitespace-pre text-[11px]">{`curl -X POST ${origin}/api/plugins/${p.id}/items \\
  -H "Authorization: Bearer ih_api_…" -H "Content-Type: application/json" \\
  -d '{"items":[{"key":"a1","title":"标题","data":{"任意":"JSON"}}],"keep":200}'

# 领页面上点出来的触发请求（长轮询），做完回传
curl "${origin}/api/plugins/${p.id}/requests/next?wait=25" -H "Authorization: Bearer ih_api_…"
curl -X POST ${origin}/api/plugins/requests/<id>/result -H "Authorization: Bearer ih_api_…" \\
  -H "Content-Type: application/json" -d '{"ok":true,"result":"完成"}'`}</pre>
              <p className="text-ink-soft">最近的数据：{items === null ? '…' : items.length ? items.map((i) => i.title || i.key).join('、') : '还没有'}</p>
            </>
          )}
          {!p.exposed && <p className="text-ink-soft">没对外开放：令牌和 MCP 现在看不到这个插件。</p>}
        </div>
      )}
    </article>
  )
}

function CustomForm({ initial, onSave, onCancel }: {
  initial?: PluginInfo
  onSave: (body: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const [id, setId] = useState(initial?.id ?? '')
  const [name, setName] = useState(initial?.name ?? '')
  const [icon, setIcon] = useState(initial?.icon ?? '🧩')
  const [description, setDescription] = useState(initial?.description ?? '')
  const [level, setLevel] = useState<string>(initial?.level ?? 'admin')
  const [html, setHtml] = useState(initial?.html ?? SAMPLE_HTML)
  const submit = () => {
    const body: Record<string, unknown> = { name: name.trim(), icon: icon.trim(), description: description.trim(), level, html }
    if (!initial) body.id = id.trim()
    onSave(body)
  }
  return (
    <div className="space-y-2 rounded-lg border border-accent/40 p-3">
      <div className="grid grid-cols-2 gap-2">
        <input className={input} value={id} disabled={!!initial} onChange={(e) => setId(e.target.value)} placeholder="id（小写字母开头，如 price-watch）" />
        <input className={input} value={name} onChange={(e) => setName(e.target.value)} placeholder="名称（侧栏里显示）" />
        <input className={input} value={icon} onChange={(e) => setIcon(e.target.value)} placeholder="图标（一个 emoji）" />
        <select className={input} value={level} onChange={(e) => setLevel(e.target.value)}>
          <option value="admin">仅管理员能看</option>
          <option value="creator">创作者能看</option>
          <option value="user">所有用户能看</option>
        </select>
        <input className={input + ' col-span-2'} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="一句话说明" />
      </div>
      <label className="block space-y-1">
        <span className="text-ink-soft">
          页面 HTML：放在沙箱里运行（拿不到登录信息、调不了接口）。用 <code>InfoHub.onData(fn)</code> 拿数据，
          <code>InfoHub.trigger(动作, 参数)</code> 发起触发，<code>InfoHub.refresh()</code> 重新拉数据。
        </span>
        <textarea className={input + ' h-56 font-mono'} value={html} onChange={(e) => setHtml(e.target.value)} spellCheck={false} />
      </label>
      <div className="flex gap-2">
        <button className={btnPrimary} disabled={!name.trim() || (!initial && !id.trim())} onClick={submit}>保存</button>
        <button className={btn} onClick={onCancel}>取消</button>
      </div>
    </div>
  )
}
