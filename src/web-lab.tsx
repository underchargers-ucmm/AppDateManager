import {confirmAction} from './action-feedback';
import {useEffect,useState} from 'react';
import {adm,type Project} from './adm';
import {ModuleTitle} from './module-guide';
type Status={enabled:boolean;origin:string;backend_ref:string|null;mapbox:boolean;runtime_present:boolean;runs:{id:number;sha?:string;kind:string;state:string;detail:string}[]};
type Evidence={report:unknown;screenshots:{id:number;name:string;sha256:string}[]};
const smoke=[{role:'client',action:'goto',path:'/'},{role:'client',action:'assert_text',text:'TSKR is not connected yet'},{role:'client',action:'hierarchy'},{role:'client',action:'screenshot'}];
const pair=[{role:'client',action:'goto',path:'/'},{role:'client',action:'login'},{role:'tasker',action:'goto',path:'/'},{role:'tasker',action:'login'},{role:'client',action:'hierarchy'},{role:'client',action:'screenshot'},{role:'tasker',action:'hierarchy'},{role:'tasker',action:'screenshot'}];
export function WebLab({project}:{project:Project}){
 const [status,S]=useState<Status>();const [ref,R]=useState('');const [maps,M]=useState(false);const [sha,H]=useState('');
 const [steps,T]=useState(JSON.stringify(smoke,null,2));const [width,W]=useState(390);const [height,D]=useState(844);
 const [headed,Headed]=useState(false);const [hold,Hold]=useState(0);const [trace,Trace]=useState(false);const [video,Video]=useState(false);
 const [busy,B]=useState(false);const [error,E]=useState('');const [notice,N]=useState('');const [result,Result]=useState<Evidence>();const [job,J]=useState<number>();const [image,I]=useState('');
 const eligible=['https://github.com/underchargers-ucmm/tskr.git','https://github.com/underchargers-ucmm/tskr'].includes(project.repo)&&project.adapter==='expo';
 const refresh=async()=>S(await adm<Status>('web_lab_status',{project:project.id}));
 useEffect(()=>{if(!eligible)return;let live=true;void adm<Status>('web_lab_status',{project:project.id}).then(v=>{if(live){S(v);R(v.backend_ref||'');M(v.mapbox);}}).catch(e=>{if(live)E(String(e));});return()=>{live=false;};},[project.id,eligible]);
 const perform=async(fn:()=>Promise<void>)=>{B(true);E('');try{await fn();await refresh();}catch(e){E(String(e));}finally{B(false);}};
 if(!eligible)return <section className="panel"><ModuleTitle topic="Web Lab" icon="Monitor"/><p>Select the TSKR Expo mobile project.</p></section>;
 return <section className="panel">
  <div className="section-heading"><div><ModuleTitle topic="Web Lab" icon="Monitor"/><small>Actual Expo Web · Client & Tasker · pinned source</small></div><button disabled={busy} onClick={()=>void perform(async()=>{})}>Refresh</button></div>
  <p>Local development only. No production backend, no native security bypass, no separate app replica. Use synthetic test accounts and references.</p>
  {busy&&<p role="status">Processing Web Lab request…</p>}{error&&<p className="error" role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  <p>{status?.enabled?'Authorized: '+status.origin:'Not authorized'}</p>
  <label>Isolated Supabase project ref (blank for disconnected smoke test)<input value={ref} onChange={e=>R(e.target.value)} maxLength={20}/></label>
  <label className="toggle"><input type="checkbox" checked={maps} onChange={e=>M(e.target.checked)}/>Allow dedicated public Mapbox test requests</label>
  <p>Assign test publishable key and distinct synthetic Client/Tasker email/password entries in Key Manager, environment <b>web-lab</b>. Credentials are not entered in scenario JSON.</p>
  <div className="actions">
   <button disabled={busy} onClick={()=>void perform(async()=>{if(await confirmAction('Authorize only this isolated test backend and local TSKR browser?')){await adm('web_lab_configure',{project:project.id,enabled:true,approved:true,backend_ref:ref.trim(),mapbox:maps});N('Web Lab authorized.');}})}>Authorize Web Lab</button>
   <button disabled={busy||!status?.enabled} onClick={()=>void perform(async()=>{await adm('web_lab_configure',{project:project.id,enabled:false,approved:true});Result(undefined);I('');N('Web Lab disabled.');})}>Disable</button>
   <button disabled={busy||!status?.enabled} onClick={()=>void perform(async()=>{if(await confirmAction('Install pinned Playwright, Chromium and screenshot comparison runtime?'))N('Queued job #'+await adm<number>('queue',{project:project.id,kind:'web_lab_install',approved:true}));})}>Install / verify runtime</button>
  </div>
  <label>Exact TSKR commit SHA<input value={sha} onChange={e=>H(e.target.value.trim())} placeholder="40-character Git SHA" maxLength={40}/></label>
  <div className="actions"><label>Width<input type="number" min={320} max={1024} value={width} onChange={e=>W(Number(e.target.value))}/></label><label>Height<input type="number" min={480} max={1600} value={height} onChange={e=>D(Number(e.target.value))}/></label></div>
  <label className="toggle"><input type="checkbox" checked={headed} onChange={e=>Headed(e.target.checked)}/>Visible Chromium window</label>
  {headed&&<label>Operator interaction window (seconds)<input type="number" min={0} max={180} value={hold} onChange={e=>Hold(Number(e.target.value))}/></label>}
  <label className="toggle"><input type="checkbox" disabled={!!status?.backend_ref} checked={!status?.backend_ref&&trace} onChange={e=>Trace(e.target.checked)}/>Local trace (disconnected scenarios only)</label>
  <label className="toggle"><input type="checkbox" disabled={!!status?.backend_ref} checked={!status?.backend_ref&&video} onChange={e=>Video(e.target.checked)}/>Local video (disconnected scenarios only)</label>
  <div className="actions"><button onClick={()=>T(JSON.stringify(smoke,null,2))}>Load disconnected smoke</button><button onClick={()=>T(JSON.stringify(pair,null,2))}>Load dual-session test</button></div>
  <label>Typed scenario JSON<textarea rows={12} value={steps} onChange={e=>T(e.target.value)} spellCheck={false}/></label>
  <button className="primary" disabled={busy||!status?.enabled||!status.runtime_present||!(/^[a-f0-9]{40}$/.test(sha))} onClick={()=>void perform(async()=>{if(!await confirmAction('Run the pinned source against the locally authorized synthetic environment?'))return;N('Queued job #'+await adm<number>('queue',{project:project.id,kind:'web_lab',sha,steps:JSON.parse(steps),options:{width,height,headed,hold_seconds:headed?hold:0,trace:!status?.backend_ref&&trace,video:!status?.backend_ref&&video},approved:true}));Result(undefined);I('');})}>Run Web Lab</button>
  {status?.runs.map(r=><div key={r.id} className="setting-row"><div><b>#{r.id} · {r.kind} · {r.state}</b><small>{r.sha?.slice(0,8)} {r.detail}</small></div>{r.kind==='web_lab'&&!['queued','running','publishing'].includes(r.state)&&<button disabled={busy||!status.enabled} onClick={()=>void perform(async()=>{J(r.id);I('');Result(await adm<Evidence>('web_lab_result',{project:project.id,job:r.id}));})}>View evidence</button>}</div>)}
  {result&&<><pre className="terminal-output">{JSON.stringify(result.report,null,2)}</pre>{result.screenshots.map(s=><button disabled={busy} key={s.id} onClick={()=>void perform(async()=>I('data:image/png;base64,'+await adm<string>('web_lab_screen',{project:project.id,job,artifact:s.id})))}>{s.name}</button>)}{image&&<img alt="Web Lab screenshot or visual difference" src={image} style={{maxWidth:'100%'}}/>}</>}
 </section>;
}
