import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect,useState} from 'react';
import {adm,type Project} from './adm';
type Run={id:number;kind:string;state:string;detail:string};
type Status={enabled:boolean;origin:string|null;allowed_origins?:string[];oauth_test?:boolean;profiles?:Record<string,{state:string;expires_at?:number;last_check?:{at:number;passed:boolean;session_valid?:boolean}}> ;runtime_present:boolean;runs:Run[]};
type Result={report:unknown;screenshots:{id:number;name:string}[]};
export function BrowserLab({project}:{project:Project}) {
  const [status,setStatus]=useState<Status>();
  const [origin,setOrigin]=useState('http://localhost:3000');
  const [extra,setExtra]=useState('');
  const [oauthTest,setOauthTest]=useState(false);
  const [provider,setProvider]=useState('google');
  const [retain,setRetain]=useState(false);
  const [checks,setChecks]=useState('[]');
  const [loginPath,setLoginPath]=useState('/');
  const [returnPath,setReturnPath]=useState('/dashboard');
  const [marker,setMarker]=useState('Signed in');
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
    if(!await confirmAction('Run an authorized synthetic test on the dedicated browser environment?')) return;
    const number=await adm<number>('queue',{project:project.id,kind,approved:true,...(kind==='browser_lab'?{steps:JSON.parse(steps)}:{})});
    setNotice('Queued job #'+number);setResult(undefined);setScreen('');
  });
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Browser Lab" icon="Monitor"/><small>Dedicated Chromium, isolated test scenarios</small></div>
      <button disabled={busy} onClick={()=>void run(async()=>{})}>Refresh</button></div>
    <p>Use synthetic data and trusted test origins. Additional origins require explicit local approval. Redirects, downloads and WebSockets remain blocked; goto_origin supports explicit cross-origin navigation. This is not a hostile-site sandbox.</p>
    {busy && <p role="status">Processing request…</p>}{error&&<p role="alert" className="error">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {status&&<>
      <p>{status.enabled?'Authorized origin: '+status.origin:'No test origin authorized'}</p>
      <label>Test origin<input value={origin} onChange={e=>setOrigin(e.target.value)} disabled={busy}/></label>
      <p>Approved origins: {status.allowed_origins?.join(', ')||'None'}</p>
      <label>Additional trusted test origins (one per line)<textarea rows={3} value={extra} onChange={e=>setExtra(e.target.value)} disabled={busy}/></label>
      <label className="toggle"><input type="checkbox" checked={oauthTest} disabled={busy} onChange={e=>setOauthTest(e.target.checked)}/>Allow synthetic OAuth authorization-code + PKCE tests</label>
      <p>OAuth mode: {status.oauth_test?'authorized':'off'}. Use a dedicated test identity provider, not real user credentials. Redirects are bounded to approved origins; screenshots and page hierarchy are disabled for OAuth runs.</p>
      <div className="actions">
        <button disabled={busy} onClick={()=>void run(async()=>{if(await confirmAction('Authorize these exact trusted origins and the selected synthetic OAuth test mode?'))await adm('browser_configure',{project:project.id,origin,extra_origins:extra.split('\n').map(x=>x.trim()).filter(Boolean),oauth_test:oauthTest,enabled:true,approved:true});})}>Authorize origin</button>
        <button disabled={busy||!status.enabled} onClick={()=>void run(async()=>{await adm('browser_configure',{project:project.id,enabled:false,approved:true});setScreen('');setResult(undefined);})}>Disable</button>
        <button disabled={busy||!status.enabled} onClick={()=>submit('browser_install')}>Install / verify runtime</button>
      </div>
      {status.oauth_test && <button disabled={busy} onClick={()=>setSteps(JSON.stringify([{action:'goto',path:'/'},{action:'click',label:'Sign in with test provider'},{action:'oauth_assert_authorization',origin:status.allowed_origins?.find(x=>x!==status.origin)||'http://localhost:4000',path:'/authorize'},{action:'click',label:'Authorize test account'},{action:'oauth_assert_return',path:'/dashboard',text:'Signed in'}],null,2))}>Load OAuth test template</button>}
      <details><summary>Actual Google / Apple sign-in acceptance</summary>
        <p>Use dedicated test accounts only. Enroll once to retain an isolated local Chromium profile for up to seven days of approved reuse. The browser profile contains sensitive session data; never use a personal account or save passwords. ADM does not export cookies, credentials or screenshots.</p>
        <label>Provider<select value={provider} onChange={e=>setProvider(e.target.value)}><option value="google">Google</option><option value="apple">Apple</option></select></label>
        <label>Application start path<input value={loginPath} onChange={e=>setLoginPath(e.target.value)}/></label>
        <label>Expected post-login path<input value={returnPath} onChange={e=>setReturnPath(e.target.value)}/></label>
        <label>Expected signed-in marker<input value={marker} onChange={e=>setMarker(e.target.value)}/></label>
        <label className="toggle"><input type="checkbox" checked={retain} onChange={e=>setRetain(e.target.checked)}/>Retain dedicated test browser session</label>
        {retain&&<label>Read-only authenticated checks (JSON array of path and text)<textarea rows={4} value={checks} onChange={e=>setChecks(e.target.value)} placeholder='[{"path":"/account","text":"Account"}]'/></label>}
        <p>Saved session: {status.profiles?.[provider]?.state||'empty'} {status.profiles?.[provider]?.expires_at?new Date(status.profiles[provider].expires_at!*1000).toLocaleString():''}</p>
        {status.profiles?.[provider]?.last_check&&<small>Last check: {status.profiles[provider].last_check!.passed?'passed':'failed'} · {new Date(status.profiles[provider].last_check!.at*1000).toLocaleString()}</small>}
        <div className="actions">
          <button disabled={busy||!status.enabled||!status.runtime_present||!['ready','reauthentication_required','expired_or_changed'].includes(status.profiles?.[provider]?.state||'')} onClick={()=>void run(async()=>{
            if(!await confirmAction('Clear the dedicated profile and open the official provider for local reauthentication?'))return;
            const number=await adm<number>('browser_renew_provider_profile',{project:project.id,provider,approved:true});
            setNotice('Queued reauthentication #'+number);
          })}>Reauthenticate</button>
          <button disabled={busy||status.profiles?.[provider]?.state!=='ready'} onClick={()=>void run(async()=>{
            const number=await adm<number>('browser_verify_retained_session',{project:project.id,provider,approved:true});
            setNotice('Queued retained session check #'+number);
          })}>Verify retained session</button>
          <button disabled={busy||!status.profiles?.[provider]||status.profiles[provider].state==='empty'} onClick={()=>void run(async()=>{
            if(await confirmAction('Delete only this dedicated local test browser profile? Provider-side sessions are not revoked.'))await adm('browser_clear_provider_profile',{project:project.id,provider,approved:true});
          })}>Clear local session</button>
        </div>
        <button disabled={busy||!status.enabled||!status.runtime_present||!marker.trim()} onClick={()=>void run(async()=>{
          if(!await confirmAction('Open an isolated local browser for actual-provider acceptance? Use a test account only.'))return;
          const number=await adm<number>('browser_provider_acceptance',{project:project.id,provider,start_path:loginPath,return_path:returnPath,marker,retain_session:retain,checks:retain?JSON.parse(checks):[],approved:true});
          setNotice('Queued actual-provider acceptance #'+number);setResult(undefined);setScreen('');
        })}>Run actual-provider acceptance</button>
      </details>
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
