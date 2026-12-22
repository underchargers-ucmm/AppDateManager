import React, {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AllAiWorkspace} from '../../src/all-ai-workspace';
import {AiWorkspace} from '../../src/ai-workspace';
import {McpPermissions} from '../../src/mcp-permissions';
import {AllDevelopmentAccess} from '../../src/development-access';
import {blank} from '../../src/adm';
import '../../src/style.css';

const projects = [{...blank,id:'a',name:'TRIF'},{...blank,id:'b',name:'TSKR'}];
const config={enabled:true,browser_enabled:true,browser_profile:'Profile 3',review_mode:'chat',chat_send_enabled:true,daily_limit:12,rules:'QA only',revision:1};
const workspaces=Object.fromEntries(projects.map((p,i)=>[p.id,{config:{...config,rules:i?'Other QA rule':'QA only',chat_url:'https://chatgpt.com/c/'+(i?'22222222-2222-4222-8222-222222222222':'11111111-1111-4111-8111-111111111111')},requests:[{project:p.id,request_id:'same',request_sha256:'synthetic',state:'awaiting_chat',created:1797898120,policy_current:true,request:{kind:'qa_plan',question:'Question for '+p.name,evidence:'synthetic',requires_owner:false}}],codex_available:true}]));
const mcp={revision:1,available:true,attached:true,legacy_projects:[],legacy_operations:[],projects:{a:['read','build'],b:['read']},routine:['read'],approval:['release','ask_ai_supervisor','read_ai_supervisor','send_ai_chat_prompt','submit_ai_decision'],available_operations:['read','build','release','ask_ai_supervisor','read_ai_supervisor','send_ai_chat_prompt','submit_ai_decision'],new_operations:[],service_running:true,verified_since_restart:true};
const access=Object.fromEntries(projects.map(p=>[p.id,{profile:p.id==='a'?'read_only':'standard_development',revision:1,automatic:[],requires_separate_grant:[],consequential:[],profile_operations:{},interactive_platform:true}]));
const reviews=[{id:'review1',project:'a',scope:'*',kind:'permissions',profile:'homebrew-arm',state:'pending',created:1797898120,expires:1797998120,review_digest:'synthetic-review',before:{projects:{a:'TRIF',b:'TSKR'},grants:{a:['read'],b:['read']}},after:{projects:{a:'TRIF',b:'TSKR'},grants:{a:['read','build'],b:['read','build']}}}];
(window as any).__fixture={workspaces,mcp,access,reviews,calls:[],selected:''};
(window as any).__TAURI_INTERNALS__={invoke:async(_cmd,{action,data})=>{
 const f=(window as any).__fixture;f.calls.push({action,data});
 if(action==='ai_bridge_status')return structuredClone(workspaces[data.project]);
 if(action==='ai_bridge_browser_profiles')return [{id:'Profile 3',name:'IT'}];
 if(action==='ai_bridge_configure_all'){for(const id of Object.keys(workspaces)){const w=workspaces[id];const defaults={...w.shared?.defaults,...data.changes};w.shared={defaults,revision:(w.shared?.revision??0)+1,overrides:w.shared?.overrides??[]};for(const [key,val] of Object.entries(defaults)){if(!w.shared.overrides.includes(key))w.config[key]=val;}w.config.revision++;}return true;}
 if(action==='ai_bridge_configure'){const w=workspaces[data.project];for(const [key,val] of Object.entries(data)){if(key in w.config && key!=='revision' && w.config[key]!==val){w.config[key]=val;if(key in (w.shared?.defaults??{}))w.shared.overrides=[...new Set([...w.shared.overrides,key])];}}w.config.revision++;return w.config;}
 if(action==='ai_bridge_inherit'){const w=workspaces[data.project];Object.assign(w.config,w.shared.defaults);w.shared.overrides=[];w.config.revision++;return w.config;}
 if(action==='browser_status')return {enabled:false,origin:null,runtime_present:false,runs:[]};
 if(action==='mcp_permissions_status')return structuredClone(mcp);
 if(action==='admin_settings_reviews')return structuredClone(reviews);
 if(action==='admin_settings_decide'){const row=reviews.find(r=>r.id===data.id);if(!row||row.state!=='pending'||data.review_digest!==row.review_digest)throw Error('Stale review');await new Promise(r=>setTimeout(r,200));row.state=data.approved?'applied':'rejected';return structuredClone(row);}
 if(action==='admin_diagnostic_logs')return data.source?{source:data.source,generation:'synthetic',output:'dns_resolution_failure (synthetic)',next_offset:100,size:100,eof:true}:{sources:[{source:'tunnel_stderr',available:true,size:100}]};
 if(action==='ai_bridge_setup_sessions'){
   if(!data.confirmed||data.permission_revision!==mcp.revision)throw Error('Unreviewed or stale setup');
   for(const [id,session] of Object.entries(data.sessions)){const w=workspaces[id];if(w.config.revision!==session.revision)throw Error('Stale setup');w.config.chat_url=session.chat_url;w.config.chat_send_enabled=true;w.config.revision++;mcp.projects[id]=[...new Set([...mcp.projects[id],'ask_ai_supervisor','read_ai_supervisor','send_ai_chat_prompt','submit_ai_decision'])];}mcp.revision++;return true;
 }

 if(action==='mcp_permissions_save'){
   mcp.shared??={defaults:{},overrides:{}};
   if(data.scope==='*'){Object.assign(mcp.shared.defaults,data.changes);for(const id of data.project_ids){const ops=new Set(mcp.projects[id]??[]);const values={...mcp.shared.defaults,...mcp.shared.overrides[id]};if(values['@member']===false){delete mcp.projects[id];continue;}for(const [op,on] of Object.entries(values)){if(op!=='@member'){if(on)ops.add(op);else ops.delete(op);}}mcp.projects[id]=[...ops];}}
   else if(data.inherit){mcp.projects[data.scope]=Object.keys(mcp.shared.defaults).filter(k=>k!=='@member'&&mcp.shared.defaults[k]);delete mcp.shared.overrides[data.scope];}
   else {const before=mcp.projects[data.scope]??[];const after=data.projects[data.scope]??[];const o=mcp.shared.overrides[data.scope]??{};for(const op of mcp.available_operations){if(before.includes(op)!==after.includes(op)){if(after.includes(op)===mcp.shared.defaults[op])delete o[op];else o[op]=after.includes(op);}}mcp.shared.overrides[data.scope]=o;mcp.projects[data.scope]=after;}
   mcp.revision++;return true;
 }
 if(action==='project_access')return structuredClone(access[data.project]);
 if(action==='save_all_project_access'){for(const id of Object.keys(access)){access[id].profile=data.profile;access[id].revision++;}return structuredClone(access);}
 if(action==='host_access_status')return {enabled:false,revision:1,registered:{},roots:[],terminal_mode:'visible'};
 if(action==='host_terminal_sessions')return [];
 if(action==='host_maintenance_status')return {state:{state:'idle'},log:{output:''}};
 if(action==='host_file_status')return {roots:[],plans:[]};
 throw Error(action);
}};
function Fixture(){const [page,setPage]=useState('ai');const [selected,setSelected]=useState('');return <main className="workspace-main"><div className="actions"><button onClick={()=>{setSelected('');setPage('ai');}}>AI</button><button onClick={()=>setPage('mcp')}>MCP</button><button onClick={()=>setPage('access')}>Access</button></div>
{page==='ai'&&(selected?<AiWorkspace key={selected} project={projects.find(p=>p.id===selected)!}/>:<AllAiWorkspace projects={projects} choose={setSelected}/>)}
{page==='mcp'&&<McpPermissions projects={projects}/>}
{page==='access'&&<AllDevelopmentAccess projects={projects}/>}</main>;}
createRoot(document.getElementById('root')).render(<Fixture/>);
