import {useEffect, useState} from 'react';
import {adm, stamp} from './adm';
import {confirmAction} from './action-feedback';

type Review = {
  id: string; project: string; scope: string; kind: string; profile: string;
  chat_eligible?: boolean; decision_channel?: string; state: string; created: number; expires: number; review_digest: string;
  before: Record<string, unknown>; after: Record<string, unknown>;
};
type Change = {field: string; before: unknown; after: unknown};
function differences(before: unknown, after: unknown, path = ''): Change[] {
  if (JSON.stringify(before) === JSON.stringify(after)) return [];
  if (before && after && typeof before === 'object' && typeof after === 'object' && !Array.isArray(before) && !Array.isArray(after)) {
    const a = before as Record<string, unknown>, b = after as Record<string, unknown>;
    return [...new Set([...Object.keys(a), ...Object.keys(b)])].flatMap(key =>
      differences(a[key], b[key], path ? path + ' / ' + key : key));
  }
  return [{field:path, before, after}];
}
const show = (value: unknown) => value === undefined ? 'Not set' : typeof value === 'string' ? value : JSON.stringify(value);
const kindName: Record<string,string> = {permissions:'MCP permissions', project_access:'Project access', ai_workspace:'AI Workspace', worker:'Worker preferences', host_preferences:'Host preferences', agent_terminal:'Agent terminal'};

export function AdminSettingsReviews() {
  const [rows, setRows] = useState<Review[]>([]);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const load = async () => setRows(await adm<Review[]>('admin_settings_reviews'));
  useEffect(() => {
    let live = true;
    const refresh = () => void adm<Review[]>('admin_settings_reviews').then(value => {if(live)setRows(value);})
      .catch(e => {if(live)setError(String(e));});
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => {live = false; clearInterval(timer);};
  }, []);
  const decide = async (row: Review, approve: boolean) => {
    if (busy) return;
    setBusy(row.id); setError(''); setNotice('');
    try {
      if (!await confirmAction(approve
        ? 'Apply only these reviewed ADM settings? Existing action-level approvals still apply.'
        : 'Reject this request? No ADM settings will change.')) {
        setNotice('Review cancelled. Nothing changed.'); return;
      }
      const receipt = await adm<Review>('admin_settings_decide', {id:row.id, review_digest:row.review_digest, approved:approve});
      await load();
      setNotice(receipt.state === 'applied' ? 'Approved settings saved.' : 'Request rejected. Nothing changed.');
    } catch(e) {setError(String(e));} finally {setBusy('');}
  };
  const pending = rows.filter(row => row.state === 'pending');
  const history = rows.filter(row => row.state !== 'pending');
  return <section className="panel" data-adm-private>
    <div className="section-heading"><div><h3>Settings approval inbox</h3><small>{pending.length} awaiting review</small></div>
      <button disabled={!!busy} onClick={() => void load().catch(e => setError(String(e)))}>Refresh</button></div>
    <p className="muted">Routine settings can be reviewed in chat using native confirmation or the separately granted chat execution permission. Security and new access grants still require local owner review.</p>
    {error && <p className="error" role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!pending.length && <p>No pending settings requests.</p>}
    {pending.map(row => {
      const names = row.before.projects as Record<string,string>;
      const changes = differences(row.before,row.after).filter(c => !c.field.endsWith(' / revision') && c.field !== 'revision');
      return <div key={row.id} className="setting-row"><div style={{minWidth:0,overflowWrap:'anywhere'}}>
        <strong>{kindName[row.kind] ?? row.kind} · {row.scope === '*' ? 'All projects' : names[row.scope]}</strong>
        <p className="muted">{Object.values(names).join(', ')} · {row.profile} · Expires {stamp(row.expires)}</p>
        <p className="muted">{row.chat_eligible ? 'Routine chat review eligible' : 'Local owner review required'}</p>
        <details open><summary>Review {changes.length} changes</summary>
          {changes.length ? changes.map(change => {
            const name = change.field.split(' / ').map(part => names[part] ?? part.replaceAll('_',' ')).join(' / ');
            return <div key={change.field} className="setting-row"><div style={{minWidth:0,overflowWrap:'anywhere'}}>
              <strong>{name}</strong><p className="muted">Before: {show(change.before)}</p><p>After: {show(change.after)}</p>
            </div></div>;
          }) : <p>No effective changes beyond the settings revision.</p>}
        </details>
        <div className="actions"><button className="primary" disabled={!!busy} onClick={() => void decide(row,true)}>{busy === row.id ? 'Reviewing…' : 'Approve and apply'}</button>
          <button disabled={!!busy} onClick={() => void decide(row,false)}>Reject</button></div>
      </div></div>;
    })}
    {!!history.length && <details><summary>Past requests ({history.length})</summary>
      {history.slice(0,20).map(row => <p key={row.id}>{kindName[row.kind] ?? row.kind} · {row.state} · {row.decision_channel === 'mcp_elicitation' ? 'Native chat review · ' : row.decision_channel === 'delegated_mcp' ? 'Delegated chat execution · ' : ''}{stamp(row.created)}</p>)}</details>}
  </section>;
}

type LogSource = {source:string;available:boolean;size?:number;mode?:string};
type LogPage = {source:string;generation:string;output:string;next_offset:number;size:number;eof:boolean;reset_required?:boolean;blocked?:string;waiting_for_complete_line?:boolean};
export function AdminDiagnosticLogs() {
  const [sources,setSources] = useState<LogSource[]>([]);
  const [source,setSource] = useState('tunnel_stderr');
  const [page,setPage] = useState<LogPage>();
  const [query,setQuery] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const catalog = async () => setSources((await adm<{sources:LogSource[]}>('admin_diagnostic_logs')).sources);
  useEffect(() => {void catalog().catch(e=>setError(String(e)));}, []);
  const read = async (mode:'tail'|'start'|'next') => {
    if (busy) return;
    setBusy(true); setError('');
    try{
      const next=await adm<LogPage>('admin_diagnostic_logs',{source,query:query.trim() || undefined,
        ...(mode==='start'?{offset:0}:mode==='next'&&page?{offset:page.next_offset,generation:page.generation}:{})});
      if(next.reset_required){setPage(undefined);setError('Log changed or rotated. Start again or load the latest page.');}
      else setPage(next);
      await catalog();
    }catch(e){setError(String(e));}finally{setBusy(false);}
  };
  return <section className="panel" data-adm-private><div className="section-heading"><div><h3>Diagnostic logs</h3><small>Available even when the tunnel is offline</small></div>
    <button disabled={busy} onClick={() => void catalog().catch(e=>setError(String(e)))}>Refresh sources</button></div>
    <label className="ai-field">Log source<select value={source} disabled={busy} onChange={e=>{setSource(e.target.value);setPage(undefined);}}>
      {sources.map(item=><option key={item.source} value={item.source} disabled={!item.available}>{item.source.replaceAll('_',' ')} · {item.available ? ((item.size??0)/1024).toFixed(0)+' KB' : 'Unavailable'}</option>)}</select></label>
    <label className="ai-field">Filter<input value={query} disabled={busy} placeholder="DNS, timeout, error…" onChange={e=>{setQuery(e.target.value);setPage(undefined);}}/></label>
    <div className="actions"><button className="primary" disabled={busy} onClick={()=>void read('tail')}>{busy?'Reading…':'Latest'}</button>
      <button disabled={busy} onClick={()=>void read('start')}>From beginning</button>
      <button disabled={busy||!page||page.eof||!!page.blocked} onClick={()=>void read('next')}>Next page</button></div>
    <p className="muted">Build and device logs remain in Live Logs. Tunnel and audit logs omit private transport payloads and command contents.</p>
    {error&&<p className="error" role="alert">{error}</p>}
    {page&&<><small>{page.next_offset} / {page.size} bytes{page.eof?' · End':''}</small>{page.blocked&&<p role="status">{page.blocked}</p>}
      <pre className="terminal" style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',maxHeight:'24rem',overflow:'auto'}}>{page.output || 'No matching complete records.'}</pre></>}
  </section>;
}
