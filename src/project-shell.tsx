import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useCallback, useEffect, useRef, useState} from 'react';
import {Terminal as Xterm} from '@xterm/xterm';
import {FitAddon} from '@xterm/addon-fit';
import {SearchAddon} from '@xterm/addon-search';
import '@xterm/xterm/css/xterm.css';
import {adm, sentence, type Project} from './adm';
import {type Access} from './development-access';

export type Session = {id: string; name: string; status: string; cwd: string; protected: boolean; full?: boolean;
  exit_code: number | null; command_exit: number | null};
type Output = Session & {cursor: number; output: string; history: string[]; truncated: boolean};

export function ProjectShell({project}: {project: Project}) {
  const [access, setAccess] = useState<Access>();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [selected, setSelected] = useState('');
  const [name, setName] = useState('Project shell');
  const [cwd, setCwd] = useState('');
  const [seconds, setSeconds] = useState(7200);
  const [buffer, setBuffer] = useState(384);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const ask = useCallback(<T,>(operation: string, fields: Record<string, unknown> = {}) =>
    adm<T>('interactive_shell', {project: project.id, operation, ...fields}), [project.id]);
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const permission = await adm<Access>('project_access', {project: project.id});
        if (!live) return;
        setAccess(permission);
        if (permission.profile === 'full_development' && permission.interactive_platform) {
          const items = await ask<Session[]>('list');
          if (live) {setSessions(items); setSelected(id => items.some(item => item.id === id) ? id : items.find(item => item.status === 'running')?.id ?? '');}
        }
      } catch (reason) {if (live) setError(String(reason));}
      finally {if (live) timer = setTimeout(poll, 2200);}
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [ask, project.id]);
  const launch = async (protectedMode: boolean) => {
    setBusy(true); setError('');
    try {
      const item = await ask<Session>('open', {name, cwd: cwd || undefined, seconds, output_kib: buffer, protected: protectedMode, inject: protectedMode});
      setSessions(old => [item, ...old]); setSelected(item.id);
    } catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  };
  const current = sessions.find(item => item.id === selected);
  return <section className="panel">
    <div className="section-heading"><ModuleTitle topic="Interactive terminal" icon="Terminal"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {access?.profile !== 'full_development' ? <p className="muted">Enable Full Development Access in this project's Access tab.</p>
      : !access.interactive_platform ? <p className="muted">Interactive sessions require ADM's macOS sandbox runtime.</p>
      : <>
        <div className="actions shell-settings">
          <label>Session name<input value={name} maxLength={60} onChange={e => setName(e.target.value)}/></label>
          <label>Starting directory<input placeholder={project.directory} value={cwd} onChange={e => setCwd(e.target.value)}/></label>
          <label>Lifetime in seconds<input type="number" min={60} max={21600} value={seconds} onChange={e => setSeconds(Number(e.target.value))}/></label>
          <label>Scrollback KiB<input type="number" min={32} max={512} value={buffer} onChange={e => setBuffer(Number(e.target.value))}/></label>
        </div>
        <div className="actions shell-settings">
          <button className="primary" disabled={busy} onClick={() => void launch(false)}>New shell</button>
          <button disabled={busy} onClick={async () => {
            if (await confirmAction('Start a local shell with the development credentials allowed in Key Manager and read-only checkout access?'))
              void launch(true);
          }}>New protected shell</button>
        </div>
        <div className="actions shell-tabs" role="tablist" aria-label="Terminal sessions">
          {sessions.map(item => <button key={item.id} role="tab" aria-selected={item.id === selected} onClick={() => setSelected(item.id)}>
            <span className={'status ' + item.status}><i/>{item.status === 'running' ? 'Active' : sentence(item.status)}</span> {item.name}{item.protected ? ' · local' : ''}
          </button>)}
        </div>
        {current && <ShellTab key={current.id} session={current} ask={ask}/>}
      </>}
  </section>;
}
export function ShellTab({session, ask}: {session: Session; ask: <T>(operation: string, fields?: Record<string, unknown>) => Promise<T>}) {
  const host = useRef<HTMLDivElement>(null);
  const searchAddon = useRef<SearchAddon | null>(null);
  const [search, setSearch] = useState('');
  const [command, setCommand] = useState('');
  const [folder, setFolder] = useState(session.cwd);
  const [label, setLabel] = useState(session.name);
  const [protectedName, setProtectedName] = useState('');
  const [receipt, setReceipt] = useState<Session>(session);
  const [history, setHistory] = useState<string[]>([]);
  const [error, setError] = useState('');
  const control = useCallback(async (operation: string, fields: Record<string, unknown> = {}) => {
    try {await ask(operation, {id: session.id, ...fields});} catch (reason) {setError(String(reason));}
  }, [ask, session.id]);
  useEffect(() => {
    if (!host.current || session.status === 'interrupted' && !session.full) return;
    const term = new Xterm({cursorBlink: true, scrollback: 4500, convertEol: false, fontSize: 13,
      theme: {background: '#121824', foreground: '#e6ecf7'}, disableStdin: session.status !== 'running'});
    const fit = new FitAddon(), find = new SearchAddon();
    term.loadAddon(fit); term.loadAddon(find); searchAddon.current = find;
    term.open(host.current); fit.fit(); term.focus();
    let live = true, timer: ReturnType<typeof setTimeout>, resizeTimer: ReturnType<typeof setTimeout>, cursor = 0;
    let pendingInput = Promise.resolve();
    const input = term.onData(text => {
      pendingInput = pendingInput.then(async () => {
        for (const part of text.match(/[\s\S]{1,2000}/gu) ?? []) await control('input', {text: part});
      });
    });
    const observer = new ResizeObserver(() => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        if (!live) return;
        const before = [term.rows, term.cols]; fit.fit();
        if (session.status === 'running' && (before[0] !== term.rows || before[1] !== term.cols))
          void control('resize', {rows: term.rows, columns: term.cols});
      }, 90);
    });
    observer.observe(host.current);
    if (session.status === 'running') void control('resize', {rows: term.rows, columns: term.cols});
    const poll = async () => {
      try {
        const page = await ask<Output>('read', {id: session.id, after: cursor});
        if (!live) return;
        if (page.truncated) term.writeln('[Earlier output expired]');
        if (page.output) term.write(page.output);
        cursor = page.cursor; setReceipt(page); setHistory(page.history);
        term.options.disableStdin = page.status !== 'running';
        if (page.status === 'running') timer = setTimeout(poll, 300);
      } catch (reason) {if (live) setError(String(reason));}
    };
    void poll();
    return () => {live = false; clearTimeout(timer); clearTimeout(resizeTimer); observer.disconnect(); input.dispose(); term.dispose(); searchAddon.current = null;};
  }, [ask, control, session.id, session.status, session.full]);
  return <div>
    <div className="actions shell-settings">
      <input aria-label="Search terminal output" placeholder="Search output" value={search} onChange={e => setSearch(e.target.value)}
        onKeyDown={e => {if (e.key === 'Enter' && search) searchAddon.current?.findNext(search);}}/>
      <button disabled={!search} onClick={() => searchAddon.current?.findNext(search)}>Find next</button>
      <small>{receipt.status}{receipt.command_exit !== null ? ' · Last command exit ' + receipt.command_exit : ''}
        {receipt.exit_code !== null ? ' · Shell exit ' + receipt.exit_code : ''}</small>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="shell-surface" ref={host} aria-label="Project terminal"/>
    {receipt.status === 'running' && <>
      <form className="actions shell-settings" onSubmit={e => {
        e.preventDefault(); if (command) {void control('command', {text: command}); setCommand('');}
      }}><input aria-label="Shell command" placeholder="Run a command" value={command} onChange={e => setCommand(e.target.value)}/>
        <button disabled={!command}>Run</button>
        <button type="button" onClick={() => void control('interrupt')}>Interrupt</button>
        <button className="danger" type="button" onClick={() => void control('close')}>Close shell</button>
      </form>
      <div className="actions shell-settings">
        <input aria-label="Working directory" value={folder} onChange={e => setFolder(e.target.value)}/>
        <button disabled={!folder} onClick={() => void control('cwd', {cwd: folder})}>Change directory</button>
        <input aria-label="Session name" value={label} onChange={e => setLabel(e.target.value)}/>
        <button disabled={!label} onClick={() => void control('rename', {name: label})}>Rename</button>
      </div>
      {session.protected && <div className="actions shell-settings">
        <input aria-label="Assigned credential name" placeholder="Credential variable for a masked prompt" value={protectedName} onChange={e => setProtectedName(e.target.value)}/>
        <button disabled={!protectedName} onClick={() => void control('protected_input', {name: protectedName})}>Send protected input</button>
      </div>}
    </>}
    {history.length > 0 && <details><summary>Command history</summary><ul>
      {[...history].reverse().map((value, i) => <li key={i}><button onClick={() => setCommand(value)}>{value}</button></li>)}
    </ul></details>}
  </div>;
}
