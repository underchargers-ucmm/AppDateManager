import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';

export type Access = {profile: string | null; revision: number; automatic: string[]; requires_separate_grant: string[];
  shared?: {configured:boolean;profile:string|null;overridden:boolean;revision:number};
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
        <div className="tabs" role="radiogroup" aria-label="Project access profile">
          {Object.entries({'': 'Existing permission grants', ...accessNames}).map(([value, label]) => <button key={value} type="button"
            role="radio" aria-checked={selection === value} className={selection === value ? 'selected' : ''}
            onClick={() => setSelection(value)}>{label}</button>)}
        </div>
        <button className="primary" disabled={busy || (selection || null) === status.profile} onClick={async () => {
          const added = (status.profile_operations[selection] ?? []).filter(name => !status.automatic.includes(name));
          const changes = added.length ? '\n\nAdds ' + added.map(name => name.replaceAll('_', ' ')).join(', ') : '';
          if (!await confirmAction(`Apply ${accessNames[selection] ?? 'existing permission grants'} to ${project.name}?` + changes)) return;
          setBusy(true); setError(''); setNotice('');
          try {setStatus(await adm<Access>('save_project_access', {project: project.id, profile: selection || null, revision: status.revision, confirmed: true, as_override:true})); setNotice('Project access saved.');}
          catch (reason) {setError(String(reason));}
          finally {setBusy(false);}
        }}>Save access</button>
      </div>
      <small>{status.profile ? accessNames[status.profile] : 'Using existing tunnel grants'}</small>
      {status.shared?.configured && <div className="actions"><small>{status.shared.overridden ? 'Custom project override' : 'Shared access default'}</small>
        <button disabled={busy || (!status.shared.overridden && status.profile === status.shared.profile)} onClick={async()=>{
          if(!await confirmAction('Use the saved shared access profile for this project?'))return;
          setBusy(true);setError('');setNotice('');
          try{const next=await adm<Access>('save_project_access',{project:project.id,profile:status.shared!.profile,revision:status.revision,confirmed:true});
            setStatus(next);setSelection(next.profile ?? '');setNotice('Shared access restored.');}
          catch(e){setError(String(e));}finally{setBusy(false);}
        }}>Use shared settings</button></div>}
      {status.profile === 'full_development' && !status.interactive_platform && <p className="error">Interactive PTY requires the macOS sandbox runtime.</p>}
      <details><summary>Permission diagnostics</summary>
        <p><b>Profile operations</b> {status.automatic.map(name => name.replaceAll('_', ' ')).join(', ') || 'None'}</p>
        <p><b>Separate grants and approvals</b> {status.requires_separate_grant.map(name => name.replaceAll('_', ' ')).join(', ')}</p>
      </details>
    </>}
  </section>;
}

/** One explicitly reviewed profile change across all current projects. */
export function AllDevelopmentAccess({projects}: {projects: Project[]}) {
  const ids = projects.map(p => p.id).sort().join(',');
  const [statuses,setStatuses] = useState<Record<string,Access>>();
  const [selection,setSelection] = useState<string>();
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [notice,setNotice] = useState('');
  useEffect(() => {
    let live=true;
    void Promise.all(ids.split(',').filter(Boolean).map(async id => [id,await adm<Access>('project_access',{project:id})] as const))
      .then(rows => {if(live){setStatuses(Object.fromEntries(rows));setSelection(undefined);}})
      .catch(e => {if(live)setError(String(e));});
    return () => {live=false;};
  }, [ids]);
  const rows=Object.values(statuses ?? {});
  const saved=rows[0]?.shared?.configured ? rows[0].shared.profile ?? '' : rows.every(row => row.profile === rows[0]?.profile) ? rows[0]?.profile ?? '' : undefined;
  const current=selection ?? saved;
  const save=async () => {
    if(!statuses || current === undefined || busy) return;
    if(!await confirmAction(`Save ${accessNames[current] ?? 'existing permission grants'} as the shared default for ${projects.length} configured projects? Individual overrides stay unchanged. This changes project access profiles, not the action-level approvals or individual tunnel membership.`))return;
    setBusy(true);setError('');setNotice('');
    try {
      setStatuses(await adm<Record<string,Access>>('save_all_project_access',{revisions:Object.fromEntries(Object.entries(statuses).map(([id,value]) => [id,value.revision])),profile:current || null,shared_revision:rows[0]?.shared?.revision ?? 0,confirmed:true}));
      setSelection(undefined);setNotice('Shared access profile saved for all projects.');
    }catch(e){setError(String(e));}finally{setBusy(false);}
  };
  return <section className="panel" data-adm-private><div className="section-heading"><div><ModuleTitle topic="Project access" icon="Shield"/><small>All projects · shared access profile</small></div></div>
    {error && <p className="error" role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {statuses && <><p>Save one access profile for all projects. Individual overrides are preserved; use shared settings on a project to remove its exception.</p>
      <label className="ai-field">Access profile<select disabled={busy} value={current ?? '__mixed__'} onChange={e=>setSelection(e.target.value)}>
        {current === undefined && <option value="__mixed__" disabled>Different profiles</option>}
        {Object.entries({'':'Existing permission grants',...accessNames}).map(([value,label])=><option key={value} value={value}>{label}</option>)}
      </select></label>
      <button className="primary" disabled={busy || !projects.length || current === undefined} onClick={()=>void save()}>Save access for all projects</button>
      <details><summary>Current project profiles</summary>{projects.map(p=><p key={p.id}>{p.name} · {accessNames[statuses[p.id]?.profile ?? ''] ?? 'Existing permission grants'}{statuses[p.id]?.shared?.overridden ? ' · Custom override' : ''}</p>)}</details>
    </>}
  </section>;
}

type Registered = Record<string, {caller?: string; profile?: string; at?: number; name?: string}>;
type HostAccess = {enabled: boolean; revision: number; default_profile: string | null; roots: string[];
  terminal_mode: 'visible' | 'background'; registered: Registered; terminal?: Record<string, unknown> | null};
type Session = {id: string; name?: string; project: string; alive: boolean; busy: boolean; owner_control: boolean;
  closed?: boolean; revoked?: boolean; last_exit_code?: number | null};
type Maintenance = {state: {state: string; mode?: string; phase?: string; error?: string; previous?: string; target?: string; [key: string]: unknown};
  log: {output: string}; health?: {connection?: Record<string, unknown>; running_bundle_version?: string;
    installed_app_version?: string; audit_intact?: boolean; audit?: {status: string; records: number; legacy_gaps: number};
    worker?: {login_service?: {status: string; next_step?: string}}; install_journal?: unknown}};

/** Owner Host Access: local-only switch, native Terminal preference and sessions, ADM self-maintenance and emergency controls. */
export function OwnerHostAccess() {
  const [status, setStatus] = useState<HostAccess>();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [maintenance, setMaintenance] = useState<Maintenance>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const load = async (diagnose = false) => {
    const [next, list] = await Promise.all([adm<HostAccess>('host_access_status', {diagnose}), adm<Session[]>('host_terminal_sessions')]);
    setStatus(previous => ({...next, terminal: next.terminal ?? previous?.terminal}));
    setSessions(list);
  };
  useEffect(() => {
    void load().catch(reason => setError(String(reason)));
    void adm<Maintenance>('host_maintenance_status').then(setMaintenance).catch(() => undefined);
  }, []);
  const running = maintenance?.state.state === 'running';
  useEffect(() => {
    const timer = setInterval(() => void adm<Maintenance>('host_maintenance_status').then(setMaintenance).catch(() => undefined), running ? 3000 : 10000);
    return () => clearInterval(timer);
  }, [running]);
  if (!status) return error ? <p className="error" role="alert">{error}</p> : null;
  // Every control reports the backend's own result; nothing is shown as done before the worker confirms it.
  const act = async (label: string, run: () => Promise<unknown>, done: string, review?: string) => {
    if (busy || (review && !await confirmAction(review))) return;
    setBusy(label); setError(''); setNotice('');
    try {await run(); await load(); setNotice(done);}
    catch (reason) {setError(String(reason));}
    finally {setBusy('');}
  };
  const control = (session: string, operation: string) => adm('host_terminal_control', {session, operation});
  const maintain = (mode: string) => act(mode, async () => {
    await adm('host_maintenance_start', {mode, confirmed: true});
    setMaintenance(await adm<Maintenance>('host_maintenance_status'));
  }, `ADM ${mode} started. Progress is shown below.`, mode === 'update'
    ? 'Update ADM from the latest main?\n\nADM tests, builds and verifies the new version, backs up the installed app and database, swaps it in, and rolls back automatically if health checks fail.'
    : mode === 'repair' ? 'Reinstall the current ADM version from source? The installed app and database are backed up first.'
    : mode === 'rollback' ? 'Roll ADM back to the previous verified backup?'
    : 'Recover an interrupted ADM install? The journal decides which bundle and database to restore.');
  const live = sessions.filter(item => !item.closed);
  const registered = Object.entries(status.registered ?? {});
  const terminal = status.terminal;
  const connection = maintenance?.health?.connection;
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Owner host access" icon="Shield"/><small>{status.enabled ? 'Enabled' : 'Disabled'}</small></div>
      <button disabled={!!busy} onClick={() => void act('refresh', () => load(), 'Status refreshed.')}>Refresh</button></div>
    <p className="muted">One local switch for host commands, host files, project registration and ADM self-maintenance over the authenticated tunnel. Per-project grants still apply. Authorization here does not bypass macOS Automation, Accessibility or administrator prompts. Locations: {status.roots.join(', ')}.</p>
    {busy && <p role="status">Working…</p>}
    {notice && <p role="status">{notice}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions">
      <button className={status.enabled ? '' : 'primary'} disabled={!!busy} onClick={() => void act('access',
        () => adm('host_access_set', {enabled: !status.enabled, revision: status.revision, confirmed: true, default_profile: 'full_development'}),
        status.enabled ? 'Owner host access disabled. Remote host activity stopped.' : 'Owner host access enabled.',
        status.enabled ? 'Disable Owner Host Access? Host commands, files, project registration and self-maintenance stop for all connections. Running host jobs are cancelled and remote Terminal control is revoked.'
          : 'Enable Owner Host Access?\n\nAuthorized MCP connections with host grants can run commands as you, manage files in your development locations, register projects and update, restart or roll back ADM. A host shell runs with your full user rights and does not isolate credentials. New projects get Full Development Access.')}>
        {status.enabled ? 'Disable owner host access' : 'Enable owner host access'}</button>
    </div>

    <div className="setting-row"><div>
      <strong>Native Terminal</strong>
      <p className="muted">Visible runs AI commands in a Terminal.app window you can watch, interrupt and take over. Background runs them in a hidden ADM shell.</p>
      <div className="tabs" role="radiogroup" aria-label="Host command terminal">
        {(['visible', 'background'] as const).map(mode => <button key={mode} type="button" role="radio" aria-checked={status.terminal_mode === mode}
          className={status.terminal_mode === mode ? 'selected' : ''} disabled={!!busy} onClick={() => status.terminal_mode !== mode &&
          void act('mode', () => adm('host_terminal_mode', {mode}), `Host commands now run in ${mode === 'visible' ? 'visible Terminal.app' : 'the background'}.`)}>
          {mode === 'visible' ? 'Visible Terminal (default)' : 'Background'}</button>)}
      </div>
      <div className="actions">
        <button disabled={!!busy} onClick={() => void act('open', () => adm('host_terminal_open', {name: 'Owner'}), 'Terminal window opened.')}>Open Terminal</button>
        <button disabled={!!busy} onClick={() => void act('diagnose', () => load(true), 'Terminal permissions checked.')}>Check Terminal permissions</button>
      </div>
      {terminal && <div className="diagnostics">
        {Object.entries(terminal).filter(([key]) => key !== 'sessions').map(([key, value]) =>
          <div key={key}><span>{key.replaceAll('_', ' ')}</span><span>{String(value ?? '—')}</span></div>)}
      </div>}
      {live.length ? live.map(item => <div className="project-row" key={item.id}>
        <div className="project-identity"><strong>{item.name ?? item.id}</strong>
          <small>{item.project} · {!item.alive ? 'Shell exited' : item.busy ? 'Running a command' : 'Idle'}
            {item.owner_control ? ' · You have control' : ''}{item.revoked ? ' · Remote control revoked' : ''}
            {item.last_exit_code != null ? ` · Last exit ${item.last_exit_code}` : ''}</small></div>
        <div className="actions">
          <button disabled={!!busy || !item.alive} onClick={() => void act('take', () => control(item.id, item.owner_control ? 'release' : 'takeover'),
            item.owner_control ? 'Control returned to AI.' : 'You have control. AI input is paused.')}>{item.owner_control ? 'Release to AI' : 'Take over'}</button>
          <button disabled={!!busy || !item.busy} onClick={() => void act('interrupt', () => control(item.id, 'interrupt'), 'Interrupt sent.')}>Interrupt</button>
          <button disabled={!!busy} onClick={() => void act('focus', () => control(item.id, 'focus'), 'Terminal brought forward.')}>Show</button>
          <button disabled={!!busy} onClick={() => void act('close', () => control(item.id, 'close'), 'Terminal session closed.',
            `Close ${item.name ?? item.id}? Its shell and any running command end.`)}>Close</button>
        </div>
      </div>) : <p className="muted">No ADM Terminal sessions.</p>}
    </div></div>

    <div className="setting-row"><div>
      <strong>ADM maintenance</strong>
      <p className="muted">Installed {maintenance?.health?.installed_app_version ?? '—'} · Running {maintenance?.health?.running_bundle_version ?? '—'} · Last run {maintenance?.state.state ?? 'idle'}
        {maintenance?.state.phase ? ` · ${maintenance.state.phase}` : ''}{maintenance?.state.error ? ` · ${maintenance.state.error}` : ''}</p>
      <div className="actions">
        <button className="primary" disabled={!!busy || running} onClick={() => void maintain('update')}>Update from main</button>
        <button disabled={!!busy || running} onClick={() => void maintain('repair')}>Repair</button>
        <button disabled={!!busy || running} onClick={() => void maintain('rollback')}>Roll back</button>
        <button disabled={!!busy || running} onClick={() => void maintain('recover')}>Recover install</button>
        <button disabled={!!busy || running} onClick={() => void act('reconnect',
          () => adm('host_maintenance_reconnect', {confirmed:true}),
          'Tunnel restart scheduled. Wait for a new remote MCP response.', 'Restart the existing ADM tunnel? Active MCP requests may disconnect.')}>Reconnect tunnel</button>
        <button disabled={!!busy} onClick={() => void act('health', async () =>
          setMaintenance(await adm<Maintenance>('host_maintenance_status', {health: true})), 'Health checked.')}>Check health</button>
      </div>
      {maintenance?.state.state === 'succeeded' && connection && connection.remote !== 'verified' &&
        <p role="status">Local installation passed. {connection.remote === 'last_verified_idle' ? 'Remote connection was verified previously; no recent call.' : 'Remote connectivity is not verified yet. Check the tunnel logs or reconnect when the network returns.'}</p>}
      {connection && <div className="diagnostics">
        {Object.entries(connection).map(([key, value]) => <div key={key}><span>{key.replaceAll('_', ' ')}</span>
          <span>{typeof value === 'number' && key !== 'mcp_initialized' ? stamp(value) : String(value ?? (key === 'mcp_initialized' ? 'Not probed' : '—'))}</span></div>)}
        {maintenance?.health?.audit_intact !== undefined && <div><span>audit log</span><span>{maintenance.health.audit_intact ? 'Intact' : maintenance.health.audit?.status === 'legacy_gaps'
          ? `${maintenance.health.audit.legacy_gaps} known gaps from ADM 0.5.11 or earlier. No records altered.` : 'Check failed. Review the host audit log.'}</span></div>}
        {maintenance?.health?.worker?.login_service && <div><span>login service</span><span>{maintenance.health.worker.login_service.status.replaceAll('_', ' ')}
          {maintenance.health.worker.login_service.next_step && `. ${maintenance.health.worker.login_service.next_step}`}</span></div>}
      </div>}
      {!!maintenance?.log.output && <details open={running}><summary>Maintenance log</summary><pre className="terminal">{maintenance.log.output}</pre></details>}
    </div></div>

    {!!registered.length && <div className="setting-row"><div>
      <strong>Remotely registered projects</strong>
      {registered.map(([id, record]) => <div className="project-row" key={id}>
        <div className="project-identity"><strong>{record.name ?? id}</strong>
          <small>{record.caller ?? 'MCP'} · {record.profile ?? 'no profile'}{record.at ? ' · ' + stamp(record.at) : ''}</small></div>
        <button disabled={!!busy} onClick={() => void act('revoke', () => adm('host_registration_revoke', {project: id, confirmed: true}),
          'Registration revoked.', `Revoke MCP access ${record.name ?? id} received when it was registered? The project stays in ADM.`)}>Revoke access</button>
      </div>)}
    </div></div>}

    <div className="setting-row"><div>
      <strong>Emergency stop</strong>
      <p className="muted">Disables owner host access, cancels running host jobs and revokes AI control of every Terminal session. Works without the tunnel.</p>
      <div className="actions">
        <button className="danger" disabled={!!busy} onClick={() => void act('stop', () => adm('host_emergency_stop', {confirmed: true}),
          'Remote host activity stopped.', 'Stop all remote host activity now?')}>Stop remote activity</button>
        <button className="danger" disabled={!!busy} onClick={() => void act('stop', () => adm('host_emergency_stop', {confirmed: true, stop_tunnel: true}),
          'Remote host activity and the tunnel stopped.', 'Stop all remote host activity and the MCP tunnel? Reconnect later from MCP permissions.')}>Stop and disconnect tunnel</button>
      </div>
    </div></div>
  </section>;
}
