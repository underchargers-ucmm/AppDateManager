import {useEffect,useState} from 'react';
import {adm,type Project} from './adm';
type Run={id:number;kind:string;state:string;detail:string};
type Status={enabled:boolean;origin:string|null;allowed_origins?:string[];oauth_test?:boolean;runtime_present:boolean;runs:Run[]};
type Result={report:unknown;screenshots:{id:number;name:string}[]};
export function BrowserLab({project}:{project:Project}) {
  const [status,setStatus]=useState<Status>();
  const [origin,setOrigin]=useState('http://localhost:3000');
  const [extra,setExtra]=useState('');
  const [oauthTest,setOauthTest]=useState(false);
  const [steps,setSteps]=useState(JSON.stringify([{action:'goto',path:'/'},{action:'hierarchy'},{action:'screenshot'}],null,2));
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const [busy,setBusy]=useState(false);
  const [result,setResult]=useState<Result>();
  const [job,setJob]=useState<number>();
  const [screen,setScreen]=useState('');
  const refresh=async()=>setStatus(await adm<Status>('browser_status',{project:project.id}));
  useEffect(()=>{void refresh().catch(e=>setError(String(e)));},[project.id]);
  const run=async(action:()=>Promise<void>)=>{setBusy(true);setError('');try{await action();await refresh();}catch(e){setError(String(e));}finally{setBusy(false);}};
  const submit=(kind:string)=>void run(async()=>{
    if(!window.confirm('Run an authorized synthetic test on the dedicated browser environment?')) return;
    const number=await adm<number>('queue',{project:project.id,kind,approved:true,...(kind==='browser_lab'?{steps:JSON.parse(steps)}:{})});
    setNotice('Queued job #'+number);setResult(undefined);setScreen('');
  });
  return <section className="panel">
    <div className="section-heading"><div><h2>Browser Lab</h2><small>Dedicated Chromium, isolated test scenarios</small></div>
      <button disabled={busy} onClick={()=>void run(async()=>{})}>Refresh</button></div>
    <p>Use synthetic data and trusted test origins. Additional origins require explicit local approval. Redirects, downloads and WebSockets remain blocked; goto_origin supports explicit cross-origin navigation. This is not a hostile-site sandbox.</p>
    {error&&<p role="alert" className="error">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {status&&<>
      <p>{status.enabled?'Authorized origin: '+status.origin:'No test origin authorized'}</p>
      <label>Test origin<input value={origin} onChange={e=>setOrigin(e.target.value)} disabled={busy}/></label>
      <p>Approved origins: {status.allowed_origins?.join(', ')||'None'}</p>
      <label>Additional trusted test origins (one per line)<textarea rows={3} value={extra} onChange={e=>setExtra(e.target.value)} disabled={busy}/></label>
      <label className="toggle"><input type="checkbox" checked={oauthTest} disabled={busy} onChange={e=>setOauthTest(e.target.checked)}/>Allow synthetic OAuth authorization-code + PKCE tests</label>
      <p>OAuth mode: {status.oauth_test?'authorized':'off'}. Use a dedicated test identity provider, not real user credentials. Redirects are bounded to approved origins; screenshots and page hierarchy are disabled for OAuth runs.</p>
      <div className="actions">
        <button disabled={busy} onClick={()=>void run(async()=>{if(window.confirm('Authorize these exact trusted origins and the selected synthetic OAuth test mode?'))await adm('browser_configure',{project:project.id,origin,extra_origins:extra.split('\n').map(x=>x.trim()).filter(Boolean),oauth_test:oauthTest,enabled:true,approved:true});})}>Authorize origin</button>
        <button disabled={busy||!status.enabled} onClick={()=>void run(async()=>{await adm('browser_configure',{project:project.id,enabled:false,approved:true});setScreen('');setResult(undefined);})}>Disable</button>
        <button disabled={busy||!status.enabled} onClick={()=>submit('browser_install')}>Install / verify runtime</button>
      </div>
      {status.oauth_test && <button disabled={busy} onClick={()=>setSteps(JSON.stringify([{action:'goto',path:'/'},{action:'click',label:'Sign in with test provider'},{action:'oauth_assert_authorization',origin:status.allowed_origins?.find(x=>x!==status.origin)||'http://localhost:4000',path:'/authorize'},{action:'click',label:'Authorize test account'},{action:'oauth_assert_return',path:'/dashboard',text:'Signed in'}],null,2))}>Load OAuth test template</button>}
      <label>Scenario JSON<textarea rows={8} value={steps} onChange={e=>setSteps(e.target.value)} spellCheck={false}/></label>
      <button className="primary" disabled={busy||!status.enabled||!status.runtime_present} onClick={()=>submit('browser_lab')}>Queue scenario</button>
      {status.runs.map(r=><div className="setting-row" key={r.id}><div><b>#{r.id} · {r.kind} · {r.state}</b><small>{r.detail}</small></div>
        {r.kind==='browser_lab'&& !['queued','running','publishing'].includes(r.state)&&<button disabled={busy||!status.enabled} onClick={()=>void run(async()=>{setJob(r.id);setScreen('');setResult(await adm<Result>('browser_result',{project:project.id,job:r.id}));})}>View evidence</button>}</div>)}
      {result&&<><pre className="terminal-output">{JSON.stringify(result.report,null,2)}</pre>
        {result.screenshots.map(s=><button key={s.id} disabled={busy} onClick={()=>void run(async()=>setScreen('data:image/png;base64,'+await adm<string>('browser_screen',{project:project.id,job,artifact:s.id})))}>{s.name}</button>)}
        {screen&&<img alt="Synthetic browser scenario screenshot" src={screen} style={{maxWidth:'100%'}}/>}</>}
    </>}
  </section>;
}
