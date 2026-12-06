// Junli image Responses API. Submissions are never retried; only the saved task is polled.
import fs from 'node:fs';
import path from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const catalog = new Map();
const temporary = e => !e.http || [429, 500, 502, 503, 504].includes(e.http);
async function request(url, key, body, headers = {}) {
  const r = await fetch(url, { method: body ? 'POST' : 'GET',
    headers: { Authorization: `Bearer ${key}`, ...(body ? {'Content-Type':'application/json'} : {}), ...headers },
    ...(body ? {body: JSON.stringify(body)} : {}), signal: AbortSignal.timeout(120000) });
  const j = await r.json().catch(() => null);
  if (!r.ok || !j) {
    const e = new Error(`Junli HTTP ${r.status}: ${j?.error?.message || j?.detail || 'API request failed'}`);
    e.http = r.status; throw e;
  }
  return j;
}
function save(file, value) {
  const tmp = `${file}.${randomUUID()}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(value), {mode: 0o600}); fs.renameSync(tmp, file);
}
async function modelInfo(base, key, model) {
  const id = createHash('sha256').update(base + key).digest('hex');
  let c = catalog.get(id);
  if (!c || c.until < Date.now()) {
    c = {until: Date.now() + 300000, data: (await request(`${base}/models`, key)).data || []};
    catalog.set(id, c);
  }
  const m = c.data.find(m => m.id === model);
  if (!m || m.kind !== 'image' || !m.protocols?.includes('responses')) throw new Error(`Junli model ${model} does not support image Responses`);
  return m;
}
export async function junliImage(c, key, {prompt, negative='', width, height, out}, {pollMs=5000, timeoutMs=1200000}={}) {
  if (!key) throw new Error('Junli image API key is missing');
  const base = (c.baseUrl || 'https://img.junliai.org/v1').replace(/\/+$/, '');
  const model = c.model || 'gpt-image-2.5-sunburst';
  const info = await modelInfo(base, key, model);
  // Native video canvas ratios at the model's 1K tier; never reuse OpenAI's 2:3 default.
  const autoSize = width === height ? '1024x1024' : height > width ? '720x1280' : '1280x720';
  const size = c.size && c.size !== 'auto' ? c.size : autoSize;
  const dims = /^(\d+)x(\d+)$/.exec(size);
  if (!dims) throw new Error('Junli image size must be WIDTHxHEIGHT');
  const ratio = Number(dims[1]) / Number(dims[2]);
  if (!info.supported_ratios?.some(r => {const [w,h]=r.split(':').map(Number);return Math.abs(w/h-ratio)<0.01;}))
    throw new Error(`Junli model ${model} does not support size ${size}`);
  const body = {model, background: true, input: negative ? `${prompt}. Avoid: ${negative}.` : prompt, size, response_format: 'url'};
  const fingerprint = createHash('sha256').update(JSON.stringify({base,body})).digest('hex');
  fs.mkdirSync(path.dirname(out), {recursive:true});
  const manifest = `${out}.junli-task.json`;
  let task = fs.existsSync(manifest) ? JSON.parse(fs.readFileSync(manifest, 'utf8')) : null;
  if (task && task.fingerprint !== fingerprint) throw new Error('Junli output already belongs to another request; choose a new output path');
  if (!task) {
    task = {fingerprint, idempotencyKey: randomUUID(), state: 'submitting'};
    save(manifest, task);
    const j = await request(`${base}/responses`, key, body, {'Idempotency-Key':task.idempotencyKey});
    if (!j.id) throw new Error('Junli submission returned no task ID; do not resubmit automatically');
    task.id = j.id; task.state = j.status; save(manifest, task);
  }
  if (!task.id) throw new Error('Junli previous submission outcome is unknown; automatic resubmission blocked to avoid duplicate charges');
  const url = `${base}/responses/${encodeURIComponent(task.id)}`;
  const deadline = Date.now() + timeoutMs;
  let failures = 0;
  while (Date.now() < deadline) {
    let j;
    try {j = await request(url, key); failures = 0;}
    catch(e) {if (!temporary(e) || ++failures>5) throw e; await pause(pollMs); continue;}
    task.state = j.status; save(manifest,task);
    if (j.status === 'completed') {
      let result = j.output?.[0]?.result;
      if (Array.isArray(result)) result=result[0];
      if (result?.data) result=result.data[0];
      if (result?.b64_json) fs.writeFileSync(out,Buffer.from(result.b64_json,'base64'));
      else {
        const value = typeof result==='string' ? result : result?.url;
        if (!value) throw new Error('Junli completed task has no image result');
        const media = new URL(value,base+'/');
        if (!['https:','http:'].includes(media.protocol)) throw new Error('Junli returned an unsupported media URL');
        const protectedContent = media.origin===new URL(base).origin && /^\/v1\/images\/[^/]+\/content$/.test(media.pathname);
        let downloaded = false;
        for(let i=0;i<3;i++) {
          try {
            const r=await fetch(media,{headers:protectedContent?{Authorization:`Bearer ${key}`}:{},signal:AbortSignal.timeout(120000)});
            if (!r.ok) throw new Error(`Junli image download HTTP ${r.status}`);
            const bytes=Buffer.from(await r.arrayBuffer());
            if(bytes.length<1000) throw new Error('Junli image download is empty or too small');
            fs.writeFileSync(out,bytes); downloaded=true; break;
          }catch(e){if(i===2)throw e;await pause(pollMs);}
        }
        if(!downloaded)throw new Error('Junli image download failed');
      }
      return {file:out,task_id:task.id};
    }
    if (['failed','cancelled','incomplete','expired'].includes(j.status)) throw new Error(`Junli task ${j.status}: ${j.error?.message || 'no image generated'}`);
    if (!['queued','in_progress'].includes(j.status)) throw new Error(`Junli unknown task status: ${j.status}`);
    await pause(pollMs);
  }
  await request(url+'/cancel',key,{}).catch(()=>{});
  throw new Error(`Junli generation timed out; task ${task.id} retained for inspection`);
}
