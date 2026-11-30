import {useEffect,useState} from 'react';
import {adm,type Project} from './adm';

type Status = {signed_in:boolean; enabled?:boolean; enabled_projects?:string[]; pending?:number; conflicts?:{operation:string;table:string;id:string;patch:unknown;current:unknown}[]; mirror_count?:number; last_sync?:number; automatic?:boolean; automatic_status?:{status:string;next_at:number}; automatic_leases?:{lease_id:string;resource:string;status:string;until:number;expires_at:number}[]};
export function CloudSync({projects}:{projects:Project[]}) {
  const [account,setAccount] = useState<Status>();
  const [project,setProject] = useState('');
  const [status,setStatus] = useState<Status>();
  const [email,setEmail] = useState('');
  const [password,setPassword] = useState('');
  const [title,setTitle] = useState('');
  const [body,setBody] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const refresh = async () => {
    setAccount(await adm<Status>('cloud_status'));
    setStatus(project ? await adm<Status>('cloud_status',{project}) : undefined);
  };
  useEffect(()=>{void refresh().catch(e=>setError(String(e)));},[project]);
  const run = async (action:string,data:Record<string,unknown>) => {
    setBusy(true);setError('');setNotice('');
    try {
      const receipt = await adm<Record<string,unknown>>(action,data);
      setNotice(receipt.confirmation_required ? 'Check your email to confirm the account, then sign in.' :
        action==='cloud_account' && receipt.signed_in===false ? 'Signed out locally. Server revocation: '+String(receipt.server_revoked) :
        'Operation completed: '+JSON.stringify(receipt));
      await refresh();
    } catch(e){setError(String(e));}
    finally{setBusy(false);setPassword('');}
  };
  return <section className="panel">
    <div className="section-heading"><div><h2>ADM Cloud</h2><small>Optional metadata synchronization · separate from application backends</small></div>
      <button disabled={busy} onClick={()=>void refresh().catch(e=>setError(String(e)))}>Refresh</button></div>
    <p>Local builds and permissions remain independent. Cloud data never runs commands or changes local locks.</p>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {account && !account.signed_in && <form className="fields" onSubmit={e=>{e.preventDefault();void run('cloud_account',{operation:'signin',email,password});}}>
      <label>Email<input type="email" required value={email} onChange={e=>setEmail(e.target.value)}/></label>
      <label>Password<input type="password" required minLength={8} value={password} onChange={e=>setPassword(e.target.value)}/></label>
      <div className="actions"><button className="primary" disabled={busy || !email || password.length<8}>Sign in</button>
        <button type="button" disabled={busy || !email || password.length<8} onClick={()=>void run('cloud_account',{operation:'signup',email,password})}>Create account</button></div>
    </form>}
    {account?.signed_in && <>
      <div className="actions"><button disabled={busy} onClick={()=>void run('cloud_account',{operation:'signout'})}>Sign out</button></div>
      <label>Cloud project<select disabled={busy} value={project} onChange={e=>{setProject(e.target.value);setStatus(undefined);}}>
        <option value="">Select a project</option>{projects.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select></label>
      {project && status && <div className="setting-row"><div>
        <b>{status.enabled?'Metadata sync enabled':'Metadata sync disabled'}</b>
        <p>{status.enabled ? (status.pending??0)+' pending · '+(status.mirror_count??0)+' cached records' : 'No metadata is sent unless enabled and queued.'}</p>
        <button disabled={busy} onClick={()=>void run('cloud_enable',{project,enabled:!status.enabled,approved:true})}>{status.enabled?'Disable synchronization':'Enable sanitized metadata'}</button>
      </div></div>}
      {status?.enabled && <>
        <label className="toggle"><input type="checkbox" disabled={busy} checked={!!status.automatic}
          onChange={e=>{const enabled=e.target.checked;if(!enabled || window.confirm('Automatically send already queued, reviewed metadata and pull cloud updates while the local worker runs?'))void run('cloud_automatic',{project,enabled,approved:true});}}/>Automatic synchronization</label>
        {status.automatic_status && <p>Automatic sync: {status.automatic_status.status}</p>}
        {status.automatic_leases?.map(l=><p key={l.lease_id}>Lease {l.resource}: {l.status} · authorized until {new Date(l.until*1000).toLocaleString()}</p>)}
        <div className="actions">
          <button disabled={busy} onClick={()=>void run('cloud_queue_project',{project,approved:true})}>Queue project and features</button>
          <button disabled={busy} onClick={()=>void run('cloud_queue_jobs',{project,approved:true})}>Queue redacted job and test history</button>
          <button className="primary" disabled={busy} onClick={()=>void run('cloud_sync',{project,approved:true})}>Synchronize pending metadata</button>
        </div>
        <form className="fields" onSubmit={e=>{e.preventDefault();void run('cloud_queue_note',{project,title,body,category:'handoff',approved:true});}}>
          <label>Handoff title<input required maxLength={200} value={title} onChange={e=>setTitle(e.target.value)}/></label>
          <label className="wide">Sanitized development context<textarea required maxLength={24000} rows={4} value={body} onChange={e=>setBody(e.target.value)}/></label>
          <button disabled={busy || !title.trim() || !body.trim()}>Queue handoff note</button>
        </form>
        <div className="actions">
          <button disabled={busy} onClick={()=>void run('cloud_usage',{project})}>Estimate account metadata storage</button>
          <button disabled={busy} onClick={()=>void run('cloud_maintenance',{project,apply:false})}>Preview retention</button>
          <button disabled={busy} onClick={()=>{if(window.confirm('Apply default retention for your ADM cloud account? Old receipts are removed and completed jobs archived, not deleted.'))void run('cloud_maintenance',{project,apply:true,approved:true});}}>Apply default retention</button>
        </div>
        <small>Storage estimates exclude indexes and shared database overhead. Check the Supabase dashboard for actual plan usage.</small>
        {status.conflicts?.map(c=><div key={c.operation} className="setting-row"><div>
          <b>Conflicting {c.table} record</b><p>Review both versions. Discarding the queued edit does not overwrite the cloud or change local source.</p>
          <details><summary>Compare versions</summary><pre>{JSON.stringify({local:c.patch,cloud:c.current},null,2)}</pre></details>
          <button disabled={busy} onClick={()=>void run('cloud_discard_conflict',{project,operation:c.operation,approved:true})}>Discard conflicting queued edit</button>
        </div></div>)}
      </>}
    </>}
  </section>;
}
