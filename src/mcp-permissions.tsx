import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useCallback, useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';
import {HostFileManager} from './host-file-manager';
import {OwnerHostAccess} from './development-access';
import {AdminSettingsReviews, AdminDiagnosticLogs} from './admin-settings-review';

type Policy = Record<string, string[]>;
type Access = {
  revision: number; available: boolean; attached: boolean; legacy_projects: string[]; legacy_operations: string[];
  projects?: Policy; shared?: {defaults:Record<string,boolean>;overrides:Record<string,Record<string,boolean>>}; routine: string[]; approval: string[]; available_operations?: string[]; new_operations: string[];
  new_routine?: string[]; new_approval?: string[];
  project_diagnostics?: Record<string, {granted: string[]; missing_routine: string[]; missing_approval: string[]; unsupported: string[]}>;
  development_profiles?: Record<string, {profile: string | null; automatic: string[]}>;
  work_tunnel?:string; service_running: boolean; verified_since_restart: boolean; last_mcp_response?: {at: number; version: string};
};
type Mode = 'load' | 'save' | 'attach' | 'inherit';
const MEMBER = '@member';
const CHAT_EXECUTION = 'apply_reviewed_routine_settings';
const operationCatalog = (access: Access) => [...new Set([...(access.available_operations ?? []), ...access.routine, ...access.approval])].sort();

export function McpPermissions({projects}: {projects: Project[]}) {
  const [profile, setProfile] = useState('homebrew-arm');
  const [scope, setScope] = useState('');
  const [access, setAccess] = useState<Access>();
  const [policy, setPolicy] = useState<Policy>({});
  const [sharedDraft, setSharedDraft] = useState<Record<string,boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    const info = await adm<Access>('mcp_permissions_status', {profile});
    setAccess(info);
    setSharedDraft({});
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
    const enablesChat = mode === 'save' && (scope
      ? policy[scope]?.includes(CHAT_EXECUTION) && !saved[scope]?.includes(CHAT_EXECUTION)
      : commonGrant(CHAT_EXECUTION) === true && access?.shared?.defaults[CHAT_EXECUTION] !== true);
    const reviewMessage = mode === 'inherit'
      ? 'Remove this project’s permission overrides and use the saved shared settings?'
      : scope ? 'Save only this project’s reviewed permissions as its override? Existing approvals still apply.'
      : 'Save the shared permission defaults for all configured projects? Explicit project overrides remain in effect. Existing action-level approvals and project access profiles still apply.';
    if ((mode === 'save' || mode === 'inherit') && !await confirmAction(reviewMessage + (enablesChat
      ? ' Chat execution delegates exact routine settings to this MCP profile without another local click. The client is responsible for asking the chat user; ADM cannot independently verify chat identity. New grants and security changes remain local.'
      : ''))) return;
    setBusy(true); setError(''); setNotice('');
    try {
      if (mode === 'attach') {
        await adm('mcp_permissions_attach', {profile});
        setNotice('Tunnel restarted. Make an MCP request through the connector, then refresh to confirm connectivity.');
      } else if (mode !== 'load') {
        await adm('mcp_permissions_save', {profile, revision: access?.revision, projects: policy,
          scope:scope || '*', project_ids:ids, changes:scope ? {} : sharedValues(), inherit:mode === 'inherit', confirmed:true});
        setNotice('Grants saved. Refreshing effective permissions…');
      }
      await load();
      if (mode === 'save' || mode === 'inherit') setNotice('Grants saved and refreshed.');
      if (mode === 'load') setNotice('Permission status refreshed.');
    } catch (err) {setError(String(err));}
    finally {setBusy(false);}
  };

  const ids = projects.map(project => project.id);
  const visibleProjects = scope ? projects.filter(project => project.id === scope) : [];
  const operations = access ? operationCatalog(access) : [];
  const commonGrant = (op: string): boolean | undefined => {
    if (Object.hasOwn(sharedDraft,op)) return sharedDraft[op];
    if (Object.hasOwn(access?.shared?.defaults ?? {},op)) return access!.shared!.defaults[op];
    if (!ids.length) return undefined;
    const relevant = op === MEMBER ? ids : ids.filter(id => Object.hasOwn(policy,id));
    if (!relevant.length) return undefined;
    const flags = relevant.map(id => op === MEMBER ? Object.hasOwn(policy,id) : policy[id].includes(op));
    return flags.every(value => value === flags[0]) ? flags[0] : undefined;
  };
  const sharedValues = () => Object.fromEntries([MEMBER,...operations].flatMap(op => {
    const value = commonGrant(op); return value === undefined ? [] : [[op,value]];
  }));
  const sharedGrant = (op: string, checked: boolean) => setSharedDraft(previous => ({...previous,[op]:checked}));
  const sharedGroup = (ops: string[], checked: boolean) => setSharedDraft(previous => ({...previous,...Object.fromEntries(ops.map(op=>[op,checked]))}));
  const selectGrants = async (ids: string[], all: boolean) => {
    if (!access || !ids.length) return;
    if (all && !await confirmAction(`Select every available permission for ${ids.length} project(s), including sensitive release, credential-related and device operations? Review and save the draft. Existing action-level approval requirements still apply.`)) return;
    const grants = all ? operationCatalog(access) : access.routine;
    if (!scope) {
      setSharedDraft(previous => ({...previous,[MEMBER]:true,...Object.fromEntries(grants.map(op=>[op,true]))}));
    } else {
      setPolicy(previous => {
        const next = {...previous};
        for (const id of ids) next[id] = all ? [...grants] : [...new Set([...(next[id] ?? []), ...grants])];
        return next;
      });
    }
    setNotice(all ? 'All available grants selected in draft. Review and save to authorize.' : 'Routine grants selected in draft. Separate grants were not changed.');
  };
  const canonical = (value: Policy) => JSON.stringify(Object.entries(value)
    .map(([id, ops]) => [id, [...ops].sort()]).sort());
  const saved = access?.projects ?? Object.fromEntries((access?.legacy_projects ?? []).map(id => [id, access?.legacy_operations ?? []]));
  const hasUnsaved = canonical(policy) !== canonical(saved) || Object.keys(sharedDraft).length > 0;
  const discard = () => {setPolicy(saved);setSharedDraft({});setNotice('Draft discarded.');};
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
    <AdminSettingsReviews/>
    <div className="section-heading"><ModuleTitle topic="MCP permissions" icon="Shield"/>
      <button disabled={busy} onClick={() => void update('load')}>Refresh status</button></div>
    <div className="tabs" role="radiogroup" aria-label="Tunnel profile">
      {Object.entries(tunnelProfiles).map(([value, name]) => <button key={value} type="button" role="radio" aria-checked={profile === value}
        className={profile === value ? 'selected' : ''} disabled={busy || hasUnsaved} onClick={() => setProfile(value)}>{name}</button>)}
    </div>
    {busy && <p role="status">Updating MCP permissions…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {access && <>
      <p>{access.work_tunnel === 'running' ? 'Work tunnel service running.' : access.attached ? 'Permission profile attached.' : access.available ? 'Existing tunnel detected.' : 'No editable local Homebrew tunnel config detected.'}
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
      {operations.includes(CHAT_EXECUTION) && <div className="setting-row"><div>
        <strong>Chat execution</strong>
        <p>Enable Apply reviewed routine settings once for the selected MCP profile and project scope. Chat clients can then execute exact reviewed routine changes without opening this inbox. ADM records delegated execution, not verified human identity. New access grants, credential and security changes, and releases remain local.</p>
      </div></div>}
      <label className="ai-field">Project scope<select aria-label="MCP project scope" value={scope} disabled={busy || hasUnsaved} onChange={e => setScope(e.target.value)}>
        <option value="">All projects</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select></label>
      {!scope && <div className="setting-row"><div>
        <h3>Shared operation grants</h3>
        <p>Set shared grants once. Individual overrides are preserved and can be reset from the project view. Mixed checkboxes are not changed until you choose a default. Separate action approvals still apply.</p>
        <label className="toggle"><input type="checkbox" checked={commonGrant(MEMBER) === true}
          ref={el => {if(el)el.indeterminate=commonGrant(MEMBER) === undefined;}} disabled={busy || !ids.length}
          onChange={e=>sharedGrant(MEMBER,e.target.checked)}/>Authorize projects by default</label>
        <small>{ids.filter(id=>Object.hasOwn(policy,id)).length}/{ids.length} currently authorized · {Object.values(access.shared?.overrides ?? {}).filter(v=>Object.keys(v).length).length} project exceptions</small>
        <div className="actions">
          <button disabled={busy || !ids.length} onClick={() => selectGrants(ids,true)}>Select all permissions</button>
          <button disabled={busy || !ids.length} onClick={() => selectGrants(ids,false)}>Select routine only</button>
        </div>
        {commonGrant(MEMBER) !== true && <p>Enable the shared authorization default to edit shared operation grants.</p>}
        {groups.map(([group,ops]) => !!ops.length && <fieldset className="grant-group" key={group} disabled={busy || commonGrant(MEMBER) !== true}>
          <legend>{group} · {ops.filter(op => commonGrant(op) === true).length}/{ops.length} shared</legend>
          <div className="actions">
            <button type="button" onClick={async () => (group !== 'Separate authorization' || await confirmAction('Select every separate-authorization grant for all configured projects? Action-level approvals still apply.')) && sharedGroup(ops,true)}>Select all</button>
            <button type="button" onClick={() => sharedGroup(ops,false)}>Clear all</button>
          </div>
          <div className="grant-grid">{ops.map(op => {const every=commonGrant(op)===true; const some=commonGrant(op)===undefined; return <label className="toggle" key={op}>
            <input type="checkbox" checked={every} ref={el => {if (el) el.indeterminate=some;}} onChange={e => sharedGrant(op,e.target.checked)}/><span>{label(op)}</span>
          </label>;})}</div>
        </fieldset>)}
        <details><summary>Effective access by project</summary>{projects.map(p => <p key={p.id}>{p.name} · {access.project_diagnostics?.[p.id]?.granted.length ?? 0}/{operations.length} effective grants · {label(access.development_profiles?.[p.id]?.profile ?? 'explicit grants')}{Object.keys(access.shared?.overrides[p.id] ?? {}).length ? ' · Custom override' : ''}</p>)}</details>
      </div></div>}
      {visibleProjects.map(project => <div className="setting-row" key={project.id}>
        <div>
          <label className="toggle"><input type="checkbox" checked={Object.hasOwn(policy, project.id)}
            disabled={busy} onChange={e => toggleProject(project.id, e.target.checked)}/>{project.name}</label>
          {!!Object.keys(access.shared?.defaults ?? {}).length && <div className="actions">
            <small>{Object.keys(access.shared?.overrides[project.id] ?? {}).length ? 'Custom project override' : 'Shared settings'}</small>
            <button disabled={busy || hasUnsaved} onClick={() => void update('inherit')}>Use shared settings</button>
          </div>}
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
        <button disabled={busy || !hasUnsaved} onClick={discard}>Discard draft</button>
        <button className="primary" disabled={busy || (scope ? !hasUnsaved : !ids.length)} onClick={() => void update('save')}>{scope ? 'Save project override' : 'Save all'}</button>
        <button disabled={busy || hasUnsaved || access.work_tunnel === 'running' || !access.available || !access.revision} onClick={() => void update('attach')}>
          {access.work_tunnel === 'running' ? 'Work tunnel active' : access.attached ? 'Restart tunnel' : 'Connect and restart tunnel'}
        </button>
      </div>
    </>}
    <OwnerHostAccess/>
    <AdminDiagnosticLogs/>
    <HostFileManager projects={projects}/>
  </section>;
}

const label = (operation: string) => operation === CHAT_EXECUTION ? 'Apply reviewed routine settings' : operation.replaceAll('_', ' ');
const tunnelProfiles = {'homebrew-arm': 'Homebrew · Apple silicon', 'homebrew-intel': 'Homebrew · Intel'};
