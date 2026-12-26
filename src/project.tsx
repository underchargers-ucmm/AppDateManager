import {useEffect, useRef, useState, type ReactNode} from 'react';
import {androidAdapters, blank, commandNames, managedSource, sourceType, sourceTypes, type Project, type SourceType} from './adm';
import {confirmAction} from './action-feedback';
import {ModuleInfo, type Guide} from './module-guide';

export function Field({label, children, wide = false}: {label: string; children: ReactNode; wide?: boolean}) {
  return <label className={wide ? 'wide' : ''}>{label}{children}</label>;
}

export const adapters = {
  custom: 'Custom commands', expo: 'Expo', 'react-native': 'React Native', android: 'Native Android',
  ios: 'Native iOS · configured command', flutter: 'Flutter for Android', web: 'React, Vite, or Next.js',
  rust: 'Rust or Tauri', electron: 'Electron',
};
const editorGuides = {General: 'Project configuration', Pipeline: 'Project pipeline', Environment: 'Project inputs', Android: 'Android configuration',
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
export const platforms = {android: 'Android', ios: 'iOS', desktop: 'Desktop', web: 'Web'};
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
  const [section, setSection] = useState<EditorTab>('General');
  const [invalid, setInvalid] = useState('');
  const flag = (field: HTMLElement, label: string, message: string) => {
    setInvalid(field.getAttribute('name') ?? ''); setProblem(label + ': ' + message);
    field.scrollIntoView({block: 'center'}); field.focus({preventScroll: true});
  };
  const type = sourceType(project);
  const snapshot = type === 'local_folder' || type === 'zip_archive';
  const archive = type === 'git_bundle' || type === 'zip_archive';
  const fixedSource = !!initial && managedSource(initial);
  const targets = project.platforms ?? [];
  const ios = project.adapter === 'ios' || (['expo', 'react-native'].includes(project.adapter) && targets.includes('ios'));
  const android = androidAdapters.has(project.adapter) && (!targets.length || targets.includes('android'));
  const tabs: EditorTab[] = ['General', 'Pipeline', 'Environment', ...(android ? ['Android' as const] : []),
    ...(ios ? ['iOS' as const] : []), ...(project.adapter === 'expo' && !managedSource(project) ? ['Expo Updates' as const] : [])];
  const set = <K extends keyof Project>(key: K, value: Project[K]) => setProject(previous => ({...previous, [key]: value}));
  return <form className="panel editor" data-adm-project-state={submitting ? 'processing' : problem ? 'error' : initial ? 'edit' : 'enrollment'}
    data-adm-source-type={type} aria-busy={submitting || busy} onSubmit={async event => {
    event.preventDefault();
    if (inFlight.current || busy) return;
    inFlight.current = true;
    setProblem(''); setInvalid('');
    const editor = event.currentTarget;
    let saved = false;
    try {
      if (!project.name.trim() || !project.repo.trim()) throw new Error('Enter a project name and source location.');
      for (const [name, label, text] of [['env', 'Public environment variables', env], ['inputs', 'Public inputs', inputs],
        ['recipes', 'Approved terminal recipes', recipes]]) {
        try {JSON.parse(text);}
        catch {return flag(editor.querySelector<HTMLElement>(`[name="${name}"]`)!, label, 'enter valid JSON. Check quotes, commas and braces.');}
      }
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
  }} onInvalidCapture={event => {
    // Replaces the native bubble, which cannot be read once the section scrolls.
    event.preventDefault();
    const field = event.target as HTMLInputElement;
    if (field !== event.currentTarget.querySelector('.project-editor-fields :is(input, select, textarea):invalid')) return;
    flag(field, field.labels?.[0]?.childNodes[0]?.textContent ?? 'Required field', field.validationMessage);
    settled?.(false);
  }}>
    <nav className="tabs" aria-label="Project settings sections">
      {tabs.map(item => <button key={item} type="button" className={section === item ? 'selected' : ''}
        aria-current={section === item || undefined} onClick={event => event.currentTarget.form?.querySelector(`[data-section="${item}"]`)?.scrollIntoView({behavior: 'smooth', block: 'start'})}>{item}</button>)}
    </nav>
    <fieldset className="project-editor-fields" disabled={submitting || busy}
      onWheelCapture={event => {if (event.target === document.activeElement && event.target instanceof HTMLInputElement) event.target.blur();}}
      onScroll={event => {
        const box = event.currentTarget, sections = [...box.querySelectorAll<HTMLElement>('[data-section]')];
        const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 2;
        const current = atEnd ? sections.at(-1) : sections.filter(item => item.offsetTop - box.offsetTop <= box.scrollTop + 60).at(-1);
        if (current) setSection(current.dataset.section as EditorTab);
      }}>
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
      {managedSource(project) ? <label className="toggle wide"><input type="checkbox" checked={project.source_refresh === 'automatic'}
        onChange={e => set('source_refresh', e.target.checked ? 'automatic' : 'manual')}/> Refresh this source automatically</label> : <>
        <label className="toggle wide"><input type="checkbox" checked={project.distribution === 'github-release'}
          onChange={e => set('distribution', e.target.checked ? 'github-release' : 'local')}/> Allow uploads to an existing GitHub draft release</label>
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
      <Field label="Approved terminal recipes (JSON)" wide>
        <textarea name="recipes" aria-invalid={invalid === 'recipes' || undefined} rows={5} spellCheck={false} value={recipes} onChange={e => setRecipes(e.target.value)}
          placeholder='{"typecheck":{"argv":["npm","run","typecheck"],"timeout":180}}'/>
      </Field>
      <label className="toggle wide"><input type="checkbox" checked={project.cache_prepare} onChange={e => set('cache_prepare', e.target.checked)}/> Reuse npm ci output when lockfiles and toolchain match</label>
    </div></section>
    <section className="editor-section" data-section="Environment"><h3>Environment <ModuleInfo topic={editorGuides['Environment']} icon="Environment"/></h3><div className="fields">
      <Field label="Local environment file path" wide><input spellCheck={false} value={project.build_env_file ?? ''}
        onChange={e => set('build_env_file', e.target.value)}/></Field>
      <Field label="Required environment variable names (one per line)" wide>
        <textarea rows={4} spellCheck={false} value={required} onChange={e => setRequired(e.target.value)}/>
      </Field>
      <Field label="Public environment variables (JSON)" wide><textarea name="env" aria-invalid={invalid === 'env' || undefined}
        rows={4} spellCheck={false} value={env} onChange={e => setEnv(e.target.value)}/></Field>
      <Field label="Public inputs and approved options for MCP (JSON)" wide>
        <textarea name="inputs" aria-invalid={invalid === 'inputs' || undefined} rows={4} spellCheck={false} value={inputs}
          onChange={e => setInputs(e.target.value)} placeholder='{"BACKEND_URL":["https://staging.example.com"]}'/>
      </Field>
      <p className="muted wide">Keep secret values on the Accounts page, not here.</p>
    </div></section>
    {tabs.includes('Android') && <section className="editor-section" data-section="Android"><h3>Android <ModuleInfo topic={editorGuides['Android']} icon="Testing"/></h3><div className="fields">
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
    {tabs.includes('Expo Updates') && <section className="editor-section" data-section="Expo Updates"><h3>Expo Updates <ModuleInfo topic={editorGuides['Expo Updates']} icon="Updates"/></h3><div className="fields">
      {Object.entries(otaNames).map(([key, name]) => <Field key={key} label={name}>
        <input spellCheck={false} value={project.ota[key as keyof typeof otaNames]} onChange={e => set('ota', {...project.ota, [key]: e.target.value})}/>
      </Field>)}
      <Field label="Initial rollout (%)"><input type="number" min={1} max={100} value={project.ota.rollout} onChange={e => set('ota', {...project.ota, rollout: e.target.valueAsNumber})}/></Field>
      <label className="toggle wide"><input type="checkbox" checked={project.ota.auto} onChange={e => set('ota', {...project.ota, auto: e.target.checked})}/> Authorize compatible automatic updates to this exact Expo project and channel</label>
      <p className="muted wide">Capture the installed APK from a connected Android device in Builds, App updates. ADM checks the runtime and signing certificate before publishing.</p>
    </div></section>}
    </fieldset>
    {problem && <p className="error" role="alert" data-adm-private>{problem}</p>}
    {submitting && <p role="status">{initial ? 'Saving project…' : 'Verifying source and enrolling project…'}</p>}
    <div className="actions editor-footer">
      {draft !== pristine.current && !submitting && <span className="status queued"><i/>Unsaved changes</span>}
      <button type="button" disabled={submitting || busy} onClick={cancel}>Cancel</button>
      <button className="primary" data-adm-hierarchy="project-submit" disabled={submitting || busy}>
        {submitting ? (initial ? 'Saving…' : 'Enrolling…') : initial ? 'Save project' : 'Enroll project'}
      </button>
    </div>
  </form>;
}
