import {useCallback, useEffect, useRef, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {ShellTab, type Session} from './project-shell';

type Command = {id: string; project: string; name: string; command: string; cwd: string; state: string; started: number; exit_code?: number | null;
  full?: boolean; keep?: boolean; unprotected?: boolean; detail?: string; output_size: number};
type Status = {enabled: boolean; revision: number; folders: Record<string, string[]>; host_access: boolean; tunnel: boolean; touch_id: boolean; free_places: string[];
  unprotected_tools: string[]; projects: {id: string; name: string; folders: string[]; added: string[]}[]; jobs: Command[]};
const live = (row: Command) => row.state === 'running' || row.state === 'waiting';
const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);

export function FullTerminal({project}: {project: Project}) {
  const [status, setStatus] = useState<Status>();
  const [tabs, setTabs] = useState<Session[]>([]);
  const [tab, setTab] = useState('');
  const [open, setOpen] = useState('');
  const [folders, setFolders] = useState<string>();
  const [command, setCommand] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const ask = useCallback(<T,>(operation: string, fields: Record<string, unknown> = {}) =>
    adm<T>('full_terminal_tab', {project: project.id, operation, ...fields}), [project.id]);
  const load = useCallback(async () => {
    const value = await adm<Status>('full_terminal_status');
    setStatus(value);
    setTabs(value.enabled ? await ask<Session[]>('list') : []);
  }, [ask]);
  useEffect(() => {
    let alive = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {await load();} catch (reason) {if (alive) setError(String(reason));}
      if (alive) timer = setTimeout(poll, 2000);
    };
    void poll();
    return () => {alive = false; clearTimeout(timer);};
  }, [load]);
  const act = async (work: () => Promise<unknown>, done?: string) => {
    setBusy(true); setError('');
    try {await work(); await load(); if (done) actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  if (!status) return <section className="panel" aria-label="Full terminal"><p role="status">{error || 'Loading the full terminal…'}</p></section>;
  const mine = status.projects.find(row => row.id === project.id);
  const added = mine?.added.join('\n') ?? '';
  const save = (enabled: boolean, text: string) => adm('full_terminal_set', {enabled, revision: status.revision, confirmed: true,
    folders: {...status.folders, [project.id]: lines(text)}});
  const toggle = async () => {
    if (!await confirmAction(status.enabled ? 'Turn off the full terminal? Its tabs and running commands stop now.'
      : 'Let Claude run any command in any folder of this Mac, for every project, without asking you each time? You can turn it off here at any moment.'
        + (status.tunnel ? ' This also turns off the tunnel to ChatGPT, and it stays off until you turn it on again.' : ''))) return;
    if (!status.enabled && status.tunnel) {
      setBusy(true); setError('');
      try {await adm('full_terminal_tunnel', {on: false, confirmed: true});} catch (reason) {setError(String(reason)); setBusy(false); return;}
    }
    await act(() => save(!status.enabled, folders ?? added), status.enabled ? 'The full terminal is off.' : 'The full terminal is on for Claude.');
  };
  const current = tabs.find(row => row.id === tab);
  const commands = status.jobs.filter(row => row.project === project.id);
  return <>
    <section className="panel" aria-label="Full terminal">
      <div className="section-heading"><ModuleTitle topic="Full terminal" icon="Terminal"/></div>
      {error && <p className="error" role="alert">{error}</p>}
      {!status.host_access && <p className="muted">Turn on Owner host access in Settings, MCP access, first.</p>}
      <div className="setting-row"><div><b>Claude can run any command</b>
        <small>{status.enabled ? 'On for every project. ChatGPT is always refused.' : 'Off. Only you can turn this on, here.'}</small></div>
        <button className={status.enabled ? 'danger' : 'primary'} disabled={busy || !status.host_access && !status.enabled} onClick={() => void toggle()}>{status.enabled ? 'Turn off' : 'Turn on'}</button></div>
      <div className="setting-row"><div><b>Tunnel to ChatGPT</b>
        <small>{status.tunnel ? status.enabled ? 'Running. The full terminal is blocked until you turn this off.' : 'Running.' : 'Off. ChatGPT cannot reach this Mac.'}</small></div>
        <button disabled={busy} onClick={async () => {
          const on = !status.tunnel;
          if (await confirmAction(on ? 'Turn the tunnel to ChatGPT on? The full terminal turns off, and its running commands stop.' : 'Turn the tunnel to ChatGPT off? It stays off after a restart, until you turn it on here.'))
            await act(() => adm('full_terminal_tunnel', {on, confirmed: true}), on ? 'The tunnel is on.' : 'The tunnel is off.');
        }}>{status.tunnel ? 'Turn tunnel off' : 'Turn tunnel on'}</button></div>
      <label className="ai-field">Folders of {project.name}<textarea rows={2} disabled={busy} value={folders ?? added} placeholder="/Users/me/Projects/app"
        onChange={event => setFolders(event.target.value)}/>
        <small>One per line. Files can be deleted without asking only here{mine && mine.folders.length > mine.added.length
          ? `, and in its agent terminal folders: ${mine.folders.filter(path => !mine.added.includes(path)).join(', ')}` : ''}.</small></label>
      {folders !== undefined && folders !== added && <div className="actions"><button className="primary" disabled={busy}
        onClick={() => void act(async () => {await save(status.enabled, folders); setFolders(undefined);}, 'Folders saved.')}>Save folders</button>
        <button disabled={busy} onClick={() => setFolders(undefined)}>Discard</button></div>}
      <details><summary>What is protected, and what is not</summary>
        <ul>
          <li>Outside these folders, macOS refuses to delete, move or replace files. Claude has to ask you, and you see the path, the size and what is lost.</li>
          <li>Unsaved Git work is copied into ADM before each command. Ignored files are not copied.</li>
          <li>Passwords, keys, browser data and ADM’s own records cannot be opened. Tools can still read their own sign-in files, such as npm and Supabase.</li>
          <li>These places can be cleaned without asking, because tools do it all the time: {status.free_places.join(', ')}.</li>
          <li>These tools cannot run under the protection: {status.unprotected_tools.join(', ')}. ADM records every use, but cannot stop what they delete.</li>
          <li>Editing or emptying a file in place is not blocked.</li>
          <li>sudo {status.touch_id ? 'asks for your Touch ID every time.' : 'is refused, because Touch ID for sudo is not set up.'}</li>
        </ul></details>
    </section>
    {status.enabled && <section className="panel" aria-label="Full terminal tabs">
      <div className="section-heading"><h2>Tabs</h2><button disabled={busy} onClick={() => void act(async () => setTab((await ask<Session>('open', {name: `Tab ${tabs.length + 1}`})).id))}>New tab</button></div>
      {!tabs.length && <p className="muted">No tabs. A tab keeps its folder and log when ADM or the Mac restarts.</p>}
      {!!tabs.length && <div className="actions shell-tabs" role="tablist" aria-label="Full terminal tabs">{tabs.map(row =>
        <button key={row.id} role="tab" aria-selected={row.id === tab} onClick={() => setTab(row.id)}><span className={'status ' + row.status}><i/>{row.status === 'running' ? 'Active' : sentence(row.status)}</span> {row.name}</button>)}</div>}
      {current && <ShellTab key={current.id} session={current} ask={ask}/>}
    </section>}
    {(status.enabled || !!commands.length) && <section className="panel" aria-label="Full terminal commands">
      <div className="section-heading"><h2>Commands</h2></div>
      {status.enabled && <form className="actions shell-settings" onSubmit={event => {event.preventDefault(); const text = command.trim();
        if (text) void act(async () => {const row = await adm<Command>('full_terminal_run', {project: project.id, command: text}); setCommand(''); setOpen(row.id);});}}>
        <input aria-label="Command" placeholder="Run a command" value={command} onChange={event => setCommand(event.target.value)}/><button disabled={busy || !command.trim()}>Run</button></form>}
      {!commands.length && <p className="muted">Nothing has run yet. Claude’s commands appear here while they run.</p>}
      <ul className="attention">{commands.map(row => <li key={row.id}><div><strong>{row.name || row.command}</strong>
        <small>{sentence(row.state)}{row.exit_code !== undefined && row.exit_code !== null ? `, exit ${row.exit_code}` : ''} · {stamp(row.started)}{row.unprotected ? ' · without delete protection' : ''}</small>
        {row.name && <span><code>{row.command}</code></span>}{row.detail && <span>{row.detail}</span>}
        <div className="actions"><button onClick={() => setOpen(open === row.id ? '' : row.id)}>{open === row.id ? 'Hide log' : 'Show log'}</button>
          {live(row) ? <button className="danger" disabled={busy} onClick={() => void act(() => adm('full_terminal_job', {job: row.id, operation: 'stop'}))}>Stop</button>
            : status.enabled && <button disabled={busy} onClick={() => void act(async () => setOpen((await adm<Command>('full_terminal_job', {job: row.id, operation: 'again'})).id))}>Start again</button>}
          {row.full && <label className="toggle"><input type="checkbox" checked={row.keep === true} disabled={busy}
            onChange={event => {const keep = event.target.checked; void act(() => adm('full_terminal_job', {job: row.id, operation: 'keep', keep}));}}/>Start again after a restart</label>}</div>
        {open === row.id && <Log job={row.id}/>}</div></li>)}</ul>
    </section>}
  </>;
}

function Log({job}: {job: string}) {
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const box = useRef<HTMLPreElement>(null);
  useEffect(() => {
    let alive = true, offset = 0, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const page = await adm<{output: string; next_offset: number; output_size: number; state: string}>('full_terminal_job', {job, operation: 'read', offset});
        if (!alive) return;
        offset = page.next_offset;
        if (page.output) setText(old => (old + page.output).slice(-2_000_000));  // The whole log stays on disk.
        if (offset < page.output_size || page.state === 'running' || page.state === 'waiting') timer = setTimeout(poll, offset < page.output_size ? 0 : 500);
      } catch (reason) {if (alive) setError(String(reason));}
    };
    void poll();
    return () => {alive = false; clearTimeout(timer);};
  }, [job]);
  useEffect(() => {if (box.current) box.current.scrollTop = box.current.scrollHeight;}, [text]);
  return error ? <p className="error" role="alert">{error}</p> : <pre className="terminal" ref={box} tabIndex={0} aria-label="Command log">{text || 'No output yet.'}</pre>;
}
