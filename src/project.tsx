import {useEffect, useRef, useState, type ReactNode} from 'react';
import {adm, androidAdapters, blank, commandNames, managedSource, sourceType, sourceTypes, type Job, type Project, type SourceStatus, type SourceType} from './adm';
import {confirmAction} from './action-feedback';
import {ModuleInfo, type Guide} from './module-guide';

export function Field({label, children, wide = false}: {label: string; children: ReactNode; wide?: boolean}) {
  return <label className={wide ? 'wide' : ''}>{label}{children}</label>;
}

const adapters = {
  custom: 'Custom commands', expo: 'Expo', 'react-native': 'React Native', android: 'Native Android',
  ios: 'Native iOS · configured command', flutter: 'Flutter for Android', web: 'React, Vite, or Next.js',
  rust: 'Rust or Tauri', electron: 'Electron',
};
const editorGuides = {General: 'Project configuration', Pipeline: 'Project pipeline', Android: 'Android configuration',
  'Expo Updates': 'Expo configuration', iOS: 'Project pipeline'} satisfies Record<string, Guide>;
type EditorTab = keyof typeof editorGuides;
const stepTitles = {prepare: 'Prepare dependencies', unit: 'Unit tests', integration: 'Integration tests',
  ui: 'UI tests', build: 'Build override'};
const androidNames = {package: 'Application identifier', sha1: 'Release certificate SHA-1', sha256: 'Release certificate SHA-256',
  keystore: 'Existing keystore path', alias: 'Keystore alias', bundletool: 'Bundletool JAR path',
  avd: 'Android Virtual Device name', serial: 'Emulator serial', maestro: 'Maestro flow or directory'};
const otaNames = {project: 'Expo project UUID', channel: 'Update channel', environment: 'EAS environment', profile: 'Android build profile'};

const sourceLocations = {
  remote_git: 'GitHub HTTPS URL', local_git: 'Local Git repository path', git_bundle: 'Git bundle path',
  local_folder: 'Local source folder path', zip_archive: 'ZIP archive path',
};
const platforms = {android: 'Android', ios: 'iOS', desktop: 'Desktop', web: 'Web'};
const iosInputs = {
  IOS_BUNDLE_IDENTIFIER: 'Bundle identifier', IOS_DEVELOPMENT_TEAM: 'Apple Development team',
  IOS_DEVICE_UDID: 'Authorized device UDID', IOS_SCHEME: 'Xcode scheme',
};

export function ProjectEditor({initial, save, cancel, busy, dirty, settled}: {
  initial?: Project; save: (project: Project) => Promise<void>; cancel: () => void; busy: boolean;
  dirty?: (changed: boolean) => void; settled?: (saved: boolean) => void;
}) {
  const [project, setProject] = useState(initial ?? blank);
  const [env, setEnv] = useState(JSON.stringify(project.env, null, 2));
  const [inputs, setInputs] = useState(JSON.stringify(project.public_inputs ?? {}, null, 2));
  const [commands, setCommands] = useState(Object.fromEntries(commandNames.map(key => [key, project.commands[key].join('\n')])));
  const [required, setRequired] = useState((project.required_env ?? []).join('\n'));
  const [paths, setPaths] = useState(project.artifacts.join('\n'));
  const [workspacePaths, setWorkspacePaths] = useState((project.workspace_paths ?? []).join('\n'));
  const [recipes, setRecipes] = useState(JSON.stringify(project.terminal_recipes ?? {}, null, 2));
  const [problem, setProblem] = useState('');
  const draft = JSON.stringify([project, env, inputs, commands, required, paths, workspacePaths, recipes]);
  const pristine = useRef(draft);
  useEffect(() => {dirty?.(draft !== pristine.current);}, [draft, dirty]);
  const [submitting, setSubmitting] = useState(false);
  const inFlight = useRef(false);
  const type = sourceType(project);
  const snapshot = type === 'local_folder' || type === 'zip_archive';
  const archive = type === 'git_bundle' || type === 'zip_archive';
  const fixedSource = !!initial && managedSource(initial);
  const ios = project.adapter === 'ios' || (['expo', 'react-native'].includes(project.adapter) && project.platforms?.includes('ios'));
  const tabs: EditorTab[] = ['General', 'Pipeline', ...(androidAdapters.has(project.adapter) ? ['Android' as const] : []),
    ...(ios ? ['iOS' as const] : []), ...(project.adapter === 'expo' && !managedSource(project) ? ['Expo Updates' as const] : [])];
  const set = <K extends keyof Project>(key: K, value: Project[K]) => setProject(previous => ({...previous, [key]: value}));
  return <form className="panel editor" data-adm-project-state={submitting ? 'processing' : problem ? 'error' : initial ? 'edit' : 'enrollment'}
    data-adm-source-type={type} aria-busy={submitting || busy} onSubmit={async event => {
    event.preventDefault();
    if (inFlight.current || busy) return;
    inFlight.current = true;
    setProblem('');
    let saved = false;
    try {
      if (!project.name.trim() || !project.repo.trim()) throw new Error('Enter a project name and source location.');
      const values = Object.fromEntries(commandNames.map(key => [key, commands[key].split('\n').map(x => x.trim()).filter(Boolean)]));
      const form = {...project, env: JSON.parse(env), public_inputs: JSON.parse(inputs),
        required_env: required.split('\n').map(x => x.trim()).filter(Boolean), artifacts: paths.split('\n').map(x => x.trim()).filter(Boolean),
        workspace_paths: workspacePaths.split('\n').map(x => x.trim()).filter(Boolean), terminal_recipes: JSON.parse(recipes),
        commands: values as Project['commands']};
      if (!initial && !await confirmAction('Enroll ' + project.name + ' from ' + project.repo +
        (type === 'remote_git' ? '?' : type === 'local_git'
          ? '? Full Development allows verified revisions on the tracked branch to run in development, QA and staging.'
          : '? ADM may read this path to import source. Execution requires a separate approval for the chosen revision.'))) return;
      setSubmitting(true);
      await save(form);
      saved = true;
    } catch (error) {setProblem(error instanceof Error ? error.message : String(error));}
    finally {inFlight.current = false; setSubmitting(false); settled?.(saved);}
  }}>
    <nav className="tabs" aria-label="Project settings sections">
      {tabs.map(item => <button key={item} type="button" onClick={event =>
        event.currentTarget.form?.querySelector(`[data-section="${item}"]`)?.scrollIntoView({behavior: 'smooth', block: 'start'})}>{item}</button>)}
    </nav>
    <fieldset className="project-editor-fields" disabled={submitting || busy}>
    <section className="editor-section" data-section="General"><h3>General <ModuleInfo topic={editorGuides['General']} icon="Projects"/></h3><div className="fields">
      <Field label="Project name"><input data-adm-target="project-name" required maxLength={120} value={project.name} onChange={e => set('name', e.target.value)}/></Field>
      <Field label="Source type"><select data-adm-target="source-type" value={type} disabled={!!initial} onChange={e => {
        const next = e.target.value as SourceType;
        setProject(previous => ({...previous, source_type: next, repo: '', branch: next === 'remote_git' ? 'main' : '',
          source_checksum: '', source_revision: '', auto: false, distribution: 'local', ota: {...previous.ota, auto: false}}));
      }}>
        {Object.entries(sourceTypes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></Field>
      <Field label="Build adapter"><select data-adm-target="project-adapter" value={project.adapter} onChange={e => set('adapter', e.target.value)}>
        {Object.entries(adapters).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </select></Field>
      <Field label={sourceLocations[type]} wide><input data-adm-target="project-source-location" required value={project.repo}
        readOnly={fixedSource} placeholder={type === 'remote_git' ? 'https://github.com/owner/repository' : '/absolute/path'}
        onChange={e => set('repo', e.target.value)}/></Field>
      {!snapshot && <Field label="Tracked branch"><input data-adm-target="project-branch" required={type === 'remote_git'}
        readOnly={fixedSource} value={project.branch} placeholder="Use source default branch" onChange={e => set('branch', e.target.value)}/></Field>}
      {!initial && (type === 'git_bundle' || type === 'local_git') && <Field label="Initial commit SHA (optional)">
        <input value={project.source_revision ?? ''} pattern="[a-f0-9]{40}" onChange={e => set('source_revision', e.target.value)}/>
      </Field>}
      {archive && !initial && <Field label="Expected SHA-256 (optional)" wide>
        <input value={project.source_checksum ?? ''} pattern="[a-fA-F0-9]{64}" onChange={e => set('source_checksum', e.target.value)}/>
      </Field>}
      <Field label="Application directory"><input readOnly={fixedSource} value={project.directory} onChange={e => set('directory', e.target.value)}/></Field>
      <div className="wide"><span>Target platforms</span><div className="actions">
        {Object.entries(platforms).map(([value, label]) => <label className="toggle" key={value}><input type="checkbox"
          checked={project.platforms?.includes(value) ?? false} onChange={e => set('platforms', e.target.checked
            ? [...(project.platforms ?? []), value] : (project.platforms ?? []).filter(platform => platform !== value))}/>{label}</label>)}
      </div></div>
      {!initial && <Field label="Build environment"><select data-adm-target="project-environment" value={project.build_environment ?? 'development'}
        onChange={e => set('build_environment', e.target.value as Project['build_environment'])}>
        <option value="development">Development</option><option value="staging">Staging</option><option value="production">Production</option>
      </select></Field>}
      <Field label="Approved development file paths (one per line)" wide>
        <textarea rows={3} spellCheck={false} value={workspacePaths} placeholder={'src/\nREADME.md'}
          onChange={e => setWorkspacePaths(e.target.value)}/>
      </Field>
      <Field label="Poll interval (seconds)"><input type="number" min={15} max={86400} value={project.poll_seconds} onChange={e => set('poll_seconds', e.target.valueAsNumber)}/></Field>
      {managedSource(project) ? <Field label="Source refresh"><select value={project.source_refresh ?? 'manual'}
        onChange={e => set('source_refresh', e.target.value as Project['source_refresh'])}>
        <option value="manual">Manual</option><option value="automatic">Automatic source refresh</option>
      </select></Field> : <>
        <Field label="Distribution"><select value={project.distribution} onChange={e => set('distribution', e.target.value)}>
          <option value="local">Local artifacts</option><option value="github-release">Existing GitHub draft release</option>
        </select></Field>
        <label className="toggle wide"><input type="checkbox" checked={project.auto} onChange={e => set('auto', e.target.checked)}/> Watch the tracked branch and queue new commits</label>
      </>}
    </div></section>
    <section className="editor-section" data-section="Pipeline"><h3>Pipeline <ModuleInfo topic={editorGuides['Pipeline']} icon="Projects"/></h3><div className="fields">
      <p className="muted wide">Enter one argument per line, starting with the executable. At least one validation command is required. Only run repositories and commands you trust.</p>
      {commandNames.map(key => <Field key={key} label={stepTitles[key]}>
        <textarea rows={3} spellCheck={false} value={commands[key]} onChange={e => setCommands({...commands, [key]: e.target.value})}/>
      </Field>)}
      <Field label="Artifact paths (one per line, relative to repository)"><textarea rows={3} spellCheck={false} value={paths} onChange={e => setPaths(e.target.value)}/></Field>
      <Field label="Job timeout (seconds)"><input type="number" min={5} max={21600} value={project.timeout} onChange={e => set('timeout', e.target.valueAsNumber)}/></Field>
      <Field label="Automatic retries"><input type="number" min={0} max={5} value={project.retries} onChange={e => set('retries', e.target.valueAsNumber)}/></Field>
      <Field label="Minimum free storage (GiB)"><input type="number" min={1} max={500}
        value={project.min_free_gib ?? (androidAdapters.has(project.adapter) ? 4 : 1)}
        onChange={e => set('min_free_gib', e.target.valueAsNumber)}/></Field>
      <Field label="Managed Node version"><input value={project.node_version ?? ''} placeholder="Use the system default"
        onChange={e => set('node_version', e.target.value)}/></Field>
      <Field label="Local environment file path"><input spellCheck={false} value={project.build_env_file ?? ''}
        onChange={e => set('build_env_file', e.target.value)}/></Field>
      <Field label="Required environment variable names (one per line)" wide>
        <textarea rows={4} spellCheck={false} value={required} onChange={e => setRequired(e.target.value)}/>
      </Field>
      <Field label="Public environment variables (JSON)" wide><textarea rows={4} spellCheck={false} value={env} onChange={e => setEnv(e.target.value)}/></Field>
      <Field label="Public inputs and approved options for MCP (JSON)" wide>
        <textarea rows={4} spellCheck={false} value={inputs} onChange={e => setInputs(e.target.value)}
          placeholder='{"BACKEND_URL":["https://staging.example.com"]}'/>
      </Field>
      <Field label="Approved terminal recipes (JSON)" wide>
        <textarea rows={5} spellCheck={false} value={recipes} onChange={e => setRecipes(e.target.value)}
          placeholder='{"typecheck":{"argv":["npm","run","typecheck"],"timeout":180}}'/>
      </Field>
      <label className="toggle wide"><input type="checkbox" checked={project.cache_prepare} onChange={e => set('cache_prepare', e.target.checked)}/> Reuse npm ci output when lockfiles and toolchain match</label>
    </div></section>
    {tabs.includes('Android') && <section className="editor-section" data-section="Android"><h3>Android <ModuleInfo topic={editorGuides['Android']} icon="Device Lab"/></h3><div className="fields">
      {Object.entries(androidNames).map(([key, name]) => <Field key={key} label={name}>
        <input autoComplete="off" spellCheck={false} value={project.android[key as keyof typeof androidNames]}
          onChange={e => set('android', {...project.android, [key]: e.target.value})}/>
      </Field>)}
      <Field label="Minimum version code"><input type="number" min={0} max={2100000000} value={project.android.version_floor}
        onChange={e => set('android', {...project.android, version_floor: e.target.valueAsNumber})}/></Field>
      <Field label="JDK major (optional)"><input type="number" min={0} max={99} value={project.android.java_major || ''}
        onChange={e => set('android', {...project.android, java_major: Number(e.target.value)})}/></Field>
      <Field label="SDK platform (optional)"><input type="number" min={0} max={999} value={project.android.sdk_platform || ''}
        onChange={e => set('android', {...project.android, sdk_platform: Number(e.target.value)})}/></Field>
      <Field label="Build Tools version (optional)"><input value={project.android.build_tools ?? ''}
        onChange={e => set('android', {...project.android, build_tools: e.target.value})}/></Field>
      <Field label="NDK version (optional)"><input value={project.android.ndk ?? ''}
        onChange={e => set('android', {...project.android, ndk: e.target.value})}/></Field>
      <p className="muted wide">Use the existing signing key. Store its passwords in Key Manager as ADM_STORE_PASSWORD and ADM_KEY_PASSWORD.</p>
    </div></section>}
    {tabs.includes('iOS') && <section className="editor-section" data-section="iOS"><h3>iOS <ModuleInfo topic={editorGuides['iOS']} icon="Projects"/></h3><div className="fields">
      {Object.entries(iosInputs).map(([key, label]) => <Field key={key} label={label}><input autoComplete="off" spellCheck={false}
        value={project.env[key] ?? ''} onChange={e => {
          const value = e.target.value;
          set('env', {...project.env, [key]: value});
          setEnv(previous => {
            try {return JSON.stringify({...JSON.parse(previous), [key]: value}, null, 2);}
            catch {return previous;}
          });
        }}/></Field>)}
    </div></section>}
    {tabs.includes('Expo Updates') && <section className="editor-section" data-section="Expo Updates"><h3>Expo Updates <ModuleInfo topic={editorGuides['Expo Updates']} icon="OTA Updates"/></h3><div className="fields">
      {Object.entries(otaNames).map(([key, name]) => <Field key={key} label={name}>
        <input spellCheck={false} value={project.ota[key as keyof typeof otaNames]} onChange={e => set('ota', {...project.ota, [key]: e.target.value})}/>
      </Field>)}
      <Field label="Initial rollout (%)"><input type="number" min={1} max={100} value={project.ota.rollout} onChange={e => set('ota', {...project.ota, rollout: e.target.valueAsNumber})}/></Field>
      <label className="toggle wide"><input type="checkbox" checked={project.ota.auto} onChange={e => set('ota', {...project.ota, auto: e.target.checked})}/> Authorize compatible automatic updates to this exact Expo project and channel</label>
      <p className="muted wide">Capture the installed APK from a connected Android device in OTA Updates. ADM checks the runtime and signing certificate before publishing.</p>
    </div></section>}
    </fieldset>
    {problem && <p className="error" role="alert" data-adm-private>{problem}</p>}
    {submitting && <p role="status">{initial ? 'Saving project…' : 'Verifying source and enrolling project…'}</p>}
    <div className="actions editor-footer">
      <button type="button" disabled={submitting || busy} onClick={cancel}>Cancel</button>
      <button className="primary" data-adm-hierarchy="project-submit" disabled={submitting || busy}>
        {submitting ? (initial ? 'Saving…' : 'Enrolling…') : initial ? 'Save project' : 'Enroll project'}
      </button>
    </div>
  </form>;
}

export function ProjectSource({project, refreshJob, busy, refresh, actions, saved}: {
  project: Project; refreshJob?: Job; busy: boolean; refresh: () => void; saved: () => Promise<void>;
  actions: (sha: string, approved: boolean) => ReactNode;
}) {
  const [status, setStatus] = useState<SourceStatus>();
  const [choice, setChoice] = useState('');
  const [older, setOlder] = useState('');
  const [path, setPath] = useState('');
  const [checksum, setChecksum] = useState('');
  const [problem, setProblem] = useState('');
  const [notice, setNotice] = useState('');
  const [working, setWorking] = useState(false);
  const inFlight = useRef(false);
  const fetchInFlight = refreshJob?.state === 'queued' || refreshJob?.state === 'running';
  const sourceBusy = busy || working || fetchInFlight;
  const archived = project.source_type === 'git_bundle' || project.source_type === 'zip_archive';
  const pending = status?.pending;
  const selected = status?.revisions.find(item => item.sha === choice) ??
    status?.revisions.find(item => item.sha === status.head);

  useEffect(() => {
    let active = true;
    void adm<SourceStatus>('source_status', {project: project.id, sha: choice || undefined}).then(
      result => {if (active) setStatus(result);},
      error => {if (active) setProblem(String(error));},
    );
    return () => {active = false;};
  }, [project.id, project.revision, project.remote_sha, refreshJob?.id, refreshJob?.state, choice]);

  async function change(action: string, fields: Record<string, unknown>, review: string, success: string) {
    if (inFlight.current || sourceBusy) return;
    inFlight.current = true;
    try {
      if (!await confirmAction(review)) return;
      setWorking(true); setProblem(''); setNotice('');
      const result = await adm<SourceStatus>(action, {project: project.id, confirmed: true, ...fields});
      setStatus(result); setNotice(success);
      if (action === 'source_apply') {setChoice(''); setPath(''); setChecksum(''); await saved();}
    } catch (error) {setProblem(String(error));}
    finally {inFlight.current = false; setWorking(false);}
  }

  return <section className="project-source" aria-label="Source revisions" aria-busy={!!sourceBusy}>
    <div className="project-meta"><span>Current revision</span><code data-adm-private>{status?.head ?? project.remote_sha ?? 'Loading…'}</code></div>
    {status?.source_head && <div className="project-meta"><span>Local Git HEAD</span><code data-adm-private>{status.source_head}</code></div>}
    {status?.previous && <div className="project-meta"><span>Previous revision</span><code data-adm-private>{status.previous}</code></div>}
    {status?.changes && <p data-adm-private>{status.changes}</p>}
    {status?.sha256 && <div className="project-meta"><span>Source SHA-256</span><code data-adm-private>{status.sha256}</code></div>}
    {!!status?.branches?.length && <p className="muted" data-adm-private>Imported branches {status.branches.join(', ')}</p>}
    {status?.detected_adapter && <p className="muted">Detected project type {status.detected_adapter}</p>}
    <div className="actions">
      <button disabled={sourceBusy} onClick={refresh}>{fetchInFlight ? 'Refreshing source…' : 'Refresh source'}</button>
      {refreshJob && !fetchInFlight && <span role="status" data-adm-private>{refreshJob.detail}</span>}
    </div>
    {archived && <div className="fields">
      <Field label="Replacement source file"><input placeholder="/absolute/path" value={path} onChange={e => setPath(e.target.value)}/></Field>
      <Field label="Expected SHA-256 (optional)"><input value={checksum} onChange={e => setChecksum(e.target.value)}/></Field>
      <div><button disabled={sourceBusy || !path.trim() || !status?.head} onClick={() => void change('source_stage',
        {path: path.trim(), checksum: checksum.trim(), expected_sha: status?.head},
        'Verify and import the candidate from ' + path.trim() + '?', 'Candidate verified and ready for review.')}>Verify candidate</button></div>
    </div>}
    {pending && <div className="project-source">
      <div className="project-meta"><span>Incoming revision</span><code data-adm-private>{pending.sha}</code></div>
      {pending.sha256 && <div className="project-meta"><span>Incoming SHA-256</span><code data-adm-private>{pending.sha256}</code></div>}
      {pending.changes && <p data-adm-private>{pending.changes}</p>}
      <div><button disabled={sourceBusy} onClick={() => void change('source_apply',
        {sha: pending.sha, checksum: pending.sha256, expected_sha: pending.previous},
        'Replace the current source ' + pending.previous + ' with the verified revision ' + pending.sha + '?',
        'Source revision applied.')}>Apply verified revision</button></div>
    </div>}
    {selected && <>
      <Field label="Revision to use">
        <select value={selected.sha} disabled={sourceBusy} onChange={e => setChoice(e.target.value)}>
          {status?.revisions.map(item => <option key={item.sha} value={item.sha}>
            {item.sha}{item.sha === status.head ? ' · current' : ''}{item.approved ? ' · approved' : ''}
          </option>)}
        </select>
      </Field>
      <details>
        <summary>Use an older revision by SHA</summary>
        <div className="fields">
          <Field label="Exact source revision"><input value={older} onChange={e => setOlder(e.target.value)}/></Field>
          <div><button disabled={sourceBusy || !/^[a-f0-9]{40}$/.test(older.trim())} onClick={async () => {
            if (inFlight.current) return;
            inFlight.current = true;
            setWorking(true); setProblem('');
            try {
              const result = await adm<SourceStatus>('source_status', {project: project.id, sha: older.trim()});
              setStatus(result); setChoice(older.trim());
            } catch (error) {setProblem(String(error));}
            finally {inFlight.current = false; setWorking(false);}
          }}>Select revision</button></div>
        </div>
      </details>
      {!selected.approved && <div><button disabled={sourceBusy} onClick={() => void change('source_approve', {sha: selected.sha},
        'Approve dependencies, tests and build commands for the exact source revision ' + selected.sha + '?',
        'Execution approved for this revision.')}>Approve execution</button></div>}
      {actions(selected.sha, selected.approved && !working)}
    </>}
    {working && <p role="status">Working with selected source…</p>}
    {problem && <p className="error" role="alert" data-adm-private>{problem}</p>}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
