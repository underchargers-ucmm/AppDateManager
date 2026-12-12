import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect,useState} from 'react';
import {adm,type Project} from './adm';
import {ProviderBilling} from './provider-billing';

type Status = {signed_in:boolean; enabled?:boolean; enabled_projects?:string[]; pending?:number; conflicts?:{operation:string;table:string;id:string;patch:unknown;current:unknown}[]; mirror_count?:number; last_sync?:number; automatic?:boolean; coordination_required?:boolean; capacity?:{database_bytes:number;limit_bytes:number;level:string;percent:number;checked_at:number}|null; automatic_status?:{status:string;next_at:number}; automatic_leases?:{lease_id:string;resource:string;status:string;until:number;expires_at:number}[]};
type FeatureReview={registry_revision:number;has_more:boolean;candidates:{cloud:{id:string;revision:number;name:string;contract:string;parent_id:string|null;protection:string};local:unknown}[]};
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
  const [featureReview,setFeatureReview] = useState<FeatureReview>();
  const [quota,setQuota]=useState('500');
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
      if(action==='cloud_account' || action==='cloud_enable')setFeatureReview(undefined);
      await refresh();
    } catch(e){setError(String(e));}
    finally{setBusy(false);setPassword('');}
  };
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="ADM Cloud" icon="Cloud"/><small>Optional metadata synchronization · separate from application backends</small></div>
      <button disabled={busy} onClick={()=>void refresh().catch(e=>setError(String(e)))}>Refresh</button></div>
    <p>Local builds and permissions remain independent. Cloud data never runs commands or changes local locks.</p>
    {busy && <p role="status">Processing request…</p>}{error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {account && !account.signed_in && <form className="fields" onSubmit={e=>{e.preventDefault();void run('cloud_account',{operation:'signin',email,password});}}>
      <label>Email<input type="email" required value={email} onChange={e=>setEmail(e.target.value)}/></label>
      <label>Password<input type="password" required minLength={8} value={password} onChange={e=>setPassword(e.target.value)}/></label>
      <div className="actions"><button className="primary" disabled={busy || !email || password.length<8}>Sign in</button>
        <button type="button" disabled={busy || !email || password.length<8} onClick={()=>void run('cloud_account',{operation:'signup',email,password})}>Create account</button></div>
    </form>}
    {account?.signed_in && <>
      <div className="actions"><button disabled={busy} onClick={()=>void run('cloud_account',{operation:'signout'})}>Sign out</button></div>
      <ProviderBilling/>
      <label>Cloud project<select disabled={busy} value={project} onChange={e=>{setProject(e.target.value);setStatus(undefined);setFeatureReview(undefined);}}>
        <option value="">Select a project</option>{projects.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select></label>
      {project && status && <div className="setting-row"><div>
        <b>{status.enabled?'Metadata sync enabled':'Metadata sync disabled'}</b>
        <p>{status.enabled ? (status.pending??0)+' pending · '+(status.mirror_count??0)+' cached records' : 'No metadata is sent unless enabled and queued.'}</p>
        <button disabled={busy} onClick={()=>void run('cloud_enable',{project,enabled:!status.enabled,approved:true})}>{status.enabled?'Disable synchronization':'Enable sanitized metadata'}</button>
      </div></div>}
      {status?.coordination_required && !status.enabled && <button disabled={busy} onClick={async()=>{if(await confirmAction('Disable local workspace lease requirement?'))void run('cloud_coordination',{project,enabled:false,approved:true});}}>Disable workspace coordination requirement</button>}
      {status?.enabled && <>
        <label className="toggle"><input type="checkbox" disabled={busy} checked={!!status.automatic}
          onChange={async e=>{const enabled=e.target.checked;if(!enabled || await confirmAction('Automatically send already queued, reviewed metadata and pull cloud updates while the local worker runs?'))void run('cloud_automatic',{project,enabled,approved:true});}}/>Automatic synchronization</label>
        {status.automatic_status && <p>Automatic sync: {status.automatic_status.status}</p>}
        <label className="toggle"><input type="checkbox" disabled={busy || (!status.automatic&&!status.coordination_required)} checked={!!status.coordination_required}
          onChange={async e=>{const enabled=e.target.checked;if(await confirmAction('Change local workspace lease requirement? Enabled projects require explicit active workspace:main leases for file edits and block terminal recipes.'))void run('cloud_coordination',{project,enabled,approved:true});}}/>Require workspace lease for managed writes</label>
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
          <button disabled={busy} onClick={()=>void run('cloud_capacity',{project})}>Measure ADM database size</button>
          <button disabled={busy} onClick={()=>void run('cloud_usage',{project})}>Estimate account metadata storage</button>
          <button disabled={busy} onClick={()=>void run('cloud_maintenance',{project,apply:false})}>Preview retention</button>
          <button disabled={busy} onClick={async()=>{if(await confirmAction('Apply default retention for your ADM cloud account? Old receipts are removed and completed jobs archived, not deleted.'))void run('cloud_maintenance',{project,apply:true,approved:true});}}>Apply default retention</button>
        </div>
        <label>Database capacity threshold (MB)<input type="number" min={1} step={1} value={quota} onChange={e=>setQuota(e.target.value)}/></label>
        <button disabled={busy||!Number.isInteger(Number(quota))||Number(quota)<1} onClick={()=>void run('cloud_capacity_limit',{limit_mb:Number(quota),approved:true})}>Save capacity threshold</button>
        {status.capacity && <p role="status" className={status.capacity.level==='normal'?'':'error'}>{status.capacity.level.toUpperCase()} · {(status.capacity.database_bytes/1000000).toFixed(2)} / {status.capacity.limit_bytes/1000000} MB ({status.capacity.percent}%) · measured {new Date(status.capacity.checked_at*1000).toLocaleString()}</p>}
        <small>Aggregate PostgreSQL database size, not provider billing or disk usage. Alerts at 70%, 85% and 95% of the configured threshold. Auto-sync checks once daily while the worker runs.</small>
        <button disabled={busy} onClick={async()=>{setBusy(true);setError('');try{setFeatureReview(await adm<FeatureReview>('cloud_feature_candidates',{project}));}catch(e){setError(String(e));}finally{setBusy(false);}}}>Review remote feature contracts</button>
        {featureReview && <div>
          <p>Only explicit local review can import a feature. Remote protection settings are never applied; protected local contracts cannot be overwritten.</p>
          {featureReview.candidates.map(c=><div key={c.cloud.id} className="setting-row"><div><b>{c.cloud.name}</b>
            <details><summary>Compare local and remote</summary><pre>{JSON.stringify(c,null,2)}</pre></details>
            <button disabled={busy} onClick={async()=>{if(await confirmAction('Merge this reviewed contract into the local registry as unlocked?')){void run('cloud_merge_feature',{project,id:c.cloud.id,remote_revision:c.cloud.revision,local_revision:featureReview.registry_revision,approved:true});setFeatureReview(undefined);}}}>Merge contract locally</button></div></div>)}
          {!featureReview.candidates.length && <p>No differing feature contracts.</p>}
          {featureReview.has_more && <p>Review the first 100 differences, then refresh.</p>}
        </div>}
        {status.conflicts?.map(c=><div key={c.operation} className="setting-row"><div>
          <b>Conflicting {c.table} record</b><p>Review both versions. Discarding the queued edit does not overwrite the cloud or change local source.</p>
          <details><summary>Compare versions</summary><pre>{JSON.stringify({local:c.patch,cloud:c.current},null,2)}</pre></details>
          <button disabled={busy} onClick={()=>void run('cloud_discard_conflict',{project,operation:c.operation,approved:true})}>Discard conflicting queued edit</button>
        </div></div>)}
      </>}
    </>}
  </section>;
}
