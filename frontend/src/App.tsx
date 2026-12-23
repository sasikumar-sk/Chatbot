import { useEffect, useState } from 'react'
import axios from 'axios'
import { Bot, ChevronLeft, Database, Plus, Search, ClipboardList, Workflow, ShieldCheck, Boxes, PlugZap, GitBranch, Bell, BarChart3, ScrollText, Settings, PanelLeftClose, Send, CheckCircle2 } from 'lucide-react'

const API = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
const api = axios.create({baseURL:API})

const nav = [
 ['AI Assistant',Bot],['My Requests',ClipboardList],['Dataset Discovery',Search],['New Dataset Onboarding',Plus],['Existing Dataset Remediation',Workflow],
 ['Metadata Remediation',Workflow],['Dataset Catalogue',Database],['Metadata Management',Database],['Business Glossary',Boxes],
 ['Ownership & Stewardship',ShieldCheck],['Governance Assessment',ShieldCheck],['Lineage Explorer',GitBranch],
 ['Data Quality Evidence',CheckCircle2],['Approval Centre',CheckCircle2],['Readiness Assessment',ShieldCheck],
 ['Integration Centre',PlugZap],['Notifications',Bell],['Reports & Analytics',BarChart3],['Audit History',ScrollText],
 ['Administration & Settings',Settings]
] as const

type DataResponse={data:any}
type Message={role:string,content:string,structured_response?:any}

async function get(path:string){return (await api.get(path)).data.data}

export default function App(){
 const initialPage=new URLSearchParams(window.location.search).get('page')
 const initialActive=(initialPage && nav.some(([label])=>label===initialPage)?initialPage:'AI Assistant') as string
 const [active,setActive]=useState(initialActive); const [collapsed,setCollapsed]=useState(false)
 const [conversation,setConversation]=useState<string>(); const [messages,setMessages]=useState<Message[]>([])
 const [input,setInput]=useState(''); const [busy,setBusy]=useState(false); const [pageData,setPageData]=useState<any>(null)
 function navigate(label:string){
   if(label==='AI Assistant'||label==='Dataset Discovery'){
     setActive(label)
     return
   }
   const url=`${window.location.origin}/?page=${encodeURIComponent(label)}`
   window.open(url,'_blank','noopener,noreferrer')
 }
 useEffect(()=>{if(active==='AI Assistant')return; loadPage(active)},[active])
 async function loadPage(name:string){
   try{
    if(name==='Dataset Discovery'||name==='Dataset Catalogue') setPageData(await get('/api/datasets'))
    else if(name==='New Dataset Onboarding') setPageData((await get('/api/workflows')).filter((w:any)=>w.type==='Onboarding'))
    else if(name==='Existing Dataset Remediation') setPageData((await get('/api/workflows')).filter((w:any)=>w.type==='Remediation'))
    else if(name==='Approvals & Tasks'||name==='Approval Centre') setPageData(await get('/api/approvals'))
    else if(name==='Integration Centre') setPageData(await get('/api/integrations'))
    else if(name==='Notifications') setPageData(await get('/api/notifications'))
    else if(name==='Audit & Activity'||name==='Audit History') setPageData(await get('/api/audit'))
       else if(name==='Reports'||name==='Reports & Analytics') setPageData(await get('/api/reports'))
    else if(name==='My Requests') setPageData(await get('/api/requests'))
    else if(name==='Metadata Management') setPageData(await get('/api/metadata'))
    else if(name==='Business Glossary') setPageData(await get('/api/glossary'))
    else if(name==='Ownership & Stewardship') setPageData(await get('/api/ownership'))
    else if(name==='Governance Assessment') setPageData(await get('/api/governance'))
    else if(name==='Lineage Explorer') setPageData(await get('/api/lineage'))
    else if(name==='Data Quality Evidence') setPageData(await get('/api/dq'))
    else if(name==='Readiness Assessment') setPageData(await get('/api/datasets'))
    else if(name==='Metadata Remediation') setPageData(await get('/api/metadata/gaps'))
    else setPageData({notice:'This workspace is connected to the local agent services. Use AI Assistant for governed workflow actions.'})
   }catch{setPageData({error:'Backend unavailable. Start FastAPI on port 8000.'})}
 }
 async function send(text:string){
  if(!text.trim())return
  setBusy(true); setMessages(m=>[...m,{role:'user',content:text}])
  try{
   const r=(await api.post('/api/chat/message',{conversation_id:conversation,message:text,user_id:'alex.morgan',context:{}})).data.data
   setConversation(r.conversation_id)
   setMessages(m=>[...m,{role:'assistant',content:r.assistant_message,structured_response:r.structured_response}])
  }catch{setMessages(m=>[...m,{role:'assistant',content:'The backend is unavailable. Please start FastAPI and try again.'}])}
  setBusy(false); setInput('')
 }
 async function approve(id:string,status:'approve'|'reject'){
  await api.post(`/api/approvals/${id}/${status}`)
  setPageData(await get('/api/approvals'))
 }
 async function advanceWorkflow(id:string){
  await api.post(`/api/workflows/${id}/advance`)
  setPageData(await get('/api/workflows'))
 }
 return <div className="app">
  <aside className={collapsed?'sidebar collapsed':'sidebar'}>
   <div className="brand"><div className="brandMark">TA</div>{!collapsed&&<div><b>Takeda</b><small>Data Product Agent</small></div>}</div>
   <button className="collapse" onClick={()=>setCollapsed(!collapsed)} title="Collapse sidebar"><ChevronLeft size={18}/></button>
   <nav>{nav.map(([label,Icon])=> <button key={label} className={active===label?'nav active':'nav'} title={collapsed?label:undefined} onClick={()=>navigate(label)}><Icon size={18}/>{!collapsed&&<span>{label}</span>}</button>)}</nav>
   <div className="user">{!collapsed&&<><div className="avatar">AM</div><div><b>Alex Morgan</b><small>Data Steward</small></div></>}</div>
  </aside>
  <main>{active==='AI Assistant'?<Chat messages={messages} input={input} setInput={setInput} send={send} busy={busy} openPage={setActive}/>:<Page title={active} data={pageData} onApprove={approve} onAdvance={advanceWorkflow} onNavigate={setActive} openChat={()=>setActive('AI Assistant')}/>}</main>
 </div>
}

function Chat({messages,input,setInput,send,busy,openPage}:{messages:Message[],input:string,setInput:(v:string)=>void,send:(v:string)=>void,busy:boolean,openPage:(page:string)=>void}){
 return <div className="chatShell">
  <header className="topbar"><div><h1>AI Assistant</h1><span>Enterprise data onboarding & governance</span></div><div className="status"><i></i> Backend ready</div></header>
  {messages.length===0?<div className="welcome">
   <div className="heroIcon"><Bot size={30}/></div><h2>How can I help you today?</h2><p>I can help discover datasets, onboard products, remediate metadata, and manage governance.</p>
   <div className="suggestions">
    {    ['Discover datasets','I want to onboard Customer Master','Show existing metadata gaps','Show approvals'].map(s=><button key={s} onClick={()=>send(s)}>{s}</button>)}
   </div>
  </div>:<div className="messages">{messages.map((m,i)=><div key={i} className={'message '+m.role}><div className="bubble">{m.content}{m.structured_response?.discovery&&<DiscoveryView discovery={m.structured_response.discovery}/>} {m.structured_response?.workflow&&<WorkflowCard workflow={m.structured_response.workflow} send={send} openPage={openPage}/>} {m.structured_response?.datasets&&!m.structured_response?.discovery&&<DatasetCards datasets={m.structured_response.datasets}/>}</div></div>)}</div>}
  {busy&&<div className="typing">Agent is working…</div>}
  <div className="composer"><button className="attach">+</button><input value={input} onChange={e=>setInput(e.target.value)} onKeyDown={e=>e.key==='Enter'&&send(input)} placeholder="Ask about datasets, onboarding, governance…"/><button className="send" onClick={()=>send(input)} disabled={busy}><Send size={18}/></button></div>
 </div>
}

function DatasetCards({datasets}:{datasets:any[]}){
 return <div className="cards">{datasets.map(d=><div className="datasetCard" key={d.id}><div><b>{d.name}</b><span>{d.id}</span></div><small>{d.table}</small><em>{d.status}</em></div>)}</div>
}

function DiscoveryView({discovery}:{discovery:any}){
 return <div className="discoveryView">
  <div className="discoveryOverall">Overall: <b>{discovery.overall_result}</b></div>
  <div className="discoveryColumns">
   <section><h3>CDGC (governed view)</h3>{discovery.cdgc?.length?discovery.cdgc.map((m:any)=><div className="match" key={m.asset_id}><b>{m.name}</b><small>ID: {m.asset_id} · {m.match_type} · {m.score}%</small><small>Domain: {m.metadata_references?.domain||'—'} · Owner: {m.metadata_references?.owner||'—'}</small></div>):<p>No governed match</p>}</section>
   <section><h3>Unity Catalog (Databricks view)</h3>{discovery.unity_catalog?.length?discovery.unity_catalog.map((m:any)=><div className="match" key={m.full_name}><b>{m.name}</b><small>{m.full_name} · {m.match_type} · {m.score}%</small><small>Columns: {m.technical_metadata?.columns?.map((c:any)=>c.name).join(', ')||'—'}</small></div>):<p>No Databricks match</p>}</section>
  </div>
  <small className="simulated">{discovery.disclaimer}</small>
 </div>
}

function WorkflowCard({workflow,send,openPage}:{workflow:any,send:(text:string)=>void,openPage:(page:string)=>void}){
 const [cat03,setCat03]=useState<any>(null)
 async function runCat03(){
  const fullName=workflow.dataset_name==='Customer Master'?'enterprise.customer_master':
    `enterprise.${workflow.dataset_name.toLowerCase().replace(/[^a-z0-9]+/g,'_')}`
  const response=await api.post('/api/capabilities/CAT-03/execute',{unity_full_name:fullName,scenario:'covered_completed'})
  setCat03(response.data.data.result)
 }
 return <div className="workflowCard">
  <div><b>{workflow.type} · {workflow.dataset_name}</b><span>{workflow.status}</span></div>
  <small>Stage: {workflow.stage} · Readiness: {workflow.readiness||'—'}</small>
  {workflow.next_action&&<small className="nextAction">Next: {workflow.next_action}</small>}
  <div className="workflowStages">{(workflow.history||[]).map((h:any,i:number)=><span key={i}>{h.stage}</span>)}</div>
  <div className="workflowActions">
   {workflow.type==='Onboarding'&&<button onClick={runCat03}>Run CAT-03 scan</button>}
   {workflow.status==='Pending approval'?
    <button onClick={()=>openPage('Approval Centre')}>Open Approval Centre</button>:
    workflow.status!=='Completed'&&<button onClick={()=>send('continue')}>Continue next step</button>}
   <button className="secondary" onClick={()=>openPage(workflow.type==='Remediation'?'Existing Dataset Remediation':'New Dataset Onboarding')}>Open workflow</button>
  </div>
  {cat03&&<div className="cat03Result">
   <b>CAT-03 · {cat03.overall}</b>
   <small>Source: {cat03.catalog_source?.name||'None'} · Job: {cat03.job?.status||'Not started'}</small>
   {cat03.asset&&<small>CDGC asset: {cat03.asset.cdgc_asset_id} · Unity: {cat03.asset.unity_full_name}</small>}
  </div>}
 </div>
}

function Page({title,data,onApprove,onAdvance,onNavigate,openChat}:{title:string,data:any,onApprove:(id:string,status:'approve'|'reject')=>void,onAdvance:(id:string)=>void,onNavigate:(page:string)=>void,openChat:()=>void}){
 const approvals=Array.isArray(data)&&data[0]?.type
 return <div className="page"><header className="topbar"><div><h1>{title}</h1><span>Takeda Data Product Agent</span></div><button className="chatButton" onClick={openChat}><Bot size={16}/> Open AI Assistant</button></header>
 <div className="pageContent">
  {data?.error?<div className="error">{data.error}</div>:!data?<div className="loading">Loading…</div>:data.notice?<div className="info">{data.notice}</div>:typeof data==='object'&&!Array.isArray(data)?<pre>{JSON.stringify(data,null,2)}</pre>:(
   <div className="table">
    {title==='Integration Centre'&&data.map((i:any)=><div className="row" key={i.name}><div><b>{i.name}</b><small>{i.description}</small></div><span className="badge">SIMULATED</span><span>{i.status}</span></div>)}
    {(title==='Approvals & Tasks'||title==='Approval Centre')&&data.map((a:any)=><div className="row approval" key={a.id}><div><b>{a.dataset_name}</b><small>{a.summary}</small></div><span>{a.status}</span>{a.status==='Pending'&&<div><button onClick={()=>onApprove(a.id,'approve')}>Approve</button><button className="danger" onClick={()=>onApprove(a.id,'reject')}>Reject</button></div>}</div>)}
    {(title==='Dataset Discovery'||title==='Dataset Catalogue')&&data.map((d:any)=><div className="row" key={d.id}><div><b>{d.name}</b><small>{d.table}</small></div><span>{d.domain}</span><em>{d.status}</em></div>)}
    {(title==='New Dataset Onboarding'||title==='Existing Dataset Remediation'||title==='Metadata Remediation')&&data.map((w:any)=><div className="row workflowRow" key={w.id}><div><b>{w.dataset_name}</b><small>{w.id} · {w.type} · Stage: {w.stage}</small>{w.next_action&&<small className="nextAction">Next: {w.next_action}</small>}</div><span>{w.status}</span><div className="rowActions">{w.status==='Pending approval'?<button onClick={()=>onNavigate('Approval Centre')}>Open approval</button>:w.status!=='Completed'&&<button onClick={()=>onAdvance(w.id)}>Advance</button>}<button className="secondary" onClick={openChat}>Open AI Assistant</button></div></div>)}
    {!['Integration Centre','Approvals & Tasks','Approval Centre','Dataset Discovery','Dataset Catalogue','New Dataset Onboarding','Existing Dataset Remediation','Metadata Remediation'].includes(title)&&data.map((x:any,i:number)=><div className="row" key={i}><div><b>{x.title||x.name||x.id||'Record'}</b><small>{x.message||x.description||x.dataset_name||x.action||''}</small></div><span>{x.status||x.severity||''}</span></div>)}
   </div>
  )}
 </div></div>
}
