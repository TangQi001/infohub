import {useCallback, useEffect, useState, type FormEvent} from 'react'
import WorkBuddyLogin, {startWorkBuddyLogin, type WorkBuddyLoginState} from './WorkBuddyLogin'
import {request, time} from '../lib/publishhubApi'

type Kind='experts'|'skills'|'connectors'
type Counts=Record<Kind,number>
interface Job {id:string;action:string;date:string;status:string;step:string;error?:string;createdAt:string}
interface Review {assetId:string;name?:string;displayName?:{zh?:string};note:string;autoRepair:boolean}
interface Overview {jobs:Job[];days:{date:string;total:number}[];reviews:{items:Review[];error?:string;checkedAt?:string;source?:string}}
interface Asset {kind:Kind;name:string;displayName:{zh:string};version:string;hasZip:boolean;status:string;record?:{lastError?:string;reviewNote?:string}}
const LABEL:Record<string,string>={experts:'专家',skills:'技能',connectors:'连接器',prepare:'生成并打包',publish:'提交审核',collect:'采集需求',generate:'生成资产',finalize:'完善资产',validate:'校验',pack:'打包',queued:'排队中',running:'执行中',done:'已完成',failed:'失败',interrupted:'已中断',local:'本地待提交',draft:'草稿',under_review:'审核中',rejected:'已驳回',published:'已发布',approved:'已通过'}
const KINDS:Kind[]=['experts','skills','connectors']
const wb=<T,>(path:string,body?:unknown)=>request<T>(`/workbuddy/${path}`,body===undefined?undefined:{method:'POST',body:JSON.stringify(body)})
const today=()=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())
const errorText=(e:unknown)=>e instanceof Error?e.message:String(e)

export default function WorkBuddy(){
 const [data,setData]=useState<Overview|null>(null),[date,setDate]=useState(today),[assets,setAssets]=useState<Asset[]>([])
 const [counts,setCounts]=useState<Counts>({experts:0,skills:0,connectors:0}),[automatic,setAutomatic]=useState(false)
 const [busy,setBusy]=useState(''),[notice,setNotice]=useState(''),[error,setError]=useState(''),[auth,setAuth]=useState('尚未检查登录状态')
 const [browserLogin,setBrowserLogin]=useState<WorkBuddyLoginState|null>(null)
 const [log,setLog]=useState(''),[only,setOnly]=useState(''),[kind,setKind]=useState<Kind|'all'>('all'),[plan,setPlan]=useState('')
 const active=data?.jobs.some(j=>['running','queued'].includes(j.status))||false
 const refresh=async()=>{setData(await wb<Overview>('workflow'))}
 const loadAssets=async()=>{setAssets((await wb<{assets:Asset[]}>(`days/${date}?platform=0`)).assets||[])}
 useEffect(()=>{refresh().catch(e=>setError(errorText(e)));wb<{perKind:Counts;publish:boolean}>('settings').then(r=>{setCounts(r.perKind);setAutomatic(r.publish)}).catch(e=>setError(errorText(e)))},[])
 useEffect(()=>{setAssets([]);setPlan('');setOnly('');loadAssets().catch(e=>setError(errorText(e)))},[date])
 useEffect(()=>{if(!active)return;const t=window.setInterval(()=>{Promise.all([refresh(),loadAssets()]).catch(e=>setError(errorText(e)))},5000);return()=>clearInterval(t)},[active,date])
 const action=async(name:string,work:()=>Promise<void>)=>{if(busy)return;setBusy(name);setError('');setNotice('');try{await work()}catch(e){setError(errorText(e))}finally{setBusy('')}}
 const selectedAsset=assets.find(a=>`${a.kind}/${a.name}`===only)
 const kinds=selectedAsset?[selectedAsset.kind]:kind==='all'?KINDS:[kind]
 const start=(mode:'prepare'|'publish')=>action(mode,async()=>{const r=await wb<{job:Job}>('workflow/run',{action:mode,date,kinds,only:selectedAsset?[selectedAsset.name]:[]});setNotice(`${LABEL[mode]}已开始，任务 ${r.job.id.slice(0,8)}。`);await refresh()})
 const loginDone=useCallback((name:string)=>{setAuth(`已登录：${name}`);setNotice('登录已更新，可以刷新审核状态。')},[])
 const login=(event:FormEvent<HTMLFormElement>)=>{
  event.preventDefault()
  const form=event.currentTarget
  const fields=new FormData(form)
  const cookie=String(fields.get('cookie')??'').trim()
  const userAgent=String(fields.get('userAgent')??'').trim()
  form.reset()
  void action('login',async()=>{
   if(!cookie)throw new Error('请粘贴完整 Cookie。')
   const r=await wb<{partyName:string}>('auth/reload',{cookie,userAgent})
   loginDone(r.partyName)
  })
 }
 const preview=()=>action('plan',async()=>{const p=await wb<{plan:{name:string;hasZip:boolean}[]}>(`publish/plan/${date}?kinds=${kinds.join(',')}${selectedAsset?`&only=${encodeURIComponent(selectedAsset.name)}`:''}`);setPlan(p.plan.map(a=>`${a.name} · 工具 > 办公 · ${a.hasZip?'已打包':'尚未打包'}`).join('\n')||'当前选择没有可提交资产。')})
 return <>
  <div className="ph-section-tools"><p>从需求生成到平台审核，办公资产集中管理。</p><button className="ph-button" disabled={!!busy} onClick={()=>void action('refresh',async()=>{await refresh();await loadAssets()})}>刷新工作区</button></div>
  {error&&<p role="alert" className="ph-notice is-error">{error}</p>}{notice&&<p role="status" className="ph-notice">{notice}</p>}
  <section className="dashboard-card"><div className="portal-card-heading"><h3>生成与上传</h3><span className="ph-muted">生成后可预览，再提交审核</span></div>
   <div className="ph-form-grid"><label>日期<input type="date" value={date} onChange={e=>setDate(e.target.value)} disabled={active||!!busy}/></label><label>资产类型<select value={kind} onChange={e=>{setKind(e.target.value as Kind|'all');setOnly('');setPlan('')}} disabled={active||!!busy}><option value="all">全部类型</option>{KINDS.map(k=><option key={k} value={k}>{LABEL[k]}</option>)}</select></label><label className="ph-full">提交范围<select value={only} onChange={e=>{setOnly(e.target.value);setPlan('')}} disabled={active||!!busy}><option value="">所选类型的全部资产</option>{assets.filter(a=>kind==='all'||a.kind===kind).map(a=><option key={`${a.kind}/${a.name}`} value={`${a.kind}/${a.name}`}>{a.displayName.zh} · {LABEL[a.kind]}</option>)}</select></label></div>
   <div className="ph-form-actions"><span>“生成并打包”不提交平台。</span><button className="ph-button" disabled={!!busy||active} onClick={()=>void start('prepare')}>生成并打包</button><button className="ph-button" disabled={!!busy||active} onClick={()=>void preview()}>预览提交清单</button><button className="ph-button primary" disabled={!!busy||active||!assets.some(a=>a.hasZip&&(kind==='all'||a.kind===kind)&&(!only||`${a.kind}/${a.name}`===only))} onClick={()=>void start('publish')}>提交审核</button></div>{plan&&<pre className="ph-wb-log">{plan}</pre>}
  </section>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>资产清单</h3><span className="ph-muted">{date} · {assets.length} 个</span></div><div className="ph-table-wrap"><table className="ph-table"><thead><tr><th>资产</th><th>类型</th><th>版本</th><th>状态</th><th>包</th></tr></thead><tbody>{assets.map(a=><tr key={`${a.kind}/${a.name}`}><td><b>{a.displayName.zh}</b><small>{a.record?.reviewNote||a.record?.lastError||a.name}</small></td><td>{LABEL[a.kind]}</td><td>{a.version}</td><td>{LABEL[a.status]||a.status}</td><td>{a.hasZip?'已打包':'待打包'}</td></tr>)}</tbody></table></div>{!assets.length&&<p className="ph-empty">这一天还没有资产。点击“生成并打包”开始，或选择已有日期。</p>}<p className="ph-muted">已有日期：{data?.days.filter(d=>d.total>0).map(d=><button className="ph-wb-date" key={d.date} onClick={()=>setDate(d.date)}>{d.date} · {d.total} 个</button>)}</p></section>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>审核反馈</h3><button disabled={!!busy} onClick={()=>void action('reviews',async()=>{const r=await wb<{error?:string}>('workflow/reviews',{});await refresh();if(r.error)throw new Error(r.error);setNotice('审核状态已刷新。')})}>从平台刷新</button></div>{data?.reviews.error&&<p className="ph-notice is-error">{data.reviews.error}</p>}{data?.reviews.items.map(r=><article className="ph-wb-review" key={r.assetId}><b>{r.displayName?.zh||r.name||r.assetId}</b><p>{r.note}</p><small>{r.autoRepair?'类目问题：提交时会校验并选择“工具 > 办公”。':'需要按审核意见修改，流程会阻止原样重提。'}</small></article>)}{!data?.reviews.items.length&&<p className="ph-empty">尚未取得驳回记录。检查登录后，点击“从平台刷新”。</p>}<p className="ph-muted">{data?.reviews.source==='attachment'?'当前反馈来自本次提供的审核附件。':`最近核对：${time(data?.reviews.checkedAt)}`}</p></section>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>执行记录</h3><span className="ph-muted">失败会停在对应步骤</span></div>{data?.jobs.map(j=><div className="ph-job-row" key={j.id}><span><b>{j.date} · {LABEL[j.action]}</b><small>{time(j.createdAt)} · {LABEL[j.step]||'准备中'}{j.error&&` · ${j.error}`}</small></span><span className={`ph-status status-${j.status}`}>{LABEL[j.status]||j.status}</span><button className="ph-button" onClick={()=>void action('log',async()=>setLog((await wb<{log:string}>(`workflow/jobs/${j.id}`)).log||'日志尚未生成'))}>查看日志</button></div>)}{!data?.jobs.length&&<p className="ph-empty">暂无通过此工作区启动的任务。</p>}{log&&<><button className="ph-wb-date" onClick={()=>setLog('')}>收起日志</button><pre className="ph-wb-log">{log}</pre></>}</section>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>每日设置</h3><span className="ph-muted">北京时间每天 06:30 执行</span></div><div className="ph-form-grid">{KINDS.map(k=><label key={k}>{LABEL[k]}数量<input type="number" min="0" max="12" value={counts[k]} onChange={e=>setCounts(c=>({...c,[k]:Number(e.target.value)}))}/></label>)}</div><div className="ph-form-actions"><label className="ph-inline-label"><input type="checkbox" checked={automatic} onChange={e=>setAutomatic(e.target.checked)}/>每日生成后自动提交审核</label><button className="ph-button" disabled={!!busy||active} onClick={()=>void action('settings',async()=>{await wb('settings',{perKind:counts,publish:automatic});setNotice('每日设置已保存。')})}>保存设置</button></div></section>
  <section className="dashboard-card">
   <div className="portal-card-heading">
    <h3>WorkBuddy 登录</h3>
    <button disabled={!!busy} onClick={()=>void action('auth',async()=>{
     const r=await wb<{parties:{name:string}[]}>('auth/check',{})
     setAuth(`已登录：${r.parties.map(p=>p.name).join('、')}`)
    })}>检查登录</button>
   </div>
   <p className="ph-muted">{auth}</p>
   <button className="ph-button primary" disabled={!!busy||!!browserLogin} onClick={()=>void action('browser-login',async()=>{
    setBrowserLogin(await startWorkBuddyLogin())
   })}>{busy==='browser-login'?'正在打开…':'扫码登录'}</button>
   <details className="ph-login-guide">
    <summary>手动粘贴 Cookie</summary>
    <ol>
     <li><a href="https://open.workbuddy.cn/dashboard" target="_blank" rel="noopener noreferrer">打开 WorkBuddy 开放平台</a>，在浏览器完成登录。</li>
     <li>按 F12 打开网络面板，刷新页面，选择一条 /api/v2/open-platform/ 请求。</li>
     <li>将请求头中的完整 Cookie 和同一条请求的 User-Agent 粘贴到下面。</li>
    </ol>
    <form onSubmit={login}>
     <label className="ph-wb-cookie">平台 Cookie<textarea name="cookie" rows={3} autoComplete="off" spellCheck={false} placeholder="需包含 session 或 session_2" required/></label>
     <label className="ph-wb-cookie">浏览器 User-Agent（选填）
      <textarea name="userAgent" rows={2} autoComplete="off" spellCheck={false}/>
     </label>
     <div className="ph-form-actions"><button className="ph-button" disabled={!!busy} type="submit">验证并保存登录态</button></div>
    </form>
   </details>
  </section>
  {browserLogin&&<WorkBuddyLogin initial={browserLogin} onClose={()=>setBrowserLogin(null)} onSuccess={loginDone}/>}
 </>
}
