import {lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode} from 'react';
import {invoke} from '@tauri-apps/api/core';
import {createRoot} from 'react-dom/client';
import {adm, active, androidAdapters, stamp, type Job, type Log, type Project, type Snapshot} from './adm';
import {Field, ProjectEditor} from './project';
import './style.css';
import {DeviceLab} from './device-lab';
import {NavIcon} from './nav-icon';
import {inspectUi, interact, remotePages, targetName, visualPages, type UiCommand} from './remote-ui';
import {McpPermissions} from './mcp-permissions';
import {AndroidSdk, NodeToolchain, ProjectEnvironment} from './toolchain';
import {WorkspaceFiles} from './workspace-files';
import {RegressionGuard} from './regression-guard';
import {CloudSync} from './cloud-sync';
import {BrowserLab} from './browser-lab';
import {Terminal} from './terminal';
import {KeyManager} from './key-manager';
import {DevelopmentAccess} from './development-access';
import {ArtifactRecovery, ReleaseApprovals, OtaClassification} from './development-operations';

const ProjectShell = lazy(() => import('./project-shell').then(module => ({default: module.ProjectShell})));

const navigation = [
  ['Workspace', [['Dashboard', '◫'], ['Projects', '▱'], ['Development Files', '▤'], ['Terminal', '›_'], ['Build Queue', '≋'], ['Live Logs', '⌁'], ['Build History', '◷']]],
  ['Release', [['Artifacts', '◇'], ['OTA Updates', '↗'], ['Key Manager', '⚿']]],
  ['System', [['Device Lab', '▣'], ['Environment', '⊞'], ['Settings', '⚙']]],
] as const;
type Page = typeof navigation[number][1][number][0];
type Confirm = {text: string; label: string; run: () => Promise<void>};
const explain = (err: unknown) => err instanceof Error ? err.message : String(err);
const id = (sha?: string) => sha?.slice(0, 8) ?? 'Pending fetch';

function Status({state}: {state: string}) {
  return <span className={`status ${state}`}><i/>{state.replaceAll('-', ' ')}</span>;
}

function Empty({children}: {children: ReactNode}) {
  return <div className="empty">{children}</div>;
}

function Jobs({items, names, pick, cancel, retry}: {
  items: Job[]; names: Record<string, string>; pick: (id: number) => void;
  cancel: (id: number) => void; retry: (id: number) => void;
}) {
  if (!items.length) return <Empty>No jobs to display.</Empty>;
  return <div className="table-scroll"><table>
    <thead><tr><th>Job</th><th>Commit</th><th>Status</th><th>Queued</th><th>Actions</th></tr></thead>
    <tbody>{items.map(job => <tr key={job.id}>
      <td><strong>{names[job.project]}</strong><small>#{job.id} · {job.kind}{job.attempt > 1 ? ` · attempt ${job.attempt}` : ''}</small>{job.detail && <small className="detail">{job.detail}</small>}</td>
      <td className="mono">{id(job.sha)}</td><td><Status state={job.state}/></td><td>{stamp(job.queued)}</td>
      <td><div className="actions"><button data-adm-target={'job-' + job.id} draggable
        onDragStart={event => event.dataTransfer.setData('application/x-adm-job', String(job.id))}
        onClick={() => pick(job.id)}>Logs</button>
        {['queued', 'running'].includes(job.state) && <button onClick={() => cancel(job.id)}>Cancel</button>}
        {['failed', 'cancelled'].includes(job.state) && ['auto', 'fetch', 'tests', 'build', 'preflight'].includes(job.kind) &&
          <button onClick={() => retry(job.id)}>Retry</button>}
      </div></td>
    </tr>)}</tbody>
  </table></div>;
}

type JobDiagnostic = {
  code?: string; stage?: string; recovery?: string;
  stages?: {attempt: number; stage: string; status: string; executable?: string; detail?: string}[];
};

function LiveLogs({job, jobs, choose, names, query, setQuery}: {
  job?: Job; jobs: Job[]; choose: (id: number) => void; names: Record<string, string>;
  query: string; setQuery: (value: string) => void;
}) {
  const [lines, setLines] = useState<Log[]>([]);
  const [error, setError] = useState('');
  const [follow, setFollow] = useState(true);
  const [diagnostic, setDiagnostic] = useState<JobDiagnostic>();
  const output = useRef<HTMLPreElement>(null);
  const jobId = job?.id;
  useEffect(() => {
    if (!jobId) return;
    let mounted = true;
    void adm<JobDiagnostic | null>('job_diagnostic', {id: jobId})
      .then(value => {if (mounted) setDiagnostic(value ?? undefined);})
      .catch(() => {});
    return () => {mounted = false;};
  }, [jobId, job?.state, job?.attempt]);
  useEffect(() => {
    if (!jobId) return;
    let disposed = false;
    setLines([]);
    let cursor = 0;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const entries = await adm<Log[]>(query ? 'search_logs' : 'logs', {id: jobId, after: cursor, query, limit: 200});
        if (disposed) return;
        setError('');
        if (entries.length > 0) {
          cursor = entries[entries.length - 1].id;
          setLines(old => [...old, ...entries].slice(-5000));
        }
      } catch (err) { if (!disposed) setError(explain(err)); }
      if (!disposed) timer = setTimeout(poll, 900);
    };
    void poll();
    return () => {disposed = true; clearTimeout(timer);};
  }, [jobId, query]);
  useEffect(() => {
    if (follow && output.current) output.current.scrollTop = output.current.scrollHeight;
  }, [follow, lines, query]);
  return <section className="panel">
    <div className="bar">
      <select aria-label="Select a build job" value={jobId ?? ''} onChange={e => choose(Number(e.target.value))}>
        <option value="" disabled>Select a job</option>
        {jobs.map(item => <option key={item.id} value={item.id}>#{item.id} · {names[item.project]} · {item.kind} · {id(item.sha)}</option>)}
      </select>
      {job && <Status state={job.state}/>}
      <input data-adm-target="log-filter" aria-label="Search loaded logs" placeholder="Search persisted logs" maxLength={120} value={query} onChange={e => setQuery(e.target.value)}/>
      <label className="toggle"><input type="checkbox" checked={follow} onChange={e => setFollow(e.target.checked)}/> Follow output</label>
    </div>
    {error && <p className="error">{error}</p>}
    {diagnostic?.code && <p className="muted">{diagnostic.code.replaceAll('_', ' ')}
      {diagnostic.stage && ' · ' + diagnostic.stage.replaceAll('_', ' ')}
      {diagnostic.recovery === 'retry_scheduled' && ' · retry scheduled'}
      {diagnostic.recovery === 'recover_compiled_apk' && ' · Check Recover APK in the project settings.'}</p>}
    {!!diagnostic?.stages?.length && <details><summary>Build stages</summary>
      <ul>{diagnostic.stages.map(stage => <li key={stage.attempt + ':' + stage.stage}>
        Attempt {stage.attempt} · {stage.stage.replaceAll('_', ' ')} · {stage.status}
        {stage.executable && ' · ' + stage.executable}{stage.detail && ' · ' + stage.detail}
      </li>)}</ul>
    </details>}
    <pre ref={output} className="terminal">{lines.map(line => line.message).join('\n') ||
      (query ? 'No matches in persisted logs.' : job?.detail || (jobId ? 'Waiting for output…' : 'Select a job to inspect its output.'))}</pre>
  </section>;
}

type UpdateInfo = {current: string; configured: boolean; update: {version: string; notes: string | null} | null};

type UpdateStatus = {
  pending: {target: string; phase?: string; error?: string; backup?: string} | null;
  health: {version: string; schema: number; tunnel_restarted: boolean} | null;
  migration: {from: number; to: number; backup?: string; recovered_jobs: boolean} | null;
};
const updatePhases: Record<string, string> = {
  reserved: 'Queue paused',
  stopping_worker: 'Stopping the worker',
  backing_up: 'Verifying the database backup',
  ready_to_install: 'Installing the verified update',
  preparation_failed: 'Update preparation failed',
  checking_database: 'Checking database integrity',
  starting_worker: 'Verifying the new worker',
  restarting_tunnel: 'Restarting the MCP tunnel',
  health_check_failed: 'Post-install health check failed',
};

function AppUpdates({blocked}: {blocked: boolean}) {
  const [info, setInfo] = useState<UpdateInfo>();
  const [status, setStatus] = useState<UpdateStatus>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function check() {
    setBusy(true); setError('');
    try { setInfo(await invoke<UpdateInfo>('adm_update_check')); }
    catch (err) { setError(explain(err)); }
    finally { setBusy(false); }
  }
  async function install() {
    if (!info?.update || !window.confirm('Install ADM ' + info.update.version + ' and restart?')) return;
    setBusy(true); setError('');
    try { await invoke('adm_update_install', {expected: info.update.version}); }
    catch (err) { setError(explain(err)); }
    finally { setBusy(false); }
  }
  async function resume() {
    setBusy(true); setError('');
    try { await invoke('adm_update_resume'); }
    catch (err) { setError(explain(err)); }
    finally { setBusy(false); }
  }
  useEffect(() => { void check(); }, []);
  useEffect(() => {
    let live = true;
    const refresh = async () => {
      try {
        const next = await adm<UpdateStatus>('self_update_status');
        if (live) setStatus(next);
      } catch (err) {
        if (live) setError(explain(err));
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => { live = false; window.clearInterval(timer); };
  }, []);
  const pending = status?.pending;
  return <section className="panel">
    <div className="section-heading"><h2>AppDateManager updates</h2></div>
    <p className="muted">{info ? 'Installed version ' + info.current : 'Signed desktop releases'}</p>
    {info && !info.configured && <p>Install the signed bootstrap build to enable updates.</p>}
    {info?.configured && !info.update && <p>No newer release found.</p>}
    {info?.update && <><h3>Version {info.update.version}</h3><p style={{whiteSpace:'pre-wrap'}}>{info.update.notes || 'No release notes.'}</p></>}
    {pending && <p role="status">ADM {pending.target} · {updatePhases[pending.phase ?? 'reserved']}</p>}
    {pending?.error && <p className="error" role="alert">{pending.error}</p>}
    {status?.migration?.backup && <p className="muted">Database schema {status.migration.from} → {status.migration.to}. Verified backup {status.migration.backup}.</p>}
    {status?.migration?.recovered_jobs && <p>Restored job history from the archived jobs table.</p>}
    {status?.health && !pending && <p>ADM {status.health.version} worker and database passed the post-install checks.</p>}
    {blocked && <p>Finish or cancel all jobs before installing.</p>}
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions">
      <button disabled={busy} onClick={() => void check()}>Check for updates</button>
      {pending?.phase === 'health_check_failed' && <button disabled={busy} onClick={() => void resume()}>Retry health check</button>}
      {info?.update && <button className="primary" disabled={busy || blocked} onClick={() => void install()}>{busy ? 'Working…' : 'Install and restart'}</button>}
    </div>
  </section>;
}

function App() {
  const [page, setPage] = useState<Page>('Dashboard');
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [projectId, setProjectId] = useState('');
  const [editing, setEditing] = useState<Project | 'new'>();
  const [projectTab, setProjectTab] = useState<'Overview' | 'Environment' | 'Access'>('Overview');
  const [logJob, setLogJob] = useState(0);
  const [logQuery, setLogQuery] = useState('');
  const [remoteEnabled, setRemoteEnabled] = useState(false);
  const remoteGeneration = useRef({key: '', version: 0});
  const remoteView = useRef<{project: string; page: Page; ready: boolean; logJob: number; jobs: Job[]}>({project:'', page:'Dashboard', ready:false, logJob:0, jobs:[]});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState<Confirm>();
  const [diagnostics, setDiagnostics] = useState<Record<string, string | null>>();
  const [serial, setSerial] = useState('');
  const [group, setGroup] = useState('');
  const [percent, setPercent] = useState('');
  const [tag, setTag] = useState('');
  const [artifactInfo, setArtifactInfo] = useState<{id: number; data: unknown}>();
  const [history, setHistory] = useState('');
  const [setupChecked, setSetupChecked] = useState(false);
  const refresh = useCallback(async () => setSnapshot(await adm<Snapshot>('overview')), []);
  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        if (!disposed) await refresh();
      } catch (err) {
        if (!disposed) setError(explain(err));
      } finally {
        if (!disposed) timer = setTimeout(poll, 2200);
      }
    };
    void poll();
    return () => {disposed = true; clearTimeout(timer);};
  }, [refresh]);
  const projects = snapshot?.projects ?? [];
  const selected = projects.find(p => p.id === projectId) ?? projects[0];
  const allJobs = snapshot?.jobs ?? [];
  const jobs = projectId ? allJobs.filter(job => job.project === projectId) : allJobs;
  const names = Object.fromEntries(projects.map(p => [p.id, p.name]));
  const queued = jobs.filter(job => active.has(job.state));
  const finished = jobs.filter(job => !active.has(job.state) && job.state !== 'skipped');
  const last = finished.filter(job => job.kind !== 'fetch').slice(0, 5);
  const workerState = snapshot?.settings.paused ? 'paused' : snapshot?.worker ? 'running' : 'offline';

  const go = (target: Page) => {
    setPage(target); setEditing(undefined); setNotice(''); setError(''); setConfirm(undefined);
  };
  const chooseProject = (value: string) => {
    setProjectId(value); setProjectTab('Overview'); setLogJob(0); setLogQuery(''); setSerial(''); setGroup(''); setPercent(''); setTag(''); setEditing(undefined); setDiagnostics(undefined); setArtifactInfo(undefined);
  };
  async function perform(run: () => Promise<unknown>, message = '') {
    setBusy(true); setError(''); setNotice('');
    try {
      await run();
      await refresh();
      setNotice(message);
    } catch (err) { setError(explain(err)); }
    finally { setBusy(false); }
  }
  const jobAction = async (project: Project, kind: string, fields: Record<string, unknown> = {}) => {
    const result = await adm<number>('queue', {project: project.id, kind, ...fields});
    setLogJob(result);
    setPage(kind === 'fetch' ? 'Projects' : 'Build Queue');
  };
  const pick = (job: number) => {setLogJob(job); go('Live Logs');};
  remoteView.current = {project: projectId, page, ready: !busy && !editing && !confirm && !!snapshot, logJob, jobs};
  const remoteKey = JSON.stringify([projectId, page, busy, !!editing, !!confirm, logJob]);
  if (remoteGeneration.current.key !== remoteKey) {
    remoteGeneration.current = {key: remoteKey, version: remoteGeneration.current.version + 1};
  }
  useEffect(() => {
    setRemoteEnabled(false);
    if (!projectId) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const view = remoteView.current;
        if (disposed || view.project !== projectId) return;
        const result = await adm<{enabled: boolean; command: UiCommand | null}>(
          'ui_control_poll', {project: projectId, page: view.page, ready: view.ready && document.visibilityState === 'visible'});
        if (disposed || remoteView.current.project !== projectId) return;
        setRemoteEnabled(result.enabled);
        const cmd = result.command;
        if (cmd) {
          const latest = remoteView.current;
          let applied = false, verified = false, captureVersion: number | undefined;
          let details: Record<string, unknown> | undefined;
          if (latest.ready && remotePages.includes(latest.page)) {
            if (cmd.operation === 'navigate' && cmd.value && remotePages.includes(cmd.value)) {
              go(cmd.value as Page);
              if (cmd.value === 'Live Logs' && !latest.jobs.some(j => j.id === latest.logJob)) setLogJob(latest.jobs[0]?.id ?? 0);
              applied = true;
            } else if (cmd.operation === 'log_filter' || (cmd.operation === 'type' && latest.page === 'Live Logs')) {
              setLogQuery(cmd.value ?? cmd.text ?? ''); setPage('Live Logs');
              if (!latest.jobs.some(j => j.id === latest.logJob)) setLogJob(latest.jobs[0]?.id ?? 0);
              applied = true;
            } else if (cmd.operation === 'hierarchy' && visualPages.has(latest.page)) {
              details = inspectUi(); applied = true;
            } else if (cmd.operation === 'screenshot' && visualPages.has(latest.page)) {
              captureVersion = remoteGeneration.current.version;
              try {
                await adm('ui_control_capture', {project: projectId, id: cmd.id});
                verified = !disposed && captureVersion === remoteGeneration.current.version && remoteView.current.ready;
                applied = verified;
              } catch (err) {
                details = {error: explain(err)};
              }
            } else if (cmd.operation !== 'hierarchy' && cmd.operation !== 'screenshot') {
              applied = interact(cmd, id => {
                if (!latest.jobs.some(job => job.id === id)) return false;
                pick(id);
                return true;
              });
            }
          }
          if (!disposed) {
            await new Promise<void>(resolve => requestAnimationFrame(() => setTimeout(resolve, 0)));
            if (captureVersion !== undefined && (captureVersion !== remoteGeneration.current.version || document.visibilityState !== 'visible')) {
              applied = false; verified = false;
            }
            await adm('ui_control_ack', {project: projectId, id: cmd.id, applied, verified, page: remoteView.current.page, result: details});
          }
        }
      } catch (err) {
        if (!disposed) {setRemoteEnabled(false); setNotice('Remote UI connection unavailable: ' + explain(err));}
      } finally {if (!disposed) timer = setTimeout(poll, 2000);}
    };
    void poll();
    return () => {disposed = true; clearTimeout(timer);};
  }, [projectId]);
  const work = (project: Project, kind: string, fields: Record<string, unknown> = {}) =>
    void perform(() => jobAction(project, kind, fields), 'Job queued.');
  const showJobs = (items: Job[]) => <Jobs items={items} names={names} pick={pick}
    cancel={number => void perform(() => adm('cancel', {id: number}), 'Cancellation requested.')}
    retry={number => void perform(() => adm('retry', {id: number}), 'Job queued again.')}/>;
  const buildButtons = (p: Project) => <div className="actions">
    <button disabled={busy} onClick={() => work(p, 'fetch')}>Fetch</button>
    <button disabled={busy} onClick={() => work(p, 'preflight', {sha: p.remote_sha ?? undefined})}>Preflight</button>
    <button disabled={busy} onClick={() => work(p, 'tests', {sha: p.remote_sha ?? undefined})}>Run tests</button>
    <button className="primary" disabled={busy} onClick={() => work(p, 'build', {sha: p.remote_sha ?? undefined})}>
      {androidAdapters.has(p.adapter) ? 'Build APK' : 'Build'}</button>
    {androidAdapters.has(p.adapter) && <button disabled={busy} onClick={() => work(p, 'build', {
      sha: p.remote_sha ?? undefined, format: 'aab',
    })}>Build AAB</button>}
  </div>;

  return <div className="app-shell">
    <aside>
      <div className="brand"><span className="app-icon" aria-hidden="true">◇</span><div><b>AppDateManager</b><small>Local build workspace</small></div></div>
      <nav aria-label="Workspace">
        {navigation.map(([section, links]) => <div className="nav-section" key={section}><div className="nav-label">{section}</div>
          {links.map(([label]) => <button key={label} data-adm-target={remotePages.includes(label) ? targetName(label) : undefined}
            onDragOver={label === 'Live Logs' ? e => {if (e.dataTransfer.types.includes('application/x-adm-job')) e.preventDefault();} : undefined}
            onDrop={label === 'Live Logs' ? e => {
              e.preventDefault();
              const id = Number(e.dataTransfer.getData('application/x-adm-job'));
              if (jobs.some(job => job.id === id)) pick(id);
            } : undefined}
            aria-current={page === label ? 'page' : undefined}
            className={page === label ? 'selected' : ''} onClick={() => go(label)}>
            <span className="nav-icon" aria-hidden="true"><NavIcon label={label}/></span>{label}
            {label === 'Build Queue' && queued.length > 0 && <span className="count">{queued.length}</span>}
          </button>)}
        </div>)}
      </nav>
      <div className="worker-status"><Status state={workerState}/><small>Local worker</small></div>
    </aside>
    <main>
      <header>
        <div><h1>{editing ? (editing === 'new' ? 'Add project' : 'Edit project') : page}</h1>
        {page === 'Dashboard' && <p>Build, validate, and release from this Mac.</p>}</div>
        <div className="actions">
          {!editing && projects.length > 0 && page !== 'Settings' && <select aria-label="Project filter" value={projectId}
            onChange={e => chooseProject(e.target.value)}>
            <option value="">All projects</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>}
          {projectId && <label className="toggle"><input type="checkbox" aria-label="Allow remote UI control for selected project" checked={remoteEnabled} onChange={e => {
            const enabled = e.target.checked;
            void perform(async () => {await adm('ui_control_enable', {project: projectId, enabled}); setRemoteEnabled(enabled);}, enabled ? 'Remote UI enabled for this project.' : 'Remote UI disabled.');
          }}/> Remote UI</label>}
          {!editing && ['Dashboard', 'Projects'].includes(page) && <button className="primary" onClick={() => {
            go('Projects'); setEditing('new');
          }}>＋ Add project</button>}
        </div>
      </header>
      {error && <div className="error banner" role="alert">{error}<button onClick={() => setError('')}>Dismiss</button></div>}
      {notice && <div className="notice banner" role="status">{notice}</div>}
      {busy && <div className="progress" role="status" aria-label="Working"/>}
      {!snapshot && !error && <section className="panel"><Empty>Loading local workspace…</Empty></section>}

      {snapshot && page === 'Device Lab' && (selected && androidAdapters.has(selected.adapter)
        ? <DeviceLab key={selected.id} project={selected} edit={() => {go('Projects'); setEditing(selected);}}/>
        : <section className="panel"><Empty>Select an Android project to configure test devices.</Empty></section>)}

      {snapshot && page === 'Dashboard' && <>
        <div className="metrics">
          <div className="panel metric"><span>Tracked projects</span><strong>{projectId ? 1 : projects.length}</strong><small>{projects.filter(x => x.auto && (!projectId || x.id === projectId)).length} watching a branch</small></div>
          <div className="panel metric"><span>Active jobs</span><strong>{queued.length}</strong><small>{queued.filter(j => j.state !== 'queued').length} executing</small></div>
          <div className="panel metric"><span>Verified artifacts</span><strong>{snapshot.artifacts.filter(x => (!projectId || x.project === projectId) && ['apk','aab','file'].includes(x.kind)).length}</strong><small>Stored locally</small></div>
        </div>
        {!projects.length && <section className="panel">
          <div className="setup">
            <div><h2>Set up your first project</h2><p>{setupChecked ? 'Add a trusted repository and define its validation pipeline.' : 'Check your local tools before adding a project.'}</p></div>
            <div className="actions">
              {!setupChecked && <button disabled={busy} onClick={() => void perform(async () => {
                setDiagnostics(await adm<Record<string, string | null>>('diagnostics'));
                setSetupChecked(true);
              })}>Check tools</button>}
              {setupChecked && <button className="primary" onClick={() => { go('Projects'); setEditing('new'); }}>Continue to project setup</button>}
              <button onClick={() => go('Settings')}>Import examples</button>
            </div>
          </div>
          {setupChecked && diagnostics && <dl className="diagnostics">{['git', 'node', 'javac', 'Android SDK'].map(name =>
            <div key={name}><dt>{name}</dt><dd>{diagnostics[name] || 'Missing or not configured'}</dd></div>)}
          </dl>}
        </section>}
        <section className="panel"><div className="section-heading"><h2>Recent activity</h2><button onClick={() => go('Build History')}>View history</button></div>
          {showJobs(last)}
        </section>
      </>}

      {page === 'Projects' && (editing
        ? <ProjectEditor key={editing === 'new' ? 'new' : editing.id} initial={editing === 'new' ? undefined : editing} busy={busy}
            cancel={() => setEditing(undefined)} save={async data => {
              setBusy(true);
              try {
                const result = await adm<Project>('save', {project: data});
                await refresh(); setProjectId(result.id); setEditing(undefined); setNotice('Project saved.');
              } finally {setBusy(false);}
            }}/>
        : <>
          {selected && <div className="actions project-tabs" role="tablist" aria-label="Project sections">
            {(['Overview', 'Environment', 'Access'] as const).map(tab => <button role="tab" aria-selected={projectTab === tab}
              key={tab} onClick={() => setProjectTab(tab)}>{tab}</button>)}
          </div>}
          {projectTab === 'Environment' && selected && <ProjectEnvironment key={selected.id} project={selected} busy={busy}
            restore={revision => setConfirm({text: `Restore the previous public values for ${selected.name}?`, label: 'Restore',
              run: () => adm('update_project_environment', {project: selected.id, expected_revision: revision, restore: true, approved: true})})}/>}
          {projectTab === 'Access' && selected && <DevelopmentAccess key={selected.id} project={selected}/>}
          {(!selected || projectTab === 'Overview') && <section className="panel">
          {projects.filter(p => !projectId || p.id === projectId).map(p => <article key={p.id} className="project-row">
            <div className="project-identity"><b>{p.name}</b><small>{p.repo}</small><small>{p.branch} · {p.adapter} · {id(p.remote_sha)}</small>
              {p.poll_error && <small className="error">{p.poll_error}</small>}</div>
            <div className="actions"><Status state={p.auto ? 'watching' : 'manual'}/>{buildButtons(p)}
              <button onClick={() => setEditing(p)}>Edit</button></div>
          </article>)}
          {snapshot && !projects.length && <Empty>Add a repository to configure its pipeline.</Empty>}
        </section>}</>)}

      {snapshot && page === 'Build Queue' && <section className="panel">
        <div className="section-heading"><h2>{queued.length} active {queued.length === 1 ? 'job' : 'jobs'}</h2><button disabled={busy}
          onClick={() => void perform(async () => {
            await adm('settings', {paused: !snapshot.settings.paused});
            if (snapshot.settings.paused) await adm('wake');
          })}>{snapshot.settings.paused ? 'Resume queue' : 'Pause queue'}</button></div>
        {showJobs(queued)}
      </section>}

      {snapshot && page === 'Live Logs' && <LiveLogs key={logJob} job={allJobs.find(job => job.id === logJob)}
        jobs={jobs} choose={setLogJob} names={names} query={logQuery} setQuery={setLogQuery}/>}

      {snapshot && page === 'Build History' && <section className="panel">
        <div className="section-heading"><h2>Completed jobs</h2><select aria-label="Filter by result" value={history} onChange={e => setHistory(e.target.value)}>
          <option value="">All outcomes</option>{['success', 'failed', 'cancelled', 'uncertain'].map(s => <option key={s}>{s}</option>)}
        </select></div>{showJobs(finished.filter(job => !history || job.state === history))}
      </section>}

      {snapshot && page === 'Artifacts' && selected && <>
        <ArtifactRecovery key={selected.id} project={selected} queue={number => {setLogJob(number); go('Live Logs');}}/>
        {selected.distribution === 'github-release' && <ReleaseApprovals key={'approve-' + selected.id} project={selected}
          onJob={number => {setLogJob(number); go('Live Logs');}}/>}
      </>}
      {snapshot && page === 'Artifacts' && <section className="panel">
        <div className="section-heading"><h2>Local files</h2>
          {selected?.distribution === 'github-release' && <input aria-label="GitHub draft tag" value={tag} placeholder="Existing GitHub draft tag" onChange={e => setTag(e.target.value)}/>}
        </div>
        {snapshot.artifacts.filter(item => !projectId || item.project === projectId).map(item => {
          const project = projects.find(p => p.id === item.project);
          const meta = JSON.parse(item.metadata);
          return <article className="project-row" key={item.id}><div className="project-identity">
            <b>{item.path.split('/').pop()}</b><small>{names[item.project]} · Job #{item.job} · {item.kind}{meta.version_code ? ` · Version ${meta.version_code}` : ''}</small>
            <small className="mono">SHA-256 {item.sha256}</small></div>
            {artifactInfo?.id === item.id && <pre className="mono">{JSON.stringify(artifactInfo.data, null, 2)}</pre>}
            <div className="actions">
              <button disabled={busy} onClick={() => void perform(async () =>
                setArtifactInfo({id: item.id, data: await adm('inspect_artifact', {project: item.project, id: item.id})}))}>Inspect</button>
              {project && item.kind !== 'artifact-export' && <button disabled={busy} onClick={() =>
                work(project, 'export_artifacts', {ids: [item.id]})}>Export ZIP</button>}
              <button onClick={() => void perform(() => adm('reveal', {id: item.id}))}>Show in Finder</button>
              {project?.distribution === 'github-release' && ['apk', 'aab', 'file'].includes(item.kind) &&
                <button disabled={!tag || busy} onClick={() => setConfirm({
                  text: `Upload this artifact to the existing draft ${tag} in ${project.repo}?`,
                  label: 'Upload', run: () => jobAction(project, 'distribute', {artifact: item.id, tag, approved: true}),
                })}>Upload</button>}
            </div></article>;
        })}
        {!snapshot.artifacts.some(item => !projectId || item.project === projectId) && <Empty>Validated build artifacts and emulator reports appear here.</Empty>}
      </section>}

      {snapshot && page === 'OTA Updates' && (!selected || selected.adapter !== 'expo'
        ? <section className="panel"><Empty>Select an Expo project to inspect its installed baseline and releases.</Empty></section>
        : <>
          <section className="panel">
            <div className="section-heading"><div><h2>{selected.name}</h2><small>{selected.ota.channel || 'Channel required'} · {selected.ota.environment || 'Environment required'}</small></div>
              <Status state={selected.ota.auto ? 'watching' : 'manual'}/></div>
            <div className="release-target">
              {snapshot.baselines[selected.id] ? <div><b>Verified installed APK</b><small>{snapshot.baselines[selected.id].package} · Version {snapshot.baselines[selected.id].version_code} · {snapshot.baselines[selected.id].device_kind}</small>
                <small className="mono">{snapshot.baselines[selected.id].fingerprint}</small></div>
                : <p className="muted">Capture the APK from the device that has the current release installed.</p>}
              <div className="actions"><input aria-label="Connected ADB device serial" placeholder="Device serial from adb devices" value={serial} onChange={e => setSerial(e.target.value)}/>
                <button disabled={!serial || busy} onClick={() => work(selected, 'baseline', {serial})}>Capture baseline</button></div>
            </div>
            <div className="actions editor-footer">
              <button onClick={() => work(selected, 'fetch')} disabled={busy}>Fetch target commit</button>
              <button className="primary" disabled={!selected.remote_sha || !snapshot.baselines[selected.id] || busy}
                onClick={() => setConfirm({text: `Publish Android commit ${id(selected.remote_sha)} to ${selected.ota.channel} at ${selected.ota.rollout}% rollout?`,
                  label: 'Publish OTA', run: () => jobAction(selected, 'publish', {sha: selected.remote_sha, channel: selected.ota.channel, approved: true}),
                })}>Publish OTA</button>
            </div>
          </section>
          <OtaClassification key={selected.id} project={selected} jobs={allJobs}/>
          <ReleaseApprovals key={'approve-' + selected.id} project={selected} onJob={number => {setLogJob(number); go('Live Logs');}}/>
          <section className="panel"><div className="section-heading"><h2>Release history</h2>
            <div className="actions">
              <input aria-label="Optional Expo group UUID" placeholder="Group UUID for recovery (optional)" value={group} onChange={e => setGroup(e.target.value)}/>
              <input aria-label="New rollout percentage" placeholder="Rollout %" type="number" min={1} max={100}
                value={percent} onChange={e => setPercent(e.target.value)}/>
            </div>
          </div>
            {snapshot.releases.filter(r => r.project === selected.id).map(release => <article className="project-row" key={release.id}>
              <div className="project-identity"><b>{release.operation.startsWith('rollback') ? 'Rollback' : 'Android update'} · {id(release.sha)}</b>
                <small>{release.channel} · {stamp(release.created)}</small><small className="mono">{release.remote_group ?? release.marker}</small></div>
              <Status state={release.state}/>
              {release.state === 'uncertain' && <button disabled={busy} onClick={() => work(selected, 'reconcile', {release: release.id, group})}>Reconcile</button>}
              {release.state === 'published' && <button disabled={!/^([1-9][0-9]?|100)$/.test(percent) || busy} onClick={() => setConfirm({
                text: `Advance group ${release.remote_group} on ${selected.ota.channel} to ${percent}%?`, label: 'Advance rollout',
                run: () => jobAction(selected, 'rollout', {release: release.id, percent: Number(percent), channel: selected.ota.channel, approved: true}),
              })}>Advance rollout</button>}
              {release.state === 'published' && <button disabled={!selected.remote_sha || busy} onClick={() => setConfirm({
                text: `Republish group ${release.remote_group} to ${selected.ota.channel}?`, label: 'Roll back',
                run: () => jobAction(selected, 'rollback', {release: release.id, sha: release.sha, channel: selected.ota.channel, approved: true}),
              })}>Roll back to this update</button>}
            </article>)}
            {!snapshot.releases.some(r => r.project === selected.id) && <Empty>No Expo release receipts for this project.</Empty>}
          </section>
        </>)}

      {snapshot && page === 'Key Manager' && <KeyManager projects={projects} selected={projectId || undefined}/>}

      {page === 'Development Files' && (selected
        ? <><WorkspaceFiles key={selected.id} project={selected}
          prepare={() => work(selected, 'prepare_workspace', {sha: selected.remote_sha ?? undefined})}
          edit={() => {go('Projects'); setEditing(selected);}}/><RegressionGuard key={selected.id} project={selected}/></>
        : <section className="panel"><Empty>Add a project to prepare a development checkout.</Empty></section>)}

      {page === 'Terminal' && (selected
        ? <><Suspense fallback={<section className="panel">Loading terminal…</section>}><ProjectShell key={selected.id} project={selected}/></Suspense><Terminal key={'recipes-' + selected.id} project={selected}
          prepare={() => work(selected, 'prepare_workspace', {sha: selected.remote_sha ?? undefined})}
          edit={() => {go('Projects'); setEditing(selected);}}/></>
        : <section className="panel"><Empty>Add a project to open a terminal.</Empty></section>)}

      {page === 'Environment' && <>
      {selected && <BrowserLab key={selected.id} project={selected}/>}
      {selected && <ProjectEnvironment key={selected.id} project={selected} busy={busy}
        restore={revision => setConfirm({
          text: `Restore the public values from before the last environment edit for ${selected.name}?`,
          label: 'Restore values',
          run: () => adm('update_project_environment',
            {project: selected.id, expected_revision: revision, restore: true, approved: true}),
        })}/>}
      {selected && <NodeToolchain key={selected.id} project={selected} busy={busy}
        choose={(version, revision) => setConfirm({
          text: `Verify and select Node ${version} for ${selected.name}? ADM will download it into its managed toolchain directory if needed.`,
          label: 'Continue',
          run: () => jobAction(selected, 'install_project_node', {version, expected_revision: revision, approved: true}),
        })}/>}
      {selected && androidAdapters.has(selected.adapter) && <AndroidSdk key={selected.id} project={selected} busy={busy}
        refreshCatalog={() => work(selected, 'refresh_android_sdk')}
        install={(packages, revision) => setConfirm({
          text: `Install ${packages.join(', ')} in the Android SDK configured for ${selected.name}?`,
          label: 'Install packages',
          run: () => jobAction(selected, 'install_android_sdk', {packages, expected_revision: revision, approved: true}),
        })}/>}
      <section className="panel">
        <div className="section-heading"><div><h2>Toolchain diagnostics</h2><small>{projectId ? selected?.name : 'Default local environment'}</small></div>
          <button className="primary" disabled={busy} onClick={() => void perform(async () => {
            setDiagnostics(await adm<Record<string, string | null>>('diagnostics', {project: projectId || null}));
          })}>Run diagnostics</button></div>
        {diagnostics ? <dl className="diagnostics">{Object.entries(diagnostics).map(([tool, value]) =>
          <div key={tool}><dt>{tool}</dt><dd className={value ? 'mono' : 'muted'}>{value ?? 'Missing or not configured'}</dd></div>)}</dl>
          : <Empty>Check Git, Node, Java, Android SDK, connected devices, and available emulators.</Empty>}
        <p className="muted">Gradle wrapper validation runs in each project. Emulator results and physical-device acceptance are tracked separately.</p>
      </section></>}

      {snapshot && page === 'Settings' && <>
        <AppUpdates blocked={allJobs.some(job => active.has(job.state))}/>
        <McpPermissions projects={projects}/>
        <CloudSync projects={projects}/>
        <section className="panel"><div className="section-heading"><h2>Background worker</h2><Status state={workerState}/></div>
          <div className="setting-row"><div><b>Pause queue</b><small>Let active work finish and hold new jobs.</small></div>
            <input aria-label="Pause queue" type="checkbox" checked={snapshot.settings.paused} disabled={busy} onChange={e => {
              const paused = e.target.checked;
              void perform(async () => { await adm('settings', {paused}); if (!paused) await adm('wake'); });
            }}/></div>
          <div className="setting-row"><div><b>Start worker at login</b><small>Run the local queue with macOS launchd.</small></div>
            <input aria-label="Start worker at login" type="checkbox" checked={snapshot.launch_agent} disabled={busy}
              onChange={e => void perform(() => adm('launch_agent', {enabled: e.target.checked}))}/></div>
          <div className="setting-row"><div><b>Prevent idle sleep during jobs</b></div>
            <input aria-label="Prevent idle sleep" type="checkbox" checked={snapshot.settings.prevent_sleep} disabled={busy}
              onChange={e => void perform(() => adm('settings', {prevent_sleep: e.target.checked}))}/></div>
          <div className="actions editor-footer"><button disabled={busy} onClick={() => void perform(() => adm('restart'), 'Worker restart requested.')}>Restart worker</button></div>
        </section>
        <section className="panel"><div className="section-heading"><h2>Project setup</h2></div>
          <p className="muted">Examples start with automation disabled. Verify each project’s build commands and release identity before enabling automation.</p>
          <div className="actions"><button disabled={busy} onClick={() => void perform(() => adm('import_example'), 'Example imported.')}>Import sample project</button>
            <button disabled={busy} onClick={() => void perform(() => adm('import_example', {name: 'tskr'}), 'TSKR templates imported.')}>Import TSKR templates</button></div>
        </section>
      </>}
    </main>
    {confirm && <div className="scrim" onClick={() => setConfirm(undefined)}><div className="dialog panel" role="alertdialog" aria-modal="true" aria-label="Confirm action" onClick={e => e.stopPropagation()}>
      <h2>{confirm.label}</h2><p>{confirm.text}</p><div className="actions editor-footer"><button autoFocus onClick={() => setConfirm(undefined)}>Cancel</button>
        <button className="primary" onClick={() => {
          const run = confirm.run; setConfirm(undefined); void perform(run, 'Action accepted.');
        }}>{confirm.label}</button></div>
    </div></div>}
  </div>;
}

createRoot(document.getElementById('root')!).render(<App/>);
