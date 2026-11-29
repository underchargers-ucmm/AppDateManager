import React,{useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {invoke} from '@tauri-apps/api/core';
import './style.css';
type Project={name:string,path:string,branch:string,test:string[],build:string[],auto:boolean,last?:string};
type Receipt={sha:string,status:string,log:string};
const blank:Project={name:'',path:'',branch:'main',test:['npm','test'],build:['npm','run','build'],auto:false};
function App(){
 const [projects,setProjects]=useState<Project[]>([]),[draft,setDraft]=useState<Project>(blank),[busy,setBusy]=useState(false),[log,setLog]=useState(''),[ready,setReady]=useState(false);
 const current=useRef<Project[]>([]), running=useRef(false);
 useEffect(()=>{invoke<Project[]>('load').then(p=>{current.current=p;setProjects(p);setReady(true)}).catch(e=>setLog(String(e)))},[]);
 async function persist(p:Project[]){await invoke('save',{projects:p});current.current=p;setProjects(p)}
 async function build(i:number,force:boolean){if(running.current)return;running.current=true;setBusy(true);
 try{const p=current.current[i];if(!p)return;setLog('Running '+p.name+'…');const r=await invoke<Receipt>('build',{project:p,force});setLog(r.status+' '+r.sha+'\n'+r.log);if(r.status==='success')await persist(current.current.map((x,j)=>j===i?{...x,last:r.sha}:x))}
 catch(e){setLog(String(e))}finally{running.current=false;setBusy(false)}}
 useEffect(()=>{if(!ready)return;const id=setInterval(async()=>{if(running.current)return;for(let i=0;i<current.current.length;i++){if(current.current[i].auto)await build(i,false)}},60000);return()=>clearInterval(id)},[ready]);
 return <main><header><h1>AppDateManager</h1><span>LOCAL BUILD ENGINE · v0.1</span></header><section><h2>Projects</h2>{projects.map((p,i)=><article key={p.path}><div><b>{p.name}</b><small>{p.path} · {p.branch}</small><small>{p.last||'No successful build yet'}</small></div><label><input type="checkbox" disabled={busy} checked={p.auto} onChange={e=>persist(projects.map((x,j)=>j===i?{...x,auto:e.target.checked}:x)).catch(e=>setLog(String(e)))}/> Auto</label><button disabled={busy} onClick={()=>build(i,true)}>Build</button></article>)}</section>
 <section><h2>Add trusted project</h2><form onSubmit={async e=>{e.preventDefault();try{if(projects.some(p=>p.path===draft.path))throw Error('Checkout already configured');await persist([...projects,draft]);setDraft(blank)}catch(e){setLog(String(e))}}}>
 {(['name','path','branch'] as const).map(k=><label key={k}>{k}<input required value={draft[k]} onChange={e=>setDraft({...draft,[k]:e.target.value})}/></label>)}
 {(['test','build'] as const).map(k=><label key={k}>{k} command (one argument per line)<textarea required value={draft[k].join('\n')} onChange={e=>setDraft({...draft,[k]:e.target.value.split('\n')})}/></label>)}
 <button disabled={!ready||busy}>Add project</button></form></section><section><h2>Build output</h2><pre>{log||'No activity'}</pre></section></main>
}
createRoot(document.getElementById('root')!).render(<App/>);
