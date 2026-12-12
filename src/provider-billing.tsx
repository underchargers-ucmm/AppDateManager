import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect,useState} from 'react';
import {adm} from './adm';
type Entitlement={key:string;has_access:boolean;enabled:boolean;value?:number;unit?:string;unlimited?:boolean;choices?:string[]};
type Metric={metric:string;label:string;unit:string;used:number;limit:number|null;percent:number|null;level:string};
type Status={connected:boolean;provider?:{plan:string;checked_at:number;entitlements:Entitlement[]}|null;usage?:{period_start:string;period_end:string;observed_on:string;stale:boolean;metrics:Metric[]}|null;live_billing_usage_available:boolean};
const METRICS=[['database_size','ADM database size','GB'],['storage_size','Organization storage','GB'],['egress','Organization egress','GB'],['cached_egress','Organization cached egress','GB'],['monthly_active_users','Monthly active users','users'],['edge_invocations','Edge invocations','invocations'],['realtime_messages','Realtime messages','messages'],['peak_connections','Peak realtime connections','connections'],['log_ingest','Log ingest','GB']];
export function ProviderBilling(){
  const [status,setStatus]=useState<Status>();const [token,setToken]=useState('');
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const [start,setStart]=useState('');const [end,setEnd]=useState('');
  const [observed,setObserved]=useState('');
  const [values,setValues]=useState<Record<string,{used:string;limit:string}>>({});
  const refresh=async()=>setStatus(await adm<Status>('cloud_billing_status'));
  useEffect(()=>{void refresh().catch(e=>setError(String(e)));},[]);
  const run=async(action:string,data:Record<string,unknown>={})=>{
    setBusy(true);setError('');
    try{await adm(action,data);await refresh();}
    catch(e){setError(String(e));}finally{setBusy(false);setToken('');}
  };
  const open=(page:string)=>void adm('cloud_billing_dashboard',{page}).catch(e=>setError(String(e)));
  const change=(id:string,field:'used'|'limit',value:string)=>setValues(old=>({...old,[id]:{...{used:'',limit:''},...old[id],[field]:value}}));
  return <div className="setting-row"><div style={{width:'100%'}}>
    <ModuleTitle topic="Provider usage" icon="Cloud" level={3}>Supabase plan and usage</ModuleTitle>
    <p>ADM organization only. Live read-only plan and feature entitlements use the official Management API. Billing-cycle usage is separately recorded from the official dashboard; no undocumented billing endpoint or inferred invoice amounts.</p>
    <div className="actions"><button onClick={()=>open('usage')}>Official usage dashboard</button><button onClick={()=>open('billing')}>Official billing dashboard</button><button onClick={()=>open('tokens')}>Scoped token settings</button></div>
    {busy && <p role="status">Processing request…</p>}{error&&<p className="error" role="alert">{error}</p>}
    {!status?.connected&&<><label>Scoped PAT · organization settings read<input type="password" value={token} onChange={e=>setToken(e.target.value)} autoComplete="off" placeholder="sbp_fc…"/></label><button disabled={busy||!token} onClick={async()=>{if(await confirmAction('Read the ADM organization plan and entitlements only, and keep this scoped token in the local Keychain?'))void run('cloud_billing_connect',{token,approved:true});}}>Connect provider reader</button></>}
    {status?.connected&&<div className="actions"><button disabled={busy} onClick={()=>void run('cloud_billing_refresh')}>Refresh provider plan</button><button disabled={busy} onClick={async()=>{if(await confirmAction('Remove the locally saved read-only token?'))void run('cloud_billing_disconnect',{approved:true});}}>Disconnect token</button></div>}
    {status?.provider&&<><p><b>Plan: {status.provider.plan}</b> · Checked {new Date(status.provider.checked_at*1000).toLocaleString()}</p><details><summary>Provider feature entitlements ({status.provider.entitlements.length})</summary><table><thead><tr><th>Feature</th><th>Access</th><th>Limit</th></tr></thead><tbody>{status.provider.entitlements.map(e=><tr key={e.key}><td>{e.key}</td><td>{e.has_access&&e.enabled?'Enabled':'Disabled'}</td><td>{e.unlimited?'Unlimited':e.value!==undefined?e.value+' '+(e.unit||''):e.choices?.join(', ')||'—'}</td></tr>)}</tbody></table></details></>}
    <h4>Record official dashboard usage</h4><p>Copy usage and quota in matching units for the same scope and billing period. Leave unknown quotas blank. Values are operator-entered, not fetched automatically.</p>
    <div className="fields"><label>Period start<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label><label>Period end<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label><label>Observed on<input type="date" value={observed} onChange={e=>setObserved(e.target.value)}/></label></div>
    <details><summary>Enter usage and quotas</summary><table><thead><tr><th>Metric</th><th>Used</th><th>Quota</th></tr></thead><tbody>{METRICS.map(([id,label,unit])=><tr key={id}><td>{label} ({unit})</td><td><input aria-label={label+' used'} type="number" min="0" step="any" value={values[id]?.used||''} onChange={e=>change(id,'used',e.target.value)}/></td><td><input aria-label={label+' quota'} type="number" min="0" step="any" value={values[id]?.limit||''} onChange={e=>change(id,'limit',e.target.value)}/></td></tr>)}</tbody></table></details>
    <button disabled={busy||!start||!end||!observed||!Object.values(values).some(v=>v.used.trim())} onClick={async()=>{if(await confirmAction('Confirm these values were copied from the official usage dashboard for the stated period and scope.'))void run('cloud_billing_save_usage',{approved:true,record:{period_start:start,period_end:end,observed_on:observed,metrics:Object.entries(values).filter(([,v])=>v.used.trim()).map(([metric,v])=>({metric,used:Number(v.used),limit:v.limit.trim()?Number(v.limit):null}))}});}}>Save reviewed usage</button>
    {status?.usage&&<><p>Operator-entered usage · {status.usage.period_start} – {status.usage.period_end} · observed {status.usage.observed_on}{status.usage.stale?' · STALE — refresh from dashboard':''}</p><table><thead><tr><th>Metric</th><th>Used / quota</th><th>Warning</th></tr></thead><tbody>{status.usage.metrics.map(m=><tr key={m.metric}><td>{m.label}</td><td>{m.used.toLocaleString()} / {m.limit?.toLocaleString()??'unknown'} {m.unit}</td><td>{m.percent===null?'No verified quota':m.percent+'% · '+m.level}</td></tr>)}</tbody></table></>}
  </div></div>;
}
