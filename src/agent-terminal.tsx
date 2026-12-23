import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

type Network = 'off' | 'internet' | 'internet_and_local';
type Test = {ok: boolean; escapes: string[]};
type Boundaries = {enabled: boolean; folders: string[]; read_only: string[]; commands: string[]; network: Network; revision: number;
  workspace_ready: boolean; isolation: {supported: boolean; scoped?: Test; guarded?: Test}};
const networks: Record<Network, string> = {off: 'No network', internet: 'Internet, not this Mac', internet_and_local: 'Internet and local servers'};
const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);
const empty = {enabled: false, folders: '', read_only: '', commands: '', network: 'off' as Network};

export function AgentTerminal({projects}: {projects: Project[]}) {
  const [project, setProject] = useState('');
  const [saved, setSaved] = useState<Boundaries>();
  const [draft, setDraft] = useState(empty);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const show = (value: Boundaries) => {
    setSaved(value);
    setDraft({enabled: value.enabled, network: value.network, folders: value.folders.join('\n'),
      read_only: value.read_only.join('\n'), commands: value.commands.join(' ')});
  };
  useEffect(() => {
    setSaved(undefined); setError(''); setDraft(empty);
    if (!project) return;
    let live = true;
    adm<Boundaries>('scoped_terminal_status', {project}).then(value => {if (live) show(value);}).catch(reason => {if (live) setError(String(reason));});
    return () => {live = false;};
  }, [project]);
  const save = async () => {
    if (!saved || busy) return;
    const name = projects.find(p => p.id === project)?.name;
    if (!await confirmAction(draft.enabled
      ? `Let agents run ${draft.commands.trim() ? 'the listed commands' : 'any installed tool'} in ${name} without asking? ${networks[draft.network]}. They cannot reach your Keychain, other projects or ADM.`
      : `Turn off the agent terminal for ${name}? Running commands finish.`)) return;
    setBusy(true); setError('');
    try {
      show(await adm<Boundaries>('scoped_terminal_save', {project, revision: saved.revision, confirmed: true, fields: {
        enabled: draft.enabled, network: draft.network, folders: lines(draft.folders), read_only: lines(draft.read_only),
        commands: draft.commands.split(/[\s,]+/).filter(Boolean)}}));
      actionFeedback('Terminal boundaries saved.');
    } catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const failed = saved?.isolation.supported ? [saved.isolation.scoped, saved.isolation.guarded].filter(test => test && !test.ok) as Test[] : [];
  const nowhere = draft.enabled && !saved?.workspace_ready && !lines(draft.folders).length;
  return <section className="panel" aria-label="Agent terminal">
    <div className="section-heading"><ModuleTitle topic="Agent terminal" icon="Terminal"/></div>
    <label className="ai-field">Project<select value={project} disabled={busy} onChange={event => setProject(event.target.value)}>
      <option value="">Choose a project</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
    {error && <p className="error" role="alert">{error}</p>}
    {project && !saved && !error && <p role="status">Checking isolation on this Mac…</p>}
    {!!failed.length && <p className="error" role="alert">This Mac did not stop every escape test, so agent commands stay off: {failed.flatMap(test => test.escapes).join(', ').replaceAll('_', ' ')}.</p>}
    {saved && !saved.isolation.supported && <p className="muted">Agent commands need macOS isolation, which this system does not have.</p>}
    {saved && <form onSubmit={event => {event.preventDefault(); void save();}}>
      <label className="toggle"><input type="checkbox" checked={draft.enabled} disabled={busy} onChange={event => setDraft({...draft, enabled: event.target.checked})}/>Agents can run commands without asking</label>
      <div className="fields">
        <label>Folders they can change<textarea rows={3} value={draft.folders} placeholder="/Users/me/Projects/app" onChange={event => setDraft({...draft, folders: event.target.value})}/>
          <small>One per line. {saved.workspace_ready ? 'The ADM workspace is always included.' : 'The ADM workspace is not prepared yet.'}</small></label>
        <label>Folders they can only read<textarea rows={3} value={draft.read_only} onChange={event => setDraft({...draft, read_only: event.target.value})}/></label>
        <label>Commands<input value={draft.commands} placeholder="node npm npx git" onChange={event => setDraft({...draft, commands: event.target.value})}/>
          <small>Leave empty for any installed tool.</small></label>
        <label>Network<select value={draft.network} onChange={event => setDraft({...draft, network: event.target.value as Network})}>
          {Object.entries(networks).map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select></label>
      </div>
      {nowhere && <p className="muted">Prepare the ADM workspace or add a folder first.</p>}
      <div className="actions"><button className="primary" disabled={busy || nowhere}>{busy ? 'Saving…' : 'Save boundaries'}</button></div>
    </form>}
  </section>;
}
