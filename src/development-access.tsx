import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

export type Access = {profile: string | null; revision: number; automatic: string[]; requires_separate_grant: string[];
  consequential: string[]; profile_operations: Record<string, string[]>; interactive_platform: boolean};
export const accessNames: Record<string, string> = {
  read_only: 'Read Only', standard_development: 'Standard Development', full_development: 'Full Development Access',
};
export function DevelopmentAccess({project}: {project: Project}) {
  const [status, setStatus] = useState<Access>();
  const [selection, setSelection] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  useEffect(() => {
    let live = true;
    void adm<Access>('project_access', {project: project.id}).then(value => {
      if (live) {setStatus(value); setSelection(value.profile ?? '');}
    }).catch(reason => {if (live) setError(String(reason));});
    return () => {live = false;};
  }, [project.id]);
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Project access" icon="Shield"/><small>{project.name}</small></div></div>
    {busy && <p role="status">Saving access…</p>}{notice && <p role="status">{notice}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {status && <>
      <p className="muted">Access applies to this project and to tunnel connections authorized for it. Production releases have a separate approval.</p>
      <div className="actions">
        <select aria-label="Project access profile" value={selection} onChange={e => setSelection(e.target.value)}>
          <option value="">Existing permission grants</option>
          {Object.entries(accessNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <button className="primary" disabled={busy || (selection || null) === status.profile} onClick={async () => {
          const added = (status.profile_operations[selection] ?? []).filter(name => !status.automatic.includes(name));
          const changes = added.length ? '\n\nAdds ' + added.map(name => name.replaceAll('_', ' ')).join(', ') : '';
          if (!await confirmAction(`Apply ${accessNames[selection] ?? 'existing permission grants'} to ${project.name}?` + changes)) return;
          setBusy(true); setError(''); setNotice('');
          try {setStatus(await adm<Access>('save_project_access', {project: project.id, profile: selection || null, revision: status.revision, confirmed: true})); setNotice('Project access saved.');}
          catch (reason) {setError(String(reason));}
          finally {setBusy(false);}
        }}>Save access</button>
      </div>
      <small>{status.profile ? accessNames[status.profile] : 'Using existing tunnel grants'}</small>
      {status.profile === 'full_development' && !status.interactive_platform && <p className="error">Interactive PTY requires the macOS sandbox runtime.</p>}
      <details><summary>Permission diagnostics</summary>
        <p><b>Profile operations</b> {status.automatic.map(name => name.replaceAll('_', ' ')).join(', ') || 'None'}</p>
        <p><b>Separate grants and approvals</b> {status.requires_separate_grant.map(name => name.replaceAll('_', ' ')).join(', ')}</p>
      </details>
    </>}
  </section>;
}

type HostAccess = {enabled: boolean; revision: number; default_profile: string | null; roots: string[]};
export function OwnerHostAccess() {
  const [status, setStatus] = useState<HostAccess>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void adm<HostAccess>('host_access_status').then(setStatus).catch(reason => setError(String(reason)));
  }, []);
  if (!status) return error ? <p className="error" role="alert">{error}</p> : null;
  const toggle = async () => {
    const enable = !status.enabled;
    if (!await confirmAction(enable
      ? 'Enable Owner Host Access?\n\nAuthorized MCP connections with host grants can run commands as you, manage files in your development locations, register projects and update, restart or roll back ADM. New projects get Full Development Access.'
      : 'Disable Owner Host Access? Host commands, files, project registration and self-maintenance stop for all connections.')) return;
    setBusy(true); setError('');
    try {setStatus(await adm<HostAccess>('host_access_set', {enabled: enable, revision: status.revision, confirmed: true, default_profile: 'full_development'}));}
    catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  };
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Owner host access" icon="Shield"/><small>{status.enabled ? 'Enabled' : 'Disabled'}</small></div></div>
    <p className="muted">One local switch for host commands, host files, project registration and ADM self-maintenance over the authenticated tunnel. Per-project grants still apply. Locations: {status.roots.join(', ')}.</p>
    {error && <p className="error" role="alert">{error}</p>}
    <button className={status.enabled ? '' : 'primary'} disabled={busy} onClick={toggle}>{status.enabled ? 'Disable owner host access' : 'Enable owner host access'}</button>
  </section>;
}
