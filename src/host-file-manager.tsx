import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type Root = {id: string; path: string; label: string; mode: 'scan' | 'read' | 'all'};
type Plan = {plan_id: string; root_id: string; operation: string; approved: boolean; created: number;
  files: {path: string; size: number; sha256: string}[]; destination?: string; content_sha256?: string; bytes?: number};
type Status = {roots: Root[]; plans: Plan[]};

// Local Settings only. No remote UI targets, no MCP enrollment or approval route.
export function HostFileManager({projects}: {projects: Project[]}) {
  const [project, setProject] = useState(projects[0]?.id ?? '');
  const [path, setPath] = useState('~');
  const [mode, setMode] = useState<Root['mode']>('scan');
  const [status, setStatus] = useState<Status>({roots: [], plans: []});
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!projects.some(p => p.id === project)) setProject(projects[0]?.id ?? '');
  }, [projects, project]);
  useEffect(() => {
    let active = true;
    setStatus({roots: [], plans: []}); setError(''); setNotice('');
    if (project) void adm<Status>('host_file_status', {project}).then(s => {
      if (active) setStatus(s);
    }).catch(e => {if (active) setError(String(e));});
    return () => {active = false;};
  }, [project]);
  const run = async (action: string, values: Record<string, unknown> = {}, message = '') => {
    if (!project || busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      if (action !== 'host_file_status') await adm(action, {project, ...values});
      setStatus(await adm<Status>('host_file_status', {project}));
      setNotice(message);
    } catch (e) {setError(String(e));}
    finally {setBusy(false);}
  };
  return <section className="panel">
    <div className="section-heading"><h3>Host File Manager</h3>
      <button disabled={busy || !project} onClick={() => void run('host_file_status')}>Refresh folders and plans</button></div>
    <p>Authorize your Home, a project folder or a mounted external volume for one MCP project. OS privacy restrictions and protected paths still apply. All includes scan, read, create, move, recoverable removal and restore. Every mutation requires one reviewed local approval.</p>
    <label>Project<select value={project} disabled={busy} onChange={e => setProject(e.target.value)}>
      {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select></label>
    <label>Folder path<input value={path} disabled={busy} onChange={e => setPath(e.target.value)} placeholder="~/Sites"/></label>
    <label>Folder access<select value={mode} disabled={busy} onChange={e => setMode(e.target.value as Root['mode'])}>
      <option value="scan">Scan only</option><option value="read">Scan and read text</option><option value="all">All supported operations</option>
    </select></label>
    <button disabled={busy || !project || !path.trim()} onClick={() => {
      if (window.confirm(`Authorize ${path} for this MCP project (${mode})? This permits access to eligible files in the selected folder and its subfolders.`))
        void run('host_file_enroll', {path: path.trim(), mode, confirmed: true}, 'Folder enrolled. Review and save the corresponding MCP grants above.');
    }}>Enroll folder</button>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {status.roots.map(r => <div className="setting-row" key={r.id}><div>
      <strong>{r.label} · {r.mode}</strong><p>{r.path}</p>
      <button disabled={busy} onClick={() => {
        if (window.confirm(`Revoke ${r.path}? Existing quarantine files remain on disk and can be recovered locally.`))
          void run('host_file_revoke', {root_id:r.id, confirmed:true}, 'Folder access revoked.');
      }}>Revoke access</button>
    </div></div>)}
    <h4>Pending file operations</h4>
    {!status.plans.length && <p>No current plans. Refresh after an MCP client prepares a plan.</p>}
    {status.plans.map(p => <div className="setting-row" key={p.plan_id}><div>
      <strong>{p.operation} · {status.roots.find(r => r.id === p.root_id)?.path ?? 'Folder'}</strong>
      <p>{p.files.length} selected file(s) · {p.files.reduce((n,f) => n + f.size, 0).toLocaleString()} bytes</p>
      {!!p.files.length && <details open><summary>Exact file selection</summary><ul>{p.files.map(f => <li key={f.path}>{f.path} · {f.size.toLocaleString()} B</li>)}</ul></details>}
      {p.destination && <p>Destination: {p.destination}</p>}
      {p.content_sha256 && <p>New text: {p.bytes} bytes · SHA-256: <code>{p.content_sha256}</code></p>}
      <p>Plan: <code>{p.plan_id}</code>. Expires 15 minutes after creation. No overwrite or permanent deletion.</p>
      <button disabled={busy || p.approved} onClick={() => {
        if (window.confirm(`Approve only this exact ${p.operation} plan? Review the listed paths before approving.`))
          void run('host_file_approve', {root_id:p.root_id, plan_id:p.plan_id, confirmed:true}, 'Approved once. The MCP client may execute this exact plan.');
      }}>{p.approved ? 'Approved' : 'Approve exact plan'}</button>
    </div></div>)}
  </section>;
}
