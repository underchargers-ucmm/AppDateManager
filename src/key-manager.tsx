import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';
import {useEffect, useState, type FormEvent} from 'react';
import {adm, stamp, type Project} from './adm';
import {Field} from './project';

const types = {
  api_key: 'API key', publishable_key: 'Publishable key', access_token: 'Access token',
  oauth_client_id: 'OAuth client ID', oauth_client_secret: 'OAuth client secret',
  environment_variable: 'Environment variable', signing_password: 'Signing password',
  keystore_reference: 'Keystore reference', firebase_config: 'Firebase configuration',
  certificate: 'Certificate', ssh_key_reference: 'SSH key reference',
  service_account: 'Service-account configuration', custom: 'Custom credential',
};
type Kind = keyof typeof types;
type Assignment = {project: string; env_name: string; environment: string; terminal: number};
type Key = {id: string; label: string; provider: string; kind: Kind; env_name: string; environment: string;
  description: string; expires: number | null; validation: string; last_used: number | null; created: number;
  updated: number; assignments: Assignment[]; history?: {operation: string; project: string | null; created: number; related?: string}[]};
type Mode = 'add' | 'import' | 'edit' | 'replace' | 'rotate' | 'generate' | 'copy' | 'assign';
const fileKinds = new Set(['firebase_config', 'certificate', 'service_account']);
const generates = new Set(['custom', 'environment_variable', 'signing_password']);

export function KeyManager({projects, selected}: {projects: Project[]; selected?: string}) {
  const [list, setList] = useState<Key[]>([]);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [detail, setDetail] = useState<Key>();
  const [editor, setEditor] = useState<{mode: Mode; entry?: Key}>();
  const [busy, setBusy] = useState(false);
  const [mapping, setMapping] = useState<{id: string; assignment: Assignment}>();
  const refresh = async () => setList(await adm<Key[]>('key_manager_list'));
  useEffect(() => {void refresh().catch(reason => setError(String(reason)));}, []);
  const mutate = async (operation: string, fields: Record<string, unknown>) => {
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await adm<string | boolean | string[]>('key_manager_change', {operation, ...fields});
      await refresh();
      setEditor(undefined); setDetail(undefined); setMapping(undefined);
      setNotice(operation === 'validate' ? String(result).replaceAll('_', ' ') : 'Key Manager updated.');
    } catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  };
  const names = Object.fromEntries(projects.map(p => [p.id, p.name]));
  const visible = list.filter(item => (!selected || item.assignments.some(a => a.project === selected)) &&
    (!filter || item.kind === filter) && [item.label, item.provider, item.env_name, item.environment].some(text => text.toLowerCase().includes(query.trim().toLowerCase())));
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Key Manager" icon="Key Manager">Credentials</ModuleTitle><small>Stored in macOS Keychain</small></div>
      <div className="actions">{(['add', 'import', 'generate'] as const).map(mode =>
        <button className={mode === 'add' ? 'primary' : ''} key={mode} disabled={busy} onClick={() => setEditor({mode})}>
          {mode === 'add' && <NavIcon label="Plus" size={15}/>}
          {{add: 'Add credential', import: 'Import credential', generate: 'Generate secret'}[mode]}
        </button>)}</div>
    </div>
    <div className="actions">
      <div className="icon-input"><NavIcon label="Search" size={16}/><input aria-label="Search credentials"
        placeholder="Search name, provider or variable" value={query} onChange={e => setQuery(e.target.value)}/></div>
      <select aria-label="Credential type" value={filter} onChange={e => setFilter(e.target.value)}><option value="">All credential types</option>
        {Object.entries(types).map(([id, label]) => <option value={id} key={id}>{label}</option>)}</select>
    </div>
    {busy && <p role="status">Processing request…</p>}{error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {editor && <KeyForm key={(editor.entry?.id ?? '') + editor.mode} {...editor} projects={projects} selected={selected}
      busy={busy} submit={mutate} cancel={() => setEditor(undefined)}/>}
    {visible.map(item => <article className="project-row key-row" key={item.id}>
      <div className="project-identity"><b>{item.label}</b><small>{item.provider} · {types[item.kind]} · {item.environment}</small>
        <small className="mono">{item.env_name}</small><small>{item.validation.replaceAll('_', ' ')}
          {item.expires ? ' · Expires ' + stamp(item.expires) : ''}{item.last_used ? ' · Used ' + stamp(item.last_used) : ''}</small></div>
      <div className="actions">
        {(['edit', 'replace', 'rotate', 'assign', 'copy'] as const).map(mode => <button key={mode} disabled={busy}
          onClick={() => setEditor({mode, entry: item})}>{{edit: 'Edit', replace: 'Replace', rotate: 'Rotate', assign: 'Share reference', copy: 'Copy to project'}[mode]}</button>)}
        <button disabled={busy} onClick={() => void mutate('validate', {id: item.id})}>Validate</button>
        <button onClick={async () => {try {setDetail(detail?.id === item.id ? undefined :
          (await adm<Key[]>('key_manager_list', {id: item.id}))[0]);} catch (reason) {setError(String(reason));}}}>History</button>
        <button className="danger" disabled={busy} onClick={async () => {
          if (await confirmAction(`Delete ${item.label} and all its assignments?`)) void mutate('delete', {id: item.id, approved: true});
        }}>Delete</button>
      </div>
      <div className="key-assignments">
        {item.assignments.map(a => <div className="actions" key={a.project}>
          <small>{names[a.project]} · {a.environment} · {a.env_name}</small>
          {a.environment === 'development' && <button disabled={busy} onClick={async () => {
            if (a.terminal || await confirmAction('Allow this development value in the protected local terminal?'))
              void mutate('terminal', {id: item.id, project: a.project, enabled: !a.terminal});
          }}>{a.terminal ? 'Revoke terminal use' : 'Allow terminal use'}</button>}
          <button disabled={busy} onClick={() => setMapping({id: item.id, assignment: {...a, environment: a.environment === 'legacy' ? 'development' : a.environment}})}>Edit assignment</button>
          <button disabled={busy} onClick={async () => {
            if (await confirmAction(`Remove ${a.env_name} from ${names[a.project]}?`))
              void mutate('unassign', {id: item.id, project: a.project});
          }}>Remove assignment</button>
        </div>)}
      </div>
      {mapping?.id === item.id && <form className="actions key-assignments" onSubmit={event => {
        event.preventDefault(); void mutate('remap', {id: item.id, ...mapping.assignment});
      }}>
        <label>Variable in {names[mapping.assignment.project]} <input required value={mapping.assignment.env_name}
          onChange={e => setMapping({...mapping, assignment: {...mapping.assignment, env_name: e.target.value}})}/></label>
        <label>Assigned environment <input required value={mapping.assignment.environment}
          onChange={e => setMapping({...mapping, assignment: {...mapping.assignment, environment: e.target.value}})}/></label>
        <div className="actions"><button disabled={busy}>Save assignment</button><button type="button" onClick={() => setMapping(undefined)}>Cancel</button></div>
      </form>}
      {detail?.id === item.id && <div className="key-assignments">
        <small className="mono">{detail.id}</small><small>Created {stamp(detail.created)} · Modified {stamp(detail.updated)}</small>
        {detail.description && <p>{detail.description}</p>}
        {detail.history?.map((event, index) => <small key={index}>{stamp(event.created)} · {event.operation.replaceAll('_', ' ')}
          {event.project && names[event.project] ? ' · ' + names[event.project] : ''}</small>)}
      </div>}
    </article>)}
    {!visible.length && <p className="muted">No credentials match this view.</p>}
  </section>;
}

function KeyForm({mode, entry, projects, selected, busy, submit, cancel}: {
  mode: Mode; entry?: Key; projects: Project[]; selected?: string; busy: boolean;
  submit: (operation: string, fields: Record<string, unknown>) => Promise<void>; cancel: () => void;
}) {
  const [kind, setKind] = useState<Kind>(entry?.kind ?? (mode === 'generate' ? 'custom' : 'api_key'));
  const [project, setProject] = useState(selected ?? '');
  const [destinations, setDestinations] = useState<Record<string, {env_name: string; environment: string}>>({});
  const [file, setFile] = useState<File>();
  const [error, setError] = useState('');
  const metadata = ['add', 'import', 'edit', 'generate'].includes(mode);
  const destinationsOnly = mode === 'copy' || mode === 'assign';
  const needsValue = !['edit', 'generate', 'copy', 'assign'].includes(mode);
  const environment = entry?.environment === 'legacy' ? 'development' : (entry?.environment ?? 'development');
  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setError('');
    const form = new FormData(event.currentTarget);
    const data: Record<string, unknown> = {id: entry?.id};
    try {
      if (metadata) {
        const expiry = String(form.get('expires') || '');
        Object.assign(data, {label: form.get('label'), provider: form.get('provider'), kind,
          env_name: form.get('env_name'), environment: form.get('environment'), description: form.get('description'),
          expires: expiry ? new Date(expiry + 'T00:00:00').getTime() / 1000 : null, project: project || undefined});
      }
      if (needsValue) {
        if (file && file.size > 262144) throw new Error('Choose a file under 256 KiB.');
        data.value = file ? await file.text() : form.get('value');
      }
      if (destinationsOnly) {
        const choices = Object.entries(destinations).map(([target, values]) => ({project: target, ...values}));
        if (!choices.length) throw new Error('Select a destination project.');
        if (mode === 'copy') data.destinations = choices;
        else Object.assign(data, choices[0]);
      }
      await submit(mode, data);
    } catch (reason) {setError(String(reason));}
  };
  return <form className="fields key-editor" onSubmit={event => void run(event)}>
    <ModuleTitle topic="Credential editor" icon="Key Manager" level={3}>
      {mode === 'copy' ? 'Copy to projects' : mode === 'assign' ? 'Share this Keychain reference' : `${mode[0].toUpperCase() + mode.slice(1)} credential`}
    </ModuleTitle>
    {error && <p role="alert" className="error">{error}</p>}
    {metadata && <>
      <Field label="Display name"><input name="label" defaultValue={entry?.label} maxLength={120} required/></Field>
      <Field label="Provider"><input name="provider" defaultValue={entry?.provider} maxLength={120} required/></Field>
      <Field label="Credential type"><select value={kind} onChange={e => setKind(e.target.value as Kind)}>
        {Object.entries(types).filter(([id]) => mode !== 'generate' || generates.has(id)).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
      </select></Field>
      <Field label="Environment variable"><input name="env_name" defaultValue={entry?.env_name} required/></Field>
      <Field label="Environment"><input name="environment" defaultValue={environment} list="key-environments" required/></Field>
      <datalist id="key-environments"><option>development</option><option>staging</option><option>production</option></datalist>
      <Field label="Expiration date"><input type="date" name="expires" defaultValue={entry?.expires ? new Date(entry.expires * 1000).toISOString().slice(0, 10) : ''}/></Field>
      <Field label="Description"><input name="description" defaultValue={entry?.description} maxLength={1000}/></Field>
      {mode !== 'edit' && <Field label="Initial project"><select value={project} onChange={e => setProject(e.target.value)}>
        <option value="">Unassigned</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select></Field>}
    </>}
    {needsValue && (fileKinds.has(kind)
      ? <Field label="Local configuration file"><input type="file" required onChange={e => setFile(e.target.files?.[0])}/></Field>
      : <Field label={kind.endsWith('_reference') ? 'Absolute local file path' : 'Credential value'}>
        <input name="value" type="password" required autoComplete="new-password"/>
      </Field>)}
    {mode === 'generate' && <small>ADM generates and stores a random value for authorized project processes.</small>}
    {destinationsOnly && <>
      {projects.filter(p => !entry?.assignments.some(a => a.project === p.id)).map(p => {
        const destination = destinations[p.id];
        return <div className="actions" key={p.id}><label>
          <input type={mode === 'copy' ? 'checkbox' : 'radio'} name="destination" checked={!!destination} onChange={e => {
            const next = mode === 'copy' ? {...destinations} : {};
            if (e.target.checked) next[p.id] = {env_name: entry?.env_name ?? '', environment};
            else delete next[p.id];
            setDestinations(next);
          }}/>{p.name}</label>
          {destination && <><input aria-label={p.name + ' variable name'} value={destination.env_name} required onChange={e => setDestinations({...destinations, [p.id]: {...destination, env_name: e.target.value}})}/>
            <input aria-label={p.name + ' environment'} value={destination.environment} required onChange={e => setDestinations({...destinations, [p.id]: {...destination, environment: e.target.value}})}/></>}
        </div>;
      })}
    </>}
    <div className="actions"><button className="primary" disabled={busy}>Save</button><button type="button" onClick={cancel}>Cancel</button></div>
  </form>;
}
