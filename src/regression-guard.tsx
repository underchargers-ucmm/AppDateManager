import {useCallback, useEffect, useState} from 'react';
import {adm, type Job, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

type Protection = 'unlocked' | 'protected' | 'locked';
type Feature = {id: string; parent_id: string | null; name: string; contract: string; protection: Protection; paths: string[]; dependencies?: string[]; checks?: string[]};
type Registry = {revision: number; features: Feature[]; history?: {operation: string; sha?: string; revision?: number; job?: number}[]};
type Changes = {state: 'nothing' | 'not_fetched' | 'not_accepted' | 'same' | 'changed' | 'unknown'; head: string | null; files: string[]; features: string[]; diff: string};
type Draft = Omit<Feature, 'id' | 'paths' | 'dependencies'> & {id?: string; paths: string; dependencies: string; checks: string[]};
const blank: Draft = {parent_id: null, name: '', contract: '', protection: 'protected', paths: '', dependencies: '', checks: []};
const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);
const checkNames: Record<string, string> = {unit: 'Unit tests', integration: 'Integration tests', ui: 'Screen tests'};

/** Features that must keep working. A build stops when their files changed and the owner has not accepted that. */
export function RegressionGuard({project, jobs, fetch}: {project: Project; jobs: Job[]; fetch: () => void}) {
  const [registry, setRegistry] = useState<Registry>();
  const [changes, setChanges] = useState<Changes>();
  const [draft, setDraft] = useState<Draft>();
  const [diff, setDiff] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const {id, remote_sha: head} = project;
  const load = useCallback(async () => {
    setRegistry(await adm<Registry>('regression_status', {project: id}));
    setChanges(await adm<Changes>('regression_changes', {project: id}));
  }, [id]);
  const testing = jobs.find(job => job.kind === 'tests' && job.sha === head);
  useEffect(() => {load().catch(reason => setError(String(reason)));}, [load, head, testing?.state]);
  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true); setError('');
    try {await work(); await load(); actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  if (!registry || !changes) return <section className="panel"><p role="status">{error || 'Checking the protected features…'}</p></section>;
  const {features} = registry;
  const guarded = (feature?: Feature): boolean => !!feature && (feature.protection !== 'unlocked' || guarded(features.find(row => row.id === feature.parent_id)));
  const needed = features.some(row => guarded(row) && row.checks?.length);
  const passed = !!registry.history?.some(row => row.operation === 'validation' && row.sha === head && row.revision === registry.revision);
  const put = (feature: Omit<Feature, 'id'> & {id?: string}, done: string) =>
    act(() => adm('regression_save_local', {project: id, expected_revision: registry.revision, feature, approved: true}), done);
  const toggle = async (feature: Feature) => {
    const on = feature.protection === 'unlocked';
    if (await confirmAction(on ? `Protect “${feature.name}”? AI cannot change its files through ADM, and builds stop when they changed, until you accept.`
      : `Stop protecting “${feature.name}”?`)) await put({...feature, protection: on ? 'protected' : 'unlocked'}, on ? 'Protected.' : 'No longer protected.');
  };
  const save = async () => {
    const {paths, dependencies, ...rest} = draft!;
    if (!await confirmAction(`Save “${rest.name.trim()}”?`)) return;
    await act(async () => {
      await adm('regression_save_local', {project: id, expected_revision: registry.revision, feature: {...rest, paths: lines(paths), dependencies: lines(dependencies)}, approved: true});
      setDraft(undefined);
    }, 'Saved.');
  };
  const said = {
    nothing: 'Nothing is protected yet.', not_fetched: 'ADM has not looked at the newest version of this project yet.',
    not_accepted: 'You have not accepted a version since you last changed this list. Builds wait for that.',
    same: 'Everything here is still as you accepted it.', unknown: 'ADM could not compare the newest version with the one you accepted.',
    changed: `Changed since you accepted it: ${changes.features.join(', ')}. Builds wait until you accept.`,
  }[changes.state];
  const accept = ['not_accepted', 'changed', 'unknown'].includes(changes.state);
  return <>
    <section className="panel" aria-label="Protected features">
      <div className="section-heading"><ModuleTitle topic="Regression Guard" icon="Shield">Protected features</ModuleTitle>
        <button className={features.length ? '' : 'primary'} disabled={busy} onClick={() => setDraft({...blank})}>Add a feature</button></div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="setting-row"><div><b className={'status ' + (changes.state === 'same' ? 'success' : accept ? 'uncertain' : 'cancelled')}><i/>{said}</b>
        {accept && needed && <small>{testing && ['queued', 'running'].includes(testing.state) ? 'The tests are running.' : passed ? 'The tests passed on the newest version.' : 'Run the tests before you accept.'}</small>}</div>
        <div className="actions">
          {changes.state === 'not_fetched' && <button disabled={busy} onClick={fetch}>Get the newest version</button>}
          {changes.state === 'changed' && <button aria-expanded={diff} onClick={() => setDiff(!diff)}>{diff ? 'Hide changes' : 'See changes'}</button>}
          {accept && needed && !passed && <button disabled={busy || !head || !!testing && ['queued', 'running'].includes(testing.state)} onClick={() => void act(() =>
            adm('regression_validate_head', {project: id, sha: head, expected_revision: registry.revision, approved: true}), 'The tests are in the queue.')}>Run tests</button>}
          {accept && <button className="primary" disabled={busy || !head || needed && !passed} onClick={async () => {
            if (await confirmAction(`Accept version ${head!.slice(0, 8)}? Builds compare with it from now on.`))
              await act(() => adm('regression_pin_baseline', {project: id, sha: head, expected_revision: registry.revision, approved: true}), 'Accepted.');
          }}>Accept</button>}</div></div>
      {changes.state === 'changed' && diff && <><ul data-adm-private>{changes.files.map(path => <li key={path}><code>{path}</code></li>)}</ul>
        <pre className="terminal-output" tabIndex={0} aria-label="Changes" data-adm-private>{changes.diff}</pre></>}
      {!features.length && !draft && <p>Add what must never break, such as login or booking. ADM then tells you when an AI touched its files.</p>}
    </section>
    {draft && <section className="panel" aria-label={draft.id ? 'Edit feature' : 'New feature'}><h2>{draft.id ? 'Edit feature' : 'New feature'}</h2>
      <form className="question-form" onSubmit={event => {event.preventDefault(); void save();}}>
        <label>What must keep working?<input required autoFocus maxLength={160} placeholder="Login" value={draft.name} onChange={event => setDraft({...draft, name: event.target.value})}/></label>
        <label>How do you know that it works?<textarea required rows={3} placeholder="I can sign in with my number and see my bookings." value={draft.contract} onChange={event => setDraft({...draft, contract: event.target.value})}/></label>
        <label>Which files or folders belong to it?<textarea required={!features.some(row => row.parent_id === draft.id)} rows={3} placeholder={'src/login/\nsrc/session.ts'} value={draft.paths} onChange={event => setDraft({...draft, paths: event.target.value})}/>
          <small>One per line, from the project’s folder. End a folder with a slash.</small></label>
        <details><summary>More options</summary>
          <label>Part of<select value={draft.parent_id ?? ''} onChange={event => setDraft({...draft, parent_id: event.target.value || null})}><option value="">Nothing else</option>
            {features.filter(row => row.id !== draft.id).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
          <label>Files it needs from elsewhere<textarea rows={2} value={draft.dependencies} onChange={event => setDraft({...draft, dependencies: event.target.value})}/></label>
          <fieldset><legend>Tests that must pass before you accept</legend>{Object.entries(checkNames).map(([check, label]) => <label className="toggle" key={check}>
            <input type="checkbox" checked={draft.checks.includes(check)} onChange={event => setDraft({...draft, checks: event.target.checked ? [...draft.checks, check] : draft.checks.filter(row => row !== check)})}/>{label}</label>)}</fieldset>
        </details>
        <div className="actions"><button className="primary" disabled={busy}>Save</button><button type="button" disabled={busy} onClick={() => setDraft(undefined)}>Cancel</button></div>
      </form></section>}
    <div className="project-list">{features.map(feature => <article className="panel feature-card" key={feature.id}>
      <div className="section-heading"><h3>{feature.name}</h3>
        <button role="switch" aria-checked={feature.protection !== 'unlocked'} aria-label={`Protect ${feature.name}`} disabled={busy} onClick={() => void toggle(feature)}>{feature.protection === 'unlocked' ? 'Off' : 'On'}</button></div>
      <p>{feature.contract}</p>
      <small data-adm-private>{feature.paths.join(', ') || 'No files of its own'}</small>
      {feature.parent_id && <small>Part of {features.find(row => row.id === feature.parent_id)?.name}</small>}
      <div className="actions"><button disabled={busy} onClick={() => setDraft({...feature, paths: feature.paths.join('\n'), dependencies: feature.dependencies?.join('\n') ?? '', checks: feature.checks ?? []})}>Edit</button></div>
    </article>)}</div>
  </>;
}
