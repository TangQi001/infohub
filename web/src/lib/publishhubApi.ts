import type { IconName } from '../components/Icon'
export const PUBLISH_PAGES = [
  {id:'overview', label:'发布总览', icon:'dashboard'},
  {id:'compose', label:'发布台', icon:'send'},
  {id:'jobs', label:'发布记录', icon:'clock'},
  {id:'workbuddy', label:'WorkBuddy 资产', icon:'panels'},
  {id:'analytics', label:'账号数据', icon:'activity'},
  {id:'works', label:'作品数据', icon:'panels'},
  {id:'accounts', label:'账号矩阵', icon:'shield'},
  {id:'platforms', label:'平台能力', icon:'globe'},
  {id:'reports', label:'运营日报', icon:'book'},
] as const satisfies readonly {id:string;label:string;icon:IconName}[]
export type PublishPage = typeof PUBLISH_PAGES[number]['id']
export function publishPage(raw: string | null | undefined): PublishPage {
  return PUBLISH_PAGES.some(p=>p.id===raw) ? raw as PublishPage : 'overview'
}
export interface Platform {platform:string;name:string;available:boolean;reason:string;capability?:{name:string;media_kinds:string[];title_max:number;desc_max:number;max_images:number;notes?:string;auth?:string}}
export interface Account {platform:string;ref:string;label:string;ready:boolean;ready_detail:string;source:string;avatar?:string}
export interface Target {id:number;platform:string;account_ref:string;account_label:string;status:string;detail:string;submitted:boolean;result_url:string;attempts:number}
export interface Job {id:number;title:string;desc:string;topics:string;media_kind:string;status:string;created_at:string;scheduled_at:string|null;targets:Target[]}
export interface MetricAccount {platform:string;account_ref:string;label:string;followers:number|null;works_count:number|null;fans_delta:number|null;error:string;trend:Record<string,unknown>[]}
export interface Work {remote_id:string;title:string;media_kind:string;url?:string;published_at?:string;fetched_at?:string;views?:number|null;likes?:number|null;comments?:number|null;collects?:number|null;shares?:number|null;status?:string}
export interface Reports {feed_id:number|null;folder:string;schedule:string;reports:{id:number;title:string;published_at:string;is_read:boolean}[]}
export interface LoginHint {kind:string;title:string;steps:string[];command:string;url:string}
export type Capabilities = Record<string,{supported:boolean;fields:{key:string;label:string;availability:string}[]}>

const BASE = `${import.meta.env.VITE_API_BASE ?? '/api'}/publishhub`
export async function request<T>(path:string, init?:RequestInit):Promise<T> {
 const response=await fetch(`${BASE}${path}`,{credentials:'include',...init,headers:init?.body instanceof FormData ? undefined : {'Content-Type':'application/json',...init?.headers}})
 if(!response.ok){let detail='请求失败';try{detail=(await response.json()).detail||detail}catch{/* Preserve the HTTP status when no JSON is returned. */}throw new Error(`${detail}（${response.status}）`)}
 return response.json() as Promise<T>
}
export const publishApi={
 platforms:()=>request<{platforms:Platform[]}>('/platforms'),
 accounts:()=>request<{accounts:Account[]}>('/accounts'),
 jobs:()=>request<{jobs:Job[]}>('/jobs?limit=200'),
 job:(id:number)=>request<{job:Job;targets:Target[];events:{target_id:number;from:string;to:string;detail:string;at:string}[]}>(`/jobs/${id}`),
 capabilities:()=>request<{platforms:Capabilities}>('/metrics/capabilities'),
 metrics:()=>request<{accounts:MetricAccount[]}>('/metrics/overview?days=7'),
 works:(platform:string,ref:string)=>request<{works:Work[]}>(`/metrics/works?${new URLSearchParams({platform,account_ref:ref,limit:'100'})}`),
 sync:(ref:string)=>request<{fetched:number;added:number}>(`/metrics/sync?account_id=${encodeURIComponent(ref)}`,{method:'POST'}),
 upload:(files:File[])=>{const body=new FormData();files.forEach(f=>body.append('files',f));return request<{files:{path:string;name:string}[]}>('/upload',{method:'POST',body})},
 createJob:(body:unknown)=>request<{id:number}>('/jobs',{method:'POST',body:JSON.stringify(body)}),
 retry:(id:number)=>request(`/targets/${id}/retry`,{method:'POST'}),
 reset:(id:number)=>request(`/targets/${id}/reset`,{method:'POST',body:JSON.stringify({confirm_submitted:true})}),
 reports:()=>request<Reports>('/reports'),
 generateReport:(day:string)=>request<{entry_id:number;feed_id:number;created:boolean}>('/reports/generate',{method:'POST',body:JSON.stringify({day})}),

 startBrowserLogin:(platform:string,accountId?:number)=>request<{task_id:string}>('/accounts/browser-login',{method:'POST',body:JSON.stringify({platform,account_id:accountId??null})}),
 browserLoginState:(task:string)=>request<{status:string;hint?:string;error?:string;image?:string;width?:number;height?:number}>(`/accounts/browser-login/${task}`),
 browserLoginInput:(task:string,body:unknown)=>request(`/accounts/browser-login/${task}/input`,{method:'POST',body:JSON.stringify(body)}),
 cancelBrowserLogin:(task:string)=>request(`/accounts/browser-login/${task}/cancel`,{method:'POST'}),
 loginHint:(platform:string,ref:string)=>request<LoginHint>('/accounts/login-hint',{method:'POST',body:JSON.stringify({platform,ref})}),
 addAccount:(platform:string,ref:string,label:string)=>request<{id:number}>('/accounts',{method:'POST',body:JSON.stringify({platform,ref,label})}),
}
export const STATUS:Record<string,string>={draft:'草稿',queued:'排队中',running:'执行中',pending:'平台处理中',ready:'已上线',done:'已完成',partial:'部分成功',failed:'失败',blocked:'需处理',needs_review:'待核对',canceled:'已取消'}
export const KIND:Record<string,string>={video:'视频',images:'图文',text:'文字'}
export const number=(value:number|null|undefined)=>value==null?'—':value.toLocaleString('zh-CN')
export const time=(value:string|null|undefined)=>value?new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'—'
