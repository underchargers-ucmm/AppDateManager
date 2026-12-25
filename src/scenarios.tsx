import {useCallback, useEffect, useState} from 'react';
import {confirmAction} from './action-feedback';
import {adm, stamp} from './adm';

type Element = {name?: string; text?: string; id?: string; tag?: string};
type Step = {do: string; url?: string; text?: string; kind?: string; key?: string; name?: string; orientation?: string; element?: Element};
type Run = {id: string; scenario: string; name: string; target: string; state: string; done: number; steps: number; by: string; started: number; seconds: number | null; problem: string | null};
type Status = {recording: {name: string; target: string; by: string; steps: Step[]} | null; run: Run | null;
  scenarios: {id: string; name: string; target: string; steps: number; last?: string | null}[]; history: Run[]};
type Evidence = Run & {screen?: string; address?: string; pictures: string[]; logs?: string[]; messages?: {level: string; text: string}[];
  requests?: {method: string; url: string; status: number | string | null}[]};
const states: Record<string, string> = {passed: 'Passed', failed: 'Failed', stopped: 'Stopped', interrupted: 'Interrupted', running: 'Running', waiting: 'Waiting for you'};
const checks: Record<string, string> = {shows: 'Shows', hides: 'Does not show', address: 'Address contains'};
const verbs: Record<string, string> = {open: 'Open', launch: 'Open the app', click: 'Click', click_element: 'Click', fill: 'Fill in', type: 'Type', key: 'Press', scroll: 'Scroll',
  drag: 'Swipe', back: 'Go back', forward: 'Go forward', reload: 'Reload', button: 'Press', rotate: 'Rotate to', owner: 'You finish a private step'};

function describe(step: Step) {
  if (step.do === 'check') return `Check: ${checks[step.kind ?? 'shows'].toLowerCase()} “${step.text}”`;
  const what = step.element ? step.element.name || step.element.text || step.element.id || step.element.tag : step.url ?? step.key ?? step.name ?? step.orientation ?? '';
  return `${verbs[step.do] ?? step.do}${what ? ' ' + what : ''}${step.text ? ` “${step.text}”` : ''}`;
}

export function Scenarios({project, target, ready}: {project: string; target: string; ready: boolean}) {
  const [status, setStatus] = useState<Status>();
  const [name, setName] = useState('');
  const [kind, setKind] = useState('shows');
  const [text, setText] = useState('');
  const [evidence, setEvidence] = useState<Evidence>();
  const [picture, setPicture] = useState<{name: string; png: string}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const browser = target === 'browser';
  const call = useCallback(<T,>(operation: string, fields: Record<string, unknown> = {}) => adm<T>('qa_scenarios', {project, operation, fields}), [project]);
  const run = async (operation: string, fields: Record<string, unknown> = {}) => {
    setBusy(true); setError('');
    try {setStatus(await call<Status>(operation, fields)); return true;} catch (reason) {setError(String(reason)); return false;} finally {setBusy(false);}
  };
  const active = Boolean(status?.recording || status?.run);
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      if (!document.hidden) try {const next = await call<Status>('status'); if (live) setStatus(next);} catch (reason) {if (live) setError(String(reason));}
      if (live) timer = setTimeout(poll, active ? 1500 : 6000);
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [call, active]);
  useEffect(() => {if (active) setOpen(true);}, [active]);
  const look = async (id: string, picked?: string) => {
    setError('');
    try {
      const found = evidence?.id === id ? evidence : await call<Evidence>('evidence', {run: id});
      setEvidence(found);
      const wanted = picked ?? found.pictures[found.pictures.length - 1];
      setPicture(wanted ? {name: wanted, png: (await call<{png: string}>('picture', {run: id, name: wanted})).png} : undefined);
    } catch (reason) {setError(String(reason));}
  };
  const mine = (row: {target: string}) => browser ? row.target === 'browser' : row.target !== 'browser';
  const recording = status?.recording, current = status?.run;
  const elsewhere = recording && recording.target !== target || current && current.target !== target;

  return <details className="shell-settings" open={open} onToggle={event => {if (event.target === event.currentTarget) setOpen(event.currentTarget.open);}}><summary>QA scenarios{status ? ` (${status.scenarios.filter(mine).length})` : ''}</summary>
    {error && <p className="error" role="alert">{error}</p>}
    {elsewhere && <p role="status">A scenario is being {recording ? 'recorded' : 'run'} on another screen of this project.</p>}
    {!active && <form className="actions" onSubmit={event => {event.preventDefault(); void run('record', {name, target}).then(started => {if (started) setName('');});}}>
      <input aria-label="Scenario name" placeholder="Sign up a new customer" maxLength={80} value={name} onChange={event => setName(event.target.value)}/>
      <button disabled={busy || !ready || !name.trim()}>Record a scenario</button>
      <small>{ready ? 'ADM remembers what you click and type. It never records sign-in pages or passwords.' : browser ? 'Open the browser first.' : 'Show the screen first.'}</small></form>}
    {recording && !elsewhere && <div role="group" aria-label="Recording">
      <p role="status"><strong>Recording “{recording.name}”.</strong> {recording.by === 'agent' ? 'An agent is recording.' : 'Use the screen above. Add a check wherever the result matters.'}</p>
      <ol>{recording.steps.map((step, index) => <li key={index}>{describe(step)}</li>)}</ol>
      <form className="actions" onSubmit={event => {event.preventDefault(); void run('check', {kind, text}).then(added => {if (added) setText('');});}}>
        <select aria-label="Kind of check" value={kind} onChange={event => setKind(event.target.value)}>
          <option value="shows">Shows</option><option value="hides">Does not show</option>{browser && <option value="address">Address contains</option>}</select>
        <input aria-label="Text to check" placeholder="Booking confirmed" value={text} onChange={event => setText(event.target.value)}/>
        <button disabled={busy || !text.trim()}>Add check</button></form>
      <div className="actions"><button className="primary" disabled={busy || !recording.steps.length} onClick={() => void run('finish')}>Save scenario</button>
        <button disabled={busy || !recording.steps.length} onClick={() => void run('undo')}>Remove last step</button>
        <button disabled={busy} onClick={() => void run('discard')}>Discard</button></div></div>}
    {current && !elsewhere && <div className="actions" role="status"><span><strong>{states[current.state]}: {current.name}</strong>, step {Math.min(current.done + 1, current.steps)} of {current.steps}.
      {current.state === 'waiting' && ' Finish the sign-in or decide about the waiting change above.'}</span><button onClick={() => void run('stop')}>Stop</button></div>}
    {status && !!status.scenarios.filter(mine).length && <ul className="plain-list">{status.scenarios.filter(mine).map(row => <li className="setting-row" key={row.id}>
      <div><b>{row.name}</b><small>{row.steps} steps · {row.last ? 'Last run: ' + states[row.last].toLowerCase() : 'Not run yet'}</small></div>
      <div className="actions"><button disabled={busy || active || !browser && !ready} aria-label={'Run ' + row.name}
        onClick={() => void run('play', {scenario: row.id, device: browser ? '' : target})}>Run</button>
        <button disabled={busy || active} aria-label={'Delete ' + row.name} onClick={async () => {
          if (await confirmAction(`Delete “${row.name}”? Its past runs stay until newer runs replace them.`)) void run('delete', {scenario: row.id});}}>Delete</button></div></li>)}</ul>}
    {status && !!status.history.filter(mine).length && <div className="table-scroll"><table><caption>Past runs</caption>
      <thead><tr><th>Result</th><th>Scenario</th><th>Started</th><th>Time</th><th>By</th><th>Evidence</th></tr></thead>
      <tbody>{status.history.filter(mine).map(row => <tr key={row.id}><td>{states[row.state]}{row.problem && <small>{row.problem}</small>}</td><td>{row.name}</td><td>{stamp(row.started)}</td>
        <td>{row.seconds === null ? '' : row.seconds + ' s'}</td><td>{row.by === 'agent' ? 'Agent' : 'You'}</td>
        <td><button aria-label={`Evidence of ${row.name}, ${stamp(row.started)}`} aria-expanded={evidence?.id === row.id}
          onClick={() => evidence?.id === row.id ? (setEvidence(undefined), setPicture(undefined)) : void look(row.id)}>{evidence?.id === row.id ? 'Hide' : 'Show'}</button></td></tr>)}</tbody></table></div>}
    {evidence && <div role="group" aria-label={'Evidence of ' + evidence.name}>
      <p><strong>{states[evidence.state]}</strong> after {evidence.done} of {evidence.steps} steps. {evidence.problem} {evidence.address && <code>{evidence.address}</code>}</p>
      {evidence.pictures.length > 1 && <div className="actions" role="group" aria-label="Pictures">{evidence.pictures.map(file => <button key={file} aria-pressed={picture?.name === file}
        onClick={() => void look(evidence.id, file)}>{file === 'failure.png' ? 'At the failure' : 'Step ' + Number(file.slice(5, 8))}</button>)}</div>}
      {picture ? <img className="evidence" alt={'Screen at ' + picture.name.replace('.png', '')} src={'data:image/png;base64,' + picture.png}/> : <p className="muted">No picture. ADM takes none of private pages.</p>}
      {evidence.screen && <details><summary>Text on the screen</summary><pre>{evidence.screen}</pre></details>}
      {!!evidence.messages?.length && <details><summary>Console</summary><pre>{evidence.messages.map(row => `${row.level}: ${row.text}`).join('\n')}</pre></details>}
      {!!evidence.requests?.length && <details><summary>Network</summary><pre>{evidence.requests.map(row => `${row.status ?? '…'} ${row.method} ${row.url}`).join('\n')}</pre></details>}
      {!!evidence.logs?.length && <details><summary>App logs</summary><pre>{evidence.logs.join('\n')}</pre></details>}</div>}
  </details>;
}
