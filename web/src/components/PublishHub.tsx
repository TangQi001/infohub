import { useEffect, useRef, useState, type FormEvent } from 'react'
import Icon from './Icon'
import Modal from './Modal'
import PublishAccounts from './PublishAccounts'
import WorkBuddy from './WorkBuddy'
import { publishApi, PUBLISH_PAGES, STATUS, KIND, number, time, type PublishPage, type Platform, type Account, type Target, type Reports, type Capabilities } from '../lib/publishhubApi'

function useData<T>(load:()=>Promise<T>, keys:unknown[]=[]) {
  const [data,setData]=useState<T|null>(null),[error,setError]=useState(''),[loading,setLoading]=useState(true),[revision,setRevision]=useState(0)
  useEffect(()=>{let live=true;setLoading(true);setError('');load().then(value=>{if(live)setData(value)}).catch(e=>{if(live)setError(e instanceof Error?e.message:String(e))}).finally(()=>{if(live)setLoading(false)});return()=>{live=false}},[...keys,revision])
  return {data,error,loading,refresh:()=>setRevision(v=>v+1)}
}
const message=(e:unknown)=>e instanceof Error?e.message:String(e)
const Status=({value}:{value:string})=><span className={`ph-status status-${value}`}>{STATUS[value]||value}</span>
const Empty=({children}:{children:React.ReactNode})=><div className="ph-empty">{children}</div>

interface Props {page:PublishPage;onPage:(page:PublishPage)=>void;onReadReport:(feedId:number,entryId?:number)=>void;onCreate:()=>void}
export default function PublishHub({page,onPage,onReadReport,onCreate}:Props) {
  const core=useData(async()=>{
    const [platforms,accounts,jobs,caps]=await Promise.all([publishApi.platforms(),publishApi.accounts(),publishApi.jobs(),publishApi.capabilities().catch(()=>({platforms:{} as Capabilities}))])
    return {platforms:platforms.platforms,accounts:accounts.accounts,jobs:jobs.jobs,caps:caps.platforms}
  })
  const title=PUBLISH_PAGES.find(p=>p.id===page)?.label||'PublishHub'
  const {platforms=[],accounts=[],jobs=[],caps={}}=core.data||{}
  const name=(id:string)=>platforms.find(p=>p.platform===id)?.name||id
  return <section className="publish-native" aria-label="PublishHub 工作区">
    <header className="ph-page-heading"><div><p className="eyebrow">PUBLISHHUB</p><h1>{title}</h1></div><button className="tool-button" onClick={core.refresh} disabled={core.loading} aria-label="刷新发布数据" title="刷新"><Icon name="refresh" size={17}/></button></header>
    {core.error&&<p className="ph-notice is-error" role="alert">{core.error}<button onClick={core.refresh}>重试</button></p>}
    {core.loading&&!core.data&&<p className="ph-notice" role="status">正在读取发布平台、账号和任务…</p>}
    {page==='overview'&&core.data&&<>
      <div className="ph-overview-grid"><section className="collection-summary"><div className="summary-heading"><span>已连接发布账号</span><button onClick={()=>onPage('accounts')}><Icon name="plus" size={16}/>管理账号</button></div><div className="summary-total"><strong>{accounts.filter(a=>a.ready).length}</strong><span className="summary-unit">个可发布账号</span><span className="summary-badge">{platforms.filter(p=>p.available).length} 个可用平台</span></div><div className="summary-footer"><span>内容、账号和发布状态集中在这里。</span><button onClick={()=>onPage('compose')}>开始发布 ↗</button></div></section><section className="quick-actions">{([['send','发布内容','compose'],['clock','发布记录','jobs'],['activity','账号数据','analytics'],['panels','作品数据','works'],['shield','账号矩阵','accounts'],['book','运营日报','reports']] as const).map(([icon,label,id])=><button key={id} onClick={()=>onPage(id)}><span><Icon name={icon} size={21}/></span>{label}</button>)}</section></div>
      <div className="ph-stat-grid">{[['最近任务',jobs.length],['执行中',jobs.filter(j=>j.status==='running').length],['已完成',jobs.filter(j=>j.status==='done').length],['待核对',jobs.reduce((n,j)=>n+j.targets.filter(t=>['needs_review','blocked'].includes(t.status)).length,0)]].map(([label,n])=><div className="dashboard-card" key={label}><span>{label}</span><strong>{n}</strong></div>)}</div>
      <section className="dashboard-card"><div className="portal-card-heading"><h3>最近发布</h3><button onClick={()=>onPage('jobs')}>全部记录 <Icon name="arrow" size={14}/></button></div>{jobs.slice(0,4).map(j=><button className="ph-job-row" key={j.id} onClick={()=>onPage('jobs')}><span><b>{j.title||'未命名内容'}</b><small>{j.targets.map(t=>name(t.platform)).join(' · ')} · {time(j.created_at)}</small></span><Status value={j.status}/></button>)}{!jobs.length&&<Empty>还没有发布任务。准备好内容后，从发布台开始。</Empty>}</section>
      <section className="ph-report-link dashboard-card"><Icon name="book" size={28}/><div><h3>数据回到你的信息流</h3><p>每日运营报告会进入 InfoHub「运营日报」分组，可阅读、收藏和检索。</p></div><button className="ph-button" onClick={()=>onPage('reports')}>查看日报</button></section>
    </>}
    <div hidden={page!=='compose'}><Compose platforms={platforms} accounts={accounts} loading={core.loading} onCreated={()=>{core.refresh();onPage('jobs')}} onAccounts={()=>onPage('accounts')} onCreate={onCreate}/></div>
    {page==='jobs'&&<Jobs platforms={platforms}/>}
    {page==='workbuddy'&&<WorkBuddy/>}
    {page==='analytics'&&<Analytics name={name}/>}
    {page==='works'&&<Works accounts={accounts} name={name} caps={caps}/>}
    {page==='accounts'&&<PublishAccounts platforms={platforms} accounts={accounts} onChanged={core.refresh}/>}
    {page==='platforms'&&<section className="dashboard-card ph-table-wrap"><table className="ph-table"><thead><tr><th>平台</th><th>状态</th><th>支持内容</th><th>限制与说明</th></tr></thead><tbody>{platforms.map(p=><tr key={p.platform}><td>{p.name}</td><td><Status value={p.available?'ready':'blocked'}/></td><td>{p.capability?.media_kinds.map(k=>KIND[k]||k).join(' / ')||'—'}</td><td>{p.reason||p.capability?.notes||'按平台要求发布'}</td></tr>)}</tbody></table></section>}
    {page==='reports'&&<ReportPanel onRead={onReadReport}/>}
  </section>
}

function Compose({platforms,accounts,loading,onCreated,onAccounts,onCreate}:{platforms:Platform[];accounts:Account[];loading:boolean;onCreated:()=>void;onAccounts:()=>void;onCreate:()=>void}) {
 const [selected,setSelected]=useState<string[]>([]),[chosen,setChosen]=useState<Record<string,string>>({})
 const [title,setTitle]=useState(''),[desc,setDesc]=useState(''),[topics,setTopics]=useState(''),[kind,setKind]=useState('video'),[when,setWhen]=useState(''),[files,setFiles]=useState<File[]>([])
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 const fileInput=useRef<HTMLInputElement>(null)
 const uploadCache=useRef<{files:File[];paths:string[]}|null>(null)
 const selectedPlatforms=platforms.filter(p=>selected.includes(p.platform))
 const kinds=['video','images','text'].filter(k=>selectedPlatforms.every(p=>p.capability?.media_kinds.includes(k)))
 const kindsKey=kinds.join(',')
 useEffect(()=>{if(!kinds.includes(kind)&&kinds.length)setKind(kinds[0])},[kindsKey,kind])
 const pool=(id:string)=>accounts.filter(a=>a.platform===id&&a.ready)
 const refFor=(id:string)=>chosen[id]??(pool(id).length===1?pool(id)[0].ref:'')
 const clear=()=>{setTitle('');setDesc('');setTopics('');setWhen('');setFiles([]);setSelected([]);setChosen({});setError('');uploadCache.current=null;if(fileInput.current)fileInput.current.value=''}
 const submit=async(event:FormEvent)=>{
  event.preventDefault();if(busy)return;setError('')
  if(!selected.length)return setError('请选择至少一个发布平台。')
  if(!kinds.includes(kind))return setError('所选平台没有共同支持的内容类型，请调整平台。')
  if(selected.some(p=>!refFor(p)))return setError('请为每个平台选择一个已登录的发布账号。')
  if(kind!=='text'&&!files.length)return setError('请先选择要发布的媒体文件。')
  if(kind==='video'&&files.length!==1)return setError('视频发布需要且只能选择一个视频文件。')
  if(kind==='video'&&files.some(f=>!(/\.(mp4|mov|webm|mkv|m4v)$/i.test(f.name))))return setError('请选择受支持的视频文件。')
  if(kind==='images'&&files.some(f=>!(/\.(jpg|jpeg|png|webp|heic)$/i.test(f.name))))return setError('图文发布只能上传图片。')
  if(files.some(f=>f.size>2*1024**3))return setError('单个文件不能超过 2 GiB。')
  if(when&&new Date(when).getTime()<=Date.now())return setError('定时发布时间应晚于现在。')
  for(const p of selectedPlatforms){const cap=p.capability;if(cap?.title_max&&Array.from(title).length>cap.title_max)return setError(`${p.name}标题最多 ${cap.title_max} 字。`);if(cap?.desc_max&&Array.from(desc).length>cap.desc_max)return setError(`${p.name}正文最多 ${cap.desc_max} 字。`);if(kind==='images'&&cap?.max_images&&files.length>cap.max_images)return setError(`${p.name}最多支持 ${cap.max_images} 张图片。`)}
  setBusy(true)
  try {
   let paths:string[]=[]
   if(kind!=='text'){if(uploadCache.current?.files===files)paths=uploadCache.current.paths;else{paths=(await publishApi.upload(files)).files.map(f=>f.path);uploadCache.current={files,paths}}}
   await publishApi.createJob({title,desc,topics,media_kind:kind,media_paths:paths,scheduled_at:when?new Date(when).toISOString():null,origin:'platform',targets:selected.map(platform=>({platform,account_ref:refFor(platform),account_label:accounts.find(a=>a.platform===platform&&a.ref===refFor(platform))?.label||refFor(platform)}))})
   clear();onCreated()
  }catch(e){setError(`${message(e)}。如果提交时连接中断，请先检查发布记录再重试。`)}finally{setBusy(false)}
 }
 return <form className="ph-compose" onSubmit={submit}>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>发布到</h3><span className="ph-muted">{selected.length?`已选 ${selected.length} 个平台`:'选择一个或多个平台'}</span></div><div className="ph-platform-grid">{platforms.map(p=><button key={p.platform} type="button" aria-pressed={selected.includes(p.platform)} disabled={!p.available||busy} title={p.reason||p.capability?.notes||p.name} onClick={()=>setSelected(v=>v.includes(p.platform)?v.filter(id=>id!==p.platform):[...v,p.platform])}><span className="ph-platform-dot"/><b>{p.name}</b><small>{p.capability?.media_kinds.map(k=>KIND[k]||k).join(' / ')}</small>{selected.includes(p.platform)&&<Icon name="check" size={14}/>}</button>)}</div>{!loading&&!platforms.length&&<Empty>当前没有可用发布平台。</Empty>}</section>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>内容</h3><button type="button" onClick={onCreate}>去 CreateHub 制作 <Icon name="arrowUp" size={14}/></button></div><div className="ph-form-grid"><label>标题<input value={title} onChange={e=>setTitle(e.target.value)} disabled={busy} placeholder="给这条内容起个标题"/></label><label>内容类型<select value={kind} onChange={e=>setKind(e.target.value)} disabled={busy||!kinds.length}>{kinds.map(k=><option key={k} value={k}>{KIND[k]}</option>)}</select></label><label className="ph-full">正文<textarea value={desc} onChange={e=>setDesc(e.target.value)} rows={5} disabled={busy} placeholder="写下要发布的内容…"/></label><label>话题<input value={topics} onChange={e=>setTopics(e.target.value)} disabled={busy} placeholder="多个话题用逗号分隔"/></label><label>定时发布<input type="datetime-local" value={when} onChange={e=>setWhen(e.target.value)} disabled={busy}/></label>{kind!=='text'&&<label className="ph-full">媒体文件<input ref={fileInput} type="file" multiple={kind==='images'} accept={kind==='video'?'.mp4,.mov,.webm,.mkv,.m4v':'.jpg,.jpeg,.png,.webp,.heic'} disabled={busy} onChange={e=>{setFiles([...e.target.files||[]]);uploadCache.current=null}}/>{files.length>0&&<small>{files.map(f=>`${f.name}（${(f.size/1024**2).toFixed(1)} MB）`).join(' · ')}</small>}</label>}</div></section>
  <section className="dashboard-card"><div className="portal-card-heading"><h3>发布账号</h3><button type="button" onClick={onAccounts}>管理账号 <Icon name="arrow" size={14}/></button></div>{!selected.length&&<Empty>选择平台后，在这里确认发布账号。</Empty>}{selectedPlatforms.map(p=><label className="ph-account-choice" key={p.platform}><span>{p.name}<small>{pool(p.platform).length?'选择本次使用的账号':'暂无可发布账号，请先完成登录'}</small></span><select aria-label={`${p.name}发布账号`} value={refFor(p.platform)} disabled={busy} onChange={e=>setChosen(v=>({...v,[p.platform]:e.target.value}))}><option value="">选择账号</option>{pool(p.platform).map(a=><option key={a.ref} value={a.ref}>{a.label}</option>)}</select></label>)}{error&&<p className="ph-notice is-error" role="alert">{error}</p>}<div className="ph-form-actions"><span>加入队列后将按所选账号发布。</span><button type="button" className="ph-button" onClick={clear} disabled={busy}>清空</button><button type="submit" className="ph-button primary" disabled={busy||loading}>{busy?'正在提交…':'加入发布队列'}<Icon name="send" size={14}/></button></div></section>
 </form>
}

function Jobs({platforms}:{platforms:Platform[]}) {
 const {data,error,loading,refresh}=useData(publishApi.jobs)
 const [busy,setBusy]=useState<number|null>(null),[notice,setNotice]=useState(''),[reset,setReset]=useState<Target|null>(null),[checked,setChecked]=useState(false),[detail,setDetail]=useState<number|null>(null)
 useEffect(()=>{const timer=window.setInterval(refresh,15000);return()=>clearInterval(timer)},[])
 const act=async(t:Target,force=false)=>{setBusy(t.id);setNotice('');try{if(force)await publishApi.reset(t.id);else await publishApi.retry(t.id);setReset(null);refresh()}catch(e){setNotice(message(e))}finally{setBusy(null)}}
 return <><section className="dashboard-card"><div className="portal-card-heading"><h3>发布任务</h3><button onClick={refresh} disabled={loading}>刷新</button></div>{(error||notice)&&<p className="ph-notice is-error" role="alert">{error||notice}</p>}{data?.jobs.map(j=><article className="ph-job-card" key={j.id}><div className="ph-job-row"><span><button className="ph-job-title" onClick={()=>setDetail(j.id)}>{j.title||'未命名内容'}</button><small>#{j.id} · {KIND[j.media_kind]||j.media_kind} · {time(j.created_at)}{j.scheduled_at&&` · 定时 ${time(j.scheduled_at)}`}</small></span><Status value={j.status}/></div><div className="ph-targets">{j.targets.map(t=><div key={t.id}><span><b>{platforms.find(p=>p.platform===t.platform)?.name||t.platform}</b><small>{t.account_label}</small></span><Status value={t.status}/>{t.result_url&&/^https?:\/\//i.test(t.result_url)&&<a href={t.result_url} target="_blank" rel="noopener noreferrer" aria-label="查看已发布作品"><Icon name="external" size={14}/></a>}{t.status==='failed'&&!t.submitted&&<button disabled={busy===t.id} onClick={()=>void act(t)}>重试</button>}{['needs_review','blocked'].includes(t.status)&&<button disabled={busy===t.id} onClick={()=>{setReset(t);setChecked(false)}}>核对处理</button>}{t.detail&&<p>{t.detail}</p>}</div>)}</div></article>)}{!loading&&!data?.jobs.length&&<Empty>还没有发布任务。</Empty>}</section>
 {detail!==null&&<JobDetail id={detail} onClose={()=>setDetail(null)}/>}
 {reset&&<Modal labelId="ph-reset-title" onClose={()=>setReset(null)} canClose={busy===null}><div className="p-6"><h2 id="ph-reset-title" className="text-lg font-medium">核对平台发布结果</h2><p className="mt-3 text-sm text-ink-soft">仅当你已确认平台上没有该内容时，才能重置此目标。重置后会再次进入发布队列。</p><label className="mt-5 flex items-start gap-3 text-sm"><input type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/>我已到平台核对，确认这条内容没有发布成功。</label>{notice&&<p role="alert" className="ph-notice is-error">{notice}</p>}<div className="ph-form-actions"><button className="ph-button" onClick={()=>setReset(null)} disabled={busy!==null}>取消</button><button className="ph-button primary" onClick={()=>void act(reset,true)} disabled={!checked||busy!==null}>确认并重新排队</button></div></div></Modal>}
 </>
}
function JobDetail({id,onClose}:{id:number;onClose:()=>void}) {
 const {data,error}=useData(()=>publishApi.job(id),[id])
 return <Modal labelId="ph-detail-title" onClose={onClose}><div className="p-6"><div className="portal-card-heading"><h2 id="ph-detail-title">任务 #{id} · 状态记录</h2><button onClick={onClose} aria-label="关闭任务详情"><Icon name="close"/></button></div>{error&&<p role="alert">{error}</p>}<p className="my-4 text-sm">{data?.job.title}</p><div className="ph-events">{data?.events.map((e,i)=><div key={i}><small>{time(e.at)}</small><Status value={e.to}/><p>{e.detail||'状态更新'}</p></div>)}{data&&!data.events.length&&<Empty>暂无状态变更记录。</Empty>}</div></div></Modal>
}

function Analytics({name}:{name:(id:string)=>string}) {
 const {data,error,loading,refresh}=useData(publishApi.metrics)
 return <><div className="ph-section-tools"><p>账号当前数据与近 7 天变化；不支持的指标显示为「—」。</p><button className="ph-button" onClick={refresh} disabled={loading}>刷新账号数据</button></div>{error&&<p role="alert" className="ph-notice is-error">{error}</p>}<div className="ph-account-grid">{data?.accounts.map(a=><section className="dashboard-card" key={`${a.platform}:${a.account_ref}`}><div className="ph-account-name"><span className="ph-account-avatar">{(a.label||'?').slice(0,1)}</span><div><h3>{a.label||a.account_ref}</h3><small>{name(a.platform)}</small></div></div><div className="ph-account-numbers"><div><small>粉丝</small><strong>{number(a.followers)}</strong><span>{a.fans_delta==null?'暂无变化数据':`近 7 天 ${a.fans_delta>=0?'+':''}${number(a.fans_delta)}`}</span></div><div><small>作品</small><strong>{number(a.works_count)}</strong></div></div>{a.error&&<p className="ph-muted">{a.error}</p>}</section>)}</div>{loading&&!data&&<Empty>正在读取账号数据…</Empty>}{data&&!data.accounts.length&&<Empty>暂无可统计的账号。先在账号矩阵中完成账号配置。</Empty>}</>
}
function Works({accounts,name,caps}:{accounts:Account[];name:(id:string)=>string;caps:Capabilities}) {
 const [key,setKey]=useState(''),[busy,setBusy]=useState(false),[notice,setNotice]=useState('')
 const selected=accounts.find(a=>`${a.platform}:${a.ref}`===key)
 const works=useData(()=>selected?publishApi.works(selected.platform,selected.ref):Promise.resolve({works:[]}),[key])
 const fields=[['views','播放'],['likes','点赞'],['comments','评论'],['collects','收藏'],['shares','分享']] as const
 const supported=(field:string)=>selected&&caps[selected.platform]?.fields.some(f=>f.key===field&&f.availability!=='unsupported')
 const sync=async()=>{if(!selected)return;setBusy(true);setNotice('');try{const result=await publishApi.sync(selected.ref);setNotice(`同步完成：读取 ${result.fetched} 条，新增 ${result.added} 条。`);works.refresh()}catch(e){setNotice(message(e))}finally{setBusy(false)}}
 return <><div className="ph-section-tools"><label className="ph-inline-label">发布账号<select value={key} onChange={e=>setKey(e.target.value)}><option value="">选择要查看的账号</option>{accounts.filter(a=>a.ref).map(a=><option key={`${a.platform}:${a.ref}`} value={`${a.platform}:${a.ref}`}>{name(a.platform)} · {a.label}</option>)}</select></label><div className="flex gap-2"><button className="ph-button" disabled={!selected||works.loading} onClick={works.refresh}>刷新</button><button className="ph-button primary" disabled={!selected||busy||!['douyin','xhs','kuaishou','shipinhao'].includes(selected.platform)} onClick={()=>void sync()}>{busy?'同步中…':'同步作品'}</button></div></div>{(notice||works.error)&&<p role="status" className="ph-notice">{notice||works.error}</p>}<section className="dashboard-card ph-table-wrap"><table className="ph-table"><thead><tr><th>作品</th><th>类型</th>{fields.map(([k,label])=><th key={k}>{label}</th>)}</tr></thead><tbody>{works.data?.works.map((w,i)=><tr key={w.remote_id||i}><td><b>{w.title||'未命名作品'}</b><small>{time(w.published_at||w.fetched_at)}</small></td><td>{KIND[w.media_kind]||w.media_kind}</td>{fields.map(([field])=><td key={field}>{supported(field)?number(w[field]):'—'}</td>)}</tr>)}</tbody></table>{!key&&<Empty>选择账号后查看作品表现。</Empty>}{key&&!works.loading&&!works.error&&!works.data?.works.length&&<Empty>还没有作品数据。支持的平台可点击「同步作品」。</Empty>}</section></>
}
function ReportPanel({onRead}:{onRead:(feedId:number,entryId?:number)=>void}) {
 const {data,error,loading,refresh}=useData<Reports>(publishApi.reports)
 const yesterday=new Date(Date.now()-86400000).toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'})
 const [day,setDay]=useState(yesterday),[busy,setBusy]=useState(false),[notice,setNotice]=useState('')
 const generate=async()=>{setBusy(true);setNotice('');try{const result=await publishApi.generateReport(day);setNotice(result.created?'报告已加入 InfoHub「运营日报」分组。':'这一天的日报已经存在。');refresh()}catch(e){setNotice(message(e))}finally{setBusy(false)}}
 return <><section className="collection-summary ph-report-intro"><div><p className="eyebrow">PUBLISHHUB → INFOHUB</p><h2>运营数据，也是一份值得读的报告。</h2><p>{data?.schedule||'每天 08:00（北京时间），生成前一天的报告'}，收入 InfoHub「{data?.folder||'运营日报'}」分组。</p></div><button className="ph-button primary" disabled={!data?.feed_id} onClick={()=>data?.feed_id&&onRead(data.feed_id)}>在 InfoHub 阅读 <Icon name="arrowUp" size={15}/></button></section><section className="dashboard-card"><div className="ph-section-tools"><label className="ph-inline-label">报告日期<input type="date" max={yesterday} value={day} onChange={e=>setDay(e.target.value)}/></label><button className="ph-button" onClick={()=>void generate()} disabled={busy||!day}>{busy?'生成中…':'生成日报'}</button></div>{(error||notice)&&<p className="ph-notice" role="status">{error||notice}</p>}{data?.reports.map(r=><button className="ph-job-row" key={r.id} onClick={()=>data.feed_id&&onRead(data.feed_id,r.id)}><span><b>{r.title}</b><small>{time(r.published_at)} · {r.is_read?'已读':'未读'}</small></span><Icon name="arrowUp" size={17}/></button>)}{!loading&&!data?.reports.length&&<Empty>还没有运营日报。可以先生成昨天的报告。</Empty>}</section></>
}
