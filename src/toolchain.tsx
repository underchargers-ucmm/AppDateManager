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
    <div className="section-heading"><div><h2>Project Node.js</h2><small>{project.name}</small></div>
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
    <div className="section-heading"><div><h2>Android SDK</h2><small>{project.name}</small></div>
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
  revision: string; can_restore: boolean; dotenv_problem: string | null;
  inputs: Record<string, {required: boolean; source: keyof typeof inputSources}>;
};

const inputSources = {
  credential_registered: 'Credential registered',
  project_environment: 'Environment',
  selected_dotenv: 'Local dotenv',
  missing: 'Missing',
};

export function ProjectEnvironment({project, restore, busy}: {
  project: Project; restore: (revision: string) => void; busy: boolean;
}) {
  const [state, setState] = useState<ProjectInputs>();
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    void adm<ProjectInputs>('project_environment', {project: project.id}).then(result => {
      if (live) {setState(result); setError('');}
    }, reason => {
      if (live) setError(String(reason));
    });
    return () => {live = false;};
  }, [project.id, project.revision]);
  const inputs = Object.entries(state?.inputs ?? {});
  return <section className="panel">
    <div className="section-heading"><div><h2>Project inputs</h2><small>{project.name}</small></div>
      {state?.can_restore && <button disabled={busy} onClick={() => restore(state.revision)}>Restore previous values</button>}
    </div>
    {error && <p role="alert" className="error">{error}</p>}
    {state?.dotenv_problem && <p className="error">Review the dotenv file selected in Projects.</p>}
    {state && (inputs.length ? <div className="table-scroll">
      <table><thead><tr><th>Input</th><th>Requirement</th><th>Source</th></tr></thead>
        <tbody>{inputs.map(([name, value]) => <tr key={name}>
          <td className="mono">{name}</td><td>{value.required ? 'Required' : 'Optional'}</td><td>{inputSources[value.source]}</td>
        </tr>)}</tbody></table>
    </div> : <p className="muted">Set required inputs in Projects → Pipeline.</p>)}
  </section>;
}
