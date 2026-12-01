import {useState, type ReactNode} from 'react';
import {androidAdapters, blank, commandNames, type Project} from './adm';
import {ModuleInfo, type Guide} from './module-guide';

export function Field({label, children, wide = false}: {label: string; children: ReactNode; wide?: boolean}) {
  return <label className={wide ? 'wide' : ''}>{label}{children}</label>;
}

const adapters = {
  custom: 'Custom commands', expo: 'Expo for Android', 'react-native': 'React Native for Android', android: 'Native Android',
  ios: 'Native iOS · configured command', flutter: 'Flutter for Android', web: 'React, Vite, or Next.js',
  rust: 'Rust or Tauri', electron: 'Electron',
};
const editorGuides = {General: 'Project configuration', Pipeline: 'Project pipeline', Android: 'Android configuration',
  'Expo Updates': 'Expo configuration'} satisfies Record<string, Guide>;
type EditorTab = keyof typeof editorGuides;
const stepTitles = {prepare: 'Prepare dependencies', unit: 'Unit tests', integration: 'Integration tests',
  ui: 'UI tests', build: 'Build override'};
const androidNames = {package: 'Application identifier', sha1: 'Release certificate SHA-1', sha256: 'Release certificate SHA-256',
  keystore: 'Existing keystore path', alias: 'Keystore alias', bundletool: 'Bundletool JAR path',
  avd: 'Android Virtual Device name', serial: 'Emulator serial', maestro: 'Maestro flow or directory'};
const otaNames = {project: 'Expo project UUID', channel: 'Update channel', environment: 'EAS environment', profile: 'Android build profile'};

export function ProjectEditor({initial, save, cancel, busy}: {
  initial?: Project; save: (project: Project) => Promise<void>; cancel: () => void; busy: boolean;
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
  const [tab, setTab] = useState<EditorTab>('General');
  const tabs: EditorTab[] = ['General', 'Pipeline', ...(androidAdapters.has(project.adapter) ? ['Android' as const] : []),
    ...(project.adapter === 'expo' ? ['Expo Updates' as const] : [])];
  const set = <K extends keyof Project>(key: K, value: Project[K]) => setProject(previous => ({...previous, [key]: value}));
  return <form className="panel editor" onSubmit={async event => {
    event.preventDefault();
    try {
      setProblem('');
      const values = Object.fromEntries(commandNames.map(key => [key, commands[key].split('\n').map(x => x.trim()).filter(Boolean)]));
      await save({...project, env: JSON.parse(env), public_inputs: JSON.parse(inputs),
        required_env: required.split('\n').map(x => x.trim()).filter(Boolean), artifacts: paths.split('\n').map(x => x.trim()).filter(Boolean),
        workspace_paths: workspacePaths.split('\n').map(x => x.trim()).filter(Boolean), terminal_recipes: JSON.parse(recipes),
        commands: values as Project['commands']});
    } catch (error) { setProblem(String(error)); }
  }}>
    <div className="tabs" aria-label="Project settings">
      {tabs.map(item => <button key={item} type="button" className={tab === item ? 'selected' : ''} aria-pressed={tab === item}
        onClick={() => setTab(item)}>{item}</button>)}
      <ModuleInfo topic={editorGuides[tab]} icon={tab === 'Android' ? 'Device Lab' : tab === 'Expo Updates' ? 'OTA Updates' : 'Projects'}/>
    </div>
    {tab === 'General' && <div className="fields">
      <Field label="Project name"><input required value={project.name} onChange={e => set('name', e.target.value)}/></Field>
      <Field label="Adapter"><select value={project.adapter} onChange={e => set('adapter', e.target.value)}>
        {Object.entries(adapters).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </select></Field>
      <Field label="GitHub HTTPS URL or local Git path" wide><input required value={project.repo} placeholder="https://github.com/owner/repository" onChange={e => set('repo', e.target.value)}/></Field>
      <Field label="Tracked branch"><input required value={project.branch} onChange={e => set('branch', e.target.value)}/></Field>
      <Field label="Application directory"><input value={project.directory} onChange={e => set('directory', e.target.value)}/></Field>
      <Field label="Approved development file paths (one per line)" wide>
        <textarea rows={3} spellCheck={false} value={workspacePaths} placeholder={'src/\nREADME.md'}
          onChange={e => setWorkspacePaths(e.target.value)}/>
      </Field>
      <Field label="Poll interval (seconds)"><input type="number" min={15} max={86400} value={project.poll_seconds} onChange={e => set('poll_seconds', e.target.valueAsNumber)}/></Field>
      <Field label="Distribution"><select value={project.distribution} onChange={e => set('distribution', e.target.value)}>
        <option value="local">Local artifacts</option><option value="github-release">Existing GitHub draft release</option>
      </select></Field>
      <label className="toggle wide"><input type="checkbox" checked={project.auto} onChange={e => set('auto', e.target.checked)}/> Watch the tracked branch and queue new commits</label>
    </div>}
    {tab === 'Pipeline' && <div className="fields">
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
    </div>}
    {tab === 'Android' && <div className="fields">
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
    </div>}
    {tab === 'Expo Updates' && <div className="fields">
      {Object.entries(otaNames).map(([key, name]) => <Field key={key} label={name}>
        <input spellCheck={false} value={project.ota[key as keyof typeof otaNames]} onChange={e => set('ota', {...project.ota, [key]: e.target.value})}/>
      </Field>)}
      <Field label="Initial rollout (%)"><input type="number" min={1} max={100} value={project.ota.rollout} onChange={e => set('ota', {...project.ota, rollout: e.target.valueAsNumber})}/></Field>
      <label className="toggle wide"><input type="checkbox" checked={project.ota.auto} onChange={e => set('ota', {...project.ota, auto: e.target.checked})}/> Authorize compatible automatic updates to this exact Expo project and channel</label>
      <p className="muted wide">Capture the installed APK from a connected Android device in OTA Updates. ADM checks the runtime and signing certificate before publishing.</p>
    </div>}
    {problem && <p className="error" role="alert">{problem}</p>}
    <div className="actions editor-footer"><button type="button" onClick={cancel}>Cancel</button><button className="primary" disabled={busy}>Save project</button></div>
  </form>;
}
