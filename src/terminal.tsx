import {useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent} from 'react';
import {Terminal as Xterm} from '@xterm/xterm';
import {FitAddon} from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import {adm, type Project} from './adm';
import {confirmAction} from './action-feedback';
import type {Command, Status} from './full-terminal';

type Shell = {id: string; project: string; name: string; status: string; cwd: string; host: boolean; owner?: boolean; by: string; shell?: string};
type Page = {output: string; cursor: number; live: boolean; truncated?: boolean};
type Source = {read: (cursor: number) => Promise<Page>; write?: (text: string) => Promise<unknown>; resize?: (rows: number, columns: number) => Promise<unknown>};

const who: Record<string, string> = {claude: 'Claude: ', chatgpt: 'ChatGPT: ', ai: 'AI: '};
const running = (row: Command) => row.state === 'running' || row.state === 'waiting';
const ask = <T,>(tab: Partial<Shell>, operation: string, fields: Record<string, unknown> = {}) =>
  adm<T>('terminal_tab', {operation, project: tab.project || undefined, host: tab.host, id: tab.id, ...fields});
const title = (tab: Shell) => tab.owner ? `${/^(\/|[A-Z]:\\)Users[\\/][^\\/]+$/.test(tab.cwd) ? '~' : tab.cwd.split(/[\\/]/).pop() || '/'} — ${tab.shell ?? 'zsh'}` : (who[tab.by] ?? '') + tab.name;
const quoted = (argv: string[]) => argv.map(word => /^[\w@%+=:,./-]+$/.test(word) ? word : `'${word.replaceAll("'", "'\\''")}'`).join(' ');

export function Terminal({projects}: {projects: Project[]}) {
  const [tabs, setTabs] = useState<Shell[]>();
  const [jobs, setJobs] = useState<Command[]>([]);
  const [ended, setEnded] = useState<string[]>([]);  // Commands that were opened here. They stay after they end, until the tab is closed.
  const [selected, setSelected] = useState('');
  const [menu, setMenu] = useState<{x: number; y: number}>();
  const [error, setError] = useState('');
  const started = useRef(false);
  const load = useCallback(async () => {
    const [rows, status] = await Promise.all([ask<Shell[]>({}, 'list'), adm<Status>('full_terminal_status')]);
    setTabs(rows); setJobs(status.jobs);
    return rows;
  }, []);
  const act = useCallback(async (work: () => Promise<unknown>) => {
    setError('');
    try {await work(); await load();} catch (reason) {setError(String(reason));}
  }, [load]);
  const add = useCallback(() => act(async () => setSelected((await ask<Shell>({}, 'open')).id)), [act]);
  useEffect(() => {
    let alive = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const rows = await load();
        if (alive && !started.current) {started.current = true; if (!rows.some(row => row.owner)) await add();}
      } catch (reason) {if (alive) setError(String(reason));}
      if (alive) timer = setTimeout(poll, 2000);
    };
    void poll();
    return () => {alive = false; clearTimeout(timer);};
  }, [load, add]);
  const commands = jobs.filter(row => running(row) || ended.includes(row.id));
  const ids = [...(tabs ?? []).map(tab => tab.id), ...commands.map(row => row.id)];
  const active = ids.includes(selected) ? selected : ids[0] ?? '';
  const tab = tabs?.find(row => row.id === active);
  const job = commands.find(row => row.id === active);
  const close = async (id: string) => {
    const shell = tabs?.find(row => row.id === id), command = commands.find(row => row.id === id);
    if (command && !running(command)) {setEnded(old => old.filter(item => item !== id)); return;}
    if (command ? !await confirmAction(`Stop “${command.name || command.command}”?`)
      : !shell?.owner && !await confirmAction(`Close “${shell ? title(shell) : ''}”? What runs in it stops.`)) return;
    await act(() => command ? adm('full_terminal_job', {job: id, operation: 'stop'}) : ask(shell!, 'close'));
  };
  const show = (id: string) => {setEnded(old => old.includes(id) ? old : [...old, id]); setSelected(id);};
  const keys = (event: KeyboardEvent) => {
    if (!event.metaKey || event.ctrlKey || event.altKey) return;
    const index = Number(event.key);
    if (event.key === 't') void add();
    else if (event.key === 'w' && active) void close(active);
    else if (index >= 1 && index <= 9) {if (ids[index - 1]) setSelected(ids[index - 1]);}
    else return;
    event.preventDefault(); event.stopPropagation();
  };
  const open = (event: MouseEvent) => {
    event.preventDefault();
    const box = event.currentTarget.closest('.mac-terminal')!.getBoundingClientRect();
    setMenu({x: Math.max(0, Math.min(event.clientX - box.left, box.width - 330)), y: event.clientY - box.top});
  };
  const saved = projects.flatMap(project => Object.entries(project.terminal_recipes ?? {}).map(([name, recipe]) => ({key: project.id + name, label: `${project.name}: ${name}`, text: quoted(recipe.argv)})));
  const recent = jobs.filter(row => !running(row)).slice(0, 8);
  return <>
    {error && <p className="error" role="alert">{error}</p>}
    <section className="mac-terminal" aria-label="Terminal" onKeyDownCapture={keys} data-adm-private>
      <div className="mac-tabs">
        <div role="tablist" aria-label="Open terminals">{ids.map(id => {
          const shell = tabs?.find(row => row.id === id), command = commands.find(row => row.id === id);
          const label = shell ? title(shell) : (who[command!.app ?? ''] ?? '') + (command!.name || command!.command);
          return <div key={id} className={id === active ? 'mac-tab active' : 'mac-tab'}>
            <button className="mac-close" aria-label={`Close ${label}`} onClick={() => void close(id)}>×</button>
            <button role="tab" aria-selected={id === active} title={label} onClick={() => setSelected(id)}>{label}</button></div>;
        })}</div>
        <button aria-label="New tab" title="New tab (⌘T)" onClick={() => void add()}>+</button>
        <button aria-label="Saved and recent commands" title="Saved and recent commands" onClick={open}>⋯</button>
      </div>
      {job && <div className="mac-note"><span>{running(job) ? 'Running' : job.state === 'exited' ? `Ended, exit ${job.exit_code ?? 'unknown'}` : 'Stopped'} in {job.cwd}</span>
        {!running(job) && <button onClick={() => void act(async () => show((await adm<Command>('full_terminal_job', {job: job.id, operation: 'again'})).id))}>Run again</button>}
        <label className="toggle"><input type="checkbox" checked={job.keep === true}
          onChange={event => {const keep = event.target.checked; void act(() => adm('full_terminal_job', {job: job.id, operation: 'keep', keep}));}}/>Start again after a restart</label></div>}
      <div className="mac-screen" onContextMenu={open}>
        {tab ? <ShellView key={tab.id} tab={tab} fail={setError}/> : job ? <JobView key={job.id} job={job.id} fail={setError}/>
          : <p>{tabs ? 'No open tab. Press + to open one.' : 'Opening the terminal…'}</p>}
      </div>
      {menu && <><div className="mac-shade" onClick={() => setMenu(undefined)} onContextMenu={event => {event.preventDefault(); setMenu(undefined);}}/>
        <div className="mac-menu" role="menu" aria-label="Saved and recent commands" style={{left: menu.x, top: menu.y}}
          onKeyDown={event => {if (event.key === 'Escape') setMenu(undefined);}}>
          <b>Saved commands</b>
          {saved.map((row, index) => <button key={row.key} role="menuitem" autoFocus={!index} disabled={!tab} onClick={() => {setMenu(undefined); if (tab) void act(() => ask(tab, 'input', {text: row.text}));}}>
            {row.label}<small>{row.text}</small></button>)}
          {!saved.length && <small>None yet. Add them in a project’s settings, Pipeline.</small>}
          {!!recent.length && <b>Recent commands</b>}
          {recent.map(row => <button key={row.id} role="menuitem" onClick={() => {setMenu(undefined); show(row.id);}}>{(who[row.app ?? ''] ?? '') + (row.name || row.command)}</button>)}
        </div></>}
    </section>
  </>;
}

function ShellView({tab, fail}: {tab: Shell; fail: (text: string) => void}) {
  const {id, project, host} = tab;
  const source = useCallback((): Source => {
    const mine = {id, project, host};
    return {
      read: async cursor => {
        const page = await ask<Page & {status: string}>(mine, 'read', {after: cursor, wait: true});
        return {...page, live: page.status === 'running'};
      },
      write: text => ask(mine, 'input', {text}), resize: (rows, columns) => ask(mine, 'resize', {rows, columns}),
    };
  }, [id, project, host]);
  return <Screen source={source} fail={fail}/>;
}

function JobView({job, fail}: {job: string; fail: (text: string) => void}) {
  const source = useCallback((): Source => ({read: async offset => {
    const page = await adm<{output: string; next_offset: number; output_size: number; state: string}>('full_terminal_job', {job, operation: 'read', offset});
    if (page.next_offset >= page.output_size) await new Promise(done => setTimeout(done, 400));
    return {output: page.output, cursor: page.next_offset, live: page.next_offset < page.output_size || page.state === 'running' || page.state === 'waiting'};
  }}), [job]);
  return <Screen source={source} fail={fail}/>;
}

function Screen({source, fail}: {source: () => Source; fail: (text: string) => void}) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!box.current) return;
    const {read, write, resize} = source();
    const term = new Xterm({cursorBlink: !!write, scrollback: 10000, convertEol: !write, disableStdin: !write, fontSize: 12, fontFamily: 'Menlo, monospace',
      theme: {background: '#ffffff', foreground: '#1d1d1f', cursor: '#7f7f7f', selectionBackground: '#b4d5fe', black: '#000000', red: '#b21818', green: '#187018',
        yellow: '#8a6100', blue: '#1a4fb4', magenta: '#a0269c', cyan: '#0f7078', white: '#6b6b6b', brightBlack: '#666666', brightRed: '#c91b00', brightGreen: '#118011',
        brightYellow: '#7a5a00', brightBlue: '#0a49d6', brightMagenta: '#b0159c', brightCyan: '#007080', brightWhite: '#3c3c3c'}});
    const fit = new FitAddon();
    term.loadAddon(fit); term.open(box.current); fit.fit(); term.focus();
    let alive = true, cursor = 0, waiting = '', sending = false, timer: ReturnType<typeof setTimeout>;
    const report = (reason: unknown) => {if (alive) fail(String(reason));};
    const flush = async () => {  // What is typed while a send is on its way goes along with the next one.
      if (sending || !write) return;
      sending = true;
      try {
        while (waiting) {
          const part = [...waiting.slice(0, 2001)].slice(0, 1000).join('');
          waiting = waiting.slice(part.length);
          await write(part);
        }
      } catch (reason) {waiting = ''; report(reason);} finally {sending = false;}
    };
    const typed = term.onData(text => {waiting += text; void flush();});
    const size = () => {if (resize) resize(term.rows, term.cols).catch(report);};
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const before = `${term.rows}x${term.cols}`;
        fit.fit();
        if (before !== `${term.rows}x${term.cols}`) size();
      }, 90);
    });
    observer.observe(box.current);
    void (async () => {
      let sized = false;
      while (alive) {
        try {
          const page = await read(cursor);
          if (!alive) return;
          if (page.truncated) term.writeln('[Earlier output is no longer kept]');
          if (page.output) term.write(page.output);
          cursor = page.cursor;
          if (!sized) {sized = true; size();}  // Reading opens a tab again that ended with ADM, so its size can only be set now.
          if (!page.live) {term.options.disableStdin = true; return;}
        } catch (reason) {report(reason); await new Promise(done => setTimeout(done, 3000));}
      }
    })();
    return () => {alive = false; clearTimeout(timer); observer.disconnect(); typed.dispose(); term.dispose();};
  }, [source, fail]);
  return <div className="mac-xterm" ref={box}/>;
}
