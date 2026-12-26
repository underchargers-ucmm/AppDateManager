import {useCallback, useEffect, useState} from 'react';
import {adm} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

export type Command = {id: string; project: string; name: string; command: string; cwd: string; state: string; exit_code?: number | null; app?: string; keep?: boolean};
export type Status = {enabled: boolean; open: boolean; revision: number; folders: Record<string, string[]>; host_access: boolean; tunnel: boolean; touch_id: boolean;
  free_places: string[]; unprotected_tools: string[]; projects: {id: string; name: string; folders: string[]; added: string[]}[]; jobs: Command[]};
const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);

/** Who may use the terminal. The terminal itself is on its own page. */
export function TerminalAccess() {
  const [status, setStatus] = useState<Status>();
  const [project, setProject] = useState('');
  const [folders, setFolders] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(async () => setStatus(await adm<Status>('full_terminal_status')), []);
  useEffect(() => {load().catch(reason => setError(String(reason)));}, [load]);
  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true); setError('');
    try {await work(); await load(); actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  if (!status) return <section className="panel" aria-label="Terminal access"><p role="status">{error || 'Loading terminal access…'}</p></section>;
  const mine = status.projects.find(row => row.id === project) ?? status.projects[0];
  const added = mine?.added.join('\n') ?? '';
  const old = status.enabled && !status.open;  // Turned on before ChatGPT could use it.
  const save = (enabled: boolean, text = added) => adm('full_terminal_set', {enabled, revision: status.revision, confirmed: true,
    folders: mine ? {...status.folders, [mine.id]: lines(text)} : status.folders});
  const toggle = async (on: boolean) => {
    if (await confirmAction(on ? 'Let Claude and ChatGPT run any command in any folder of this Mac, and read .env and key files, without asking you each time? What they read goes to that AI. The Keychain and the passwords in Chrome stay closed.'
      : 'Turn the terminal off for Claude and ChatGPT? Their tabs and running commands stop now. Your own tabs stay open.'))
      await act(() => save(on), on ? 'Claude and ChatGPT can use the terminal.' : 'The terminal is off for Claude and ChatGPT.');
  };
  return <section className="panel" aria-label="Terminal access">
    <div className="section-heading"><ModuleTitle topic="Terminal access" icon="Terminal"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {!status.host_access && <p className="muted">Turn on Owner host access below first.</p>}
    <div className="setting-row"><div><b>Claude and ChatGPT can use the terminal</b>
      <small>{old ? 'On for Claude only, without key files. Press Allow both to let ChatGPT in and open key files.' : status.enabled ? 'On for every project.' : 'Off. Only you can turn this on, here.'}</small></div>
      <div className="actions">{old && <button className="primary" disabled={busy} onClick={() => void toggle(true)}>Allow both</button>}
        <button className={status.enabled ? 'danger' : 'primary'} disabled={busy || !status.host_access && !status.enabled} onClick={() => void toggle(!status.enabled)}>{status.enabled ? 'Turn off' : 'Turn on'}</button></div></div>
    <div className="setting-row"><div><b>Tunnel to ChatGPT</b>
      <small>{status.tunnel ? 'Running. ChatGPT can reach ADM.' : 'Off. ChatGPT cannot reach this Mac.'}</small></div>
      <button disabled={busy} onClick={async () => {
        const on = !status.tunnel;
        if (await confirmAction(on ? 'Turn the tunnel to ChatGPT on?' : 'Turn the tunnel to ChatGPT off? It stays off after a restart, until you turn it on here.'))
          await act(() => adm('full_terminal_tunnel', {on, confirmed: true}), on ? 'The tunnel is on.' : 'The tunnel is off.');
      }}>{status.tunnel ? 'Turn tunnel off' : 'Turn tunnel on'}</button></div>
    {mine && <details><summary>Folders where files can be deleted without asking</summary>
      <label>Project<select value={mine.id} disabled={busy} onChange={event => {setProject(event.target.value); setFolders(undefined);}}>
        {status.projects.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <label className="ai-field">Folders of {mine.name}<textarea rows={2} disabled={busy} value={folders ?? added} placeholder="/Users/me/Projects/app" onChange={event => setFolders(event.target.value)}/>
        <small>One per line{mine.folders.length > mine.added.length ? `. Also: ${mine.folders.filter(path => !mine.added.includes(path)).join(', ')}` : ''}.</small></label>
      {folders !== undefined && folders !== added && <div className="actions"><button className="primary" disabled={busy}
        onClick={() => void act(async () => {await save(status.enabled, folders); setFolders(undefined);}, 'Folders saved.')}>Save folders</button>
        <button disabled={busy} onClick={() => setFolders(undefined)}>Discard</button></div>}</details>}
    <details><summary>What is protected, and what is not</summary>
      <ul>
        <li>They can read every file, also .env and key files. They cannot change a key file.</li>
        <li>The Keychain, passwords and other browser data, mail, messages and ADM’s own records cannot be opened.</li>
        <li>Outside a project’s folders, macOS refuses to delete, move or replace files. They have to ask you, and you see the path, the size and what is lost.</li>
        <li>Unsaved Git work is copied into ADM before each command. Ignored files are not copied.</li>
        <li>These places can be cleaned without asking, because tools do it all the time: {status.free_places.join(', ')}.</li>
        <li>These tools cannot run under the protection: {status.unprotected_tools.join(', ')}. ADM records every use, but cannot stop what they delete.</li>
        <li>Editing or emptying a file in place is not blocked.</li>
        <li>sudo {status.touch_id ? 'asks for your Touch ID every time.' : 'is refused, because Touch ID for sudo is not set up.'}</li>
        <li>Your own tabs are ordinary tabs of this Mac. No AI can see or use them.</li>
      </ul></details>
  </section>;
}
