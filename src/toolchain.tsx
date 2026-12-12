import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type NodeStatus = {
  revision: string; selected: string | null; effective: string | null;
  releases: {version: string; installed: boolean}[];
};

export function NodeToolchain({project, choose, busy}: {
  project: Project; choose: (version: string, revision: string) => void; busy: boolean;
}) {
  const [status, setStatus] = useState<NodeStatus>();
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const {id, node_version} = project;
  useEffect(() => {
    let live = true;
    setStatus(undefined);
    setError('');
    void adm<NodeStatus>('project_toolchain', {project: id}).then(result => {
      if (live) setStatus(result);
    }, reason => {
      if (live) setError(String(reason));
    });
    return () => {live = false;};
  }, [id, node_version, refresh]);
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Managed Node" icon="Terminal">Project Node.js</ModuleTitle><small>{project.name}</small></div>
      <button disabled={busy} onClick={() => setRefresh(value => value + 1)}>Refresh</button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {status && <>
      <p>Selected {status.selected ?? 'system default'} · Active {status.effective ?? 'unavailable'}</p>
      {status.releases.length ? <div className="actions">{status.releases.map(({version, installed}) =>
        <button key={version} disabled={busy} onClick={() => choose(version, status.revision)}>
          {installed ? 'Select Node' : 'Install Node'} {version}
        </button>)}</div> : <p className="muted">Managed Node releases are unavailable for this host.</p>}
    </>}
  </section>;
}

type SdkStatus = {
  revision: string; sdk_ready: boolean; manager_ready: boolean; refreshed: number | null;
  installed: string[]; available: string[]; required: string[];
};

export function AndroidSdk({project, busy, refreshCatalog, install}: {
  project: Project; busy: boolean; refreshCatalog: () => void;
  install: (packages: string[], revision: string) => void;
}) {
  const [status, setStatus] = useState<SdkStatus>();
  const [error, setError] = useState('');
  const [selection, setSelection] = useState('');
  useEffect(() => {
    let live = true;
    void adm<SdkStatus>('android_sdk', {project: project.id}).then(result => {
      if (live) setStatus(result);
    }, reason => {
      if (live) setError(String(reason));
    });
    return () => {live = false;};
  }, [project.id]);
  const available = status?.available.filter(name => !status.installed.includes(name)) ?? [];
  const required = status?.required.filter(name => available.includes(name)) ?? [];
  const images = available.filter(name => name.startsWith('system-images;'));
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Android SDK" icon="Device Lab"/><small>{project.name}</small></div>
      <button disabled={busy || !status?.manager_ready} onClick={refreshCatalog}>Refresh SDK catalog</button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {status && <>
      {!status.manager_ready && <p className="muted">{status.sdk_ready
        ? 'Install Android SDK Command-line Tools in the configured SDK using Android Studio.'
        : 'Configure the Android SDK location in this project.'}</p>}
      {status.manager_ready && !status.refreshed && <p className="muted">Refresh the catalog to find compatible system images and missing SDK packages.</p>}
      <p>{status.installed.length ? 'Installed · ' + status.installed.join(', ') : 'No compatible SDK packages detected.'}</p>
      {required.length > 0 && <button disabled={busy} onClick={() => install(required, status.revision)}>
        Install missing SDK components ({required.length})
      </button>}
      {images.length > 0 && <div className="actions">
        <label>Available Android system image<select value={selection} onChange={e => setSelection(e.target.value)}>
          <option value="">Choose system image</option>{images.map(image => <option key={image}>{image}</option>)}
        </select></label>
        <button disabled={busy || !selection} onClick={() => install([selection], status.revision)}>Install image</button>
      </div>}
    </>}
  </section>;
}

type ProjectInputs = {
  revision: string; can_restore: boolean; dotenv_problem: string | null; environment: string; has_snapshot: boolean;
  last_validation?: {ok: boolean; at: number; invalid: string[]; missing: string[]; duplicate: string[]};
  inputs: Record<string, {required: boolean; source: keyof typeof inputSources; validation?: string; duplicate?: boolean; templates?: string[]}>;
};

const inputSources = {
  credential_registered: 'Credential registered',
  key_manager: 'Key Manager',
  project_environment: 'Project configuration',
  selected_dotenv: 'Local dotenv',
  missing: 'Missing',
};

export function ProjectEnvironment({project, restore, busy}: {
  project: Project; restore: (revision: string) => void; busy: boolean;
}) {
  const [state, setState] = useState<ProjectInputs>();
  const [environment, setEnvironment] = useState('development');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [working, setWorking] = useState(false);
  useEffect(() => {
    let live = true;
    void adm<ProjectInputs>('project_environment', {project: project.id}).then(result => {
      if (live) {setState(result); setEnvironment(result.environment); setError('');}
    }, reason => {
      if (live) setError(String(reason));
    });
    return () => {live = false;};
  }, [project.id, project.revision]);
  const change = async (fn: () => Promise<string | void>) => {
    setWorking(true); setError(''); setNotice('');
    try {
      const result = await fn();
      const next = await adm<ProjectInputs>('project_environment', {project: project.id});
      setState(next); setEnvironment(next.environment);
      if (result) setNotice(result);
    } catch (reason) {setError(String(reason));}
    finally {setWorking(false);}
  };
  const configure = (operation: string) => void change(async () => {
    await adm('environment_configure', {project: project.id, operation, environment});
  });
  const disabled = busy || working;
  const inputs = Object.entries(state?.inputs ?? {});
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Project inputs" icon="Environment">Project environment</ModuleTitle><small>{project.name} · {state?.environment}</small></div></div>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {state?.dotenv_problem && <p className="error">Review the dotenv file selected in Projects.</p>}
    <div className="actions shell-settings">
      <label>Environment<input value={environment} list="project-environments" onChange={e => setEnvironment(e.target.value)}/></label>
      <datalist id="project-environments"><option>development</option><option>staging</option><option>production</option></datalist>
      <button disabled={disabled || environment === state?.environment || !environment} onClick={() => configure('select')}>Select environment</button>
      <button disabled={disabled} onClick={() => void change(async () => {
        await adm('environment_validate', {project: project.id});
      })}>Validate values</button>
      <button disabled={disabled} onClick={() => configure('backup')}>Back up assignments</button>
      {state?.has_snapshot && <button disabled={disabled} onClick={async () => {
        if (await confirmAction('Restore the saved environment and credential assignments?')) configure('restore');
      }}>Restore assignments</button>}
      {state?.can_restore && <button disabled={disabled} onClick={() => restore(state.revision)}>Restore previous public values</button>}
    </div>
    <div className="actions shell-settings">
      <label>Import .env or .env.local<input type="file" disabled={disabled} onChange={async e => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (!file) return;
        const target = state?.environment ?? 'development';
        if (!await confirmAction(`Import the values into Keychain for ${target}?`)) return;
        void change(async () => {
          if (file.size > 262144) throw new Error('Choose a dotenv file under 256 KiB.');
          const result = await adm<{imported: string[]}>('environment_import', {project: project.id, text: await file.text(), filename: file.name, environment: target});
          return `Imported ${result.imported.length} variables.`;
        });
      }}/></label>
      <button disabled={disabled || !state} onClick={async () => {
        if (!await confirmAction('Write the selected environment values to a private local file outside Git?')) return;
        void change(async () => 'Local environment file saved at ' + await adm<string>('environment_export',
          {project: project.id, environment: state?.environment}));
      }}>Generate local environment file</button>
    </div>
    {state?.last_validation && <p role="status">{state.last_validation.ok ? 'Validation passed' : 'Review validation results'} · {new Date(state.last_validation.at * 1000).toLocaleString()}
      {state.last_validation.invalid.length > 0 && <small>Invalid or unavailable {state.last_validation.invalid.join(', ')}</small>}
      {state.last_validation.missing.length > 0 && <small>Missing {state.last_validation.missing.join(', ')}</small>}
      {state.last_validation.duplicate.length > 0 && <small>Duplicates {state.last_validation.duplicate.join(', ')}</small>}</p>}
    {state && (inputs.length ? <div className="table-scroll">
      <table><thead><tr><th>Input</th><th>Requirement</th><th>Source</th><th>Validation</th></tr></thead>
        <tbody>{inputs.map(([name, value]) => <tr key={name}>
          <td className="mono">{name}{value.templates?.length ? <small>{value.templates.join(', ')}</small> : null}</td>
          <td>{value.required ? 'Required' : 'Optional'}</td><td>{inputSources[value.source]}</td>
          <td>{[value.validation?.replaceAll('_', ' '), value.duplicate ? 'Duplicate' : undefined].filter(Boolean).join(' · ') || '—'}</td>
        </tr>)}</tbody></table>
    </div> : <p className="muted">Set required inputs in Projects → Pipeline or add an environment template in the development checkout.</p>)}
  </section>;
}
