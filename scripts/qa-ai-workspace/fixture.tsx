// Synthetic UI fixture, never calls the actual ADM worker.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {AiWorkspace} from '../../src/ai-workspace';
import {blank} from '../../src/adm';
import '../../src/style.css';
const config={enabled:true,browser_enabled:true,browser_profile:'Profile 3',review_mode:'chat',chat_url:'https://chatgpt.com/c/11111111-1111-4111-8111-111111111111',chat_send_enabled:false,daily_limit:12,rules:'ADM builds and synthetic QA only. Hosted changes require owner approval.',revision:1};
const request=(id,state,question,response?)=>({project:'fixture',request_id:id,request_sha256:'fake',state,created:1797898120,policy_current:true,request:{kind:'qa_plan',question,evidence:'Synthetic QA fixture only',requires_owner:state==='deferred',sha:'fc041bead7aa60a45ae08c9ed0f3872026a0e5c2'},response,...(state==='awaiting_chat'?{chat_prompt:'Synthetic prepared prompt',chat_url:config.chat_url}:{})});
const requests=[request('a','awaiting_chat','Which local layout regression should Claude test next?'),request('b','deferred','Apply a hosted migration after the QA dry-run?',{recommendation:'defer_owner',reason:'Requires owner review.',next_safe_steps:['Continue independent tests.']}),request('c','answered','Retest the calendar layout on the smaller emulator?',{recommendation:'proceed_within_scope',reason:'Use the assigned synthetic QA device.',next_safe_steps:['Record the evidence.']})];
let state=JSON.parse(sessionStorage.getItem('fixture-state')||'null')||{config,requests,codex_available:true};
(window as any).__fixture={state,calls:[],fail:false};
(window as any).__TAURI_INTERNALS__={invoke:async(_cmd,{action,data})=>{
 const fixture=(window as any).__fixture;
 fixture.calls.push({action,data});
 if(action==='ai_bridge_status')return structuredClone(state);
 if(action==='ai_bridge_browser_profiles')return [{id:'Profile 3',name:'IT'},{id:'Default',name:'Personal'}];
 if(action==='ai_bridge_configure'){if(fixture.fail)throw Error('Synthetic save failure');await new Promise(r=>setTimeout(r,250));state.config={...data,revision:state.config.revision+1};delete state.config.project;delete state.config.confirmed;delete state.config.as_override;sessionStorage.setItem('fixture-state',JSON.stringify(state));return state.config;}
 if(action==='ai_bridge_owner_note'){const row=state.requests.find(r=>r.request_id===data.request_id);row.state='owner_reviewed';row.response={recommendation:'owner_reviewed',reason:data.instruction,next_safe_steps:[]};sessionStorage.setItem('fixture-state',JSON.stringify(state));return row;}
 if(action==='browser_status')return {enabled:false,origin:null,runtime_present:false,runs:[]};
 if(action==='ai_bridge_browser')return {launch_requested:true};
 throw Error(action);
}};
createRoot(document.getElementById('root')).render(<main className="workspace-main"><header className="page-header"><div className="page-heading"><h1>AI Workspace</h1><p>Review QA questions and open the project browser.</p></div></header><AiWorkspace project={{...blank,id:'fixture',name:'TRIF'}}/></main>);
