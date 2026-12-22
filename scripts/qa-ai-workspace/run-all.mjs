// macOS regression: loopback Vite and a fresh headless Chrome profile, synthetic data only.
// Run from repository root: node scripts/qa-ai-workspace/run.mjs
import {createServer} from 'vite';
import {spawn} from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
const tmp=await fs.mkdtemp(path.join(os.tmpdir(),'adm-ui-chrome-'));
let server,chrome,ws;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
try{
 server=await createServer({logLevel:'error',server:{host:'127.0.0.1',port:0,strictPort:true}});
 await server.listen();
 const port=server.httpServer.address().port;
 chrome=spawn(process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[...(process.env.CHROME_ARGS?.split(' ') ?? []),'--headless','--disable-gpu','--disable-background-networking','--no-first-run','--no-default-browser-check','--remote-debugging-port=0','--user-data-dir='+tmp,'http://127.0.0.1:'+port+'/scripts/qa-ai-workspace/all.html'],{stdio:'ignore'});
 let ep;for(let i=0;i<60;i++){try{ep=(await fs.readFile(path.join(tmp,'DevToolsActivePort'),'utf8')).split('\n')[0];break}catch{await pause(200)}}
 if(!ep)throw Error('No fixture DevTools port');
 let tab;for(let i=0;i<60;i++){tab=(await (await fetch('http://127.0.0.1:'+ep+'/json/list')).json()).find(t=>t.type==='page' && t.url.includes('/scripts/qa-ai-workspace/'));if(tab){await pause(800);break;}await pause(200)}
 ws=new WebSocket(tab.webSocketDebuggerUrl);
 await new Promise((r,j)=>{ws.addEventListener('open',r,{once:true});ws.addEventListener('error',j,{once:true})});
 let seq=0;const pending=new Map();
 ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(pending.has(m.id)){const {r,j}=pending.get(m.id);pending.delete(m.id);m.error?j(Error(m.error.message)):r(m.result)}});
 const call=(method,params={})=>new Promise((r,j)=>{const id=++seq;pending.set(id,{r,j});ws.send(JSON.stringify({id,method,params}))});
 const ev=async expression=>{const res=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(res.exceptionDetails)throw Error(JSON.stringify(res.exceptionDetails));return res.result.value};
 console.log('Target type',tab.type);await call('Page.enable');
 await call('Emulation.setDeviceMetricsOverride',{width:1100,height:900,deviceScaleFactor:1,mobile:false});
 for(let i=0;i<40;i++){if(await ev("document.body.innerText.includes('Question for TRIF')"))break;await pause(250);}
 if(!await ev("document.body.innerText.includes('Question for TRIF')"))throw Error('fixture failed to render');
 const shot=await call('Page.captureScreenshot',{format:'jpeg',quality:70,captureBeyondViewport:false});
 await fs.writeFile('/tmp/adm-ai-shared.jpg',Buffer.from(shot.data,'base64'));
 console.log('Screenshot captured; content width',await ev('document.documentElement.scrollWidth'));
 const assert=(value,message)=>{if(!value)throw Error(message);};
 const wait=async expression=>{for(let i=0;i<50;i++){if(await ev(expression))return;await pause(60)}throw Error('Timed out: '+expression)};
 const click=async (button,scope='document')=>{
   const point=await ev(`(()=>{const e=Array.from(${scope}.querySelectorAll('button')).find(b=>b.textContent.trim()===${JSON.stringify(button)});if(!e||e.disabled)throw Error('Unavailable '+${JSON.stringify(button)});e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
   await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
   await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
   await pause(80);
 };
 const fill=async(selector,value)=>{await ev(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});const p=e instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(p,'value').set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event('input',{bubbles:true}));})()`);await pause(60)};
 const buttonDisabled=label=>ev(`Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===${JSON.stringify(label)}).disabled`);
 const choose=async v=>{await ev(`(()=>{const e=document.querySelector('[aria-label="Filter decisions"]');e.value=${JSON.stringify(v)};e.dispatchEvent(new Event('change',{bubbles:true}));})()`);await pause(60)};
 const mutations=action=>ev(`window.__fixture.calls.filter(c=>c.action===${JSON.stringify(action)}).length`);
 const rules='.ai-settings textarea';

 assert(await ev("document.querySelectorAll('.ai-request').length===2"),'Both project queues present');
 assert(await ev("document.querySelector('.ai-settings textarea').placeholder==='Different settings'"),'Mixed settings are not silently copied');
 await fill('.ai-settings textarea','Shared synthetic rule');
 await click('Refresh');await wait("document.body.innerText.includes('Unsaved shared settings kept')");
 assert(await ev("document.querySelector('.ai-settings textarea').value==='Shared synthetic rule'"),'Refresh preserves shared draft');
 await click('Save for all projects');await wait("!!document.querySelector('dialog[open]')");
 await click('Cancel',"document.querySelector('dialog[open]')");assert(await mutations('ai_bridge_configure_all')===0,'Cancel leaves all settings untouched');
 await click('Save for all projects');await wait("!!document.querySelector('dialog[open]')");
 await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Shared settings saved for all projects')");
 assert(await ev("Object.values(window.__fixture.workspaces).every(w=>w.config.rules==='Shared synthetic rule')"),'One update reaches both projects');
 assert(await ev("window.__fixture.workspaces.a.config.chat_url!==window.__fixture.workspaces.b.config.chat_url"),'Distinct chat targets preserved');
 for(const width of [1100,740,390,320]){
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});await pause(140);
   assert(await ev('document.documentElement.scrollWidth')<=width+1,'Shared UI overflow at '+width);
 }
 await call('Emulation.setDeviceMetricsOverride',{width:1100,height:900,deviceScaleFactor:1,mobile:false});
 await click('Open project inbox');await wait("document.body.innerText.includes('Reviewer setup')");
 await fill('.ai-settings textarea','Custom TRIF rule');
 await click('Save permissions');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Project permissions saved')");
 assert(await ev("window.__fixture.workspaces.a.config.rules==='Custom TRIF rule'"),'Project exception saved');
 await click('AI');await wait("document.body.innerText.includes('Shared reviewer settings')");
 assert(await ev("document.querySelector('.ai-settings textarea').value==='Shared synthetic rule'"),'Shared editor displays saved default, not mixed effective values');
 await fill('.ai-settings textarea','New shared rule');
 await click('Save for all projects');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Shared settings saved for all projects')");
 assert(await ev("window.__fixture.workspaces.a.config.rules==='Custom TRIF rule'&&window.__fixture.workspaces.b.config.rules==='New shared rule'"),'Later global save preserves one custom rule');
 await click('Open project inbox');await wait("document.body.innerText.includes('Use shared settings')");
 await click('Use shared settings');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Shared settings restored')");
 assert(await ev("window.__fixture.workspaces.a.config.rules==='New shared rule'"),'Reset project to shared setting');
 await click('AI');await wait("document.body.innerText.includes('QA session setup')");
 await click('Set up sessions');await wait("!!document.querySelector('[aria-label=\"TRIF conversation URL\"]')");
 const first='https://chatgpt.com/c/33333333-3333-4333-8333-333333333333';
 const second='https://chatgpt.com/c/44444444-4444-4444-8444-444444444444';
 await fill('[aria-label="TRIF conversation URL"]',first);
 await fill('[aria-label="TSKR conversation URL"]',first);
 assert(await buttonDisabled('Save all sessions (2)'),'Duplicate chat cannot save');
 await fill('[aria-label="TSKR conversation URL"]',second);
 await click('Save all sessions (2)');await wait("!!document.querySelector('dialog[open]')");
 await click('Cancel',"document.querySelector('dialog[open]')");assert(await mutations('ai_bridge_setup_sessions')===0,'Session setup requires local confirmation');
 await click('Save all sessions (2)');await wait("!!document.querySelector('dialog[open]')");
 await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Sessions saved.')");
 assert(await ev("window.__fixture.workspaces.a.config.chat_url==="+JSON.stringify(first)+"&&window.__fixture.workspaces.b.config.chat_url==="+JSON.stringify(second)), 'One save gives each project a distinct chat');
 assert(await ev("Object.values(window.__fixture.mcp.projects).every(ops=>ops.includes('submit_ai_decision')&&ops.includes('send_ai_chat_prompt')&&!ops.includes('release'))"),'Setup adds only review access');
 for(const width of [1100,740,390,320]){await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});await pause(140);assert(await ev('document.documentElement.scrollWidth')<=width+1,'Session setup overflow at '+width);}
 await call('Emulation.setDeviceMetricsOverride',{width:1100,height:900,deviceScaleFactor:1,mobile:false});
 await click('MCP');await wait("document.body.innerText.includes('Shared operation grants')");
 await click('Approve and apply');await wait("!!document.querySelector('dialog[open]')");
 await click('Cancel',"document.querySelector('dialog[open]')");assert(await mutations('admin_settings_decide')===0,'Cancel settings review unchanged');
 await click('Approve and apply');await wait("!!document.querySelector('dialog[open]')");
 await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Approved settings saved.')");
 assert(await mutations('admin_settings_decide')===1,'Exactly one local approval applied');
 assert(await ev("window.__fixture.reviews[0].state==='applied'"),'Receipt persisted in fixture');
 await click('Latest');await wait("document.body.innerText.includes('dns_resolution_failure (synthetic)')");
 for(const width of [1100,740,390,320]){await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});await pause(140);assert(await ev('document.documentElement.scrollWidth')<=width+1,'Settings review/log overflow at '+width);}
 await call('Emulation.setDeviceMetricsOverride',{width:1100,height:900,deviceScaleFactor:1,mobile:false});
 assert(await ev("document.querySelector('[aria-label=\"MCP project scope\"]').value===''"),'MCP starts All projects');
 const buildBox="Array.from(document.querySelectorAll('.grant-grid label')).find(x=>x.innerText.trim()==='build').querySelector('input')";
 assert(await ev(buildBox+'.indeterminate'),'Existing mixed grant visible');
 await ev(buildBox+'.click()');await pause(60);
 assert(await ev(buildBox+'.checked && !'+buildBox+'.indeterminate'),'One checkbox selects grant for all');
 await click('Save all');await wait("!!document.querySelector('dialog[open]')");
 await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Grants saved and refreshed')");
 assert(await ev("window.__fixture.mcp.projects.a.includes('build')&&window.__fixture.mcp.projects.b.includes('build')"),'Shared grant saved');
 assert(await ev("!Object.values(window.__fixture.mcp.projects).some(ops=>ops.includes('release'))"),'No unrelated permission expansion');
 const selectScope=async id=>{await ev("(()=>{let e=document.querySelector('[aria-label=\"MCP project scope\"]');e.value="+JSON.stringify(id)+";e.dispatchEvent(new Event('change',{bubbles:true}));})()");await pause(60);};
 await selectScope('a');await wait("document.body.innerText.includes('Save project override')");
 await ev("Array.from(document.querySelectorAll('details')).find(d=>d.querySelector('summary')?.textContent==='Operation grants').open=true");await pause(60);
 await ev(buildBox+'.click()');await pause(60);
 await click('Save project override');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Grants saved and refreshed')");
 assert(await ev("!window.__fixture.mcp.projects.a.includes('build')&&window.__fixture.mcp.projects.b.includes('build')"),'One project override');
 await selectScope('');await wait("document.body.innerText.includes('Shared operation grants')");
 assert(await ev(buildBox+'.checked'),'Shared default remains checked despite project exception');
 await click('Save all');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Grants saved and refreshed')");
 assert(await ev("!window.__fixture.mcp.projects.a.includes('build')&&window.__fixture.mcp.projects.b.includes('build')"),'Subsequent shared save preserves override');
 await selectScope('a');await wait("document.body.innerText.includes('Use shared settings')");
 await click('Use shared settings');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Grants saved and refreshed')");
 assert(await ev("window.__fixture.mcp.projects.a.includes('build')"),'MCP restore shared default');
 await click('Access');await wait("document.body.innerText.includes('Save access for all projects')");
 await ev("(()=>{let e=document.querySelector('select');e.value='standard_development';e.dispatchEvent(new Event('change',{bubbles:true}));})()");await pause(60);
 await click('Save access for all projects');await wait("!!document.querySelector('dialog[open]')");
 await click('Confirm',"document.querySelector('dialog[open]')");await wait("document.body.innerText.includes('Shared access profile saved for all projects')");
 assert(await ev("Object.values(window.__fixture.access).every(a=>a.profile==='standard_development')"),'Shared access profile saved');
 console.log('PASS: combined requests, mixed settings, one confirmed bulk save preserving chat routes, responsive widths, shared MCP grant without escalation of unrelated permissions, common access profile');

}finally{ws?.close();chrome?.kill();await server?.close();await pause(500);await fs.rm(tmp,{recursive:true,force:true});}
