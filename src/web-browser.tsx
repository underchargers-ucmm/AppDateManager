import {useCallback, useEffect, useRef, useState} from 'react';
import {confirmAction} from './action-feedback';
import {adm, type Project} from './adm';
import type {Profile} from './browser-profiles';
import {LiveView} from './live-view';
import {ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';
import {Scenarios} from './scenarios';

type Tab = {id: string; url: string; title: string; active: boolean};
type Changes = 'ask' | 'every_page' | 'allow';
type Held = {id: string; method: string; url: string; body: string};
type Download = {name: string; from: string; state: 'running' | 'done' | 'stopped'; size?: number};
type Status = {file_wanted?: {multiple: boolean} | null; downloads?: Download[]; held: Held[]; state: 'closed' | 'open' | 'owner_window'; tabs: Tab[]; dialog: string | null; control: {sites: string[]; until: number; changes?: Changes}; size?: [number, number]; view?: string};
type Element = {ref: number; tag: string; role?: string; type?: string; name: string};
type Panel = {messages?: {level: string; text: string}[]; requests?: {method: string; url: string; type: string; status: number | string | null; ms?: number}[]; elements?: Element[]};
const bytes = (count: number) => count < 1e6 ? `${Math.max(1, Math.round(count / 1e3))} KB` : `${(count / 1e6).toFixed(1)} MB`;
const name = (tab?: Tab) => tab && tab.url !== 'about:blank' && tab.title || 'New tab';
const panels = {console: 'Console', network: 'Network', inspect: 'Elements'} as const;

/** One profile's browser. project is set when a project uses this profile now, for its scenarios. */
export function WebBrowser({profile, project}: {profile: Profile; project?: Project}) {
  const [status, setStatus] = useState<Status>();
  const [address, setAddress] = useState('');
  const [editing, setEditing] = useState(false);
  const [sites, setSites] = useState('');
  const [changes, setChanges] = useState<Changes>('ask');
  const [panel, setPanel] = useState<keyof typeof panels | ''>('');
  const [details, setDetails] = useState<Panel>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const frame = useRef<HTMLDivElement>(null);
  const active = status?.tabs.find(tab => tab.active);
  const url = active?.url === 'about:blank' ? '' : active?.url ?? '';

  const call = useCallback(async (operation: string, fields: Record<string, unknown> = {}) => {
    try {
      const next = await adm<Status>('web_browser', {profile: profile.id, operation, fields});
      if (next.state) setStatus(next);
      setError('');
      return next;
    } catch (reason) {setError(String(reason)); throw reason;}
  }, [profile.id]);
  const run = async (operation: string, fields: Record<string, unknown> = {}) => {
    setBusy(true);
    try {await call(operation, fields);} catch {/* call shows it. */} finally {setBusy(false);}
  };
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      if (!document.hidden) {
        try {const next = await adm<Status>('web_browser', {profile: profile.id, operation: 'status', fields: {}}); if (live) setStatus(next);}
        catch (reason) {if (live) setError(String(reason));}
      }
      if (live) timer = setTimeout(poll, 1500);
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [profile.id]);
  useEffect(() => {if (!editing) setAddress(url);}, [url, editing]);
  const open = status?.state === 'open';
  useEffect(() => {
    if (!open || !frame.current) return;
    let timer: ReturnType<typeof setTimeout>;
    const observer = new ResizeObserver(entries => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const width = Math.max(320, Math.min(2560, Math.round(entries[0].contentRect.width)));
        void call('resize', {width, height: Math.max(420, Math.min(1600, Math.round(innerHeight - 330)))}).catch(() => undefined);
      }, 250);
    });
    observer.observe(frame.current);
    return () => {clearTimeout(timer); observer.disconnect();};
  }, [open, call]);
  const show = async (chosen: keyof typeof panels | '') => {
    setPanel(chosen); setDetails(undefined);
    if (chosen) setDetails(await call(chosen).then(value => value as unknown as Panel).catch(() => undefined));
  };
  const agents = async (list: string[]) => {
    if (list.length && !await confirmAction(`Let agents use this browser on ${list.join(', ')} for four hours? They act with whatever this profile is signed in to. They cannot use sign-in or CAPTCHA pages. ${changes === 'allow' ? 'They can save, send and delete there without asking you.' : 'ADM holds what could change something until you allow it, live connections included.'} Pages with an open live connection reload.`)) return;
    setBusy(true); setError('');
    try {await adm('web_browser_agents', {profile: profile.id, sites: list, changes}); await call('status'); setSites('');}
    catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const given = status?.control.sites ?? [];
  const suggestion = /^https?:/.test(url) ? new URL(url).origin : '';

  return <section className="panel" aria-label="Browser">
    <div className="section-heading"><div><ModuleTitle topic="Browser" icon="Browser"/><small>{profile.name}</small></div>
      {status && status.state !== 'owner_window' && <div className="actions">
        <button disabled={busy} title="To sign in, add extensions, or use Chrome's own developer tools" onClick={() => void run('sign_in')}>Sign in or open in Chrome</button>
        {open && <button disabled={busy} onClick={() => void run('close')}>Close browser</button>}</div>}
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {!status && !error && <p role="status">Checking the browser…</p>}
    {status?.state === 'owner_window' && <div className="banner notice" role="status">
      <span>Use the Chrome window that opened to sign in, add extensions or open developer tools. ADM and agents are disconnected from it. Everything stays in the profile {profile.name}.</span>
      <button className="primary" disabled={busy} onClick={() => void run('sign_in_done')}>{busy ? 'Closing Chrome…' : 'Done in Chrome'}</button></div>}
    {status && status.state !== 'owner_window' && <>
      {open && <div className="browser-tabs" role="group" aria-label="Browser tabs">
        {status.tabs.map(tab => <span key={tab.id} className={tab.active ? 'browser-tab selected' : 'browser-tab'}>
          <button className="quiet" aria-pressed={tab.active} title={name(tab)} onClick={() => void run('select_tab', {tab: tab.id})}>{name(tab)}</button>
          <button className="quiet" aria-label={'Close ' + name(tab)} onClick={() => void run('close_tab', {tab: tab.id})}><NavIcon label="Close" size={13}/></button>
        </span>)}
        <button className="quiet" aria-label="New tab" onClick={() => void run('new_tab', {url: 'about:blank'})}><NavIcon label="Plus" size={15}/></button>
      </div>}
      <form className="browser-bar" onSubmit={event => {event.preventDefault(); setEditing(false); void run(open ? 'navigate' : 'open', {url: address || 'about:blank'});}}>
        {open && <>
          <button type="button" aria-label="Back" onClick={() => void run('back')}><NavIcon label="Arrow" size={16}/></button>
          <button type="button" aria-label="Forward" onClick={() => void run('forward')}><NavIcon label="Arrow" size={16}/></button>
          <button type="button" aria-label="Reload" onClick={() => void run('reload')}><NavIcon label="Refresh" size={16}/></button></>}
        <input aria-label="Address" placeholder="supabase.com or localhost:5173" value={address} spellCheck={false} autoCapitalize="off" autoComplete="off"
          onFocus={event => {setEditing(true); event.target.select();}} onBlur={() => setEditing(false)} onChange={event => setAddress(event.target.value)}/>
        <button className="primary" disabled={busy}>{open ? 'Go' : busy ? 'Opening…' : 'Open browser'}</button>
      </form>
    </>}
    {open && status.dialog && <div className="banner" role="alert"><span>This page asks: {status.dialog}</span>
      <button onClick={() => void run('dialog', {accept: true})}>OK</button><button onClick={() => void run('dialog', {accept: false})}>Cancel</button></div>}
    {open && status.file_wanted && <div className="banner" role="alert"><span>This page wants {status.file_wanted.multiple ? 'files' : 'a file'} from you.</span>
      <button className="primary" disabled={busy} onClick={async () => {setBusy(true); try {await adm('web_browser_choose', {profile: profile.id, multiple: status.file_wanted?.multiple}); await call('status');}
        catch (reason) {setError(String(reason));} finally {setBusy(false);}}}>{busy ? 'Waiting for your choice…' : 'Choose…'}</button>
      <button disabled={busy} onClick={() => void run('upload', {paths: []})}>Cancel</button></div>}
    {open && status.held.length > 0 && <div className="banner" role="alert" aria-label="Changes waiting for you"><div>
      <strong>{status.held.length === 1 ? 'A change is waiting for you' : `${status.held.length} changes are waiting for you`}</strong>
      <small>Nothing is sent until you allow it. ADM blocks it after three minutes.</small>
      {status.held.map(row => <div className="setting-row" key={row.id}><div className="held-change"><code>{row.method === 'LIVE' ? 'Live connection to' : row.method} {row.url}</code>{row.body && <small>{row.body}</small>}</div>
        <div className="actions"><button onClick={() => void run('decide', {request: row.id, allow: true})}>{row.method === 'LIVE' ? 'Allow until you take control back' : 'Allow once'}</button>
          <button onClick={() => void run('decide', {request: row.id, allow: false})}>Block</button></div></div>)}
    </div></div>}
    {open && status.view && <div ref={frame}>
      <LiveView src={status.view} label={'Page: ' + name(active)} size={status.size ?? [1280, 800]} send={call}/></div>}
    {open && <>
      <div className="actions shell-settings" role="group" aria-label="Page tools">
        {Object.entries(panels).map(([key, title]) => <button key={key} aria-expanded={panel === key}
          onClick={() => void show(panel === key ? '' : key as keyof typeof panels)}>{title}</button>)}
        {panel && <button onClick={() => void show(panel)}>Refresh {panels[panel].toLowerCase()}</button>}
      </div>
      {panel && <div className="table-scroll"><table><caption>{panels[panel]}</caption>
        {details?.messages && <tbody>{details.messages.map((row, index) => <tr key={index}><td>{row.level}</td><td><code>{row.text}</code></td></tr>)}</tbody>}
        {details?.requests && <><thead><tr><th>Status</th><th>Method</th><th>Address</th><th>Type</th><th>Time</th></tr></thead>
          <tbody>{details.requests.map((row, index) => <tr key={index}><td>{row.status ?? 'Waiting'}</td><td>{row.method}</td><td><code>{row.url}</code></td><td>{row.type}</td><td>{row.ms === undefined ? '' : row.ms + ' ms'}</td></tr>)}</tbody></>}
        {details?.elements && <><thead><tr><th>Element</th><th>Name</th></tr></thead>
          <tbody>{details.elements.map(row => <tr key={row.ref}><td>{row.role ?? row.tag}{row.type ? ' · ' + row.type : ''}</td><td>{row.name || 'No name'}</td></tr>)}</tbody></>}
      </table>{details && !(details.messages ?? details.requests ?? details.elements)?.length && <p className="muted">Nothing recorded on this page yet.</p>}</div>}
    </>}
    {open && !!status.downloads?.length && <div className="shell-settings"><h3>Downloads</h3>
      <ul className="attention">{status.downloads.map((row, index) => <li key={index}><div><strong>{row.name}</strong><small>{row.state === 'done' ? bytes(row.size ?? 0) : row.state === 'running' ? 'Downloading…' : 'Stopped'} · {row.from}</small></div></li>)}</ul>
      <div className="actions"><button onClick={() => void adm('browser_profile_downloads', {profile: profile.id}).catch(reason => setError(String(reason)))}>Show in Finder</button><small>{profile.downloads}</small></div></div>}
    {project && status && status.state !== 'owner_window' && <Scenarios project={project.id} target="browser" ready={open}/>}
    {status && status.state !== 'owner_window' && profile.who !== 'owner' && <div className="shell-settings">
      <h3>Agent access</h3>
      {given.length ? <div className="actions"><button className="primary" disabled={busy} onClick={() => void agents([])}>Take control back</button>
        <small>{status.control.changes === 'allow' ? 'Agents can use and change' : status.control.changes === 'every_page' ? 'Changes and page loads wait for you. Agents can use' : 'Changes wait for you. Agents can use'} {given.join(', ')} until {new Date(status.control.until * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})}.</small></div>
        : <form className="actions" onSubmit={event => {event.preventDefault(); void agents((sites || suggestion).split(/[\s,]+/).filter(Boolean));}}>
          <input aria-label="Sites agents may use" placeholder={suggestion || 'http://localhost:5173'} value={sites} onChange={event => setSites(event.target.value)}/>
          <button disabled={busy || !(sites || suggestion).trim()}>Let agents browse</button>
          <label>Wait for you <select value={changes} onChange={event => setChanges(event.target.value as Changes)}>
            <option value="ask">When something can change</option>
            <option value="every_page">Also before every page</option>
            <option value="allow">Never: agents change things without asking</option></select></label>
          <small>Only you can use this browser.</small></form>}
    </div>}
  </section>;
}
