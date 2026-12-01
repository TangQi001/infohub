import { useEffect, useMemo, useRef, useState } from 'react'
import DOMPurify from 'dompurify'

const BASE = `:root{color-scheme:light dark;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#252c29;background:transparent;line-height:1.85;font-size:15px}*{box-sizing:border-box}body{margin:0;padding:2px 0;overflow-wrap:anywhere}img{display:block;max-width:100%;height:auto;border-radius:10px}figure{margin:26px 0}figcaption{font-size:12px;color:#7a827c;margin-top:8px}h2{font-size:23px;line-height:1.45;margin:32px 0 16px}h3{font-size:18px;margin:24px 0 12px}p{margin:0 0 18px}a{color:#53672e;text-underline-offset:3px}pre{overflow:auto;padding:18px;border-radius:8px;background:#f4f5ef;white-space:pre;font-size:13px}code{font-family:ui-monospace,monospace}table{display:block;width:100%;overflow:auto;border-collapse:collapse;margin:24px 0;font-size:14px}th,td{text-align:left;border-bottom:1px solid #dfe3d7;padding:12px;min-width:80px}th{background:#f5f6f0}blockquote,aside{border-left:3px solid #b8c497;margin:24px 0;padding:12px 20px;background:#f7f8f2}section{margin:24px 0}.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:18px;border-block:1px solid #e3e6dc;padding:20px 0}.facts dt{font-size:12px;color:#7a827c}.facts dd{margin:5px 0;font-weight:500}.lead{font-size:18px;line-height:1.95}@media(max-width:600px){:root{font-size:15px}h2{font-size:21px}table{font-size:12px}}@media(prefers-color-scheme:dark){:root{color:#e5e8df}pre,th{background:#252b26}blockquote,aside{background:#252b26}th,td,.facts{border-color:#485044}a{color:#b5ca85}}`

function documentFor(html: string, token: string): string {
  const clean = DOMPurify.sanitize(html, {
    ADD_TAGS: ['style'], ADD_ATTR: ['target'],
    FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form', 'input', 'button', 'textarea', 'select', 'link', 'meta', 'base', 'svg', 'math'],
    FORBID_ATTR: ['srcdoc', 'srcset', 'id'],
    WHOLE_DOCUMENT: false,
    FORCE_BODY: true,
  })
  const csp = `default-src 'none'; script-src 'nonce-${token}'; style-src 'unsafe-inline'; img-src https: http:; font-src 'none'; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'`
  // Only this fixed observer executes. The model supplies sanitized HTML/CSS, never scripts.
  const resize = `(()=>{const send=()=>parent.postMessage({type:'infohub-rich-height',token:'${token}',height:Math.ceil(document.body.getBoundingClientRect().height)+8},'*');new ResizeObserver(send).observe(document.body);document.addEventListener('load',send,true);send()})()`
  return `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="${csp}"><style>${BASE}</style></head><body>${clean}<script nonce="${token}">${resize}</script></body></html>`
}

export default function RichAIPage({ html, onFallback }: { html: string; onFallback: () => void }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const token = useMemo(() => Array.from(crypto.getRandomValues(new Uint8Array(18)), n => n.toString(16).padStart(2, '0')).join(''), [html])
  const document = useMemo(() => documentFor(html, token), [html, token])
  const [height, setHeight] = useState(800)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    setReady(false); setHeight(800)
    const receive = (event: MessageEvent) => {
      if (event.source !== frame.current?.contentWindow || event.data?.type !== 'infohub-rich-height' || event.data?.token !== token) return
      const value = Number(event.data.height)
      if (!Number.isFinite(value) || value <= 0) return
      setHeight(Math.max(160, Math.min(value, 24000))); setReady(true)
    }
    window.addEventListener('message', receive)
    return () => window.removeEventListener('message', receive)
  }, [token])
  return <div className="min-w-0">
    <iframe ref={frame} title="AI 图文页面" srcDoc={document} sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" referrerPolicy="no-referrer" style={{ width: '100%', height, border: 0, display: 'block', colorScheme: 'normal' }} />
    {!ready && <p className="mt-3 text-xs text-ink-soft">图文正在排版。<button onClick={onFallback} className="ml-2 text-accent underline">切换文字版</button></p>}
  </div>
}
