import React, {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AllAiWorkspace} from '../../src/all-ai-workspace';
import {McpPermissions} from '../../src/mcp-permissions';
import {AllDevelopmentAccess} from '../../src/development-access';
import {blank} from '../../src/adm';
import '../../src/style.css';

const projects = [{...blank,id:'a',name:'TRIF'},{...blank,id:'b',name:'TSKR'}];
const config={enabled:true,browser_enabled:true,browser_profile:'Profile 3',review_mode:'chat',chat_send_enabled:true,daily_limit:12,rules:'QA only',revision:1};
const workspaces=Object.fromEntries(projects.map((p,i)=>[p.id,{config:{...config,rules:i?'Other QA rule':'QA only',chat_url:'https://chatgpt.com/c/'+(i?'22222222-2222-4222-8222-222222222222':'11111111-1111-4111-8111-111111111111')},requests:[{project:p.id,request_id:'same',request_sha256:'synthetic',state:'awaiting_chat',created:1797898120,policy_current:true,request:{kind:'qa_plan',question:'Question for '+p.name,evidence:'synthetic',requires_owner:false}}],codex_available:true}]));
const mcp={revision:1,available:true,attached:true,legacy_projects:[],legacy_operations:[],projects:{a:['read','build'],b:['read']},routine:['read'],approval:['release'],available_operations:['read','build','release'],new_operations:[],service_running:true,verified_since_restart:true};
const access=Object.fromEntries(projects.map(p=>[p.id,{profile:p.id==='a'?'read_only':'standard_development',revision:1,automatic:[],requires_separate_grant:[],consequential:[],profile_operations:{},interactive_platform:true}]));
(window as any).__fixture={workspaces,mcp,access,calls:[],selected:''};
(window as any).__TAURI_INTERNALS__={invoke:async(_cmd,{action,data})=>{
 const f=(window as any).__fixture;f.calls.push({action,data});
 if(action==='ai_bridge_status')return structuredClone(workspaces[data.project]);
 if(action==='ai_bridge_browser_profiles')return [{id:'Profile 3',name:'IT'}];
 if(action==='ai_bridge_configure_all'){for(const id of Object.keys(workspaces)){Object.assign(workspaces[id].config,data.changes);workspaces[id].config.revision++;}return true;}
 if(action==='mcp_permissions_status')return structuredClone(mcp);
 if(action==='mcp_permissions_save'){mcp.projects=structuredClone(data.projects);mcp.revision++;return true;}
 if(action==='project_access')return structuredClone(access[data.project]);
 if(action==='save_all_project_access'){for(const id of Object.keys(access)){access[id].profile=data.profile;access[id].revision++;}return structuredClone(access);}
 if(action==='host_access_status')return {enabled:false,revision:1,registered:{},roots:[],terminal_mode:'visible'};
 if(action==='host_terminal_sessions')return [];
 if(action==='host_maintenance_status')return {state:{state:'idle'},log:{output:''}};
 if(action==='host_file_status')return {roots:[],plans:[]};
 throw Error(action);
}};
function Fixture(){const [page,setPage]=useState('ai');return <main className="workspace-main"><div className="actions"><button onClick={()=>setPage('ai')}>AI</button><button onClick={()=>setPage('mcp')}>MCP</button><button onClick={()=>setPage('access')}>Access</button></div>
{page==='ai'&&<AllAiWorkspace projects={projects} choose={id=>{(window as any).__fixture.selected=id;}}/>}
{page==='mcp'&&<McpPermissions projects={projects}/>}
{page==='access'&&<AllDevelopmentAccess projects={projects}/>}</main>;}
createRoot(document.getElementById('root')).render(<Fixture/>);
