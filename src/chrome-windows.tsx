import {useCallback, useEffect, useState} from 'react';
import {actionFeedback, confirmAction} from './action-feedback';
import {adm, type Project} from './adm';
import {ModuleTitle} from './module-guide';

type Chrome = {id: string; name: string; sites: string[]; connected: boolean};
type Windows = {installed: boolean; profiles: Chrome[]; projects: {id: string; name: string; profile: string | null}[]};
type Site = {allowed: boolean; account: string | null};
const known: Record<string, string> = {'github.com': 'GitHub', 'supabase.com': 'Supabase', 'chatgpt.com': 'ChatGPT', 'claude.ai': 'Claude'};

function Card({profile, windows, project, changed}: {profile: Chrome; windows: Windows; project?: Project; changed: (next?: Windows) => void}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [adding, setAdding] = useState<string>();
  const [connecting, setConnecting] = useState(false);
  const [state, setState] = useState<Record<string, Site>>();
  const act = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true); setError('');
    try {await work(); if (done) actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const sites = profile.sites.join();
  useEffect(() => {
    let live = true;
    setState(undefined);
    if (profile.connected && sites) adm<{sites: Record<string, Site>}>('chrome_state', {profile: profile.id}).then(value => {if (live) setState(value.sites);}).catch(() => {});
    return () => {live = false;};
  }, [profile.id, profile.connected, sites]);
  const allow = async (site: string, on: boolean) => {
    if (on && !await confirmAction(`Let Claude and ChatGPT use ${known[site] ?? site} in your Chrome profile ${profile.name}? They can open and read its pages with your sign-in there. `
      + 'Before they change something, ADM asks you with the exact steps, unless Trusted Agent Mode is on.')) return;
    await act(async () => {
      changed(await adm<Windows>('chrome_allow', {profile: profile.id, sites: on ? [...profile.sites, site] : profile.sites.filter(item => item !== site), confirmed: true}));
      setAdding(undefined);
    }, on ? 'Allowed.' : 'No longer allowed.');
  };
  const used = windows.projects.filter(row => row.profile === profile.id).map(row => row.name);
  const account = (site: string) => {
    const found = state?.[site];
    if (!found || !profile.sites.includes(site)) return null;
    if (!found.allowed) return <button disabled={busy} onClick={() => void act(() => adm('chrome_setup', {profile: profile.id, step: 'link', site}), 'Press Allow in Chrome.')}>Allow in Chrome</button>;
    return found.account === null ? null : <small>{found.account || 'Not signed in'}</small>;
  };
  return <article className="chrome-card" aria-label={profile.name}>
    <header><span className="avatar" aria-hidden="true">{profile.name.slice(0, 1).toUpperCase()}</span><div><h3>{profile.name}</h3>
      <small>{used.length ? `Used by ${used.join(', ')}` : 'No project uses it'}</small></div>
      <span className={'status ' + (profile.connected ? 'success' : '')}><i/>{profile.connected ? 'Connected' : 'Not connected'}</span></header>
    {error && <p className="error" role="alert">{error}</p>}
    <fieldset disabled={busy}><legend>Websites AI may use</legend>
      {[...Object.keys(known), ...profile.sites.filter(site => !known[site])].map(site => <div className="chrome-site" key={site}>
        <label><input type="checkbox" checked={profile.sites.includes(site)} onChange={event => void allow(site, event.target.checked)}/>{known[site] ?? site}</label>{account(site)}</div>)}
      {adding === undefined ? <button onClick={() => setAdding('')}>Add website</button>
        : <form className="chrome-add" onSubmit={event => {event.preventDefault(); void allow(adding.trim(), true);}}>
          <input autoFocus aria-label="Website to add" placeholder="vercel.com" value={adding} spellCheck={false} autoCapitalize="off" onChange={event => setAdding(event.target.value)}/>
          <button className="primary" disabled={!adding.trim()}>Add</button><button type="button" onClick={() => setAdding(undefined)}>Cancel</button></form>}</fieldset>
    <div className="actions"><button className={profile.connected ? 'primary' : ''} disabled={busy} onClick={() => void act(() => adm('chrome_open', {profile: profile.id, address: ''}), 'Opened in Chrome.')}>Open Chrome</button>
      {!profile.connected && <button className="primary" aria-expanded={connecting} disabled={busy} onClick={() => setConnecting(!connecting)}>Connect</button>}
      {project && !used.includes(project.name) && <button disabled={busy} onClick={() => void act(async () => changed(await adm<Windows>('chrome_choose', {project: project.id, profile: profile.id})), 'Saved.')}>Use for {project.name}</button>}</div>
    {connecting && !profile.connected && <ol className="chrome-steps">
      <li>Press Open Chrome. In that window open <code>chrome://extensions</code> and turn on Developer mode, at the top right.</li>
      <li><button disabled={busy} onClick={() => void act(() => adm('chrome_setup', {profile: profile.id, step: 'folder'}), 'Shown in Finder.')}>Show the extension</button> Drag the folder <b>chrome-extension</b> from Finder onto that page.</li>
      <li><button className="primary" disabled={busy} onClick={() => void act(async () => {await adm('chrome_setup', {profile: profile.id, step: 'link'}); changed();}, 'Connected.')}>Finish</button></li></ol>}
  </article>;
}

/** The owner's own Chrome: a card for each profile, with the websites AIs may use there. */
export function ChromeWindows({project}: {project?: Project}) {
  const [windows, setWindows] = useState<Windows>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [added, setAdded] = useState(false);
  const load = useCallback(async () => {
    try {setWindows(await adm<Windows>('chrome_windows'));} catch (reason) {setError(String(reason));}
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => {if (!document.hidden) void load();}, 5000);  // A profile added in Chrome, or connected there.
    return () => clearInterval(timer);
  }, [load]);
  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true); setError('');
    try {await work(); actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  return <section className="panel" aria-label="Your Chrome">
    <div className="section-heading"><div><ModuleTitle topic="Your Chrome" icon="Browser"/><small>Real windows, with your own sign-ins</small></div>
      <button disabled={busy || !windows?.installed} onClick={() => void act(async () => {await adm('chrome_add'); setAdded(true);}, 'Opened in Chrome.')}>New Chrome profile</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {added && <p role="status">Name the new profile in its Chrome window: click the round profile picture at the top right, then the pencil. Its card appears here.</p>}
    {!windows && !error && <p role="status">Loading Chrome profiles…</p>}
    {windows && !windows.installed && <p>Google Chrome is not installed on this Mac.</p>}
    {windows?.installed && !windows.profiles.length && <p>No Chrome profile yet. Open Chrome once, or add a profile here.</p>}
    {windows?.installed && <div className="chrome-cards">{windows.profiles.map(profile =>
      <Card key={profile.id} profile={profile} windows={windows} project={project} changed={next => {if (next) setWindows(next); else void load();}}/>)}</div>}
    {windows?.installed && !!windows.projects.length && <details><summary>Chrome profile of each project</summary>
      {windows.projects.filter(row => !project || row.id === project.id).map(row => <div className="chrome-project" key={row.id}>
        <label>{row.name}<select aria-label={`Chrome profile for ${row.name}`} value={row.profile ?? ''} disabled={busy}
          onChange={event => {const profile = event.target.value || null; void act(async () => setWindows(await adm<Windows>('chrome_choose', {project: row.id, profile})), 'Saved.');}}>
          <option value="">No profile chosen</option>{windows.profiles.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label></div>)}</details>}
  </section>;
}
