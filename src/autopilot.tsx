import {useCallback, useEffect, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

type Run = {id: string; project: string; project_name: string; goal: string; state: 'queued' | 'running' | 'waiting' | 'done' | 'failed' | 'stopped'; created: number;
  started?: number; finished?: number; next?: number; folder: string; steps: number; now: string; why?: string; report?: string; tasks: {title: string; done: boolean}[];
  notes: {at: number; text: string}[]; blocked: {what: string; needed: string}[]; refused: {what: string}[]; resumed: {at: number; why: string}[]; popups?: string[]};
type Status = {claude: string | null; jobs: Run[]};
type Item = {id: string; group: string; title: string; status: 'ok' | 'todo' | 'unknown' | 'extra'; detail: string; button: string | null; project?: string};
type Answers = {backend?: string; accounts?: string; sites?: string[]};
type Space = {items: {why: string; path: string; bytes: number}[]; bytes: number; digest: string; freed?: number; problems?: string[]};
type SetupStatus = {items: Item[]; ready: boolean; left: number; projects: Record<string, Answers>;
  rehearsal: {job: string; state: string; passed: boolean; problems: string[]} | null};
const open = (job: Run) => ['queued', 'running', 'waiting'].includes(job.state);
const color: Record<string, string> = {done: 'success', running: 'running', failed: 'failed', stopped: 'cancelled', ok: 'success', todo: 'failed', unknown: 'uncertain', extra: 'cancelled'};
const label: Record<string, string> = {done: 'Finished', ok: 'Ready', todo: 'Needs you', unknown: 'Cannot be checked', extra: 'Optional'};
const Mark = ({state}: {state: string}) => <span className={'status ' + (color[state] ?? state)}><i/>{label[state] ?? sentence(state)}</span>;

function usePolling(load: () => Promise<void>, every: number) {
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {await load(); if (alive) setError('');} catch (reason) {if (alive) setError(String(reason));}
      if (alive) timer = setTimeout(poll, every);
    };
    void poll();
    return () => {alive = false; clearTimeout(timer);};
  }, [load, every]);
  return error;
}

function JobCard({job, reload}: {job: Run; reload: () => Promise<void>}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const act = async (action: string, done: string) => {
    setBusy(true); setError('');
    try {await adm(action, {job: job.id}); await reload(); actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const finished = job.tasks.filter(task => task.done).length;
  return <article className="panel" aria-label={'Job ' + job.id}>
    <div className="section-heading"><div><h3>{job.goal.startsWith("This is ADM's rehearsal") ? 'Rehearsal' : job.goal.split('\n')[0].slice(0, 140)}</h3>
      <small>{job.project_name} · {stamp(job.started ?? job.created)} · {job.steps} steps{job.tasks.length > 0 && ` · ${finished} of ${job.tasks.length} tasks`}</small></div>
      <div className="actions"><Mark state={job.state}/>
        {open(job) ? <button className="danger" disabled={busy} onClick={() => void act('autopilot_stop', 'The job stopped. Its report is ready.')}>Stop</button>
          : <button disabled={busy} onClick={async () => {if (await confirmAction('Remove this job from the list? Its folder and report stay.')) await act('autopilot_remove', 'Removed.');}}>Remove</button>}</div></div>
    {error && <p className="error" role="alert">{error}</p>}
    {job.now && open(job) && <p role="status">{job.now}{job.state === 'waiting' && job.next ? ` Next try: ${stamp(job.next)}.` : ''}</p>}
    {job.why && !open(job) && <p>{job.why}</p>}
    {job.report && <pre className="device-receipt" aria-label="Report">{job.report}</pre>}
    {job.blocked.length > 0 && <><b>What I need from you</b><ul>{job.blocked.map(item => <li key={item.what}>{item.what} <b>{item.needed}</b></li>)}</ul></>}
    {job.tasks.length > 0 && <details open={open(job)}><summary>Tasks</summary><ul>{job.tasks.map((task, index) => <li key={index}>{task.done ? '✓ ' : '○ '}{task.title}</li>)}</ul></details>}
    {(job.notes.length > 0 || job.resumed.length > 0 || job.refused.length > 0) && <details><summary>Details</summary>
      {job.resumed.length > 0 && <><b>Interruptions, resumed by ADM</b><ul>{job.resumed.map((item, index) => <li key={index}>{stamp(item.at)}: {item.why}</li>)}</ul></>}
      {job.refused.length > 0 && <><b>Refused by ADM</b><ul>{job.refused.map((item, index) => <li key={index}>{item.what}</li>)}</ul></>}
      <b>Progress</b><ul>{[...job.notes].reverse().map((item, index) => <li key={index}>{stamp(item.at)}: {item.text}</li>)}</ul></details>}
    <small>Folder: {job.folder}</small>
  </article>;
}

export function Autopilot({projects, project, setup}: {projects: Project[]; project?: Project; setup: () => void}) {
  const [status, setStatus] = useState<Status>();
  const [ready, setReady] = useState<boolean>();
  const [goal, setGoal] = useState('');
  const [target, setTarget] = useState(project?.id ?? projects[0]?.id ?? '');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const load = useCallback(async () => setStatus(await adm<Status>('autopilot_status')), []);
  const error = usePolling(load, 2000);
  useEffect(() => {void adm<SetupStatus>('autopilot_setup').then(value => setReady(value.ready)).catch(() => undefined);}, []);
  const name = projects.find(row => row.id === target)?.name ?? '';
  const start = async () => {
    if (!await confirmAction(`Start this job on ${name}? Claude works alone until it is done. It can run any command, use the devices assigned to ${name}, and commit on its own adm/ branches. `
      + 'It cannot delete outside the project, use sudo, push to main or release. You can stop it at any moment.')) return;
    setBusy(true); setProblem('');
    try {await adm('autopilot_start', {project: target, goal, confirmed: true}); setGoal(''); await load(); actionFeedback('The job is in the queue.');}
    catch (reason) {setProblem(String(reason));} finally {setBusy(false);}
  };
  return <>
    <section className="panel" aria-label="Autopilot">
      <div className="section-heading"><ModuleTitle topic="Autopilot" icon="Autopilot"/>{ready !== undefined && <button onClick={setup}>{ready ? 'READY' : 'Finish the setup'}</button>}</div>
      {(problem || error) && <p className="error" role="alert">{problem || error}</p>}
      {ready === false && <p className="muted">The setup is not finished, so a job can stop at a macOS question. It still works on everything else.</p>}
      <label className="ai-field">What should be done?<textarea rows={4} value={goal} disabled={busy} placeholder="Test all of TRIF and give me a report" onChange={event => setGoal(event.target.value)}/></label>
      <div className="actions">
        <label className="ai-field">Project<select aria-label="Project of the job" value={target} disabled={busy} onChange={event => setTarget(event.target.value)}>{projects.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
        <button className="primary" disabled={busy || goal.trim().length < 3 || !target} onClick={() => void start()}>Start job</button></div>
      <small>One job runs at a time. The others wait in the queue.</small>
    </section>
    {status?.jobs.map(job => <JobCard key={job.id} job={job} reload={load}/>)}
    {status && !status.jobs.length && <div className="empty">No jobs yet.</div>}
  </>;
}

function ProjectAnswers({project, saved, save}: {project: Project; saved: Answers; save: (fields: Record<string, unknown>) => Promise<void>}) {
  const [text, setText] = useState<string>();
  const [sites, setSites] = useState<string>();
  return <>
    <label className="ai-field">Backend of {project.name}<select aria-label={'Backend of ' + project.name} value={saved.backend ?? ''} onChange={event => void save({backend: event.target.value})}>
      <option value="">Not chosen: jobs only read</option><option value="test">Test backend: jobs may create test data</option><option value="live">Live: jobs only read</option></select></label>
    <label className="ai-field">Test accounts of {project.name}<textarea rows={2} value={text ?? saved.accounts ?? ''} placeholder="Which accounts, on which device, and how login codes arrive. No passwords."
      onChange={event => setText(event.target.value)}/></label>
    {text !== undefined && text !== (saved.accounts ?? '') && <div className="actions"><button className="primary" onClick={() => void save({accounts: text}).then(() => setText(undefined))}>Save accounts</button></div>}
    <label className="ai-field">Websites for jobs of {project.name}<textarea rows={2} value={sites ?? saved.sites?.join('\n') ?? ''} placeholder="gotrif.com" onChange={event => setSites(event.target.value)}/>
      <small>One per line. With a test backend jobs may change things there. On sites that manage live things, such as Supabase and GitHub, jobs only read.</small></label>
    {sites !== undefined && sites !== (saved.sites?.join('\n') ?? '') && <div className="actions"><button className="primary"
      onClick={() => void save({sites: sites.split('\n').map(line => line.trim()).filter(Boolean)}).then(() => setSites(undefined))}>Save websites</button></div>}
  </>;
}

const amount = (bytes: number) => bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;

function FreeSpace() {
  const [space, setSpace] = useState<Space>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const act = async (work: () => Promise<Space>) => {
    setBusy(true); setError('');
    try {const next = await work(); setSpace(next); if (next.freed) actionFeedback(`${amount(next.freed)} is free again.`);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  return <section className="panel" aria-label="Free up space">
    <div className="section-heading"><h3>Free up space</h3><button disabled={busy} onClick={() => void act(() => adm<Space>('space_list'))}>{busy ? 'Working…' : 'Find what can go'}</button></div>
    <p className="muted">Keeps the newest ADM backup of each kind, the newest two builds per app, and everything that was released. Nothing goes without your yes.</p>
    {error && <p className="error" role="alert">{error}</p>}
    {space?.problems?.map(text => <p className="error" key={text}>{text}</p>)}
    {space && !space.items.length && <p role="status">Nothing to remove.</p>}
    {space && space.items.length > 0 && <>
      <div className="table-scroll"><table><thead><tr><th>What</th><th>Size</th><th>Path</th></tr></thead>
        <tbody>{space.items.map(item => <tr key={item.path}><td>{item.why}</td><td>{amount(item.bytes)}</td><td className="mono">{item.path}</td></tr>)}</tbody></table></div>
      <div className="actions"><button className="danger" disabled={busy} onClick={async () => {
        if (await confirmAction(`Delete these ${space.items.length} items for good? This frees ${amount(space.bytes)} and cannot be undone.`))
          await act(() => adm<Space>('space_remove', {digest: space.digest, confirmed: true}));
      }}>Delete {space.items.length} items, {amount(space.bytes)}</button></div></>}
  </section>;
}

export function AutopilotSetup({projects, project}: {projects: Project[]; project?: Project}) {
  const [status, setStatus] = useState<SetupStatus>();
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');
  const load = useCallback(async () => setStatus(await adm<SetupStatus>('autopilot_setup')), []);
  const error = usePolling(load, 5000);
  const run = async (name: string, action: string, fields: Record<string, unknown>) => {
    setBusy(name); setProblem('');
    try {setStatus(await adm<SetupStatus>(action, fields));} catch (reason) {setProblem(String(reason));} finally {setBusy('');}
  };
  if (!status) return <section className="panel"><p role="status">{error || 'Checking this Mac…'}</p></section>;
  const shown = projects.filter(row => !project || row.id === project.id);
  const items = status.items.filter(item => !item.project || shown.some(row => row.id === item.project));
  const test = project ?? projects[0];
  return <>
    <section className="panel" aria-label="Autopilot setup">
      <div className="section-heading"><ModuleTitle topic="Autopilot setup" icon="Shield"/><Mark state={status.ready ? 'ok' : 'todo'}/></div>
      {(problem || error) && <p className="error" role="alert">{problem || error}</p>}
      <p role="status">{status.ready ? 'READY. Every item is set, and a rehearsal did every action without a question from macOS.'
        : status.left ? `${status.left} ${status.left === 1 ? 'item needs' : 'items need'} you.` : 'Nothing is left to set. Now run the rehearsal.'}</p>
      {status.rehearsal && <p>Last rehearsal: {status.rehearsal.passed ? 'passed.' : status.rehearsal.state === 'done' ? 'did not pass.' : sentence(status.rehearsal.state) + '.'}</p>}
      {status.rehearsal && status.rehearsal.problems.length > 0 && <ul>{status.rehearsal.problems.map(text => <li key={text}>{text}</li>)}</ul>}
      {test && <div className="actions"><button className="primary" disabled={!!busy} onClick={async () => {
        if (await confirmAction(`Run the rehearsal with ${test.name}? Stay at the Mac and allow what macOS asks. Repeat it until nothing is asked.`)) await run('rehearsal', 'autopilot_rehearse', {project: test.id, confirmed: true});
      }}>Run the rehearsal</button></div>}
    </section>
    {[...new Set(items.map(item => item.group))].map(group => <section className="panel" key={group} aria-label={group}>
      <h3>{group}</h3>
      {items.filter(item => item.group === group).map(item => <div className="setting-row" key={(item.project ?? '') + item.id}>
        <div><b>{item.title}</b><small>{item.detail}</small></div>
        <div className="actions"><Mark state={item.status}/>{item.button === 'Use this account' && <button disabled={!!busy} onClick={async () => {
          if (await confirmAction(`${item.detail} Use the new account for this project from now on?`)) await run(item.id, 'autopilot_login_accept', {project: item.project, service: item.id});
        }}>{item.button}</button>}{item.button && !item.project && item.status !== 'ok' && <button disabled={!!busy} aria-label={`${item.button}: ${item.title}`}
          onClick={() => void run(item.id, 'autopilot_setup_act', {item: item.id})}>{busy === item.id ? 'Working…' : item.button}</button>}</div></div>)}
      {shown.filter(row => items.some(item => item.group === group && item.project === row.id)).map(row => <ProjectAnswers key={row.id} project={row} saved={status.projects[row.id] ?? {}}
        save={fields => run('save', 'autopilot_setup_save', {project: row.id, ...fields})}/>)}
    </section>)}
    <FreeSpace/>
  </>;
}
