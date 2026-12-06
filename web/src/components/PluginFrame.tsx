import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { pluginReq, type PluginInfo, type PluginItem, type PluginRequest } from '../lib/plugins'

/**
 * 数据插件的页面（2026-12-06）：管理员写的 HTML 放进沙箱 iframe（sandbox="allow-scripts"，没有 allow-same-origin：
 * 不同源、拿不到登录 cookie、调不了 InfoHub 接口）。数据由这一页拉好，用 postMessage 送进去；
 * 页面里点按钮发 trigger，也走 postMessage 回到这里，由这一页带着登录态去调接口。
 *
 * 页面里能用的（自动注入）：
 *   InfoHub.onData(fn)            每次数据到了调 fn({plugin, items, requests})
 *   InfoHub.trigger(action, data) 发起一次触发请求（外部工具来领）
 *   InfoHub.refresh()             重新拉数据
 */
const BRIDGE = `<script>
(function(){
  var handlers = [], last = null;
  window.InfoHub = {
    onData: function(fn){ handlers.push(fn); if (last) fn(last); },
    trigger: function(action, payload){ parent.postMessage({type:'infohub:trigger', action: action || 'run', payload: payload || {}}, '*'); },
    refresh: function(){ parent.postMessage({type:'infohub:refresh'}, '*'); }
  };
  window.addEventListener('message', function(ev){
    if (ev.source !== parent || !ev.data || ev.data.type !== 'infohub:data') return;
    last = ev.data.data;
    handlers.forEach(function(fn){ try { fn(last); } catch (e) { console.error(e); } });
  });
  parent.postMessage({type:'infohub:ready'}, '*');
})();
</script>`

const FALLBACK = `<style>body{font:14px system-ui,sans-serif;margin:16px;color:#333}li{margin:6px 0}code{font-size:12px;color:#666}</style>
<div id="list">还没有数据。</div>
<script>
InfoHub.onData(function(d){
  var el = document.getElementById('list');
  if (!d.items.length) { el.textContent = '还没有数据。外部工具往 /api/plugins/' + d.plugin.id + '/items 推送后会显示在这里。'; return; }
  el.innerHTML = '<ul>' + d.items.map(function(i){
    var t = document.createElement('span'); t.textContent = i.title || i.key;
    var c = document.createElement('code'); c.textContent = JSON.stringify(i.data);
    return '<li><b>' + t.innerHTML + '</b><br>' + c.outerHTML + '</li>';
  }).join('') + '</ul>';
});
</script>`

export default function PluginFrame({ id }: { id: string }) {
  const [info, setInfo] = useState<PluginInfo | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const latest = useRef<{ plugin: Pick<PluginInfo, 'id' | 'name'>; items: PluginItem[]; requests: PluginRequest[] } | null>(null)

  const send = useCallback(() => {
    if (latest.current) frame.current?.contentWindow?.postMessage({ type: 'infohub:data', data: latest.current }, '*')
  }, [])

  const load = useCallback(async () => {
    try {
      const [detail, items, requests] = await Promise.all([
        pluginReq<PluginInfo>(`/plugins/${encodeURIComponent(id)}`),
        pluginReq<{ items: PluginItem[] }>(`/plugins/${encodeURIComponent(id)}/items?limit=200`),
        pluginReq<{ requests: PluginRequest[] }>(`/plugins/${encodeURIComponent(id)}/requests`),
      ])
      setInfo((prev) => (prev && prev.html === detail.html ? prev : detail))
      latest.current = { plugin: { id: detail.id, name: detail.name }, items: items.items, requests: requests.requests }
      send()
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [id, send])

  useEffect(() => {
    setInfo(null)
    void load()
    const t = window.setInterval(() => void load(), 30000)
    return () => window.clearInterval(t)
  }, [load])

  useEffect(() => {
    const onMessage = async (ev: MessageEvent) => {
      if (!frame.current || ev.source !== frame.current.contentWindow || !ev.data || typeof ev.data !== 'object') return
      const msg = ev.data as { type?: string; action?: unknown; payload?: unknown }
      if (msg.type === 'infohub:ready') send()
      else if (msg.type === 'infohub:refresh') void load()
      else if (msg.type === 'infohub:trigger') {
        try {
          const r = await pluginReq<PluginRequest>(`/plugins/${encodeURIComponent(id)}/trigger`, {
            method: 'POST', body: JSON.stringify({ action: String(msg.action || 'run').slice(0, 60), payload: msg.payload ?? {} }),
          })
          setNote(`已发起「${r.action}」，等外部工具来处理（#${r.id}）`)
          void load()
        } catch (err) {
          setNote(err instanceof Error ? err.message : String(err))
        }
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [id, load, send])

  const doc = useMemo(() => (info ? BRIDGE + (info.html?.trim() ? info.html : FALLBACK) : ''), [info])

  if (error) return <div className="p-6 text-sm text-accent">{error}</div>
  if (!info) return <div className="p-6 text-sm text-ink-soft">加载中…</div>
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="flex items-center gap-2 border-b border-line px-4 py-2 text-sm">
        <span>{info.icon}</span>
        <b>{info.name}</b>
        <span className="truncate text-xs text-ink-soft">{info.description}</span>
        {note && <span className="ml-auto text-xs text-ink-soft">{note}</span>}
      </header>
      <iframe ref={frame} title={info.name} sandbox="allow-scripts" srcDoc={doc} className="min-h-0 w-full flex-1 border-0 bg-white" />
    </div>
  )
}
