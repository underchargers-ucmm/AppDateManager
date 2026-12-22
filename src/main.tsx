import {chooseAction, confirmAction} from './action-feedback';
import {lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode} from 'react';
import {invoke} from '@tauri-apps/api/core';
import {createRoot} from 'react-dom/client';
import {adm, active, androidAdapters, managedSource, sourceType, sourceTypes, stamp, type Job, type Log, type Project, type Snapshot} from './adm';
import {Field, ProjectEditor, ProjectSource} from './project';
import './style.css';
import {DeviceLab} from './device-lab';
import {NavIcon, type IconName} from './nav-icon';
import {ModuleInfo, ModuleSections, ModuleTitle, guides} from './module-guide';
import {inspectUi, interact, modalOpen, redactProjectsEvidence, remotePages, targetName, visualPages, type UiCommand} from './remote-ui';
import {McpPermissions} from './mcp-permissions';
import {AndroidSdk, NodeToolchain, ProjectEnvironment} from './toolchain';
import {WorkspaceFiles} from './workspace-files';
import {RegressionGuard} from './regression-guard';
import {CloudSync} from './cloud-sync';
import {BrowserLab} from './browser-lab';
import {AiWorkspace} from './ai-workspace';
import {AllAiWorkspace} from './all-ai-workspace';
import {StandaloneQA} from './standalone-qa';
import {WebLab} from './web-lab';
import {Terminal} from './terminal';
import {KeyManager} from './key-manager';
import {DevelopmentAccess, AllDevelopmentAccess} from './development-access';
import {ArtifactRecovery, ReleaseApprovals, OtaClassification} from './development-operations';

const ProjectShell = lazy(() => import('./project-shell').then(module => ({default: module.ProjectShell})));

const navigation = [
  ['Workspace', ['Dashboard', 'Projects', 'Development Files', 'Terminal', 'AI Workspace']],
  ['Builds', ['Build Queue', 'Live Logs', 'Build History', 'Artifacts']],
  ['Testing & releases', ['Web Lab', 'Device Lab', 'OTA Updates']],
  ['System', ['Key Manager', 'Environment', 'Settings']],
] as const;
type Page = typeof navigation[number][1][number];
const jobLabels: Record<string, string> = {
  auto: 'Automatic run', build: 'Build', tests: 'Tests', fetch: 'Fetch', preflight: 'Preflight',
  recover_apk: 'Recover APK', classify_ota: 'Classify OTA', device_lab: 'Device Lab', publish: 'Publish OTA',
};
const jobLabel = (kind: string) => jobLabels[kind] ?? kind.replaceAll('_', ' ');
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
      <td><div className="job-cell"><span className="item-icon"><NavIcon label={job.kind === 'tests' ? 'Shield' : job.kind === 'device_lab' ? 'Device Lab' : 'Build Queue'} size={16}/></span>
        <div><strong>{jobLabel(job.kind)}</strong><small>{names[job.project] ?? 'Project'} · #{job.id}{job.attempt > 1 ? ` · attempt ${job.attempt}` : ''}</small>
          {job.detail && <small className="detail">{job.detail}</small>}</div></div></td>
      <td className="mono">{id(job.sha)}</td><td><Status state={job.state}/></td><td>{stamp(job.queued)}</td>
      <td><div className="actions"><button data-adm-target={'job-' + job.id} draggable
        onDragStart={event => event.dataTransfer.setData('application/x-adm-job', String(job.id))}
        onClick={() => pick(job.id)}><NavIcon label="Live Logs" size={15}/> Logs</button>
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
  return <section className="panel log-panel">
    <div className="section-heading"><h2>Job output</h2></div>
    <div className="bar">
      <select aria-label="Select a build job" value={jobId ?? ''} onChange={e => choose(Number(e.target.value))}>
        <option value="" disabled>Select a job</option>
        {jobs.map(item => <option key={item.id} value={item.id}>#{item.id} · {names[item.project]} · {jobLabel(item.kind)} · {id(item.sha)}</option>)}
      </select>
      {job && <Status state={job.state}/>}
      <div className="icon-input"><NavIcon label="Search" size={16}/><input data-adm-target="log-filter" aria-label="Search loaded logs"
        placeholder="Search saved logs" maxLength={120} value={query} onChange={e => setQuery(e.target.value)}/></div>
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
  const updateInFlight = useRef(false);
  async function updateAction(run: () => Promise<unknown>) {
    if (updateInFlight.current) return;
    updateInFlight.current = true;
    setBusy(true); setError('');
    try {await run();}
    catch (err) {setError(explain(err));}
    finally {updateInFlight.current = false; setBusy(false);}
  }
  const check = () => updateAction(async () => setInfo(await invoke<UpdateInfo>('adm_update_check')));
  const install = () => updateAction(async () => {
    if (info?.update && await confirmAction('Install ADM ' + info.update.version + ' and restart?')) {
      await invoke('adm_update_install', {expected: info.update.version});
    }
  });
  const resume = () => updateAction(() => invoke('adm_update_resume'));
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
    <div className="section-heading"><ModuleTitle topic="App updates" icon="OTA Updates">AppDateManager updates</ModuleTitle></div>
    <p className="muted">{info ? 'Installed version ' + info.current : 'Signed desktop releases'}</p>
    {info && !info.configured && <p>Install the signed bootstrap build to enable updates.</p>}
    {info?.configured && !info.update && <p>No newer release found.</p>}
    {info?.update && <><h3>Version {info.update.version}</h3><p style={{whiteSpace:'pre-wrap'}}>{info.update.notes || 'No release notes.'}</p></>}
    {busy && !pending && <p role="status">Update request in progress…</p>}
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
  const [settingsStart, setSettingsStart] = useState<'Worker' | 'Templates'>('Worker');
  const main = useRef<HTMLElement>(null);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [projectId, setProjectId] = useState('');
  const [editing, setEditing] = useState<Project | 'new'>();
  const [enrolled, setEnrolled] = useState(false);
  const [projectTab, setProjectTab] = useState<'Overview' | 'Environment' | 'Access'>('Overview');
  const [logJob, setLogJob] = useState(0);
  const [logQuery, setLogQuery] = useState('');
  const [remoteEnabled, setRemoteEnabled] = useState(false);
  const remoteGeneration = useRef({key: '', version: 0});
  const remoteView = useRef<{project: string; page: Page; ready: boolean; visual: boolean; interactive: boolean; logJob: number; jobs: Job[]}>({project:'', page:'Dashboard', ready:false, visual:false, interactive:false, logJob:0, jobs:[]});
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const refreshVersion = useRef(0);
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
  const [collapsed, setCollapsedState] = useState(() => localStorage.getItem('adm.sidebar') === 'collapsed');
  const setCollapsed = (value: boolean) => {setCollapsedState(value); localStorage.setItem('adm.sidebar', value ? 'collapsed' : 'expanded');};
  const editorDirty = useRef(false);
  const afterSave = useRef<(() => void) | undefined>(undefined);
  const markDirty = useCallback((changed: boolean) => {editorDirty.current = changed;}, []);
  const refresh = useCallback(async () => {
    const version = ++refreshVersion.current;
    const next = await adm<Snapshot>('overview');
    if (version === refreshVersion.current) setSnapshot(next);
  }, []);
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
  useEffect(() => {main.current?.scrollTo(0, 0);}, [page, editing]);
  const projects = snapshot?.projects ?? [];
  const eligibleProjects = projects.filter(p => page === 'Device Lab' ? androidAdapters.has(p.adapter) : page !== 'OTA Updates' || p.adapter === 'expo');
  const selected = projectId ? eligibleProjects.find(p => p.id === projectId) : undefined;
  const artifactList = snapshot?.artifacts.filter(item => !projectId || item.project === projectId) ?? [];
  const allJobs = snapshot?.jobs ?? [];
  const jobs = projectId ? allJobs.filter(job => job.project === projectId) : allJobs;
  const currentLog = jobs.find(job => job.id === logJob) ?? jobs[0];
  const names = Object.fromEntries(projects.map(p => [p.id, p.name]));
  const queued = jobs.filter(job => active.has(job.state));
  const finished = jobs.filter(job => !active.has(job.state) && job.state !== 'skipped');
  const last = finished.filter(job => job.kind !== 'fetch').slice(0, 5);
  const workerState = snapshot?.settings.paused ? 'paused' : snapshot?.worker ? 'running' : 'offline';

  // Leaving the project editor with unsaved edits asks first: Save, Discard or Continue editing.
  const leaveEditor = (next: () => void) => {
    if (!editing || !editorDirty.current) return next();
    void chooseAction('This project has unsaved changes.', [{label: 'Discard changes', value: 'discard'},
      {label: 'Save', value: 'save', primary: true}], 'Unsaved changes', 'Continue editing', '').then(choice => {
      if (choice === 'discard') {editorDirty.current = false; next();}
      if (choice === 'save') {
        afterSave.current = next;
        document.querySelector<HTMLFormElement>('form.editor')?.requestSubmit();
      }
    });
  };
  const go = (target: Page, settingsTab: 'Worker' | 'Templates' = 'Worker') => leaveEditor(() => {
    if (target === 'Settings') setSettingsStart(settingsTab);
    if (projectId && ((target === 'Device Lab' && !projects.some(p => p.id === projectId && androidAdapters.has(p.adapter)))
      || (target === 'OTA Updates' && !projects.some(p => p.id === projectId && p.adapter === 'expo')))) setProjectId('');
    setPage(target); setEditing(undefined); setEnrolled(false); setNotice(''); setError(''); setConfirm(undefined);
  });
  const chooseProject = (value: string) => {
    setProjectId(value); setLogJob(0); setLogQuery(''); setSerial(''); setGroup(''); setPercent(''); setTag(''); setEditing(undefined); setDiagnostics(undefined); setArtifactInfo(undefined);
  };
  async function perform(run: () => Promise<unknown>, message = '') {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError(''); setNotice('');
    try {
      await run();
      await refresh();
      setNotice(message);
    } catch (err) { setError(explain(err)); }
    finally {inFlight.current = false; setBusy(false);}
  }
  const jobAction = async (project: Project, kind: string, fields: Record<string, unknown> = {}) => {
    const result = await adm<number>('queue', {project: project.id, kind, ...fields});
    setLogJob(result);
    if (kind === 'fetch') setProjectTab('Overview');
    setPage(kind === 'fetch' ? 'Projects' : 'Build Queue');
  };
  const pick = (job: number) => {setLogJob(job); go('Live Logs');};
  const interactive = !busy && !confirm && (!editing || page === 'Projects');
  const projectEvidence = page === 'Projects' && (!!editing || projectTab === 'Overview');
  remoteView.current = {project: projectId, page, ready: !!snapshot && (interactive || projectEvidence), interactive,
    visual: projectEvidence || page !== 'Projects' && interactive, logJob: currentLog?.id ?? 0, jobs};
  const remoteKey = JSON.stringify([projectId, page, busy, !!editing, !!confirm, projectTab, enrolled, currentLog?.id]);
  if (remoteGeneration.current.key !== remoteKey) {
    remoteGeneration.current = {key: remoteKey, version: remoteGeneration.current.version + 1};
  }
  useEffect(() => {
    setRemoteEnabled(false);
    const scope = projectId || '*';
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const view = remoteView.current;
        if (disposed || view.project !== projectId) return;
        const result = await adm<{enabled: boolean; command: UiCommand | null}>(
          'ui_control_poll', {project: scope, page: view.page,
            ready: view.ready && document.visibilityState === 'visible' && !document.querySelector('.module-guide[open]'),
            interactive: view.interactive && !modalOpen()});
        if (disposed || remoteView.current.project !== projectId) return;
        setRemoteEnabled(result.enabled);
        const cmd = result.command;
        if (cmd) {
          const latest = remoteView.current;
          let applied = false, verified = false, captureVersion: number | undefined;
          let details: Record<string, unknown> | undefined;
          if (latest.ready && remotePages.includes(latest.page) && !document.querySelector('.module-guide[open]')) {
            if (cmd.operation === 'navigate' && latest.interactive && !modalOpen() && !document.querySelector('.editor') &&
              cmd.value && remotePages.includes(cmd.value)) {
              go(cmd.value as Page);
              if (cmd.value === 'Live Logs' && !latest.jobs.some(j => j.id === latest.logJob)) setLogJob(latest.jobs[0]?.id ?? 0);
              applied = true;
            } else if (latest.interactive && !modalOpen() && !document.querySelector('.editor') &&
              (cmd.operation === 'log_filter' || (cmd.operation === 'type' && latest.page === 'Live Logs'))) {
              setLogQuery(cmd.value ?? cmd.text ?? ''); setPage('Live Logs');
              if (!latest.jobs.some(j => j.id === latest.logJob)) setLogJob(latest.jobs[0]?.id ?? 0);
              applied = true;
            } else if (cmd.operation === 'hierarchy' && latest.visual && visualPages.has(latest.page)) {
              details = inspectUi(); applied = true;
            } else if (cmd.operation === 'screenshot' && latest.visual && visualPages.has(latest.page)
              && !modalOpen()) {
              captureVersion = remoteGeneration.current.version;
              try {
                const capture = (redacted: boolean) => adm('ui_control_capture', {project: scope, id: cmd.id, redacted});
                if (latest.page === 'Projects') await redactProjectsEvidence(() => capture(true));
                else await capture(false);
                verified = !disposed && captureVersion === remoteGeneration.current.version && remoteView.current.ready
                  && !document.querySelector('.module-guide[open]');
                applied = verified;
              } catch (err) {
                details = {error: explain(err)};
              }
            } else if (latest.interactive && cmd.operation !== 'hierarchy' && cmd.operation !== 'screenshot') {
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
            await adm('ui_control_ack', {project: scope, id: cmd.id, applied, verified, page: remoteView.current.page, result: details});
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
    void perform(() => jobAction(project, kind, fields), kind === 'fetch' ? 'Source refresh queued.' : 'Job queued.');
  const showJobs = (items: Job[]) => <Jobs items={items} names={names} pick={pick}
    cancel={number => void perform(() => adm('cancel', {id: number}), 'Cancellation requested.')}
    retry={number => void perform(() => adm('retry', {id: number}), 'Job queued again.')}/>;
  const buildButtons = (p: Project, sha = p.remote_sha ?? undefined, approved = true) => {
    const android = androidAdapters.has(p.adapter) && (!p.platforms?.length || p.platforms.includes('android'));
    const ios = p.adapter === 'ios' || (['expo', 'react-native'].includes(p.adapter) &&
      (p.platforms?.length ? p.platforms.includes('ios') : !!p.env.IOS_BUNDLE_IDENTIFIER));
    return <div className="actions">
      {!managedSource(p) && <button disabled={busy} onClick={() => work(p, 'fetch')}><NavIcon label="Refresh" size={15}/> Fetch</button>}
      {managedSource(p) && <button disabled={busy} onClick={() => work(p, 'prepare_workspace', {sha})}>Prepare workspace</button>}
      {(!ios || android) && <button disabled={busy || !approved} onClick={() => work(p, 'preflight', {sha})}>Preflight</button>}
      {ios && <button disabled={busy || !approved} onClick={() => work(p, 'preflight', {sha, format: 'ios-app'})}>iOS preflight</button>}
      <button disabled={busy || !approved} onClick={() => work(p, 'tests', {sha})}>Run tests</button>
      {(android || !ios || (p.adapter === 'ios' && p.commands.build.length > 0)) && <button className="primary"
        disabled={busy || !approved} onClick={() => work(p, 'build', {sha})}>
        <NavIcon label="Artifacts" size={15}/> {android ? 'Build APK' : 'Build'}</button>}
      {android && <button disabled={busy || !approved} onClick={() => work(p, 'build', {sha, format: 'aab'})}>Build AAB</button>}
      {ios && <button disabled={busy || !approved} onClick={() => work(p, 'build', {sha, format: 'ios-app'})}>Build iOS development app</button>}
    </div>;
  };

  const projectChooser = (description: string) => <section className="panel" data-adm-private><h2>All projects</h2><p>{description}</p>
    <div className="actions">{eligibleProjects.map(p => <button key={p.id} onClick={() => chooseProject(p.id)}>{p.name}</button>)}</div>
    {!eligibleProjects.length && <Empty>No compatible projects configured.</Empty>}
  </section>;
  const pageTitle = editing ? (editing === 'new' ? 'Enroll project' : 'Edit project') : page;
  const pageGuide = editing ? 'Project configuration' : page;
  const metricCards: {icon: IconName; name: string; count: number; detail: string; page: Page}[] = [
    {icon: 'Projects', name: 'Projects', count: projectId ? Number(!!selected) : projects.length,
      detail: `${projects.filter(project => (project.auto || project.source_refresh === 'automatic') && (!projectId || project.id === projectId)).length} watching a source`, page: 'Projects'},
    {icon: 'Activity', name: 'Active jobs', count: queued.length,
      detail: `${queued.filter(job => job.state === 'queued').length} queued · ${queued.filter(job => job.state !== 'queued').length} running`, page: 'Build Queue'},
    {icon: 'Artifacts', name: 'Verified artifacts', count: artifactList.filter(item => ['apk', 'aab', 'file'].includes(item.kind)).length,
      detail: 'App packages and build files', page: 'Artifacts'},
  ];

  return <div className={'app-shell' + (collapsed ? ' collapsed' : '')}>
    <aside className="sidebar">
      <div className="brand"><span className="app-icon"><NavIcon label="ADM" size={24}/></span><div><b>AppDateManager</b><small>Local workspace</small></div>
        <button type="button" className="sidebar-toggle" aria-pressed={collapsed} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} onClick={() => setCollapsed(!collapsed)}>{collapsed ? '»' : '«'}</button></div>
      <nav aria-label="Workspace">
        {navigation.map(([section, links]) => <div className="nav-section" key={section}><div className="nav-label">{section}</div>
          {links.map(label => <button key={label} title={label} data-adm-target={remotePages.includes(label) ? targetName(label) : undefined}
            onDragOver={label === 'Live Logs' ? e => {if (e.dataTransfer.types.includes('application/x-adm-job')) e.preventDefault();} : undefined}
            onDrop={label === 'Live Logs' ? e => {
              e.preventDefault();
              const id = Number(e.dataTransfer.getData('application/x-adm-job'));
              if (jobs.some(job => job.id === id)) pick(id);
            } : undefined}
            aria-label={label} aria-current={page === label ? 'page' : undefined}
            className={page === label ? 'selected' : ''} onClick={() => go(label)}>
            <span className="nav-icon"><NavIcon label={label}/></span><span className="nav-text">{label}</span>
            {label === 'Build Queue' && queued.length > 0 && <span className="count">{queued.length}</span>}
          </button>)}
        </div>)}
      </nav>
      <div className="worker-status"><span className="worker-icon"><NavIcon label="Monitor" size={16}/></span>
        <div><b>Local worker</b><Status state={workerState}/></div></div>
    </aside>
    <main className={'workspace-main' + (page === 'Projects' && editing ? ' editing' : '')} ref={main}>
      <header className="page-header">
        <div className="page-heading"><div className="page-title"><h1>{pageTitle}</h1>
          <ModuleInfo topic={pageGuide} label={pageTitle} icon={page}/></div><p>{guides[pageGuide][0]}</p></div>
        <div className="actions page-actions">
          {!editing && projects.length > 0 && page !== 'Settings' && <label className="scope-control" data-adm-private>
            <NavIcon label="Projects" size={16}/>
            <select aria-label="Project filter" value={selected?.id ?? ''}
              onChange={e => chooseProject(e.target.value)}>
              <option value="">All projects</option>
              {eligibleProjects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>}
          {!editing && page !== 'Settings' && <label className="toggle remote-toggle" title={projectId ? undefined
            : 'Accepts commands only from connections granted ADM UI control for every configured project'}><input type="checkbox" disabled={busy}
            aria-label={projectId ? 'Allow remote UI control for selected project' : 'Allow remote UI control for all projects'} checked={remoteEnabled} onChange={e => {
            const enabled = e.target.checked;
            void perform(async () => {await adm('ui_control_enable', {project: projectId || '*', enabled}); setRemoteEnabled(enabled);},
              enabled ? (projectId ? 'Remote UI enabled for this project.' : 'Remote UI enabled for All Projects. Only connections authorized for every project can use it.') : 'Remote UI disabled.');
          }}/> Remote UI{projectId ? '' : ' · all projects'}</label>}
          {!editing && ['Dashboard', 'Projects'].includes(page) && <button className="primary" disabled={busy}
            data-adm-target={page === 'Projects' ? 'project-enroll' : undefined} onClick={() => {
              go('Projects'); setProjectTab('Overview'); setEditing('new');
            }}><NavIcon label="Plus" size={17}/> Enroll project</button>}
        </div>
      </header>
      {error && <div className="error banner" role="alert" data-adm-private>{error}<button onClick={() => setError('')}>Dismiss</button></div>}
      {notice && <div className="notice banner" role="status">{notice}</div>}
      {busy && <div className="progress" role="status" aria-label="Working"/>}
      {!snapshot && !error && <section className="panel"><div className="empty" role="status"><span className="loading-ring"/>Loading local workspace…</div></section>}

      {snapshot && page === 'AI Workspace' && (selected ? <AiWorkspace key={selected.id} project={selected}/> :
        <AllAiWorkspace key={'all:'+projects.map(p=>p.id).join(',')} projects={projects} choose={chooseProject}/>)}
      {snapshot && page === 'Web Lab' && (selected ? <WebLab key={selected.id} project={selected}/> : projectChooser('Choose a project to run its web tests.'))}
      {snapshot && page === 'Device Lab' && (selected && androidAdapters.has(selected.adapter)
        ? <DeviceLab key={selected.id} project={selected} edit={() => {go('Projects'); setEditing(selected);}}/>
        : projectChooser('Choose an Android project to configure its test devices.'))}

      {snapshot && page === 'Dashboard' && <>
        <div className="metrics">
          {metricCards.map(metric => <button type="button" className="metric" key={metric.name} onClick={() => go(metric.page)}>
            <span className="metric-heading"><span className="icon-tile"><NavIcon label={metric.icon} size={20}/></span>
              <NavIcon label="Arrow" size={16}/></span>
            <span className="metric-name">{metric.name}</span><strong>{metric.count}</strong><small>{metric.detail}</small>
          </button>)}
        </div>
        {!projects.length && <section className="panel">
          <div className="setup">
            <div><h2>Set up your first project</h2><p>{setupChecked ? 'Choose a source and configure its build pipeline.' : 'Check your local tools before adding a project.'}</p></div>
            <div className="actions">
              {!setupChecked && <button disabled={busy} onClick={() => void perform(async () => {
                setDiagnostics(await adm<Record<string, string | null>>('diagnostics'));
                setSetupChecked(true);
              })}>Check tools</button>}
              {setupChecked && <button className="primary" onClick={() => { go('Projects'); setEditing('new'); }}>Continue to project setup</button>}
              <button onClick={() => go('Settings', 'Templates')}>Import examples</button>
            </div>
          </div>
          {setupChecked && diagnostics && <dl className="diagnostics">{['git', 'node', 'javac', 'Android SDK'].map(name =>
            <div key={name}><dt>{name}</dt><dd>{diagnostics[name] || 'Missing or not configured'}</dd></div>)}
          </dl>}
        </section>}
        <div className="dashboard-layout">
          <section className="panel recent-jobs"><div className="section-heading"><h2>Recent activity</h2>
            <button className="quiet" onClick={() => go('Build History')}>View history <NavIcon label="Arrow" size={15}/></button></div>
            {showJobs(last)}
          </section>
          <section className="panel worker-panel">
            <div className="section-heading"><span className="icon-tile"><NavIcon label="Activity" size={21}/></span><Status state={workerState}/></div>
            <ModuleTitle topic="Background worker" icon="Monitor">Local worker</ModuleTitle>
            <p>{snapshot.settings.paused ? 'Active work can finish. Queued jobs will wait.' : snapshot.worker ? 'The worker is accepting jobs on this Mac.' : 'Open settings to start or check the worker.'}</p>
            <button onClick={() => go('Settings')}>Worker settings <NavIcon label="Arrow" size={15}/></button>
          </section>
        </div>
      </>}

      {page === 'Projects' && (editing
        ? <ProjectEditor key={editing === 'new' ? 'new' : editing.id} initial={editing === 'new' ? undefined : editing} busy={busy}
            dirty={markDirty} cancel={() => leaveEditor(() => setEditing(undefined))}
            settled={saved => {
              const next = afterSave.current;
              afterSave.current = undefined;
              if (saved) next?.();
            }} save={async data => {
              if (inFlight.current) return;
              inFlight.current = true;
              setBusy(true); setNotice(''); setError('');
              const isEnrollment = editing === 'new';
              try {
                const result = await adm<Project>(isEnrollment ? 'enroll_project' : 'save', {project: data, confirmed: isEnrollment});
                ++refreshVersion.current;
                setSnapshot(previous => previous && {...previous, projects: previous.projects.some(item => item.id === result.id)
                  ? previous.projects.map(item => item.id === result.id ? {...item, ...result} : item)
                  : [...previous.projects, result]});
                // Preserve the chosen global/project scope after edits and enrollment.
                editorDirty.current = false;
                setProjectTab('Overview'); setEditing(undefined); setEnrolled(isEnrollment);
                setNotice(isEnrollment ? 'Project enrolled.' : 'Project settings saved.');
                try {await refresh();} catch (err) {setError('Project saved. List refresh failed. ' + explain(err));}
              } finally {inFlight.current = false; setBusy(false);}
            }}/>
        : <>
          {projects.length > 0 && <div className="actions project-tabs" role="tablist" aria-label="Project sections">
            {(['Overview', 'Environment', 'Access'] as const).map(tab => <button role="tab" aria-selected={projectTab === tab}
              key={tab} onClick={() => setProjectTab(tab)}>{tab}</button>)}
          </div>}
          {projectTab === 'Environment' && selected && <ProjectEnvironment key={selected.id} project={selected} busy={busy}
            restore={revision => setConfirm({text: `Restore the previous public values for ${selected.name}?`, label: 'Restore',
              run: () => adm('update_project_environment', {project: selected.id, expected_revision: revision, restore: true, approved: true})})}/>}
          {projectTab === 'Access' && (selected ? <DevelopmentAccess key={selected.id} project={selected}/> :
            <AllDevelopmentAccess key={'all:'+projects.map(p=>p.id).join(',')} projects={projects}/>)}
          {projectTab === 'Environment' && !selected && projectChooser('Environment variables and credentials are project-specific. Choose a project to edit them.')}
          {projectTab === 'Overview' && <div className="project-list" data-adm-project-state={enrolled ? 'enrolled' : 'projects'}>
          {projects.filter(p => !projectId || p.id === projectId).map(p => <article key={p.id} className="panel project-card">
            <div className="section-heading">
              <span className="icon-tile"><NavIcon label="Projects" size={21}/></span>
              <div className="actions"><Status state={p.auto || p.source_refresh === 'automatic' ? 'watching' : 'manual'}/>
              <button className="quiet" disabled={busy} onClick={() => {setEnrolled(false); setEditing(p);}}>
                <NavIcon label="Edit" size={15}/> Edit</button></div>
            </div>
            <h2 data-adm-private>{p.name}</h2><small data-adm-private>{p.repo}</small>
            <div className="project-meta"><span>{sourceTypes[sourceType(p)]}</span>
              {p.branch && <span data-adm-private><NavIcon label="Branch" size={15}/> {p.branch}</span>}<span>{p.adapter}</span>
              {!managedSource(p) && <code data-adm-private>{id(p.remote_sha)}</code>}</div>
            {p.poll_error && <p className="error" role="alert" data-adm-private>{p.poll_error}</p>}
            <div className="project-card-actions">{managedSource(p) ? <ProjectSource project={p} busy={busy}
              refreshJob={allJobs.find(job => job.project === p.id && job.kind === 'fetch')}
              refresh={() => work(p, 'fetch')} saved={refresh} actions={(sha, approved) => buildButtons(p, sha, approved)}/>
              : buildButtons(p)}</div>
          </article>)}
          {snapshot && !projects.length && <section className="panel"><Empty>Enroll a source to configure its build pipeline.</Empty></section>}
        </div>}</>)}

      {snapshot && page === 'Build Queue' && <section className="panel">
        <div className="section-heading"><h2>{queued.length} active {queued.length === 1 ? 'job' : 'jobs'}</h2><button disabled={busy}
          onClick={() => void perform(async () => {
            await adm('settings', {paused: !snapshot.settings.paused});
            if (snapshot.settings.paused) await adm('wake');
          })}>{snapshot.settings.paused ? 'Resume queue' : 'Pause queue'}</button></div>
        {showJobs(queued)}
      </section>}

      {snapshot && page === 'Live Logs' && <LiveLogs key={currentLog?.id} job={currentLog}
        jobs={jobs} choose={setLogJob} names={names} query={logQuery} setQuery={setLogQuery}/>}

      {snapshot && page === 'Build History' && <section className="panel">
        <div className="section-heading"><h2>Completed jobs</h2><div className="tabs" role="radiogroup" aria-label="Filter by result">
          {['', 'success', 'failed', 'cancelled', 'uncertain'].map(s => <button key={s} type="button" role="radio" aria-checked={history === s}
            className={history === s ? 'selected' : ''} onClick={() => setHistory(s)}>{s || 'All outcomes'}</button>)}
        </div></div>{showJobs(finished.filter(job => !history || job.state === history))}
      </section>}

      {snapshot && page === 'Artifacts' && <ModuleSections key={projectId} label="Artifact sections" sections={[
        {label: 'Local files', icon: 'Artifacts', content:
          <section className="panel">
        <div className="section-heading"><h2>Local files</h2>
          {selected?.distribution === 'github-release' && <input aria-label="GitHub draft tag" value={tag} placeholder="Existing GitHub draft tag" onChange={e => setTag(e.target.value)}/>}
        </div>
        {artifactList.map(item => {
          const project = projects.find(p => p.id === item.project);
          const meta = JSON.parse(item.metadata);
          return <article className="project-row" key={item.id}><div className="project-identity">
            <b>{item.path.split('/').pop()}</b><small>{names[item.project]} · Job #{item.job} · {item.kind}{meta.version_code ? ` · Version ${meta.version_code}` : ''}</small>
            <small className="mono">SHA-256 {item.sha256}</small></div>
            {artifactInfo?.id === item.id && <pre className="mono">{JSON.stringify(artifactInfo.data, null, 2)}</pre>}
            <div className="actions">
              <button disabled={busy} onClick={() => {
                if (artifactInfo?.id === item.id) setArtifactInfo(undefined);
                else void perform(async () => setArtifactInfo({id: item.id, data: await adm('inspect_artifact', {project: item.project, id: item.id})}));
              }}>{artifactInfo?.id === item.id ? 'Hide details' : 'Inspect'}</button>
              {project && item.kind !== 'artifact-export' && <button disabled={busy} onClick={() =>
                work(project, 'export_artifacts', {ids: [item.id]})}>Export ZIP</button>}
              {project && item.kind === 'ios-app' && meta.device && meta.device === project.env.IOS_DEVICE_UDID &&
                <button disabled={busy} onClick={() => setConfirm({
                  text: 'Install the verified iOS app on the assigned iPhone ending in ' + meta.device.slice(-6) + '?',
                  label: 'Install on iPhone', run: () => jobAction(project, 'ios_install',
                    {artifact: item.id, device: meta.device, approved: true}),
                })}>Install on iPhone</button>}
              <button disabled={busy} onClick={() => void perform(() => adm('reveal', {id: item.id}))}>Show in Finder</button>
              {project?.distribution === 'github-release' && ['apk', 'aab', 'file'].includes(item.kind) &&
                <button disabled={!tag || busy} onClick={() => setConfirm({
                  text: `Upload this artifact to the existing draft ${tag} in ${project.repo}?`,
                  label: 'Upload', run: () => jobAction(project, 'distribute', {artifact: item.id, tag, approved: true}),
                })}>Upload</button>}
            </div></article>;
        })}
        {!artifactList.length && <Empty>Validated build artifacts and emulator reports appear here.</Empty>}
      </section>},
        ...(selected ? [{label: 'APK recovery', icon: 'Refresh' as const, content: <ArtifactRecovery project={selected}
          queue={number => {setLogJob(number); go('Live Logs');}}/>}] : []),
        ...(selected?.distribution === 'github-release' ? [{label: 'Release approvals', icon: 'Shield' as const,
          content: <ReleaseApprovals project={selected} onJob={number => {setLogJob(number); go('Live Logs');}}/>}] : []),
      ]}/>}

      {snapshot && page === 'OTA Updates' && (!selected || selected.adapter !== 'expo'
        ? projectChooser('Choose an Expo project to inspect its installed baseline and releases.')
        : <ModuleSections key={selected.id} label="OTA sections" sections={[
          {label: 'Compatibility', icon: 'Shield', content: <>
          <section className="panel">
            <div className="section-heading"><div><ModuleTitle topic="Installed baseline" icon="Device Lab"/><small>{selected.name} · {selected.ota.channel || 'Channel required'} · {selected.ota.environment || 'Environment required'}</small></div>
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
          </>},
          {label: 'Release approvals', icon: 'OTA Updates', content:
            <ReleaseApprovals project={selected} onJob={number => {setLogJob(number); go('Live Logs');}}/>},
          {label: 'Release history', icon: 'History', content:
          <section className="panel"><div className="section-heading"><ModuleTitle topic="Release history" icon="History"/>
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
          </section>},
        ]}/>)}

      {snapshot && page === 'Key Manager' && <KeyManager projects={projects} selected={projectId || undefined}/>}

      {page === 'Development Files' && (selected
        ? <ModuleSections key={selected.id} label="Development sections" sections={[
          {label: 'Files', icon: 'Development Files', content: <WorkspaceFiles project={selected}
            prepare={() => work(selected, 'prepare_workspace', {sha: selected.remote_sha ?? undefined})}
            edit={() => {go('Projects'); setEditing(selected);}}/>},
          {label: 'Regression Guard', icon: 'Shield', content: <RegressionGuard project={selected}/>},
        ]}/>
        : projectChooser('Choose a project to manage its development files.'))}

      {page === 'Terminal' && (selected
        ? <ModuleSections key={selected.id} label="Terminal sections" sections={[
          {label: 'Interactive', icon: 'Terminal', content:
            <Suspense fallback={<section className="panel">Loading terminal…</section>}><ProjectShell project={selected}/></Suspense>},
          {label: 'Recipes', icon: 'Live Logs', content: <Terminal project={selected}
            prepare={() => work(selected, 'prepare_workspace', {sha: selected.remote_sha ?? undefined})}
            edit={() => {go('Projects'); setEditing(selected);}}/>},
        ]}/>
        : projectChooser('Choose a project to open its terminal.'))}

      {page === 'Environment' && <ModuleSections key={projectId} label="Environment sections" sections={[
        {label: 'Diagnostics', icon: 'Monitor', content:
          <section className="panel">
        <div className="section-heading"><div><ModuleTitle topic="Diagnostics" icon="Monitor">Toolchain diagnostics</ModuleTitle><small>{projectId ? selected?.name : 'Default local environment'}</small></div>
          <button className="primary" disabled={busy} onClick={() => void perform(async () => {
            setDiagnostics(await adm<Record<string, string | null>>('diagnostics', {project: projectId || null}));
          })}>Run diagnostics</button></div>
        {diagnostics ? <dl className="diagnostics">{Object.entries(diagnostics).map(([tool, value]) =>
          <div key={tool}><dt>{tool}</dt><dd className={value ? 'mono' : 'muted'}>{value ?? 'Missing or not configured'}</dd></div>)}</dl>
          : <Empty>Check Git, Node, Java, Android SDK, connected devices, and available emulators.</Empty>}
        <p className="muted">Gradle wrapper validation runs in each project. Emulator results and physical-device acceptance are tracked separately.</p>
      </section>},
        ...(selected ? [
          {label: 'Project inputs', icon: 'Environment' as const, content: <ProjectEnvironment project={selected} busy={busy}
        restore={revision => setConfirm({
          text: `Restore the public values from before the last environment edit for ${selected.name}?`,
          label: 'Restore values',
          run: () => adm('update_project_environment',
            {project: selected.id, expected_revision: revision, restore: true, approved: true}),
        })}/>},
          {label: 'Node.js', icon: 'Terminal' as const, content: <NodeToolchain project={selected} busy={busy}
        choose={(version, revision) => setConfirm({
          text: `Verify and select Node ${version} for ${selected.name}? ADM will download it into its managed toolchain directory if needed.`,
          label: 'Continue',
          run: () => jobAction(selected, 'install_project_node', {version, expected_revision: revision, approved: true}),
        })}/>},
          ...(androidAdapters.has(selected.adapter) ? [
            {label: 'Android SDK', icon: 'Device Lab' as const, content: <AndroidSdk project={selected} busy={busy}
        refreshCatalog={() => work(selected, 'refresh_android_sdk')}
        install={(packages, revision) => setConfirm({
          text: `Install ${packages.join(', ')} in the Android SDK configured for ${selected.name}?`,
          label: 'Install packages',
          run: () => jobAction(selected, 'install_android_sdk', {packages, expected_revision: revision, approved: true}),
        })}/>},
          ] : []),
          {label: 'Standalone App Testing', icon: 'Device Lab' as const, content: <StandaloneQA key={selected.id} project={selected}/>},
          {label: 'Browser Lab', icon: 'Monitor' as const, content: <BrowserLab project={selected}/>},
        ] : [{label: 'Project settings', icon: 'Environment' as const, content: projectChooser('Choose a project for its environment, SDK and test settings.')}]),
      ]}/>}

      {snapshot && page === 'Settings' && <ModuleSections key={settingsStart} initial={settingsStart} label="Settings sections" sections={[
        {label: 'Worker', icon: 'Monitor', content:
          <section className="panel"><div className="section-heading"><ModuleTitle topic="Background worker" icon="Monitor"/><Status state={workerState}/></div>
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
        </section>},
        {label: 'Updates', icon: 'OTA Updates', content: <AppUpdates blocked={allJobs.some(job => active.has(job.state))}/>},
        {label: 'MCP access', icon: 'Shield', content: <McpPermissions projects={projects}/>},
        {label: 'Cloud', icon: 'Cloud', content: <CloudSync projects={projects}/>},
        {label: 'Templates', icon: 'Projects', content:
          <section className="panel"><div className="section-heading"><ModuleTitle topic="Project templates" icon="Projects"/></div>
          <p className="muted">Examples start with automation disabled. Verify each project’s build commands and release identity before enabling automation.</p>
          <div className="actions"><button disabled={busy} onClick={() => void perform(() => adm('import_example'), 'Example imported.')}>Import sample project</button>
            <button disabled={busy} onClick={() => void perform(() => adm('import_example', {name: 'tskr'}), 'TSKR templates imported.')}>Import TSKR templates</button></div>
        </section>},
      ]}/>}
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
