import { useEffect, useRef, useState } from 'react'
import Icon, { type IconName } from './Icon'
import type { Selection } from './Sidebar'
import type { FeedKind } from '../lib/api'
import type { Mode, Theme } from '../lib/prefs'
import { hasPublishHub } from '../lib/extensions'
import { usePlugins } from '../lib/plugins'
// PublishHub 是可选模块（开源版没有），没装就不列。
export const WORKSPACES: {id:Mode;name:string;icon:IconName;description:string}[]=([
 {id:'infohub',name:'InfoHub',icon:'book',description:'阅读与信息'},
 {id:'createhub',name:'CreateHub',icon:'video',description:'内容制作'},
 {id:'publishhub',name:'PublishHub',icon:'send',description:'发布与运营'},
] as {id:Mode;name:string;icon:IconName;description:string}[]).filter(w=>w.id!=='publishhub'||hasPublishHub)
export default function WorkspaceLauncher({mode,theme,onMode,onSelect,onTheme,onSidebar,lastKind,hidden,painEnabled,admin=true,creator=true,agentOpen,onToggleAgent}:{mode:Mode;theme:Theme;onMode:(mode:Mode)=>void;onSelect:(selection:Selection)=>void;onTheme:()=>void;onSidebar:()=>void;lastKind:FeedKind|null;hidden:string[];painEnabled:boolean;admin?:boolean;creator?:boolean;agentOpen?:boolean;onToggleAgent?:()=>void}) {
 const [open,setOpen]=useState(false)
 const ref=useRef<HTMLDivElement>(null),trigger=useRef<HTMLButtonElement>(null)
 useEffect(()=>{if(!open)return;const pointer=(e:PointerEvent)=>{if(!ref.current?.contains(e.target as Node))setOpen(false)};const key=(e:KeyboardEvent)=>{if(e.key==='Escape'){setOpen(false);trigger.current?.focus()}};document.addEventListener('pointerdown',pointer);document.addEventListener('keydown',key);return()=>{document.removeEventListener('pointerdown',pointer);document.removeEventListener('keydown',key)}},[open])
 const plugins=usePlugins()
 const choose=(selection:Selection)=>{onSelect(selection);setOpen(false)}
 const allModules:{label:string;icon:IconName;target:Selection;id?:string}[]=[
  {label:'全部信息',icon:'inbox',target:{type:'all'}},
  {label:'信息总览',icon:'dashboard',target:{type:'home'}},
  {label:'每日日报',icon:'file',target:{type:'report'},id:'report'},
  {label:'我的收藏',icon:'star',target:{type:'starred'},id:'starred'},
  {label:'需求雷达',icon:'radar',target:{type:'demand-radar'},id:'demand-radar'},
  {label:'自动化',icon:'clock',target:{type:'automations'},id:'automations'},
  {label:'痛点雷达',icon:'radar',target:{type:'pain'},id:'pain'},
  {label:'来源类型',icon:'globe',target:{type:'kind',kind:lastKind||'rss'},id:'kinds'},
 ]
 // 插件化（2026-12-06）：日报、雷达、自动化是插件，启用且有权限才出现。
 const pluginOf:Record<string,string>={report:'daily_report','demand-radar':'demand_radar',automations:'automations',pain:'pain_radar'}
 const modules=allModules.filter(m=>!m.id||!pluginOf[m.id]||(plugins===null?admin:plugins.some(p=>p.id===pluginOf[m.id!])))
 // 非管理员：PublishHub 发布中台不出现（创作者的发布在 CreateHub 里）；没有会员的 CreateHub 带锁，点了弹会员页。
 const spaces=WORKSPACES.filter(w=>w.id!=='publishhub'||(plugins===null?admin:plugins.some(p=>p.id==='publishhub')))
 return <div className="workspace-launcher" ref={ref}>
  {onToggleAgent && (
   <button
    className={`workspace-ai-trigger ${agentOpen ? 'is-open' : ''}`}
    aria-label="AI 助手"
    title="打开 AI 助手：感知当前分组与文章，支持问答及调用 InfoHub 全部接口"
    aria-pressed={agentOpen}
    onClick={onToggleAgent}
   >
    <Icon name="sparkles" size={15} />
    <span>AI 助手</span>
   </button>
  )}
  <button ref={trigger} className={`workspace-launcher-trigger ${open?'is-open':''}`} aria-label="工作区与模块" title="工作区与模块" aria-expanded={open} aria-controls="workspace-launcher-panel" onClick={()=>setOpen(v=>!v)}><Icon name="dashboard" size={19}/></button>
  {open&&<section className="workspace-launcher-panel" id="workspace-launcher-panel" aria-label="工作区与模块">
   <p className="launcher-label">工作区</p><nav className="workspace-options" aria-label="切换工作区">{spaces.map(w=><button key={w.id} aria-current={mode===w.id?'page':undefined} onClick={()=>{onMode(w.id);setOpen(false)}}><Icon name={w.icon} size={21}/><b>{w.name}{!creator&&w.id!=='infohub'&&<Icon name="lock" size={12} className="workspace-lock"/>}</b><small>{!creator&&w.id!=='infohub'?'创作者会员':w.description}</small></button>)}</nav>
   <p className="launcher-label">阅读模块</p><nav className="reading-modules" aria-label="阅读模块">{modules.filter(m=>(!m.id||!hidden.includes(m.id))&&(m.id!=='pain'||painEnabled)).map(m=><button key={m.label} onClick={()=>choose(m.target)}><Icon name={m.icon} size={19}/>{m.label}</button>)}</nav>
   <div className="launcher-footer"><button onClick={()=>{onSidebar();setOpen(false)}}><Icon name="menu" size={16}/>分组导航</button><button onClick={onTheme}><Icon name={theme==='dark'?'sun':'moon'} size={16}/>切换明暗</button><button onClick={()=>choose({type:'create-settings',module:'ui'})} title="设置中心" aria-label="设置中心"><Icon name="settings" size={16}/></button></div>
  </section>}
 </div>
}
