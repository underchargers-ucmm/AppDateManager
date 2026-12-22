import {useEffect, useRef, useState} from 'react';
import {adm, type Project} from './adm';

type Root = {id: string; path: string; label: string; mode: 'scan' | 'read' | 'all'};
type Plan = {plan_id: string; root_id: string; operation: string; approved: boolean; created: number;
  files: {path: string; size: number; sha256: string}[]; destination?: string; content_sha256?: string; bytes?: number};
type Status = {roots: Root[]; plans: Plan[]};
type Review = {project: string; title: string; detail: string; label: string;
  action: 'host_file_enroll' | 'host_file_revoke' | 'host_file_approve';
  values: Record<string, unknown>};
const modes = {scan: 'Scan only', read: 'Scan and read text', all: 'All supported operations'} as const;

// Local Settings only. No remote UI targets, no MCP enrollment or approval route.
export function HostFileManager({projects}: {projects: Project[]}) {
  const [project, setProject] = useState('');
  const [path, setPath] = useState('~');
  const [mode, setMode] = useState<Root['mode']>('scan');
  const [status, setStatus] = useState<Status>({roots: [], plans: []});
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [review, setReview] = useState<Review>();
  const inFlight = useRef(false);
  useEffect(() => {
    if (!projects.some(p => p.id === project)) setProject('');
  }, [projects, project]);
  useEffect(() => {
    let active = true;
    setStatus({roots: [], plans: []}); setError(''); setNotice(''); setReview(undefined);
    setLoading(Boolean(project));
    if (project) void adm<Status>('host_file_status', {project}).then(s => {
      if (active) setStatus(s);
    }).catch(e => {if (active) setError(String(e));}).finally(() => {if (active) setLoading(false);});
    return () => {active = false;};
  }, [project]);
  const run = async (request?: Review) => {
    if (!project || loading || inFlight.current || (request && request.project !== project)) return;
    inFlight.current = true;
    setBusy(true); setError(''); setNotice('');
    let saved = false;
    try {
      const receipt = request ? await adm<Root | Plan | {revoked: string}>(request.action, {project, ...request.values, confirmed: true}) : undefined;
      saved = Boolean(request);
      const refreshed = await adm<Status>('host_file_status', {project});
      setStatus(refreshed);
      if (!request) {setNotice('Folders and pending plans refreshed.'); return;}
      if (request.action === 'host_file_enroll') {
        const root = receipt as Root;
        if (!refreshed.roots.some(r => r.id === root.id && r.mode === root.mode && r.path === root.path))
          throw new Error('Enrollment returned but could not be verified in the saved folders.');
        setNotice('Folder enrolled: ' + root.path + ' · ' + modes[root.mode] + '.');
      } else if (request.action === 'host_file_revoke') {
        if (refreshed.roots.some(r => r.id === request.values.root_id)) throw new Error('Revocation could not be verified.');
        setNotice('Folder access revoked.');
      } else {
        if (!refreshed.plans.some(p => p.plan_id === request.values.plan_id && p.approved))
          throw new Error('Approval could not be verified.');
        setNotice('Exact plan approved once. The MCP client may execute it.');
      }
    } catch (e) {
      setError((saved ? 'The action returned successfully but verification failed. Refresh folders and plans before retrying. ' : 'Action not confirmed successful. ') + String(e));
    } finally {setReview(undefined); inFlight.current = false; setBusy(false);}
  };
  const locked = busy || loading || Boolean(review);
  return <section className="panel">
    <div className="section-heading"><h3>Host File Manager</h3>
      <button disabled={locked || !project} onClick={() => void run()}>{busy && !review ? 'Refreshing…' : 'Refresh folders and plans'}</button></div>
    <p>Authorize your Home, a project folder or a mounted external volume for one MCP project. OS privacy restrictions and protected paths still apply. All includes scan, read, create, move, recoverable removal and restore. Every mutation requires one reviewed local approval.</p>
    <label>Project<select value={project} disabled={locked} onChange={e => setProject(e.target.value)}>
      <option value="">Choose a project for folder access</option>
      {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select></label>
    <label>Folder path<input value={path} disabled={locked} onChange={e => setPath(e.target.value)} placeholder="~/Sites"/></label>
    <label>Folder access<select value={mode} disabled={locked} onChange={e => setMode(e.target.value as Root['mode'])}>
      <option value="scan">Scan only</option><option value="read">Scan and read text</option><option value="all">All supported operations</option>
    </select></label>
    <button className="primary" disabled={locked || !project || !path.trim()} onClick={() => {
      setError(''); setNotice('');
      setReview({project, title: 'Confirm folder enrollment', label: 'Confirm enrollment',
        detail: 'Authorize ' + path.trim() + ' for ' + (projects.find(p => p.id === project)?.name ?? project) + ' · ' + modes[mode] + '. Eligible files in this folder and its subfolders may be accessed. Protected paths and local approval requirements still apply.',
        action: 'host_file_enroll', values: {path: path.trim(), mode}});
    }}>{busy && review?.action === 'host_file_enroll' ? 'Enrolling…' : 'Enroll folder'}</button>
    {loading && <p role="status">Loading saved folders and pending plans…</p>}
    {busy && <p role="status" aria-live="polite">Submitting and verifying saved state…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="notice">{notice}</p>}
    {!loading && !status.roots.length && <p>{project ? "No folders enrolled for this project." : "Select a project to review its folder grants."}</p>}
    {status.roots.map(r => <div className="setting-row" key={r.id}><div>
      <strong>{r.label} · {r.mode}</strong><p>{r.path}</p>
      <button disabled={locked} onClick={() => {
        setError(''); setNotice('');
        setReview({project, title: 'Revoke folder access?', label: 'Revoke access',
          detail: r.path + ' · Existing quarantine files remain on disk and can be recovered locally.',
          action: 'host_file_revoke', values: {root_id:r.id}});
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
      <button disabled={locked || p.approved} onClick={() => {
        setError(''); setNotice('');
        setReview({project, title: 'Approve exact file operation?', label: 'Approve once',
          detail: p.operation + ' · ' + (status.roots.find(r => r.id === p.root_id)?.path ?? 'Folder') + ' · Plan ' + p.plan_id + '. ' + p.files.length + ' selected files. Review the exact selection below. Approval is single-use.',
          action: 'host_file_approve', values: {root_id:p.root_id, plan_id:p.plan_id}});
      }}>{p.approved ? 'Approved' : 'Approve exact plan'}</button>
    </div></div>)}
    {review && <div className="scrim"><div className="dialog panel" role="alertdialog" aria-modal="true" aria-label={review.title} style={{maxHeight:'85vh', overflowY:'auto'}}>
      <h2>{review.title}</h2><p>{review.detail}</p>
      {review.action === 'host_file_approve' && status.plans.filter(p => p.plan_id === review.values.plan_id).map(p => <div key={p.plan_id}>
        <ul>{p.files.map(f => <li key={f.path}>{f.path} · {f.size.toLocaleString()} B</li>)}</ul>
        {p.destination && <p>Destination: {p.destination}</p>}
        {p.content_sha256 && <p>New text: {p.bytes} bytes · SHA-256: {p.content_sha256}</p>}
      </div>)}
      {busy && <p role="status">Submitting and verifying…</p>}
      <div className="actions editor-footer"><button autoFocus disabled={busy} onClick={() => {setReview(undefined); setNotice('Action cancelled. No changes submitted.');}}>Cancel</button>
        <button className="primary" disabled={busy} onClick={() => void run(review)}>{busy ? 'Submitting…' : review.label}</button></div>
    </div></div>}
  </section>;
}
