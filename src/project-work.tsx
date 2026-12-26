import {useCallback, useEffect, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

type User = {id: string; kind: string; title: string; project_name: string; now: string; at: number | null; stopped: boolean; chat: string; uses: string[]; commands: string[]};
type Status = {in_use: User[]};
type Item = {id: string; group: string; title: string; status: 'ok' | 'todo' | 'unknown' | 'extra'; detail: string; button: string | null; project?: string};
type Answers = {backend?: string; accounts?: string; sites?: string[]};
type Space = {items: {why: string; path: string; bytes: number}[]; bytes: number; digest: string; freed?: number; problems?: string[]};
type SetupStatus = {items: Item[]; projects: Record<string, Answers>};
const color: Record<string, string> = {paused: 'uncertain', done: 'success', running: 'running', failed: 'failed', stopped: 'cancelled', ok: 'success', todo: 'failed', unknown: 'uncertain', extra: 'cancelled'};
const label: Record<string, string> = {done: 'Finished', ok: 'Ready', todo: 'Needs you', unknown: 'Cannot be checked', extra: 'Optional'};
const stopTask = 'Stop this task? Its commands end and it writes its report.';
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

/** Chats and commands that work now. Shows nothing while nobody works. */
export function InUse() {
  const [rows, setRows] = useState<User[]>([]);
  const reload = useCallback(async () => setRows((await adm<Status>('autopilot_status')).in_use), []);
  const failed = usePolling(reload, 4000);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const act = async (row: User, action: string, done: string) => {
    setBusy(row.id); setError('');
    try {await adm(action, {id: row.id, confirmed: true}); await reload(); actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy('');}
  };
  if (!rows.length && !failed) return null;
  return <section className="panel" aria-label="In use now" data-adm-private>
    <h2>In use now</h2>
    {(error || failed) && <p className="error" role="alert">{error || failed}</p>}
    {rows.map(row => <div className="setting-row" key={row.id}>
      <div><b>{row.title}</b><small>{[row.chat, row.kind !== 'task' && row.project_name, row.at && `last step ${stamp(row.at)}`].filter(Boolean).join(' · ')}</small>
        {row.uses.map(text => <small key={text}>{text}</small>)}
        {row.commands.map((text, index) => <small key={index}>Runs: {text}</small>)}
        {!row.uses.length && !row.commands.length && <small>{row.stopped ? 'Stopped by you. ADM refuses its calls.' : 'Uses nothing that others must wait for.'}</small>}</div>
      <div className="actions">{row.stopped ? <button disabled={!!busy} onClick={() => void act(row, 'autopilot_chat_allow', 'This chat can work again.')}>Allow again</button>
        : <button className="danger" aria-label={'Stop ' + row.title} disabled={!!busy} onClick={async () => {
          if (await confirmAction(row.kind === 'task' ? stopTask
            : `Stop ${row.title}? Its commands end, and what it uses is free again.${row.kind === 'chat' ? ' Its calls are refused until you allow it again.' : ''}`))
            await act(row, 'autopilot_chat_stop', 'Stopped.');
        }}>Stop</button>}</div></div>)}
  </section>;
}

type Always = {projects: {id: string; name: string; on: boolean; since: number | null}[]; host_access: boolean};

/** Every project, or the switch of one. */
export function AlwaysAllow({project}: {project?: Project}) {
  const [status, setStatus] = useState<Always>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const load = useCallback(async () => setStatus(await adm<Always>('always_status')), []);
  const error = usePolling(load, 5000);
  const change = async (projects: string[] | null, on: boolean, name: string) => {
    if (!await confirmAction(on ? `Always allow normal development on ${name}? Every Claude chat can then run commands, sync, commit, build, test and use devices and the browser there without asking, with no end date. `
      + 'ADM still asks for pushing to main, deploying, live database changes, store releases, sudo, spending and deleting outside the project. ChatGPT and other programs do not get this.'
      : `Turn Always allow off for ${name}? Commands that run under it stop, and Claude asks again.`)) return;
    setBusy(true); setProblem('');
    try {setStatus(await adm<Always>('always_set', {projects, on, confirmed: true})); actionFeedback(on ? 'Always allow is on.' : 'Always allow is off.');}
    catch (reason) {setProblem(String(reason));} finally {setBusy(false);}
  };
  if (!status) return <section className="panel"><p role="status">{error || 'Loading…'}</p></section>;
  return <section className="panel" aria-label="Always allow">
    <div className="section-heading"><h3>Always allow</h3>
      {!project && status.projects.some(row => !row.on) && <button className="primary" disabled={busy || !status.host_access} onClick={() => void change(null, true, 'all projects')}>Turn on for all projects</button>}</div>
    <p className="muted">Normal development without questions, from every Claude chat. It has no time limit, and stays on after restarts and updates. Only you turn it off, here.</p>
    {(problem || error) && <p className="error" role="alert">{problem || error}</p>}
    {!status.host_access && <p className="error" role="alert">ADM's access to this Mac is off, so this cannot work yet. First turn on "ADM may work on this Mac" in Settings, This Mac.</p>}
    {status.projects.filter(row => !project || row.id === project.id).map(row => <div className="setting-row" key={row.id}>
      <div><b>{row.name}</b><small>{row.on ? `On since ${stamp(row.since ?? 0)}` : 'Off: Claude asks'}</small></div>
      <button role="switch" aria-checked={row.on} aria-label={'Always allow for ' + row.name} disabled={busy || !row.on && !status.host_access} onClick={() => void change([row.id], !row.on, row.name)}>{row.on ? 'Turn off' : 'Turn on'}</button></div>)}
  </section>;
}

function ProjectAnswers({project, saved, save}: {project: Project; saved: Answers; save: (fields: Record<string, unknown>) => Promise<void>}) {
  const [text, setText] = useState<string>();
  const [sites, setSites] = useState<string>();
  return <>
    <label className="ai-field">Backend of {project.name}<select aria-label={'Backend of ' + project.name} value={saved.backend ?? ''} onChange={event => void save({backend: event.target.value})}>
      <option value="">Not chosen: AI only reads</option><option value="test">Test backend: AI may create test data</option><option value="live">Live: AI only reads</option></select></label>
    <label className="ai-field">Test accounts of {project.name}<textarea rows={2} value={text ?? saved.accounts ?? ''} placeholder="Which accounts, on which device, and how login codes arrive. No passwords."
      onChange={event => setText(event.target.value)}/></label>
    {text !== undefined && text !== (saved.accounts ?? '') && <div className="actions"><button className="primary" onClick={() => void save({accounts: text}).then(() => setText(undefined))}>Save accounts</button></div>}
    <label className="ai-field">Websites for AI on {project.name}<textarea rows={2} value={sites ?? saved.sites?.join('\n') ?? ''} placeholder="gotrif.com" onChange={event => setSites(event.target.value)}/>
      <small>One per line. With a test backend AI may change things there. On sites that manage live things, such as Supabase and GitHub, AI only reads.</small></label>
    {sites !== undefined && sites !== (saved.sites?.join('\n') ?? '') && <div className="actions"><button className="primary"
      onClick={() => void save({sites: sites.split('\n').map(line => line.trim()).filter(Boolean)}).then(() => setSites(undefined))}>Save websites</button></div>}
  </>;
}

const amount = (bytes: number) => bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;

export function FreeSpace() {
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

function useSetup() {
  const [status, setStatus] = useState<SetupStatus>();
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');
  const load = useCallback(async () => setStatus(await adm<SetupStatus>('autopilot_setup')), []);
  const error = usePolling(load, 5000);
  const run = async (name: string, action: string, fields: Record<string, unknown>) => {
    setBusy(name); setProblem('');
    try {setStatus(await adm<SetupStatus>(action, fields));} catch (reason) {setProblem(String(reason));} finally {setBusy('');}
  };
  return {status, busy, error: problem || error, run};
}

/** What ADM needs from this Mac. The tunnel is a choice in Settings, not a problem. */
export function MacSetup() {
  const {status, busy, error, run} = useSetup();
  if (!status) return <section className="panel"><p role="status">{error || 'Checking this Mac…'}</p></section>;
  const items = status.items.filter(item => !item.project && item.id !== 'tunnel');
  const left = items.filter(item => item.status === 'todo').length;
  return <section className="panel" aria-label="This Mac">
    <div className="section-heading"><ModuleTitle topic="This Mac" icon="Monitor"/><Mark state={left ? 'todo' : 'ok'}/></div>
    {error && <p className="error" role="alert">{error}</p>}
    <p role="status">{left ? `${left} ${left === 1 ? 'item needs' : 'items need'} you.` : 'Everything ADM needs is set.'}</p>
    {[...new Set(items.map(item => item.group))].map(group => <div key={group}><h3>{group}</h3>
      {items.filter(item => item.group === group).map(item => <div className="setting-row" key={item.id}>
        <div><b>{item.title}</b><small>{item.detail}</small></div>
        <div className="actions"><Mark state={item.status}/>{item.button && item.status !== 'ok' && <button disabled={!!busy} aria-label={`${item.button}: ${item.title}`}
          onClick={() => void run(item.id, 'autopilot_setup_act', {item: item.id})}>{busy === item.id ? 'Working…' : item.button}</button>}</div></div>)}</div>)}
  </section>;
}

/** What AI may use for one project: its backend, logins, websites and test accounts. */
export function ProjectSetup({project}: {project: Project}) {
  const {status, busy, error, run} = useSetup();
  if (!status) return <section className="panel"><p role="status">{error || 'Checking the project…'}</p></section>;
  return <section className="panel" aria-label="AI work setup">
    <ModuleTitle topic="AI work setup" icon="Shield"/>
    {error && <p className="error" role="alert">{error}</p>}
    {status.items.filter(item => item.project === project.id).map(item => <div className="setting-row" key={item.id}>
      <div><b>{item.title}</b><small>{item.detail}</small></div>
      <div className="actions"><Mark state={item.status}/>{item.button === 'Use this account' && <button disabled={!!busy} onClick={async () => {
        if (await confirmAction(`${item.detail} Use the new account for this project from now on?`)) await run(item.id, 'autopilot_login_accept', {project: project.id, service: item.id});
      }}>{item.button}</button>}</div></div>)}
    <ProjectAnswers project={project} saved={status.projects[project.id] ?? {}} save={fields => run('save', 'autopilot_setup_save', {project: project.id, ...fields})}/>
  </section>;
}
