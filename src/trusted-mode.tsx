import {useEffect, useState, type FormEvent} from 'react';
import {adm, type Project} from './adm';
import {ApproveAll} from './permission-rules';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

type Kind = 'cleanup' | 'projects';
type Trusted = {on: boolean; cleanup: string[]; projects: string[]; always_cleanable: string[]};
const kinds: Record<Kind, {title: string; detail: string; add: string; ask: (path: string) => string}> = {
  cleanup: {title: 'Folders agents may clean up', add: 'Folder to clean up',
    detail: 'Agents may delete what is inside, also for good. Key files, sign-in files and unsaved Git work always stay.',
    ask: path => `Let agents delete anything inside ${path}? They may skip the Trash, so it cannot always be brought back. Key files, sign-in files and unsaved Git work stay.`},
  projects: {title: 'Folders with projects', add: 'Folder with projects', detail: 'Agents may add projects to ADM from here. Projects on GitHub need no folder.',
    ask: path => `Let agents add projects to ADM from ${path}? ADM then reads and builds that source.`},
};

/** Only the owner changes these. Agents have no tool for them. */
export function TrustedMode() {
  const [data, setData] = useState<Trusted>();
  const [draft, setDraft] = useState<Record<Kind, string>>({cleanup: '', projects: ''});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = async () => setData(await adm<Trusted>('trusted_status'));
  useEffect(() => {void load().catch(reason => setError(String(reason)));}, []);
  const save = async (kind: Kind, folders: string[], done: string) => {
    setBusy(true); setError('');
    try {
      setData(await adm<Trusted>('trusted_folders', {kind, folders, confirmed: true})); actionFeedback(done);
      return true;
    } catch (reason) {setError(String(reason)); return false;} finally {setBusy(false);}
  };
  const add = async (event: FormEvent, kind: Kind) => {
    event.preventDefault();
    const path = draft[kind].trim();
    if (!data || !path || !await confirmAction(kinds[kind].ask(path))) return;
    if (await save(kind, [...data[kind], path], 'Folder added.')) setDraft({...draft, [kind]: ''});
  };
  return <section className="panel" aria-label="Trusted Agent Mode">
    <div className="section-heading"><ModuleTitle topic="Trusted Agent Mode" icon="Shield"/></div>
    <ApproveAll policy={data && {allow_all: data.on}} changed={load}/>
    {error && <p className="error" role="alert" data-adm-private>{error}</p>}
    {data && (Object.keys(kinds) as Kind[]).map(kind => <div key={kind} className="trusted-folders" role="group" aria-label={kinds[kind].title}>
      <h3>{kinds[kind].title}</h3><p className="muted">{kinds[kind].detail}</p>
      {data[kind].map(path => <div className="setting-row" key={path} data-adm-private><span className="mono">{path}</span>
        <button disabled={busy} aria-label={'Remove ' + path} onClick={() => void save(kind, data[kind].filter(item => item !== path), 'Folder removed.')}>Remove</button></div>)}
      <form className="actions" onSubmit={event => void add(event, kind)}>
        <input aria-label={kinds[kind].add} placeholder="/Users/me/folder" spellCheck={false} value={draft[kind]} onChange={event => setDraft({...draft, [kind]: event.target.value})}/>
        <button disabled={busy || !draft[kind].trim()}>Add folder</button></form>
    </div>)}
    {data && <p className="muted trusted-folders">Tool caches, older builds and folders of ended chats can always be cleaned up, except while a build runs.</p>}
  </section>;
}

/** Archive keeps everything. Remove takes the project out of ADM; its own source is not touched. */
export function ProjectEnd({project, archived, done}: {project: Project; archived: boolean; done: () => Promise<unknown>}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async (action: string, fields: Record<string, unknown>, question: string, success: string) => {
    if (question && !await confirmAction(question)) return;
    setBusy(true); setError('');
    try {await adm(action, {project: project.id, confirmed: true, ...fields}); actionFeedback(success); await done();}
    catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  return <section className="panel" aria-label="Archive or remove">
    <p className="muted">{archived ? 'Archived: it keeps everything and takes no new jobs.' : 'An archived project keeps everything, leaves the list and takes no new jobs. Remove takes it out of ADM: its records and ADM’s copies go to the Trash, and its own source stays.'}</p>
    {error && <p className="error" role="alert" data-adm-private>{error}</p>}
    <div className="actions">
      <button disabled={busy} onClick={() => void run('project_archive', {on: !archived}, '', archived ? 'Project restored.' : 'Project archived.')}>{archived ? 'Restore project' : 'Archive project'}</button>
      <button disabled={busy} onClick={() => void run('project_remove', {}, `Remove ${project.name} from ADM? Its jobs, builds and ADM’s copies go to the Trash. The source itself stays. To have it back you add the project again.`,
        'Project removed. Its records are in the Trash.')}>Remove from ADM</button></div>
  </section>;
}
