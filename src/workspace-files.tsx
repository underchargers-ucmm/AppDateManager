import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';
import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type Status = {ready: boolean; base_sha: string | null; paths: string[]};
type Entries = {entries: {name: string; path: string; type: 'file' | 'directory'}[]; next_cursor: string | null};
type WorkspaceFile = {path: string; content: string; sha256: string};

export function WorkspaceFiles({project, prepare, edit}: {project: Project; prepare: () => void; edit: () => void}) {
  const [status, setStatus] = useState<Status>();
  const [entries, setEntries] = useState<Entries>();
  const [folder, setFolder] = useState('');
  const [file, setFile] = useState<WorkspaceFile>();
  const [path, setPath] = useState('');
  const [content, setContent] = useState('');
  const [patch, setPatch] = useState<{diff: string; truncated: boolean}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [leaseId,setLeaseId] = useState('');
  const [fence,setFence] = useState('');
  const {id, revision} = project;
  const run = async (operation: () => Promise<void>) => {
    setBusy(true); setError(''); setNotice('');
    try { await operation(); }
    catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  };
  const browse = async (target: string, cursor?: string) => {
    const page = await adm<Entries>('workspace_list', {project: id, path: target, after: cursor});
    setEntries(previous => cursor && previous ? {...page, entries: [...previous.entries, ...page.entries]} : page);
    setFolder(target);
  };
  useEffect(() => {
    let live = true;
    void adm<Status>('workspace_status', {project: id}).then(async result => {
      if (!live) return;
      setStatus(result);
      if (result.ready && result.paths.length) {
        const page = await adm<Entries>('workspace_list', {project: id});
        if (live) {setEntries(page); setFolder('');}
      }
    }).catch(reason => {if (live) setError(String(reason));});
    return () => {live = false;};
  }, [id, revision]);

  const open = async (target: string) => {
    const selected = await adm<WorkspaceFile>('workspace_read', {project: id, path: target});
    setFile(selected); setPath(selected.path); setContent(selected.content); setPatch(undefined);
  };
  const save = async () => {
    const receipt = await adm<{sha256: string}>('workspace_write', {project: id, path, content,
      expected_sha256: file?.path === path ? file.sha256 : null, approved: true,
      lease_id:leaseId.trim()||null,fence:fence.trim()?Number(fence):null});
    setFile({path, content, sha256: receipt.sha256});
    setPatch(undefined);
    setNotice('Saved ' + path);
    await browse(folder);
  };
  const compare = async () => {
    setPatch(await adm<{diff: string; truncated: boolean}>('workspace_diff', {project: id, path}));
  };

  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Development Files" icon="Development Files">Workspace checkout</ModuleTitle><small>{project.name}
      {status?.base_sha && ' · Base ' + status.base_sha.slice(0, 12)}</small></div>
      <button onClick={edit} disabled={busy}>Project settings</button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {status && !status.ready && <>
      <p>Prepare a separate checkout that keeps edits between jobs.</p>
      <button className="primary" disabled={busy} onClick={prepare}>Prepare checkout</button>
    </>}
    {status?.ready && !status.paths.length && <p>Approve a file or a folder in Project settings. End a folder path with a slash.</p>}
    {status?.ready && !!status.paths.length && <div className="file-workspace">
      <div className="file-browser">
        <div className="file-toolbar">
          <code title={folder || '/'}>{folder || '/'}</code>
          <button type="button" className="quiet" disabled={busy} onClick={() => void run(() => browse(folder))} aria-label="Refresh files">
            <NavIcon label="Refresh" size={16}/>
          </button>
        </div>
        {folder && <button className="file-entry quiet" disabled={busy}
          onClick={() => void run(() => browse(folder.split('/').slice(0, -1).join('/')))}>
          <NavIcon label="Projects" size={16}/> Parent folder
        </button>}
        {entries?.entries.map(entry => <button className="file-entry quiet" key={entry.path} disabled={busy}
          aria-current={file?.path === entry.path ? 'true' : undefined}
          onClick={() => void run(() => entry.type === 'directory' ? browse(entry.path) : open(entry.path))}>
          <NavIcon label={entry.type === 'directory' ? 'Projects' : 'Development Files'} size={16}/>
          <span>{entry.name}{entry.type === 'directory' ? '/' : ''}</span>
        </button>)}
        {entries && entries.entries.length === 0 && <p>No approved files in this folder.</p>}
        {entries?.next_cursor && <button className="quiet" disabled={busy}
          onClick={() => void run(() => browse(folder, entries.next_cursor!))}>Load more</button>}
      </div>
      <div className="file-editor">
        <form className="fields workspace-editor" onSubmit={event => {event.preventDefault(); void run(save);}}>
          <label className="wide">File path<input required value={path} onChange={event => setPath(event.target.value)}/></label>
          <label className="wide">Text content<textarea rows={12} spellCheck={false} value={content}
            onChange={event => setContent(event.target.value)}/></label>
          <details className="wide"><summary>Coordinated workspace lease (when required)</summary>
            <button type="button" disabled={busy} onClick={async()=>{if(await confirmAction('Disable local workspace coordination requirement for this project?'))void run(async()=>{await adm('cloud_coordination',{project:id,enabled:false,approved:true});setNotice('Local workspace lease requirement disabled.');});}}>Disable requirement locally</button>
            <label>Lease UUID<input value={leaseId} onChange={e=>setLeaseId(e.target.value)}/></label>
            <label>Fence<input type="number" min={1} step={1} value={fence} onChange={e=>setFence(e.target.value)}/></label>
          </details>
          <div className="actions wide">
            <button type="button" disabled={busy} onClick={() => {
              setFile(undefined); setPath(folder ? folder + '/' : ''); setContent(''); setPatch(undefined);
            }}><NavIcon label="Plus" size={15}/> New file</button>
            <button className="primary" disabled={busy || !path}>Save file</button>
            <button type="button" disabled={busy || file?.path !== path} onClick={() => void run(compare)}>Compare saved file</button>
          </div>
        </form>
        {patch && <>
          <h3>Diff against the pinned base</h3>
          {patch.diff ? <pre className="terminal-output" tabIndex={0}>{patch.diff}</pre> : <p>The saved file matches its base.</p>}
          {patch.truncated && <small>Showing the first 48 KiB of the diff.</small>}
        </>}
      </div>
    </div>}
  </section>;
}
