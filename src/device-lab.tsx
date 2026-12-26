import {confirmAction} from './action-feedback';
import {useEffect, useState, type ReactNode} from 'react';
import {adm, type Project, sentence} from './adm';
import {TestAccounts} from './test-accounts';
import {StandaloneQA} from './standalone-qa';
import {PhysicalDevices} from './physical-devices';
import {Devices} from './devices';
import {ModuleSections, ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';

type Role = 'client' | 'tasker';
type Pair = Record<Role, {avd: string; serial: string}>;
type Run = {id: number; sha: string | null; state: string; detail: string};
type Step = {role: Role; action: string; [key: string]: unknown};
type Evidence = {id: number; kind: string; name: string; sha256: string; summary?: unknown};
type Result = {job: Run; report: {steps: {number: number; started_ms?:number; ended_ms?:number; role: Role; action: string; status: string; error?: string; result?: unknown}[]; simulated: boolean; cleanup: unknown[]} | null; evidence: Evidence[]};
type Identity = Partial<Record<Role, {confirmed_at:number; serial:string}>>;
type GpsSeed = {latitude:number;longitude:number;row:Pair[Role]};
type Inventory = {
  routine_access?: boolean;
  profiles: Record<string,{manufacturer:string;model:string;width:number;height:number;dpi:number;source:string}>;
  networks: Record<string,string[]>; overrides: Role[];
  gps_seed?: Partial<Record<Role,GpsSeed>>; gps_seed_b?: Partial<Record<Role,GpsSeed>>; physical_devices: string[]; enabled: boolean; identities: Identity; network_recovery: Role[]; artifacts: {id: number; sha: string; sha256: string; version_code?: number}[]; runs: Run[]; devices: {serial: string; state: string; virtual: boolean}[]; avds: string[]; images: string[]; pair: Pair | null;
  verification: {name: string; status: string; detail: string}[]};
const roles: Role[] = ['client', 'tasker'];
const defaults: Pair = {client: {avd: '', serial: 'emulator-5554'}, tasker: {avd: '', serial: 'emulator-5556'}};

export function DeviceLab({project, edit, results}: {project: Project; edit: () => void; results: ReactNode}) {
  const [inventory, setInventory] = useState<Inventory>();
  const [pair, setPair] = useState<Pair>(defaults);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [image, setImage] = useState('');
  const [camera, setCamera] = useState('virtualscene');
  const [provisionJob, setProvisionJob] = useState<number>();
  const [error, setError] = useState('');
  const [signing,setSigning] = useState<{status:string;detail:string}>();
  const dirty = JSON.stringify(inventory?.pair) !== JSON.stringify(pair);
  const checkSigning = async () => {
    setBusy(true);setError('');setSigning(undefined);
    try {setSigning(await adm<{status:string;detail:string}>('device_lab_signing',{project:project.id}));}
    catch(err){setError(String(err));}finally{setBusy(false);}
  };
  const confirmIdentity = async (role:Role, confirmed:boolean) => {
    setBusy(true);setError('');
    try {const identities=await adm<Identity>('device_lab_identity',{project:project.id,role,confirmed});setInventory(old=>old?{...old,identities}:old);}
    catch(err){setError(String(err));}finally{setBusy(false);}
  };
  useEffect(() => {
    let live = true;
    setBusy(true);
    adm<Inventory>('device_lab_inventory', {project: project.id}).then(value => {
      if (live) {setInventory(value); setPair(value.pair ?? defaults);}
    }).catch(err => {if (live) setError(String(err));}).finally(() => {if (live) setBusy(false);});
    return () => {live = false;};
  }, [project.id]);
  const refresh = async () => {
    setBusy(true); setError(''); setMessage('');
    try {
      const value = await adm<Inventory>('device_lab_inventory', {project: project.id});
      setInventory(value);
      if (value.pair && !inventory?.pair) setPair(value.pair);
    }
    catch (err) {setError(String(err));} finally {setBusy(false);}
  };
  useEffect(() => {
    if (!provisionJob) return;
    let stopped = false, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await adm<Run>('job_status', {id: provisionJob});
        if (stopped) return;
        if (terminal.has(result.state)) {
          if (result.state === 'success') {
            const value = await adm<Inventory>('device_lab_inventory', {project: project.id});
            if (!stopped) {setInventory(value); setPair(value.pair ?? defaults); setMessage(result.detail);}
          } else setError(result.detail);
          if (!stopped) setProvisionJob(undefined);
          return;
        }
      } catch (err) {if (!stopped) setError(String(err));}
      if (!stopped) timer = setTimeout(poll, 1500);
    };
    void poll();
    return () => {stopped = true; clearTimeout(timer);};
  }, [provisionJob, project.id]);
  const provision = async () => {
    setBusy(true); setError(''); setMessage('');
    try {
      const id = await adm<number>('queue', {project: project.id, kind: 'provision_emulators', image, camera});
      setProvisionJob(id);
    } catch (err) {setError(String(err));}
    finally {setBusy(false);}
  };
  const save = async () => {
    setBusy(true); setError(''); setMessage('');
    try {const saved = await adm<Pair>('device_lab_save_pair', {project: project.id, pair}); setPair(saved); setInventory(await adm<Inventory>('device_lab_inventory', {project: project.id})); setMessage('Assignments saved locally.');}
    catch (err) {setError(String(err));} finally {setBusy(false);}
  };
  const overview = <>
    <section className="panel">
      <div className="section-heading"><div><ModuleTitle topic="Android verification" icon="Shield"/><small>{project.name} · Current fetched source and local build receipts</small></div>
        <div className="actions"><button onClick={edit}>Project settings</button><button disabled={busy} onClick={() => void refresh()}>Refresh checks</button></div></div>
      {busy && <p role="status">Checking local Android tools…</p>}
      <div className="table-scroll"><table><thead><tr><th>Requirement</th><th>Status</th><th>Evidence / next action</th></tr></thead><tbody>
        {inventory?.verification.map(row => <tr key={row.name}><td>{row.name}</td><td><span className={'status ' + (row.status === 'passed' ? 'success' : row.status === 'blocked' ? 'failed' : 'uncertain')}><i/>{sentence(row.status)}</span></td><td>{row.detail}</td></tr>)}
      </tbody></table></div>
      <small>Passed artifact checks refer to recorded successful builds of the fetched SHA, not a new inspection of the APK file. Backend verification remains independent.</small>
      <div className="setting-row"><div><b>Production signing preflight</b><small>Compare the existing local keystore alias to the independently verified release certificate pins; passwords stay in Keychain.</small>{signing&&<small role="status">{signing.status}: {signing.detail}</small>}</div><button disabled={busy} onClick={()=>void checkSigning()}>Check local keystore</button></div>
    </section>
    <section className="panel"><ModuleTitle topic="Connected devices" icon="Phone"/>
      {inventory?.devices.length ? inventory.devices.map(d => <div className="project-row" key={d.serial}><b>{d.serial}</b><small>{d.virtual ? 'Virtual' : 'Physical'} · {d.state}</small></div>) : <p>No devices detected.</p>}
      <small>Virtual GPS and offline simulation are never physical GPS or carrier-network evidence.</small>
    </section>
  </>;
  const pairedDevices = <>
    <section className="panel"><ModuleTitle topic="Emulator pair" icon="Testing"/>
      <p>Use an installed system image to create a pair, or assign existing test devices below.</p>
      {inventory && !inventory.pair && <div className="actions device-pair-controls">
        <label>Installed Android image<select value={image} onChange={e => setImage(e.target.value)}>
          <option value="">Choose system image</option>{inventory.images.map(item => <option key={item}>{item}</option>)}
        </select></label>
        <label>Simulated rear camera<select value={camera} onChange={e => setCamera(e.target.value)}>
          <option value="virtualscene">Virtual scene</option><option value="emulated">Emulated camera</option><option value="none">Disabled</option>
        </select></label>
        <button disabled={busy || !!provisionJob || !image} onClick={() => void provision()}>Create Client and Tasker AVDs</button>
        {provisionJob && <small>Provisioning job #{provisionJob}</small>}
      </div>}
      <div className="lab-grid">{roles.map(role => {
        const device = inventory?.devices.find(d => d.serial === pair[role].serial);
        return <div className="lab-device" key={role}>
          <div className="device-title"><span className="item-icon"><NavIcon label="Phone" size={17}/></span>
            <h3>{role === 'client' ? 'Client' : 'Tasker'}</h3></div>
          <small>{device?.state ?? 'Not detected'} · {pair[role].serial}</small>
          <label>Virtual device<select value={pair[role].avd} disabled={busy} onChange={e => setPair(p => ({...p, [role]: {...p[role], avd: e.target.value}}))}>
            <option value="">Physical test phone (no AVD)</option>{Array.from(new Set([...(inventory?.avds ?? []), ...(pair[role].avd ? [pair[role].avd] : [])])).map(avd => <option key={avd}>{avd}</option>)}
          </select></label>
          <label>ADB device serial<input value={pair[role].serial} disabled={busy} onChange={e => setPair(p => ({...p, [role]: {...p[role], serial: e.target.value}}))}/></label>
          <label className="toggle"><input type="checkbox" disabled={busy||dirty||!inventory?.pair} checked={Boolean(!dirty&&inventory?.identities?.[role]?.serial===pair[role].serial)} onChange={e=>void confirmIdentity(role,e.target.checked)}/> Dedicated Google identity manually confirmed</label>
        </div>;
      })}</div>
      <button className="primary" disabled={busy || !inventory || !pair.client.serial || !pair.tasker.serial} onClick={() => void save()}>Save assignments</button>
      <small>Identity confirmation is local operator attestation, not verification by Google. Assignment changes clear confirmation and authorization.</small>
    </section>
    {inventory && <AutomationPanel project={project} inventory={inventory} refresh={refresh} dirty={dirty}/>}
  </>;

  return <>
    {error && <p className="banner error" role="alert">{error}</p>}
    {message && <p className="banner notice" role="status">{message}</p>}
    <ModuleSections label="Testing sections" sections={[
      {label: 'Devices', icon: 'Monitor', content: <><Devices key={project.id} project={project}/>
        <section className="panel" aria-label="Latest results"><h2>Latest results</h2>{results}</section></>},
      {label: 'Test pair', icon: 'Testing', content: pairedDevices},
      {label: 'Physical devices', icon: 'Phone', content: inventory
        ? <PhysicalDevices project={project} inventory={inventory} refresh={refresh}/>
        : <section className="panel"><p>Refresh Android verification to discover connected devices.</p></section>},
      {label: 'Test accounts', icon: 'Users', content:
        <TestAccounts project={project.id} paired={Boolean(inventory?.pair) && !dirty} refreshDevices={refresh}/>},
      {label: 'Installed apps', icon: 'Phone', content: <StandaloneQA project={project}/>},
      {label: 'Checks', icon: 'Shield', content: overview},
    ]}/>
  </>;
}


const defaultPlan: Step[] = [{role:'client',action:'launch'},{role:'tasker',action:'launch'},{role:'client',action:'screenshot'},{role:'tasker',action:'screenshot'}];
const terminal = new Set(['success','failed','cancelled','skipped','uncertain']);
const noApk = new Set(['display_layout','display_insets','display_state','display_reset','display_custom','display_profile','font_scale','network_state','boot','stop','restart','wait','online','gallery_list','gallery_add','gallery_remove','rotate','gps_seed_clear']);

function AutomationPanel({project, inventory, refresh, dirty}: {project: Project; inventory: Inventory; refresh: () => Promise<void>; dirty:boolean}) {
  const [artifact, setArtifact] = useState<number | ''>('');
  const [role,setRole] = useState<Role>('client');
  const [source,setSource] = useState(JSON.stringify(defaultPlan,null,2));
  const [job,setJob] = useState<number | null>(null);
  const [result,setResult] = useState<Result>();
  const [screens,setScreens] = useState<Partial<Record<Role,{src:string;name:string;sha256:string}>>>({});
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [selector,setSelector] = useState('');
  const [text,setText] = useState('');
  const [lat,setLat] = useState(() => String(inventory.gps_seed?.client?.latitude ?? inventory.gps_seed?.tasker?.latitude ?? 14.5995));
  const [lng,setLng] = useState(() => String(inventory.gps_seed?.client?.longitude ?? inventory.gps_seed?.tasker?.longitude ?? 120.9842));
  const validGps = Boolean(lat.trim() && lng.trim()) && Number.isFinite(Number(lat)) && Number.isFinite(Number(lng)) && Math.abs(Number(lat)) <= 90 && Math.abs(Number(lng)) <= 180;
  const running = job !== null && (result?.job.id !== job || !terminal.has(result?.job.state ?? ''));
  useEffect(() => {
    if (job === null) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const value = await adm<Result>('device_lab_result',{project:project.id,job});
        if (!live) return;
        setResult(value);
        if (!terminal.has(value.job.state)) timer=setTimeout(poll,1200);
        else void refresh();
      } catch (e) {
        if (live) {setError(String(e)); timer=setTimeout(poll,2500);}
      }
    };
    void poll();
    return () => {live=false;clearTimeout(timer);};
  },[job,project.id]);

  const authorize = async (enabled:boolean) => {
    if(enabled && !await confirmAction('Authorize ADM and explicitly granted MCP tools to control only these two dedicated test devices and capture test-app evidence? Do not use personal accounts or real customer data.')) return;
    setBusy(true);setError('');
    try {await adm('device_lab_enable',{project:project.id,enabled});if(!enabled)setScreens({});await refresh();}
    catch(e){setError(String(e));}finally{setBusy(false);}
  };
  const submit = async (steps:Step[]) => {
    setError('');
    if(!Array.isArray(steps)||!steps.length||steps.some(s=>!s||typeof s!=='object'||typeof s.action!=='string')){setError('Enter a nonempty scenario array.');return;}
    const needsApk=steps.some(step=>!noApk.has(step.action));
    if(needsApk && !artifact){setError('Select the exact previously verified APK. Testing builds no new APK.');return;}
    const removes = steps.filter(step => step.action === 'gallery_remove').length;
    const confirmation = removes ? 'Remove ' + removes + ' named ADM test fixture(s) from the assigned emulator?'
      : 'Run ' + steps.length + ' step(s) on the assigned test devices? This may interact with the configured app and its backend. Use synthetic accounts only.';
    const routine = inventory.routine_access && steps.every(({action}) =>
      ['boot','stop','restart','wait','rotate','display_layout','display_insets','display_state','display_reset',
       'display_profile','display_custom','font_scale','install','launch','relaunch','assert_app_foreground','screenshot','crashes'].includes(action));
    if (!routine && !await confirmAction(confirmation)) return;
    setBusy(true);setScreens({});setResult(undefined);
    try{const id=await adm<number>('queue',{project:project.id,kind:'device_lab',steps,artifact:needsApk?artifact:undefined,approved:true});setJob(id);}
    catch(e){setError(String(e));}finally{setBusy(false);}
  };
  const runJson=()=>{try{const parsed=JSON.parse(source);void submit(parsed);}catch{setError('Scenario is not valid JSON.');}};
  const pairAction=(action:string)=>void submit(roles.map(role=>({role,action})));
  const one=(action:string,fields:Record<string,unknown>={})=>void submit([{role,action,...fields}]);
  const disabled=busy||running||dirty||!inventory.enabled||!inventory.pair;
  const loadCapture=async(e:Evidence)=>{
    if(job===null||!inventory.enabled||running)return;
    const target:Role|undefined=e.name.endsWith('-client.png')?'client':e.name.endsWith('-tasker.png')?'tasker':undefined;
    if(!target){setError('Cannot identify captured device.');return;}
    try {const data=await adm<string>('device_lab_screen',{project:project.id,job,artifact:e.id});setScreens(old=>({...old,[target]:{src:'data:image/png;base64,'+data,name:e.name,sha256:e.sha256}}));}
    catch(err){setError(String(err));}
  };
  return <section className="panel lab-automation">
    <div className="section-heading"><div><ModuleTitle topic="Device automation" icon="Testing"/><small>{project.name}</small></div>
      <button disabled={busy||running||dirty||!inventory.pair} onClick={()=>void authorize(!inventory.enabled)}>{inventory.enabled?'Disable automation':'Authorize test devices'}</button></div>
    {!inventory.enabled&&<p>Pair and authorize dedicated devices locally before running any device action. Remote tools cannot grant themselves access.</p>}
    {inventory.network_recovery.length>0&&<p className="error">Network recovery required on {inventory.network_recovery.join(', ')}. Boot the original AVD if needed and use Restore network before other tests.</p>}
    {error&&<p className="error" role="alert">{error}</p>}
    <label>Exact signed APK<select value={artifact} disabled={busy||running} onChange={e=>setArtifact(e.target.value?Number(e.target.value):'')}>
      <option value="">Select recorded APK</option>{inventory.artifacts.map(a=><option value={a.id} key={a.id}>#{a.id} · {a.sha.slice(0,12)} · v{a.version_code??'?'}</option>)}
    </select></label>
    {!inventory.artifacts.length&&<small>No verified APK is recorded for this project. Boot/device checks work now; app tests require an existing signed artifact.</small>}
    <div className="control-group"><h3>Both devices</h3><div className="actions">
      {['boot','install','launch','screenshot','crashes','stop'].map(action=><button key={action} disabled={disabled||(['boot','stop'].includes(action)&&!!inventory.pair&&roles.some(r=>!inventory.pair?.[r].avd))} onClick={()=>pairAction(action)}>{action==='boot'?'Start both AVDs':action==='stop'?'Stop both AVDs':action[0].toUpperCase()+action.slice(1)+' both'}</button>)}
    </div></div>
    <div className="control-group"><label>Control target<select value={role} onChange={e=>setRole(e.target.value as Role)} disabled={running}><option value="client">Client · Device 01</option><option value="tasker">Tasker · Device 02</option></select></label>
    <div className="actions">
      {['boot','stop','restart','install','launch','relaunch','assert_app_foreground','back','screenshot','hierarchy','crashes','maestro'].map(action=><button key={action} disabled={disabled||(['boot','stop','restart'].includes(action)&&!inventory.pair?.[role].avd)} onClick={()=>one(action)}>{action === 'assert_app_foreground' ? 'Check foreground app' : action === 'maestro' ? 'Run Maestro' : action[0].toUpperCase() + action.slice(1)}</button>)}
    </div></div>
    {inventory.pair?.[role].avd && inventory.profiles && <Diagnostics key={project.id+role} project={project.id} role={role} inventory={inventory} disabled={disabled} apk={!!artifact} submit={submit}/>}
    <details className="control-section"><summary>Network, rotation, and test media</summary>
    <div className="actions">
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>void submit([{role,action:'offline'},{role,action:'wait',seconds:5},{role,action:'online'}])}>5s offline test</button>
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>one('online')}>Restore network</button>
      <button disabled={disabled} onClick={()=>one('logcat',{limit:100,level:'W'})}>Collect app warnings</button>
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>one('rotate',{orientation:'portrait'})}>Portrait</button>
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>one('rotate',{orientation:'landscape'})}>Landscape</button>
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>one('rotate',{orientation:'auto'})}>Automatic rotation</button>
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>one('gallery_add',{fixture:'color-bars'})}>Add gallery fixture</button>
      <button disabled={disabled||!inventory.pair?.[role].avd} onClick={()=>one('gallery_list')}>List gallery fixtures</button>
    </div></details>
    <details className="control-section"><summary>UI interaction and simulated GPS</summary>
    <div className="lab-grid">
      <div className="lab-device"><label>Exact view label / ID<input value={selector} onChange={e=>setSelector(e.target.value)} maxLength={160}/></label>
        <div className="actions"><button disabled={disabled||!selector} onClick={()=>one('find',{selector})}>Assert view</button><button disabled={disabled||!selector} onClick={()=>one('tap_view',{selector})}>Tap view</button>
        <button disabled={disabled||!selector} onClick={()=>one('wait_view',{selector,seconds:15})}>Wait for view (15s)</button>
        <button disabled={disabled||!selector} onClick={()=>one('wait_absent',{selector,seconds:15})}>Wait until absent (15s)</button></div>
        <label>Synthetic text (never credentials)<input value={text} onChange={e=>setText(e.target.value)} maxLength={120}/></label>
        <button disabled={disabled||!text} onClick={()=>one('text',{text})}>Type test text</button>
      </div>
      <div className="lab-device"><label>Simulated latitude<input type="number" value={lat} onChange={e=>setLat(e.target.value)} /></label>
        <label>Simulated longitude<input type="number" value={lng} onChange={e=>setLng(e.target.value)}/></label>
        <button disabled={disabled||!inventory.pair?.[role].avd||!validGps} onClick={()=>one('gps',{latitude:Number(lat),longitude:Number(lng)})}>Set emulator GPS once</button>
        <GpsPresets key={role} role={role} inventory={inventory} disabled={disabled||!inventory.pair?.[role].avd} hasApk={Boolean(artifact)} submit={submit}/>
      </div>
    </div></details>
    <details className="control-section"><summary>Screen previews</summary>
    <div className="control-group">
    <ModuleTitle topic="Screen previews" icon="Monitor" level={3}>Screen previews</ModuleTitle>
    <p>Open a 60-second read-only scrcpy window for the selected dedicated emulator. It is local-only, shows the whole emulator, and is not recorded or sent to MCP. Install scrcpy with Homebrew if it is missing.</p>
    <button disabled={disabled||!artifact||!inventory.pair?.[role].avd} onClick={async()=>{
      if(!await confirmAction('Show this dedicated test emulator locally for 60 seconds? Never use personal accounts or sensitive data.'))return;
      setBusy(true);setError('');setResult(undefined);setScreens({});
      try{setJob(await adm<number>('device_lab_local_mirror',{project:project.id,role,artifact,seconds:60,approved:true}));}catch(e){setError(String(e));}finally{setBusy(false);}
    }}>Open continuous video</button>
    <ContinuousVideo project={project} artifact={artifact} disabled={disabled}/>
    <LivePreview project={project} artifact={artifact} role={role} disabled={disabled}/>
    </div></details>
    <details className="control-section"><summary>Runtime permissions</summary>
    <div className="actions">{['camera','microphone','location','notifications'].map(permission=><div key={permission} className="lab-permission"><small>{permission}</small><button disabled={disabled} onClick={()=>one('permission',{permission,granted:true})}>Grant</button><button disabled={disabled} onClick={()=>one('permission',{permission,granted:false})}>Revoke</button></div>)}</div>
    </details>
    <div className="control-group">
    <ModuleTitle topic="Paired scenario" icon="Shield" level={3}>Paired regression scenario</ModuleTitle><div className="actions"><button disabled={busy||running} onClick={()=>setSource(JSON.stringify(roles.map(role=>({role,action:'boot'})),null,2))}>Boot both preset</button><button disabled={busy||running} onClick={()=>setSource(JSON.stringify(['install','launch','screenshot'].flatMap(action=>roles.map(role=>({role,action}))),null,2))}>Install and launch preset</button><button disabled={busy||running} onClick={()=>setSource(JSON.stringify(['maestro','screenshot'].flatMap(action=>roles.map(role=>({role,action}))),null,2))}>Maestro preset</button></div><small>Alternate roles to test a real shared backend. Supports tap (x,y), swipe (x,y,x2,y2,duration_ms), wait (seconds), find, tap_view, offline/online and the controls above. Offline state is restored at the end of the run.</small>
    <textarea className="lab-plan" aria-label="Scenario plan" rows={8} value={source} onChange={e=>setSource(e.target.value)} spellCheck={false}/>
    <div className="actions"><button className="primary" disabled={disabled} onClick={runJson}>Run scenario</button>
      <button disabled={!running||busy} onClick={()=>void adm('cancel',{id:job}).catch(e=>setError(String(e)))}>Cancel run</button>
      <button disabled={running||busy} onClick={()=>void refresh()}>Refresh inventory</button></div>
    </div>
    <div className="control-group"><label>Previous runs<select value={job??''} disabled={running||busy} onChange={e=>{setScreens({});setResult(undefined);setJob(e.target.value?Number(e.target.value):null);}}>
      <option value="">Select a run</option>{Array.from(new Map([...(job!==null&&!inventory.runs.some(r=>r.id===job)?[{id:job,sha:null,state:result?.job.state??'queued',detail:''}]:[]),...inventory.runs].map(r=>[r.id,r])).values()).map(r=><option key={r.id} value={r.id}>#{r.id} · {r.state} {r.sha?.slice(0,8)}</option>)}</select></label>
    {job!==null&&<p role="status">Run #{job} · {result?.job.state??'queued'} {result?.job.detail??''}</p>}
    {result?.report&&<><small>{result.report.simulated?'Contains simulated inputs; not physical acceptance.':'No simulated inputs reported.'}</small>
      <div className="table-scroll"><table><thead><tr><th>Step</th><th>Device</th><th>Action</th><th>Result</th></tr></thead><tbody>{result.report.steps.map(s=><tr key={s.number}><td>{s.number} {s.started_ms && <small>{new Date(s.started_ms).toLocaleTimeString()} · {(s.ended_ms??s.started_ms)-s.started_ms} ms</small>}</td><td>{s.role}</td><td>{s.action}</td><td>{s.status}{s.error?' · '+s.error:''}{s.result != null && <details><summary>Receipt</summary><pre>{JSON.stringify(s.result,null,2)}</pre></details>}</td></tr>)}</tbody></table></div></>}
    {result?.report && inventory.enabled && <RuntimeEvents key={role+job} result={result} role={role}/>}
    {result?.evidence.map(e=><div className="project-row" key={e.id}><small>{e.name}</small>{e.kind==='lab-screen'?<button disabled={!inventory.enabled} onClick={()=>void loadCapture(e)}>View screenshot</button>:<small>{JSON.stringify(e.summary??{})}</small>}</div>)}
    {inventory.enabled&&<div className="lab-grid">{roles.map(r=><div className="lab-device" key={r}><h3>{r==='client'?'Client · Device 01':'Tasker · Device 02'}</h3>{screens[r]?<><img className="lab-screen" src={screens[r]!.src} alt={r+' captured application screen'} onClick={e=>{
      if(disabled||!artifact||!screens[r])return;
      const rect=e.currentTarget.getBoundingClientRect(), w=e.currentTarget.naturalWidth,h=e.currentTarget.naturalHeight;
      if(!w||!h||!rect.width||!rect.height)return;
      const x=Math.min(w-1,Math.max(0,Math.floor((e.clientX-rect.left)*w/rect.width))),y=Math.min(h-1,Math.max(0,Math.floor((e.clientY-rect.top)*h/rect.height)));
      void submit([{role:r,action:'tap_verified',x,y,screen_sha256:screens[r]!.sha256},{role:r,action:'screenshot'}]);
    }}/><small>{screens[r]!.name} · click to request a verified tap and a new snapshot. Changed frames are rejected. Not live video.</small></>:<small>Open a screenshot from this run to compare device screens.</small>}</div>)}</div>}
    <small>Use dedicated test accounts. Screenshots are available only through locally scoped evidence access.</small>
    </div>
  </section>;
}


function LivePreview({project,artifact,role,disabled}:{project:Project;artifact:number|'';role:Role;disabled:boolean}){
  const [enabled,setEnabled]=useState(false);
  const [job,setJob]=useState<number|null>(null);
  const [frame,setFrame]=useState('');
  const [error,setError]=useState('');
  useEffect(()=>{void adm<{enabled:boolean}>('device_lab_preview_status',{project:project.id}).then(r=>setEnabled(r.enabled)).catch(e=>setError(String(e)));},[project.id]);
  useEffect(()=>{
    if(job===null)return;
    let active=true;let timer:ReturnType<typeof setTimeout>;
    const poll=async()=>{try{
      const status=await adm<{state:string}>('job_status',{id:job});
      if(!active)return;
      if(!['queued','running','publishing'].includes(status.state)){setJob(null);setFrame('');return;}
      if(status.state==='running'){
        const data=await adm<{png:string}>('device_lab_live_frame',{project:project.id,job});
        if(active)setFrame('data:image/png;base64,'+data.png);
      }
    }catch(e){if(active){setFrame('');setError(String(e));}}
    if(active)timer=setTimeout(poll,1000);};
    void poll();
    return()=>{active=false;clearTimeout(timer);};
  },[job,project.id]);
  const authorize=async(next:boolean)=>{
    if(next&&!await confirmAction('Allow scoped AI access to ephemeral frames of this dedicated app? Do not display sensitive data.'))return;
    try{await adm('device_lab_preview_consent',{project:project.id,enabled:next,approved:true});setEnabled(next);if(!next)setFrame('');}catch(e){setError(String(e));}
  };
  return <div><h3>Remote live preview</h3><p>Bounded 60-second preview; newest frame only. AI clients poll the scoped MCP tool. No retained video.</p>
    <button onClick={()=>void authorize(!enabled)}>{enabled?'Revoke remote frames':'Authorize remote frames'}</button>
    <button disabled={disabled||!enabled||!artifact||job!==null} onClick={async()=>{try{setError('');setJob(await adm<number>('queue',{project:project.id,kind:'device_lab',artifact,approved:true,steps:[{role,action:'remote_preview',seconds:60}]}));}catch(e){setError(String(e));}}}>Start live preview</button>
    {job!==null&&<button onClick={()=>void adm('cancel',{id:job}).catch(e=>setError(String(e)))}>Stop preview</button>}
    {frame&&enabled&&<img className="lab-screen" alt="Latest authorized live emulator frame" src={frame}/>}
    {error&&<p role="status">{error}</p>}
  </div>;
}


type StreamRole={state:string;frames?:number;error?:string;frame_age_seconds?:number};
type VideoStatus={job:number;state:string;roles:Partial<Record<Role,StreamRole>>;urls?:Partial<Record<Role,string>>;last_input?:{id:string;status:string}|null};
function ContinuousVideo({project,artifact,disabled}:{project:Project;artifact:number|'';disabled:boolean}){
  const [enabled,setEnabled]=useState(false);const [job,setJob]=useState<number|null>(null);
  const [status,setStatus]=useState<VideoStatus>();const [error,setError]=useState('');
  const [selected,setSelected]=useState<Role[]>(['client','tasker']);const [starting,setStarting]=useState(false);
  const [lastReceipt,setLastReceipt]=useState('');
  useEffect(()=>{void adm<{enabled:boolean}>('device_lab_preview_status',{project:project.id}).then(v=>setEnabled(v.enabled)).catch(e=>setError(String(e)));},[project.id]);
  useEffect(()=>{
    if(job===null)return;let active=true;let timer:ReturnType<typeof setTimeout>;
    const poll=async()=>{
      try{
        const state=await adm<{state:string}>('job_status',{id:job});
        if(!active)return;
        if(!['queued','running','publishing'].includes(state.state)){setStatus(undefined);setJob(null);setError('Video session '+state.state+'. Inspect job evidence.');return;}
        if(state.state==='running'){
          const value=await adm<VideoStatus>('device_video_status',{project:project.id,job,viewer:true});
          if(active){setStatus(value);setError('');}
        }
      }catch(e){if(active){setStatus(undefined);setError(String(e));}}
      if(active)timer=setTimeout(poll,700);
    };void poll();
    return()=>{active=false;clearTimeout(timer);};
  },[project.id,job]);
  const control=async(role:Role,operation:string,fields:Record<string,number>={})=>{
    if(job===null)return;
    try{const receipt=await adm<{id:string}>('device_video_control',{project:project.id,job,role,operation,fields,approved:true});setLastReceipt(receipt.id);setError('');}catch(e){setError(String(e));}
  };
  return <div><h3>Continuous video · Client / Tasker</h3>
    <p>Continuous H.264 capture → 12 FPS MJPEG target. Loopback-only, no video recordings. Install FFmpeg locally. A remote viewer needs a separately authorized secure tunnel; MCP manages the session, not the video bytes. Dedicated test accounts only.</p>
    <button onClick={async()=>{try{if(!enabled&&!await confirmAction('Authorize continuous video and scoped remote viewer access for dedicated test emulators only?'))return;await adm('device_lab_preview_consent',{project:project.id,enabled:!enabled,approved:true});setEnabled(!enabled);if(enabled)setStatus(undefined);}catch(e){setError(String(e));}}}>{enabled?'Revoke live sharing':'Authorize live sharing'}</button>
    {roles.map(r=><label key={r}><input type="checkbox" checked={selected.includes(r)} disabled={job!==null||starting} onChange={e=>setSelected(old=>e.target.checked?[...old,r]:old.filter(x=>x!==r))}/>{r}</label>)}
    <button disabled={disabled||!enabled||!artifact||!selected.length||job!==null||starting} onClick={async()=>{
      if(!await confirmAction('Start continuous video of the selected verified dedicated app screens for 120 seconds?'))return;
      setStarting(true);setError('');setStatus(undefined);
      try{setJob(await adm<number>('queue',{project:project.id,kind:'device_lab',artifact,approved:true,steps:selected.map(role=>({role,action:'continuous_video',seconds:120}))}));}catch(e){setError(String(e));}finally{setStarting(false);}
    }}>Start video</button>
    {job!==null&&<button onClick={()=>void adm('cancel',{id:job}).catch(e=>setError(String(e)))}>Stop all</button>}
    {job!==null&&<p>Job #{job} · {status?.state||'queued / starting'}</p>}
    {error&&<p role="status">{error}</p>}
    {status?.last_input&&lastReceipt===status.last_input.id&&<small>Interaction {status.last_input.status}</small>}
    <div className="lab-grid">{roles.filter(r=>status?.roles[r]).map(r=>{
      const state=status?.roles[r],url=status?.urls?.[r];return <div className="lab-device" key={r}>
        <h4>{r} · {state?.state} · {state?.frames??0} frames</h4>
        {state?.error&&<small>{state.error}</small>}
        {enabled&&state?.state==='streaming'&&url&&<img className="lab-screen" alt={r+' continuous app video'} src={url} referrerPolicy="no-referrer" onClick={e=>{
          const rect=e.currentTarget.getBoundingClientRect();if(!rect.width||!rect.height)return;
          const coord=(v:number)=>Math.max(0,Math.min(10000,Math.round(v*10000)));
          void control(r,'tap',{x:coord((e.clientX-rect.left)/rect.width),y:coord((e.clientY-rect.top)/rect.height)});
        }}/>}
        <div className="actions"><button onClick={()=>void control(r,'stop')}>Stop</button><button onClick={()=>void control(r,'restart')}>Restart</button><button disabled={state?.state!=='streaming'} onClick={()=>void control(r,'back')}>Back</button></div>
      </div>;
    })}</div>
  </div>;
}

function GpsPresets({role,inventory,disabled,hasApk,submit}: {role:Role;inventory:Inventory;disabled:boolean;hasApk:boolean;submit:(steps:Step[])=>Promise<void>}) {
  const a=inventory.gps_seed?.[role], b=inventory.gps_seed_b?.[role];
  const [draft,setDraft]=useState({a:{latitude:String(a?.latitude??''),longitude:String(a?.longitude??'')},b:{latitude:String(b?.latitude??''),longitude:String(b?.longitude??'')}});
  const [delay,setDelay]=useState(3);
  const valid=(slot:'a'|'b')=>Boolean(draft[slot].latitude.trim()&&draft[slot].longitude.trim())&&Number.isFinite(Number(draft[slot].latitude))&&Number.isFinite(Number(draft[slot].longitude))&&Math.abs(Number(draft[slot].latitude))<=90&&Math.abs(Number(draft[slot].longitude))<=180;
  const run=(action:string,fields:Record<string,unknown>={})=>void submit([{role,action,...fields}]);
  const route=()=>{
    if(!a||!b)return;
    const points=Array.from({length:11},(_,i)=>({latitude:a.latitude+(b.latitude-a.latitude)*i/10,longitude:a.longitude+(b.longitude-a.longitude)*i/10,seconds:i===10?0:delay}));
    run('gps_route',{points});
  };
  return <div className="control-group">
    <h3>GPS presets · {role==='client'?'Client':'Tasker'}</h3>
    <small>Choose a control target above to edit its independent presets. Location A is restored on ADM boot/restart; applying B does not overwrite A.</small>
    {(['a','b'] as const).map(slot=>{
      const saved=slot==='a'?a:b;
      return <div className="lab-device" key={slot}>
        <h4>{slot==='a'?'Location A · Pickup / start':'Location B · Drop-off / destination'}</h4>
        <small>{saved?`Saved: ${saved.latitude}, ${saved.longitude}`:'Not saved'}</small>
        <label>Latitude<input type="number" step="any" value={draft[slot].latitude} onChange={e=>setDraft(old=>({...old,[slot]:{...old[slot],latitude:e.target.value}}))}/></label>
        <label>Longitude<input type="number" step="any" value={draft[slot].longitude} onChange={e=>setDraft(old=>({...old,[slot]:{...old[slot],longitude:e.target.value}}))}/></label>
        <div className="actions">
          <button disabled={disabled||!hasApk||!valid(slot)} onClick={()=>run(slot==='a'?'gps_seed':'gps_seed_b',{latitude:Number(draft[slot].latitude),longitude:Number(draft[slot].longitude)})}>Save &amp; apply {slot.toUpperCase()}</button>
          <button disabled={disabled||!hasApk||!saved} onClick={()=>run('gps_seed_apply',{slot})}>Apply saved {slot.toUpperCase()}</button>
        </div>
      </div>;
    })}
    <label>Simulated travel duration<select value={delay} onChange={e=>setDelay(Number(e.target.value))}>{[1,2,3,5,10].map(v=><option key={v} value={v}>{v*10} seconds</option>)}</select></label>
    <div className="actions">
      <button disabled={disabled||!hasApk||!a||!b||(a.latitude===b.latitude&&a.longitude===b.longitude)} onClick={route}>Simulate A → B</button>
      <button disabled={disabled||(!a&&!b)} onClick={()=>run('gps_seed_clear')}>Clear both presets for {role}</button>
    </div>
    <small>Route uses synthetic straight-line points, not road directions. Save both locations first. No background polling; physical phones are excluded.</small>
  </div>;
}

function Diagnostics({project,role,inventory,disabled,apk,submit}: {
  project:string;
  role:Role; inventory:Inventory; disabled:boolean; apk:boolean; submit:(steps:Step[])=>Promise<void>
}) {
  const [profile,setProfile] = useState('redmi-note-13');
  const [orientation,setOrientation] = useState('portrait');
  const [cutout,setCutout] = useState('keep');
  const [probe,setProbe] = useState('speed_test');
  const [history,setHistory] = useState('');
  const [network,setNetwork] = useState('slow');
  const [values,setValues] = useState({width:1080,height:2400,dpi:440,percent:115,up:256,down:1024,minimum:50,maximum:200,seconds:10,latency:150,variation:50,asu:10,cycles:2,offline_seconds:3,online_seconds:5});
  const {width,height,dpi,percent,up,down,minimum,maximum,seconds} = values;
  const field = (key:keyof typeof values,label:string) => <label>{label}
    <input type="number" style={{width:'7em'}} value={values[key]} onChange={e=>setValues({...values,[key]:Number(e.target.value)})}/>
  </label>;
  const step = (action:string,args={}) => ({role,action,...args});
  const run = (...steps:Step[]) => void submit(steps);
  const spec = inventory.profiles[profile];
  const shape = network==='custom' ? step('network_custom',{up,down,minimum,maximum})
    : network==='jitter' ? step('jitter',{latency:values.latency,variation:values.variation})
    : network==='gsm_signal' ? step('gsm_signal',{asu:values.asu})
    : network==='intermittent' ? step('intermittent',{cycles:values.cycles,offline_seconds:values.offline_seconds,online_seconds:values.online_seconds})
    : network==='offline' ? step('offline') : step('network',{profile:network});
  const layout = step('display_layout',{orientation,cutout});
  const selected = profile==='custom' ? step('display_custom',{width,height,dpi}) : step('display_profile',{profile});
  return <details className="control-section">
    <summary>Diagnostics · {role} {inventory.overrides.includes(role)?' · Display override active':''}</summary>
    <fieldset disabled={disabled} className="diagnostic-tools">
      <div className="actions">
        <label>Display<select value={profile} onChange={e=>setProfile(e.target.value)}>
          {Object.entries(inventory.profiles).map(([id,p])=><option key={id} value={id}>{p.manufacturer} {p.model} · {p.width} × {p.height}</option>)}
          <option value="custom">Custom</option>
        </select></label>
        {spec?<small title={spec.source}>{spec.dpi} dpi estimate · Android geometry only</small>:<>{field('width','Width')}{field('height','Height')}{field('dpi','DPI')}</>}
        <button onClick={()=>run(selected,layout)}>Apply size and layout</button>
        <button onClick={()=>run(step('display_state'))}>Read display</button>
        <button onClick={()=>run(step('display_reset'))}>Restore display</button>
      </div>
      <div className="actions">
        {field('percent','Font %')}<button onClick={()=>run(step('font_scale',{percent}))}>Set font</button>
        <label>Rotation<select value={orientation} onChange={e=>setOrientation(e.target.value)}>
          {['portrait','landscape','reverse_portrait','reverse_landscape','auto'].map(o=><option key={o}>{o}</option>)}
        </select></label>
        <label>Android cutout<select value={cutout} onChange={e=>setCutout(e.target.value)}>
          {['keep','none','corner','double','tall','waterfall','hole','punch','wide','narrow'].map(c=><option key={c}>{c}</option>)}
        </select></label>
        <button onClick={()=>run(step('display_insets'))}>Read overlays and insets</button>
        <button onClick={()=>run(layout)}>Apply layout</button>
        <button disabled={!apk} onClick={()=>run(step('screenshot'),selected,layout,step('wait',{seconds:2}),step('screenshot'))}>Capture before and after</button>
      </div>
      <div className="actions">
        <label>Simulated network<select value={network} onChange={e=>setNetwork(e.target.value)}>
          {[...Object.keys(inventory.networks),'offline','custom','jitter','intermittent','gsm_signal'].map(n=><option key={n}>{n}</option>)}
        </select></label>
        {network==='custom' && <>{field('up','Up kbps')}{field('down','Down kbps')}{field('minimum','Min ms')}{field('maximum','Max ms')}</>}
        {network==='jitter' && <>{field('latency','Delay ms')}{field('variation','± ms')}</>}
        {network==='gsm_signal' && field('asu','GSM ASU (0–31)')}
        {network==='intermittent' ? <>{field('cycles','Cycles')}{field('offline_seconds','Offline s')}{field('online_seconds','Online s')}</> : field('seconds','Seconds (1–30)')}
        <button onClick={()=>run(step('network_state'))}>Read network</button>
        <button disabled={!apk} onClick={()=>network==='intermittent'?run(shape):run(shape,step('wait',{seconds}),step('online'))}>Apply temporarily</button>
      </div>
      <div className="actions">
        <button disabled={!apk} onClick={()=>run(step('runtime_start'))}>Monitor until cancelled</button>
        <button disabled={!apk} onClick={()=>run(step('runtime_watch',{seconds}),step('crashes'))}>Sample and check crashes</button>
        <label>Measurement<select value={probe} onChange={e=>setProbe(e.target.value)}>
          <option value="speed_test">Cloudflare download · 1 MB</option>
          <option value="upload_test">Cloudflare upload · 1 MB</option>
          <option value="ping_test">Jitter and loss · 10 pings</option>
          <option value="backend_test">Backend health</option>
        </select></label>
        <button disabled={!apk} onClick={()=>run(step(probe))}>Measure</button>
        <button disabled={!apk||network==='intermittent'} onClick={()=>run(step(probe),shape,step(probe),step('online'),step(probe))}>Compare before, during and after</button>
        <button onClick={async()=>{try{setHistory(JSON.stringify(await adm('diagnostic_history',{project,role}),null,2));}catch(e){setHistory(String(e));}}}>Recent results</button>
      </div>
      <small>{apk?'Use Cancel run to stop monitoring. GSM needs an active, readable GSM radio. Packet loss measurement only.':'Select the installed APK for captures, shaping, logs and probes.'}</small>
      {history&&<pre style={{maxHeight:240,overflow:'auto'}}>{history}</pre>}
    </fieldset>
  </details>
}

type RuntimeEvent = {timestamp:string; pid:number; category:string; severity:string; source:string;frames?:{line?:number;column?:number;native_index?:number}[]};
function RuntimeEvents({result,role}:{result:Result;role:Role}) {
  const [query,setQuery] = useState('');
  const [level,setLevel] = useState('');
  const events = result.report?.steps.flatMap(step=>{
    if(step.role!==role || !['runtime_watch','runtime_start'].includes(step.action) || !step.result) return [];
    const sampled = step.result as {events:RuntimeEvent[];lifecycle:RuntimeEvent[]};
    return [...sampled.events,...sampled.lifecycle].map(e=>({...e,step:step.number}));
  }) ?? [];
  if (!events.length) return null;
  const filtered = events.filter(e=>(!level||level===e.severity) &&
    e.category.toLowerCase().includes(query.trim().toLowerCase()));
  return <details className="control-section" open>
    <summary>{role} · {filtered.length} of {events.length} buffered events</summary>
    <div className="actions">
      <label>Category<input type="search" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <label>Severity<select value={level} onChange={e=>setLevel(e.target.value)}>
        <option value="">All</option>{['warning','error','fatal'].map(l=><option key={l}>{l}</option>)}
      </select></label>
    </div>
    <small>Android device time. Buffered events may predate the run or repeat across samples.</small>
    <div className="table-scroll" style={{maxHeight:240}}><table>
      <thead><tr><th>Step</th><th>Device time</th><th>PID</th><th>Source</th><th>Severity</th><th>Category</th><th>Line / column</th></tr></thead>
      <tbody>{filtered.sort((a,b)=>a.timestamp.localeCompare(b.timestamp)).map((e,i)=>
        <tr key={i}><td>{e.step}</td><td>{e.timestamp}</td><td>{e.pid}</td><td>{e.source}</td><td>{e.severity}</td><td>{e.category}</td><td>{e.frames?.map(f=>f.native_index===undefined?[f.line,f.column].join('/'):'#'+f.native_index).join(', ')}</td></tr>)}</tbody>
    </table></div>
  </details>;
}
