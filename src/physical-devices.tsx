import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {adm, active, type Project} from './adm';

type Device = {serial: string; state: string; virtual: boolean; transport?: string};
type Inventory = {devices: Device[]; physical_devices: string[]; enabled: boolean; artifacts: {id: number; version_code?: number}[]};
type Report = {job: {state: string; detail: string}; report?: {steps: unknown[]}; evidence?: {id: number; kind: string}[]};
export function PhysicalDevices({project, inventory, refresh}: {project: Project; inventory: Inventory; refresh: () => Promise<void>}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [artifact, setArtifact] = useState(0);
  const [job, setJob] = useState(0);
  const [report, setReport] = useState<Report>();
  const [preview, setPreview] = useState('');
  const [host, setHost] = useState('');
  const [port, setPort] = useState('');
  const [code, setCode] = useState('');
  const [x, setX] = useState('');
  const [y, setY] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const change = async (operation: () => Promise<unknown>) => {
    setBusy(true); setError(''); setNotice('');
    try {await operation();}
    catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  };
  useEffect(() => {
    if (!job) return;
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await adm<Report>('device_lab_result', {project: project.id, job});
        if (live) {setReport(result); if (active.has(result.job.state)) timer = setTimeout(poll, 1000);}
      } catch (reason) {if (live) setError(String(reason));}
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [project.id, job]);
  const devices = new Map(inventory.devices.filter(device => !device.virtual).map(device => [device.serial, device]));
  for (const serial of inventory.physical_devices)
    if (!devices.has(serial)) devices.set(serial, {serial, state: 'disconnected', virtual: false});
  const targets = selected.filter(serial => inventory.physical_devices.includes(serial) && devices.get(serial)?.state === 'device');
  const run = (action: string, fields = {}) => void change(async () => {
    setPreview(''); setReport(undefined);
    const steps = targets.map((_, i) => ({role: i === 0 ? 'client' : 'tasker', action, ...fields}));
    setJob(await adm<number>('queue', {project: project.id, kind: 'device_lab', physical_devices: targets, artifact, steps, approved: true}));
  });
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Physical devices" icon="Phone">Physical Android devices</ModuleTitle><small>{project.name}</small></div>
      <button disabled={busy} onClick={() => void change(refresh)}>Refresh devices</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!devices.size && <p className="muted">Connect a phone by USB or Wireless debugging and authorize it on the phone.</p>}
    {[...devices.values()].map(device => {
      const assigned = inventory.physical_devices.includes(device.serial);
      return <article className="project-row" key={device.serial}>
        <div className="project-identity"><b>{device.serial}</b><small>{device.transport ?? 'physical'} · {device.state}</small></div>
        {assigned && <label><input type="checkbox" checked={selected.includes(device.serial)}
          disabled={device.state !== 'device' || (selected.length >= 2 && !selected.includes(device.serial))}
          onChange={e => setSelected(old => e.target.checked ? [...old, device.serial] : old.filter(s => s !== device.serial))}/> Select for test</label>}
        <button disabled={busy || (!assigned && device.state !== 'device')} onClick={() => void change(async () => {
          const serials = assigned ? inventory.physical_devices.filter(s => s !== device.serial) : [...inventory.physical_devices, device.serial];
          await adm('device_lab_physical', {project: project.id, serials});
          if (assigned) setSelected(old => old.filter(s => s !== device.serial));
          await refresh();
        })}>{assigned ? 'Remove assignment' : 'Assign device'}</button>
      </article>;
    })}
    <details><summary>Wireless debugging</summary>
      <p className="muted">Use the pairing address and code shown on Android. Then connect using the Wireless debugging connection port.</p>
      <div className="actions">
        <input aria-label="Wireless device IP address" placeholder="Device IP address" value={host} onChange={e => setHost(e.target.value)}/>
        <input aria-label="Wireless debug port" placeholder="Port" type="number" min={1} max={65535} value={port} onChange={e => setPort(e.target.value)}/>
        <input aria-label="Wireless pairing code" placeholder="Pairing code" type="password" maxLength={6} autoComplete="off" value={code} onChange={e => setCode(e.target.value)}/>
        {['pair', 'connect', 'disconnect'].map(operation => <button key={operation} disabled={busy || !host || !port || (operation === 'pair' && !/^\d{6}$/.test(code))}
          onClick={() => {
            const pairingCode = operation === 'pair' ? code : undefined;
            setCode('');
            void change(async () => {
              await adm('device_lab_wireless', {project: project.id, operation, host, port: Number(port), code: pairingCode});
              await refresh(); setNotice('ADB confirmed ' + operation + '.');
            });
          }}>{operation[0].toUpperCase() + operation.slice(1)}</button>)}
      </div>
    </details>
    {targets.length > 0 && <>
      {!inventory.enabled && <button disabled={busy} onClick={async () => {
        if (await confirmAction('Enable test-device controls for this project?')) void change(async () => {
          await adm('device_lab_enable', {project: project.id, enabled: true}); await refresh();
        });
      }}>Enable test-device controls</button>}
      <div className="actions shell-settings">
        <select aria-label="Verified APK for physical devices" value={artifact} onChange={e => setArtifact(Number(e.target.value))}>
          <option value={0}>Select a verified APK</option>
          {inventory.artifacts.map(item => <option key={item.id} value={item.id}>APK #{item.id} · Version {item.version_code ?? 'unknown'}</option>)}
        </select>
        {(['install', 'inspect_installed', 'launch', 'screenshot', 'logcat', 'back'] as const).map(action =>
          <button key={action} disabled={busy || !inventory.enabled || !artifact || active.has(report?.job.state ?? '')}
            onClick={() => run(action, action === 'logcat' ? {limit: 80, level: 'I'} : {})}>
            {{install: 'Install or update', inspect_installed: 'Verify installed APK', launch: 'Launch', screenshot: 'Screenshot', logcat: 'Logcat', back: 'Back'}[action]}
          </button>)}
      </div>
      <div className="actions">
        <input aria-label="Screen X coordinate" type="number" min={0} placeholder="X" value={x} onChange={e => setX(e.target.value)}/>
        <input aria-label="Screen Y coordinate" type="number" min={0} placeholder="Y" value={y} onChange={e => setY(e.target.value)}/>
        <button disabled={!artifact || !inventory.enabled || !x || !y || busy} onClick={() => run('tap', {x: Number(x), y: Number(y)})}>Tap</button>
        {project.adapter === 'expo' && <button disabled={busy || targets.length !== 1} onClick={() => void change(async () => {
          const baseline = await adm<number>('queue', {project: project.id, kind: 'baseline', serial: targets[0]});
          setNotice('Baseline capture queued as job #' + baseline + '.');
        })}>Capture OTA baseline</button>}
      </div>
    </>}
    {report && <div className="shell-settings"><b>Job #{job} · {report.job.state}</b><small>{report.job.detail}</small>
      {report.report && <pre className="device-receipt">{JSON.stringify(report.report.steps, null, 2)}</pre>}
      {report.evidence?.filter(item => item.kind === 'lab-screen').map(item => <button key={item.id} onClick={() => void change(async () => {
        const png = await adm<string>('device_lab_screen', {project: project.id, job, artifact: item.id});
        setPreview('data:image/png;base64,' + png);
      })}>View screenshot #{item.id}</button>)}
      {preview && <img className="physical-preview" src={preview} alt="Captured physical device screen"/>}
    </div>}
  </section>;
}
