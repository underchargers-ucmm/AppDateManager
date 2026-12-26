import {useCallback, useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';

type Status = {places: string[]; address: string | null; home: string};
type Row = {name: string; path: string; folder: boolean; size: number; modified: number; private: boolean};
type Listing = {path: string; rows: Row[]; more: number};
type File = {path: string; content: string; sha256: string | null};
const size = (bytes: number) => bytes < 1024 ? `${bytes} bytes` : bytes < 1024 ** 2 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;
const last = (path: string) => path.split('/').pop() ?? path;

/** The project's real folder on this Mac. */
export function Finder({project}: {project: Project}) {
  const [status, setStatus] = useState<Status>();
  const [place, setPlace] = useState('');
  const [listing, setListing] = useState<Listing>();
  const [picked, setPicked] = useState<Row>();
  const [file, setFile] = useState<File>();
  const [text, setText] = useState('');
  const [filter, setFilter] = useState('');
  const [other, setOther] = useState('');
  const [download, setDownload] = useState<{job: string; path: string; note: string}>();
  const [naming, setNaming] = useState<{what: 'file' | 'folder' | 'rename'; name: string}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const {id} = project;
  const ask = useCallback(<T,>(operation: string, path?: string, fields: Record<string, unknown> = {}) => adm<T>('finder', {project: id, operation, path, ...fields}), [id]);
  const show = useCallback(async (path: string) => {
    setListing(await ask<Listing>('list', path)); setPicked(undefined); setFile(undefined); setFilter(''); setNaming(undefined);
  }, [ask]);
  const load = useCallback(async () => {
    const value = await ask<Status>('status');
    setStatus(value);
    if (value.places.length) {setPlace(value.places[0]); await show(value.places[0]);}
  }, [ask, show]);
  useEffect(() => {load().catch(reason => setError(String(reason)));}, [load]);
  const job = download?.job;
  useEffect(() => {
    if (!job) return;
    let alive = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const row = await ask<{state: string; exit_code: number | null; output: string}>('downloaded', undefined, {job});
        if (!alive) return;
        const note = row.output.split(/[\r\n]/).filter(Boolean).pop() ?? '';
        if (row.state === 'running' || row.state === 'waiting') {setDownload(old => old && {...old, note}); timer = setTimeout(poll, 1000); return;}
        setDownload(undefined);
        if (row.exit_code === 0) {actionFeedback('Downloaded.'); await load();} else setError(`The download stopped. ${note}`);
      } catch (reason) {if (alive) {setDownload(undefined); setError(String(reason));}}
    };
    void poll();
    return () => {alive = false; clearTimeout(timer);};
  }, [job, ask, load]);
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true); setError('');
    try {await work();} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const changed = !!file && (text !== file.content || !file.sha256);
  const leave = async () => !changed || await confirmAction(`Leave ${last(file!.path)} without saving?`);
  const go = async (path: string) => {if (await leave()) await act(() => show(path));};
  const open = async (row: Row) => {
    if (!await leave()) return;
    if (row.folder && !row.private) {await act(() => show(row.path)); return;}
    setPicked(row); setFile(undefined);
    if (!row.private && row.size <= 512 * 1024) await act(async () => {const value = await ask<File>('read', row.path); setFile(value); setText(value.content);});
  };
  const save = () => act(async () => {
    const result = await ask<{sha256: string}>('write', file!.path, {content: text, sha256: file!.sha256});
    const row = await ask<Listing>('list', listing!.path);
    setListing(row); setFile({path: file!.path, content: text, sha256: result.sha256}); setPicked(row.rows.find(item => item.path === file!.path)); actionFeedback('Saved.');
  });
  const create = async (what: 'file' | 'folder') => {if (await leave()) setNaming({what, name: ''});};
  const named = async () => {
    const {what, name} = naming!, path = `${listing!.path}/${name.trim()}`;
    if (what === 'file') {setNaming(undefined); setPicked(undefined); setFile({path, content: '', sha256: null}); setText('');}
    else await act(async () => {
      if (what === 'folder') await ask('folder', path);
      else if (name.trim() !== picked!.name) await ask('rename', picked!.path, {name});
      await show(listing!.path);
    });
  };
  const trash = async () => {
    if (await confirmAction(`Move ${picked!.name} to the Trash?`)) await act(async () => {await ask('trash', picked!.path); await show(listing!.path);});
  };
  const choose = () => act(async () => {await ask('choose', other.trim()); setOther(''); await load();});
  const elsewhere = <div className="actions"><input aria-label="Folder of this project" placeholder={`${status?.home ?? ''}/Projects/app`} value={other} onChange={event => setOther(event.target.value)}/>
    <button disabled={busy || !other.trim()} onClick={() => void choose()}>Use this folder</button></div>;
  if (!status) return <section className="panel"><p role="status">{error || 'Looking for the project’s folder…'}</p></section>;
  if (!status.places.length || download) return <section className="panel" aria-label="Files" data-adm-private>
    <div className="section-heading"><ModuleTitle topic="Files" icon="Files"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {download ? <p role="status">Downloading to {download.path}. {download.note}</p> : <>
      <p>{project.name} has no folder on this Mac yet.</p>
      {status.address && <div className="actions"><button className="primary" disabled={busy} onClick={() => void act(async () => setDownload({...await ask<{job: string; path: string}>('download'), note: ''}))}>Download to this Mac</button>
        <small>From {status.address} into {status.home}/Projects.</small></div>}
      <p>{status.address ? 'Or say where it already is:' : 'Say where it is:'}</p>{elsewhere}</>}
  </section>;
  const parts = listing ? listing.path.slice(place.length).split('/').filter(Boolean) : [];
  const rows = listing?.rows.filter(row => row.name.toLowerCase().includes(filter.toLowerCase())) ?? [];
  return <section className="finder" aria-label="Files" data-adm-private>
    <div className="finder-bar">
      <button aria-label="Back to the folder above" title="Folder above" disabled={busy || !parts.length} onClick={() => void go(listing!.path.split('/').slice(0, -1).join('/'))}>‹</button>
      {status.places.length > 1 && <select aria-label="Folder on this Mac" value={place} disabled={busy} onChange={async event => {const next = event.target.value; if (await leave()) {setPlace(next); await act(() => show(next));}}}>
        {status.places.map(path => <option key={path}>{path}</option>)}</select>}
      <nav aria-label="Folder path"><button disabled={busy} title={place} onClick={() => void go(place)}>{last(place)}</button>
        {parts.map((part, index) => <button key={index} disabled={busy} onClick={() => void go([place, ...parts.slice(0, index + 1)].join('/'))}>{part}</button>)}</nav>
      <input aria-label="Filter this folder" placeholder="Filter" value={filter} onChange={event => setFilter(event.target.value)}/>
      <button disabled={busy} onClick={() => void create('file')}>New file</button>
      <button disabled={busy} onClick={() => void create('folder')}>New folder</button>
      <button disabled={busy} onClick={() => void act(() => ask('reveal', picked?.path ?? listing!.path))}>Show in Finder</button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {naming && <form className="finder-bar" onSubmit={event => {event.preventDefault(); void named();}}>
      <input autoFocus required aria-label={naming.what === 'rename' ? `New name of ${picked?.name}` : `Name of the new ${naming.what}`} placeholder={naming.what === 'rename' ? 'New name' : `Name of the new ${naming.what}`}
        value={naming.name} onChange={event => setNaming({...naming, name: event.target.value})} onKeyDown={event => {if (event.key === 'Escape') setNaming(undefined);}}/>
      <button className="primary" disabled={busy}>{naming.what === 'rename' ? 'Rename' : 'Create'}</button><button type="button" onClick={() => setNaming(undefined)}>Cancel</button></form>}
    <div className="finder-body">
      <div className="finder-list"><table><thead><tr><th>Name</th><th>Changed</th><th>Size</th></tr></thead><tbody>
        {rows.map(row => <tr key={row.path} className={(picked?.path ?? file?.path) === row.path ? 'picked' : ''}>
          <td><button onClick={() => void open(row)}><NavIcon label={row.private ? 'Shield' : row.folder ? 'Projects' : 'Files'} size={16}/><span>{row.name}</span></button></td>
          <td>{stamp(row.modified)}</td><td>{row.folder ? '—' : size(row.size)}</td></tr>)}</tbody></table>
        {listing && !rows.length && <p>{filter ? 'Nothing here has that name.' : 'This folder is empty.'}</p>}
        {!!listing?.more && <p>{listing.more} more are not shown. Open the folder in Finder to see them.</p>}</div>
      {(picked || file) && <div className="finder-file">
        <div className="section-heading"><h3>{last(file?.path ?? picked!.path)}</h3><div className="actions">
          {file && <button className="primary" disabled={busy || !changed} onClick={() => void save()}>Save</button>}
          {picked && !picked.private && <button disabled={busy || changed} onClick={() => setNaming({what: 'rename', name: picked.name})}>Rename</button>}
          {picked && <button className="danger" disabled={busy || changed} onClick={() => void trash()}>Move to Trash</button>}</div></div>
        {file ? <textarea aria-label={`Text of ${last(file.path)}`} spellCheck={false} value={text} onChange={event => setText(event.target.value)}/>
          : picked?.private ? <p>This can hold passwords or keys, so its contents stay hidden here. Project keys are on the Accounts page.</p>
          : !busy && <p>ADM cannot show this kind of file. Use Show in Finder to open it.</p>}
      </div>}
    </div>
    <details><summary>This project is in another folder</summary>{elsewhere}</details>
  </section>;
}
