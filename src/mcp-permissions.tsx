import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useCallback, useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';
import {HostFileManager} from './host-file-manager';
import {OwnerHostAccess} from './development-access';

type Policy = Record<string, string[]>;
type Access = {
  revision: number; available: boolean; attached: boolean; legacy_projects: string[]; legacy_operations: string[];
  projects?: Policy; routine: string[]; approval: string[]; available_operations?: string[]; new_operations: string[];
  new_routine?: string[]; new_approval?: string[];
  project_diagnostics?: Record<string, {granted: string[]; missing_routine: string[]; missing_approval: string[]; unsupported: string[]}>;
  development_profiles?: Record<string, {profile: string | null; automatic: string[]}>;
  service_running: boolean; verified_since_restart: boolean; last_mcp_response?: {at: number; version: string};
};
type Mode = 'load' | 'save' | 'attach';
const operationCatalog = (access: Access) => [...new Set([...(access.available_operations ?? []), ...access.routine, ...access.approval])].sort();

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
    const available = new Set(operationCatalog(info));
    const saved = info.projects ?? Object.fromEntries(info.legacy_projects.map(id => [id, info.legacy_operations]));
    setPolicy(Object.fromEntries(Object.entries(saved).map(([id, grants]) => [id, grants.filter(op => available.has(op))])));
  }, [profile]);

  useEffect(() => {
    setAccess(undefined); setPolicy({}); setError(''); setNotice('');
    void load().catch(err => setError(String(err)));
  }, [load]);

  const update = async (mode: Mode) => {
    if (busy || (!access && mode !== 'load')) return;
    setBusy(true); setError(''); setNotice('');
    try {
      if (mode === 'attach') {
        await adm('mcp_permissions_attach', {profile});
        setNotice('Tunnel restarted. Make an MCP request through the connector, then refresh to confirm connectivity.');
      } else if (mode !== 'load') {
        await adm('mcp_permissions_save', {profile, revision: access?.revision, projects: policy,
          selected: Object.keys(policy), routine: false});
        setNotice('Grants saved. Refreshing effective permissions…');
      }
      await load();
      if (mode === 'save') setNotice('Grants saved and refreshed.');
      if (mode === 'load') setNotice('Permission status refreshed.');
    } catch (err) {setError(String(err));}
    finally {setBusy(false);}
  };

  const selected = Object.keys(policy);
  const operations = access ? operationCatalog(access) : [];
  const selectGrants = async (ids: string[], all: boolean) => {
    if (!access || !ids.length) return;
    if (all && !await confirmAction(`Select every available permission for ${ids.length} project(s), including sensitive release, credential-related and device operations? Review and save the draft. Existing action-level approval requirements still apply.`)) return;
    const grants = all ? operationCatalog(access) : access.routine;
    setPolicy(previous => {
      const next = {...previous};
      for (const id of ids) next[id] = all ? [...grants] : [...new Set([...(next[id] ?? []), ...grants])];
      return next;
    });
    setNotice(all ? 'All available grants selected in draft. Review and save to authorize.' : 'Routine grants selected in draft. Separate grants were not changed.');
  };
  const canonical = (value: Policy) => JSON.stringify(Object.entries(value)
    .map(([id, ops]) => [id, [...ops].sort()]).sort());
  const saved = access?.projects ?? Object.fromEntries((access?.legacy_projects ?? []).map(id => [id, access?.legacy_operations ?? []]));
  const hasUnsaved = canonical(policy) !== canonical(saved);
  const toggleProject = (id: string, checked: boolean) => setPolicy(previous => {
    const next = {...previous};
    if (checked) next[id] = [];
    else delete next[id];
    return next;
  });
  const toggleGrant = (id: string, op: string, checked: boolean) => setPolicy(previous => ({
    ...previous, [id]: checked ? [...previous[id], op] : previous[id].filter(item => item !== op),
  }));
  const setGroup = (id: string, ops: string[], checked: boolean) => setPolicy(previous => ({
    ...previous, [id]: checked ? [...new Set([...previous[id], ...ops])] : previous[id].filter(item => !ops.includes(item)),
  }));
  const groups = access ? [
    ['Routine', operations.filter(op => access.routine.includes(op))],
    ['Development', operations.filter(op => !access.routine.includes(op) && !access.approval.includes(op))],
    ['Separate authorization', operations.filter(op => access.approval.includes(op))],
  ] as const : [];

  return <section className="panel">
    <div className="section-heading"><ModuleTitle topic="MCP permissions" icon="Shield"/>
      <button disabled={busy} onClick={() => void update('load')}>Refresh status</button></div>
    <div className="tabs" role="radiogroup" aria-label="Tunnel profile">
      {Object.entries(tunnelProfiles).map(([value, name]) => <button key={value} type="button" role="radio" aria-checked={profile === value}
        className={profile === value ? 'selected' : ''} disabled={busy} onClick={() => setProfile(value)}>{name}</button>)}
    </div>
    {busy && <p role="status">Updating MCP permissions…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {access && <>
      <p>{access.attached ? 'Permission profile attached.' : access.available ? 'Existing tunnel detected.' : 'No editable local Homebrew tunnel config detected.'}
        {access.attached && (access.verified_since_restart ? ' MCP responded after the latest restart.' :
          access.service_running ? ' Service running. Awaiting an MCP response.' : ' Service status unavailable.')}</p>
      {access.last_mcp_response && <small>Latest MCP response {stamp(access.last_mcp_response.at)} · ADM {access.last_mcp_response.version ?? 'source'}</small>}
      {!!access.new_operations.length && <div className="setting-row"><div>
        <strong>New operation permissions available</strong>
        <p>Existing grants are preserved. Review new capabilities before enabling them.</p>
        <p>New · {access.new_operations.map(label).join(', ')}</p>
        {!!access.new_routine?.length && <p>Routine · {access.new_routine.map(label).join(', ')}</p>}
        {!!access.new_approval?.length && <p>Separate authorization · {access.new_approval.map(label).join(', ')}</p>}
      </div></div>}
      <p>Select all permissions to include routine, development and separate grants. This only edits the draft. Project access profiles and action-level approvals still apply.</p>
      <div className="actions">
        <button disabled={busy || !selected.length} onClick={() => selectGrants(selected,true)}>Select all permissions · selected projects</button>
        <button disabled={busy || !projects.length} onClick={() => selectGrants(projects.map(project => project.id),true)}>Select all permissions · all configured projects</button>
        <button disabled={busy || !selected.length} onClick={() => selectGrants(selected,false)}>Select routine only · selected projects</button>
        <button disabled={busy || !projects.length} onClick={() => selectGrants(projects.map(project => project.id),false)}>Select routine only · all configured projects</button>
      </div>
      {projects.map(project => <div className="setting-row" key={project.id}>
        <div>
          <label className="toggle"><input type="checkbox" checked={Object.hasOwn(policy, project.id)}
            disabled={busy} onChange={e => toggleProject(project.id, e.target.checked)}/>{project.name}</label>
          {policy[project.id] && <>
            <p>{operations.filter(op => policy[project.id].includes(op)).length}/{operations.length} permissions selected in draft · {policy[project.id].filter(op => access.routine.includes(op)).length}/{access.routine.length} routine · {policy[project.id].filter(op => access.approval.includes(op)).length}/{access.approval.length} separate grants</p>
            <small>Effective saved access: {access.project_diagnostics?.[project.id]?.granted.length ?? 0}/{operations.length}. Profile: {label(access.development_profiles?.[project.id]?.profile ?? 'explicit grants')}. Read Only and Standard Development restrict effective access even when all explicit grants are selected.</small>
            {!!access.project_diagnostics?.[project.id]?.unsupported.length && <p>Retired grants will be removed when saved: {access.project_diagnostics?.[project.id]?.unsupported.map(label).join(', ')}</p>}
            <div className="actions">
              <button disabled={busy} onClick={() => selectGrants([project.id],true)}>Select all permissions for this project</button>
              <button disabled={busy} onClick={() => selectGrants([project.id],false)}>Select routine only</button>
            </div>
            <details><summary>Operation grants</summary>
            {groups.map(([group, ops]) => !!ops.length && <fieldset className="grant-group" key={group} disabled={busy}>
              <legend>{group} · {ops.filter(op => policy[project.id].includes(op)).length}/{ops.length}</legend>
              <div className="actions">
                <button type="button" onClick={async () => (group !== 'Separate authorization' || await confirmAction(
                  `Select every separate-authorization grant for ${project.name}? Action-level approvals still apply.`)) && setGroup(project.id, ops, true)}>Select all</button>
                <button type="button" onClick={() => setGroup(project.id, ops, false)}>Clear all</button>
              </div>
              <div className="grant-grid">{ops.map(op => <label className="toggle" key={op}>
                <input type="checkbox" checked={policy[project.id].includes(op)}
                  onChange={e => toggleGrant(project.id, op, e.target.checked)}/>
                <span>{label(op)}{access.development_profiles?.[project.id]?.automatic.includes(op) ? <small className="muted"> · included by profile</small> : null}</span>
              </label>)}</div>
            </fieldset>)}
          </details></>}
        </div>
      </div>)}
      {hasUnsaved && <p role="status">Unsaved permission changes. Save before connecting or restarting.</p>}
      <div className="actions editor-footer">
        <button className="primary" disabled={busy} onClick={() => void update('save')}>Save reviewed grants</button>
        <button disabled={busy || hasUnsaved || !access.available || !access.revision} onClick={() => void update('attach')}>
          {access.attached ? 'Restart tunnel' : 'Connect and restart tunnel'}
        </button>
      </div>
    </>}
    <OwnerHostAccess/>
    <HostFileManager projects={projects}/>
  </section>;
}

const label = (operation: string) => operation.replaceAll('_', ' ');
const tunnelProfiles = {'homebrew-arm': 'Homebrew · Apple silicon', 'homebrew-intel': 'Homebrew · Intel'};
