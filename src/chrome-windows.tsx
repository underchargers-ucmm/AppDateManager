import {useCallback, useEffect, useState} from 'react';
import {actionFeedback} from './action-feedback';
import {adm, type Project} from './adm';
import {ModuleTitle} from './module-guide';

type Windows = {installed: boolean; profiles: {id: string; name: string}[]; projects: {id: string; name: string; profile: string | null}[]};

/** The owner's own Chrome: open a window in any profile, and choose the profile of each project. */
export function ChromeWindows({project}: {project?: Project}) {
  const [windows, setWindows] = useState<Windows>();
  const [picked, setPicked] = useState('');
  const [address, setAddress] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [added, setAdded] = useState(false);
  const load = useCallback(async () => {
    try {setWindows(await adm<Windows>('chrome_windows'));} catch (reason) {setError(String(reason));}
  }, []);
  useEffect(() => {
    void load();
    const back = () => void load();  // A profile added or renamed in Chrome shows when the owner comes back.
    window.addEventListener('focus', back);
    return () => window.removeEventListener('focus', back);
  }, [load]);
  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true); setError('');
    try {await work(); actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const profiles = windows?.profiles ?? [];
  const rows = windows?.projects.filter(row => !project || row.id === project.id) ?? [];
  const current = profiles.find(item => item.id === picked) ?? profiles.find(item => project && item.id === rows[0]?.profile) ?? profiles[0];
  const open = (profile: string, page = '') => act(() => adm('chrome_open', {profile, address: page}), 'Opened in Chrome.');
  return <section className="panel" aria-label="Your Chrome">
    <div className="section-heading"><div><ModuleTitle topic="Your Chrome" icon="Browser"/><small>Real windows, with your own sign-ins and extensions</small></div>
      <button disabled={busy || !windows?.installed} onClick={() => void act(async () => {await adm('chrome_add'); setAdded(true);}, 'Opened in Chrome.')}>New Chrome profile</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {added && <p role="status">Name the new profile in its Chrome window: click the round profile picture at the top right, then the pencil. It is in the list here when you come back.</p>}
    {!windows && !error && <p role="status">Loading Chrome profiles…</p>}
    {windows && !windows.installed && <p>Google Chrome is not installed on this Mac.</p>}
    {windows?.installed && !profiles.length && <p>No Chrome profile yet. Open Chrome once, or add a profile here.</p>}
    {windows?.installed && current && <>
      <form className="chrome-open" onSubmit={event => {event.preventDefault(); void open(current.id, address);}}>
        <select aria-label="Chrome profile" value={current.id} onChange={event => setPicked(event.target.value)}>
          {profiles.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <input aria-label="Page to open in Chrome" placeholder="github.com (optional)" value={address} spellCheck={false} autoCapitalize="off" autoComplete="off" onChange={event => setAddress(event.target.value)}/>
        <button className="primary" disabled={busy}>Open in Chrome</button></form>
      {!!rows.length && <h3>{project ? 'For this project' : 'Projects'}</h3>}
      {rows.map(row => <div className="chrome-project" key={row.id}>
        <label>{row.name}<select aria-label={`Chrome profile for ${row.name}`} value={row.profile ?? ''} disabled={busy}
          onChange={event => {const profile = event.target.value || null; void act(async () => {setWindows(await adm<Windows>('chrome_choose', {project: row.id, profile})); setPicked('');}, 'Saved.');}}>
          <option value="">No profile chosen</option>{profiles.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <button disabled={busy || !row.profile} aria-label={`Open Chrome for ${row.name}`} onClick={() => row.profile && void open(row.profile)}>Open</button></div>)}
    </>}
  </section>;
}
