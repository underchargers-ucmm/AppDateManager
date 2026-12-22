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
 chrome=spawn(process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[...(process.env.CHROME_ARGS?.split(' ') ?? []),'--headless','--disable-gpu','--disable-background-networking','--no-first-run','--no-default-browser-check','--remote-debugging-port=0','--user-data-dir='+tmp,'http://127.0.0.1:'+port+'/scripts/qa-ai-workspace/index.html'],{stdio:'ignore'});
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
 for(let i=0;i<40;i++){if(await ev("document.body.innerText.includes('Which local layout')"))break;await pause(250);}
 if(!await ev("document.body.innerText.includes('Which local layout')"))throw Error('fixture failed to render');
 const shot=await call('Page.captureScreenshot',{format:'jpeg',quality:70,captureBeyondViewport:false});
 await fs.writeFile('/tmp/adm-ai-ui-'+(process.argv[2]||'before')+'.jpg',Buffer.from(shot.data,'base64'));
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
 await choose('owner');
 assert(await ev("document.querySelectorAll('.ai-request').length===1 && document.querySelector('.ai-request').innerText.includes('hosted migration')"),'Deferred filter');
 await choose('pending');
 assert(await ev("document.querySelectorAll('.ai-request').length===1 && document.querySelector('.ai-request').innerText.includes('layout regression')"),'Pending filter');
 await choose('resolved');assert(await ev("document.querySelectorAll('.ai-request').length===1 && document.querySelector('.ai-request').innerText.includes('calendar')"),'Resolved filter');
 await choose('all');
 assert(await buttonDisabled('Save permissions'),'Save must be disabled when unchanged');
 await fill(rules,'Changed synthetic rules');
 assert(!await buttonDisabled('Save permissions'),'Save enabled after input');
 await click('Refresh');await wait("document.body.innerText.includes('Unsaved settings kept')");
 assert(await ev("document.querySelector('.ai-settings textarea').value==='Changed synthetic rules'"),'Refresh preserves draft');
 await click('Save permissions');await wait("!!document.querySelector('dialog[open]')");
 await click('Cancel',"document.querySelector('dialog[open]')");assert(await mutations('ai_bridge_configure')===0,'Cancel submitted change');
 await click('Save permissions');await wait("!!document.querySelector('dialog[open]')");
 await click('Confirm',"document.querySelector('dialog[open]')");
 assert(await buttonDisabled('Save permissions'),'Duplicate submit must be disabled');
 await wait("document.body.innerText.includes('Project permissions saved.')");
 assert(await mutations('ai_bridge_configure')===1,'Exactly one save');
 assert(await ev("window.__fixture.state.config.rules==='Changed synthetic rules'"),'Saved value');
 await fill(rules,'Rejected synthetic rules');await ev('window.__fixture.fail=true');
 await click('Save permissions');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");
 await wait("document.body.innerText.includes('Synthetic save failure')");
 assert(await ev("document.querySelector('.ai-settings textarea').value==='Rejected synthetic rules' && window.__fixture.state.config.rules==='Changed synthetic rules'"),'Failure preserves draft and persisted rules');
 await ev('window.__fixture.fail=false');await click('Discard changes');assert(await ev("document.querySelector('.ai-settings textarea').value==='Changed synthetic rules'"),'Discard restored saved state');
 await choose('owner');await fill('.ai-owner-note textarea','Defer this synthetic test');
 await click('Record instruction');await wait("!!document.querySelector('dialog[open]')");await click('Cancel',"document.querySelector('dialog[open]')");
 assert(await mutations('ai_bridge_owner_note')===0,'Cancelled note');
 await click('Record instruction');await wait("!!document.querySelector('dialog[open]')");await click('Confirm',"document.querySelector('dialog[open]')");
 await wait("document.body.innerText.includes('Owner instruction recorded.')");
 assert(await mutations('ai_bridge_owner_note')===1,'One recorded note');
 await choose('resolved');assert(await ev("document.querySelectorAll('.ai-request').length===2 && document.body.innerText.includes('Defer this synthetic test')"),'Resolved review persisted in receipt');
 await choose('all');
 // Reload only the fixture; its fake backend resides in this disposable browser's session storage.
 await call('Page.reload');await pause(500);await wait("!!document.querySelector('.ai-settings textarea') && document.body.innerText.includes('Which local layout')");
 assert(await ev("document.querySelector('.ai-settings textarea').value==='Changed synthetic rules'"),'Reload readback');
 for(const width of [1100,740,390,320]){
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   await pause(160);
   const w=await ev('({doc:document.documentElement.scrollWidth, inner:innerWidth, main:document.querySelector("main").scrollWidth})');
   assert(w.doc<=width+1 && w.main<=width+1,'Horizontal overflow at '+width+' '+JSON.stringify(w));
   const narrow=await ev("getComputedStyle(document.querySelector('.ai-layout')).gridTemplateColumns.split(' ').length===1");
   assert(width>740?!narrow:narrow,'Wrong column layout at '+width);
   if(width===390){await ev('window.scrollTo(0,0)');const s=await call('Page.captureScreenshot',{format:'jpeg',quality:65});await fs.writeFile('/tmp/adm-ai-ui-narrow.jpg',Buffer.from(s.data,'base64'))}
 }
 console.log('PASS: filters, draft-safe refresh, confirmation/cancellation, submit disable, save/error/discard, owner notes, reload, no horizontal overflow at 1100/740/390/320.');

}finally{ws?.close();chrome?.kill();await server?.close();await pause(500);await fs.rm(tmp,{recursive:true,force:true});}
