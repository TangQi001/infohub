import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {junliImage} from './junli-images.mjs';
const model={id:'gpt-image-2.5-sunburst',kind:'image',protocols:['responses'],supported_ratios:['1:1','9:16','16:9'],supported_resolutions:['1K']};
const bytes=Buffer.alloc(2048,42);
const cfg={model:model.id,baseUrl:'https://img.junliai.org/v1',size:'auto'};
const result=j=>new Response(JSON.stringify(j),{headers:{'content-type':'application/json'}});
function setup(t, handler) {
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'junli-test-'));
 const original=globalThis.fetch;
 const calls=[];
 globalThis.fetch=async(url,opts={})=>{
  const u=String(url); calls.push({url:u,opts});
  if(u.endsWith('/models')) return result({data:[model]});
  return handler(u,opts,calls);
 };
 t.after(()=>{globalThis.fetch=original;fs.rmSync(dir,{recursive:true,force:true});});
 return {out:path.join(dir,'image.png'),calls};
}
const args=out=>({prompt:'A news illustration',width:1080,height:1920,out});
const opts={pollMs:1,timeoutMs:1000};
test('polls queued and in_progress to completed, uses 9:16, saves task, resumes without another paid submission',async t=>{
 let n=0;
 const {out,calls}=setup(t,(u,o)=>{
  if(u.endsWith('/responses'))return result({id:'task1',status:'queued'});
  if(u.endsWith('/task1'))return result(++n<3?{status:n===1?'queued':'in_progress'}:{status:'completed',output:[{result:'https://media.example/image.png?signature=keep'}]});
  assert.equal(o.headers.Authorization,undefined);assert.match(u,/signature=keep/);return new Response(bytes);
 });
 await junliImage(cfg,'test-key',args(out),opts);
 await junliImage(cfg,'test-key',args(out),opts);
 assert.equal(calls.filter(c=>c.url.endsWith('/responses')).length,1);
 const sub=calls.find(c=>c.url.endsWith('/responses'));
 const b=JSON.parse(sub.opts.body);
 assert.equal(b.background,true);assert.equal(b.size,'720x1280');assert.equal(b.response_format,'url');
 assert.ok(sub.opts.headers['Idempotency-Key']);assert.equal(sub.opts.headers.Authorization,'Bearer test-key');
 assert.equal(fs.readFileSync(out).length,2048);
 assert.equal(fs.statSync(out+'.junli-task.json').mode&0o777,0o600);
 assert.ok(!fs.readFileSync(out+'.junli-task.json','utf8').includes('test-key'));
});
test('HTTP 200 failed is a business failure',async t=>{
 const {out}=setup(t,u=>result(u.endsWith('/responses')?{id:'failed',status:'queued'}:{status:'failed',error:{message:'upstream rejected'}}));
 await assert.rejects(junliImage(cfg,'test-key',args(out),opts),/task failed: upstream rejected/);assert.ok(!fs.existsSync(out));
});
test('GET 503 is retried without submitting again',async t=>{
 let n=0;const {out,calls}=setup(t,u=>u.endsWith('/responses')?result({id:'retry',status:'queued'}):++n===1?new Response('{}',{status:503}):result({status:'completed',output:[{result:{b64_json:bytes.toString('base64')}}]}));
 await junliImage(cfg,'test-key',args(out),opts);assert.equal(n,2);assert.equal(calls.filter(c=>c.url.endsWith('/responses')).length,1);
});
test('uncertain POST blocks automatic resubmission and duplicate billing',async t=>{
 const {out,calls}=setup(t,()=>{throw new Error('fetch failed');});
 await assert.rejects(junliImage(cfg,'test-key',args(out),opts),/fetch failed/);
 await assert.rejects(junliImage(cfg,'test-key',args(out),opts),/automatic resubmission blocked/);
 assert.equal(calls.filter(c=>c.url.endsWith('/responses')).length,1);
});
test('unsupported size is rejected before a paid submission',async t=>{
 const {out,calls}=setup(t,()=>{throw new Error('should not submit');});
 await assert.rejects(junliImage({...cfg,size:'1024x1536'},'test-key',args(out),opts),/does not support size/);
 assert.equal(calls.filter(c=>c.url.endsWith('/responses')).length,0);
});
test('unknown status never produces a successful result',async t=>{
 const {out}=setup(t,u=>result(u.endsWith('/responses')?{id:'unknown',status:'queued'}:{status:'unexpected'}));
 await assert.rejects(junliImage(cfg,'test-key',args(out),opts),/unknown task status/);
});
test('timeout requests cancellation and retains the task ID',async t=>{
 const {out,calls}=setup(t,u=>result(u.endsWith('/responses')?{id:'slow',status:'queued'}:{status:u.endsWith('/cancel')?'cancelled':'queued'}));
 await assert.rejects(junliImage(cfg,'test-key',args(out),{pollMs:1,timeoutMs:0}),/timed out/);
 assert.ok(calls.some(c=>c.url.endsWith('/slow/cancel')&&c.opts.method==='POST'));
 assert.equal(JSON.parse(fs.readFileSync(out+'.junli-task.json')).id,'slow');
});
test('protected content uses the API key only at its own origin',async t=>{
 const {out}=setup(t,(u,o)=>{
  if(u.endsWith('/responses'))return result({id:'auth',status:'queued'});
  if(u.endsWith('/auth'))return result({status:'completed',output:[{result:'https://img.junliai.org/v1/images/image1/content'}]});
  assert.equal(o.headers.Authorization,'Bearer test-key');return new Response(bytes);
 });
 await junliImage(cfg,'test-key',args(out),opts);assert.equal(fs.readFileSync(out).length,2048);
});
