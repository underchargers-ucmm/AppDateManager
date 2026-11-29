import {useCallback, useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';

type Policy = Record<string, string[]>;
type Access = {
  revision: number; available: boolean; attached: boolean; legacy_projects: string[]; legacy_operations: string[];
  projects?: Policy; routine: string[]; approval: string[]; new_operations: string[];
  service_running: boolean; verified_since_restart: boolean; last_mcp_response?: {at: number; version: string};
};
type Mode = 'load' | 'save' | 'routine' | 'attach';

export function McpPermissions({projects}: {projects: Project[]}) {
  const [profile, setProfile] = useState('homebrew-arm');
  const [access, setAccess] = useState<Access>();
  const [policy, setPolicy] = useState<Policy>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    const info = await adm<Access>('mcp_permissions_status', {profile});
    setAccess(info);
    setPolicy(info.projects ?? Object.fromEntries(info.legacy_projects.map(id => [id, info.legacy_operations])));
  }, [profile]);

  useEffect(() => {
    setAccess(undefined); setPolicy({}); setError(''); setNotice('');
    void load().catch(err => setError(String(err)));
  }, [load]);

  const update = async (mode: Mode) => {
    if (!access && mode !== 'load') return;
    setBusy(true); setError(''); setNotice('');
    try {
      if (mode === 'attach') {
        await adm('mcp_permissions_attach', {profile});
        setNotice('Tunnel restarted. Make an MCP request through the connector, then refresh to confirm connectivity.');
      } else if (mode !== 'load') {
        await adm('mcp_permissions_save', {profile, revision: access?.revision, projects: policy,
          selected: Object.keys(policy), routine: mode === 'routine'});
        setNotice('Grants saved.');
      }
      await load();
    } catch (err) {setError(String(err));}
    finally {setBusy(false);}
  };

  const selected = Object.keys(policy);
  const toggleProject = (id: string, checked: boolean) => setPolicy(previous => {
    const next = {...previous};
    if (checked) next[id] = [];
    else delete next[id];
    return next;
  });
  const toggleGrant = (id: string, op: string, checked: boolean) => setPolicy(previous => ({
    ...previous, [id]: checked ? [...previous[id], op] : previous[id].filter(item => item !== op),
  }));

  return <section className="panel">
    <div className="section-heading"><h2>MCP permissions</h2>
      <button disabled={busy} onClick={() => void update('load')}>Refresh status</button></div>
    <label>Tunnel profile<select value={profile} disabled={busy} onChange={e => setProfile(e.target.value)}>
      <option value="homebrew-arm">Homebrew · Apple silicon</option><option value="homebrew-intel">Homebrew · Intel</option>
    </select></label>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {access && <>
      <p>{access.attached ? 'Permission profile attached.' : access.available ? 'Existing tunnel detected.' : 'No editable local Homebrew tunnel config detected.'}
        {access.attached && (access.verified_since_restart ? ' MCP responded after the latest restart.' :
          access.service_running ? ' Service running. Awaiting an MCP response.' : ' Service status unavailable.')}</p>
      {access.last_mcp_response && <small>Latest MCP response {stamp(access.last_mcp_response.at)} · ADM {access.last_mcp_response.version ?? 'source'}</small>}
      {!!access.revision && !!access.new_operations.length && <p>New operations to review · {access.new_operations.map(label).join(', ')}</p>}
      {projects.map(project => <div className="setting-row" key={project.id}>
        <div>
          <label className="toggle"><input type="checkbox" checked={Object.hasOwn(policy, project.id)}
            onChange={e => toggleProject(project.id, e.target.checked)}/>{project.name}</label>
          {policy[project.id] && <details><summary>Operation grants</summary>
            <div className="actions">{[...access.routine, ...access.approval].map(op => <label className="toggle" key={op}>
              <input type="checkbox" checked={policy[project.id].includes(op)}
                onChange={e => toggleGrant(project.id, op, e.target.checked)}/>{label(op)}{access.approval.includes(op) ? ' (approval required)' : ''}
            </label>)}</div>
          </details>}
        </div>
      </div>)}
      <div className="actions editor-footer">
        <button disabled={busy} onClick={() => void update('save')}>Save grants</button>
        <button className="primary" disabled={busy || !selected.length} onClick={() => void update('routine')}>Authorize routine operations</button>
        <button disabled={busy || !access.available || !access.revision} onClick={() => void update('attach')}>
          {access.attached ? 'Restart tunnel' : 'Connect and restart tunnel'}
        </button>
      </div>
    </>}
  </section>;
}

const label = (operation: string) => operation.replaceAll('_', ' ');
