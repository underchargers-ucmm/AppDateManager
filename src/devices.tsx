import {useCallback, useEffect, useState} from 'react';
import {confirmAction} from './action-feedback';
import {adm, type Project} from './adm';
import {LiveView} from './live-view';
import {ModuleTitle} from './module-guide';
import {Scenarios} from './scenarios';

type Device = {id: string; platform: 'ios' | 'android'; kind: 'simulator' | 'emulator' | 'phone'; name: string; runtime: string; booted: boolean; assigned: boolean; started_by_adm: boolean};
type Status = {devices: Device[]; agents: boolean};
type Screen = {state: 'open' | 'closed'; size?: [number, number]; input?: string; problem?: string | null; recording?: boolean; saved?: string | null; view?: string};
const kinds = {simulator: 'iPhone simulator', emulator: 'Android emulator', phone: 'Android phone'};
const done: Record<string, string> = {boot: 'started', shutdown: 'shut down', launch: 'opened the app', terminate: 'closed the app', appearance: 'changed its appearance',
  install: 'installed the app'};

function DeviceScreen({project, device}: {project: string; device: Device}) {
  const [screen, setScreen] = useState<Screen>();
  const [logs, setLogs] = useState<string[]>();
  const [turned, setTurned] = useState(false);
  const [error, setError] = useState('');
  const call = useCallback(async (operation: string, fields: Record<string, unknown> = {}) => {
    try {
      const next = await adm<Screen & {lines?: string[]}>('device_screen', {project, operation, fields: {...fields, device: device.id}});
      if (next.state) setScreen(next);
      setError('');
      return next;
    } catch (reason) {setError(String(reason)); throw reason;}
  }, [project, device.id]);
  const run = (operation: string, fields = {}) => void call(operation, fields).catch(() => undefined);
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async (operation: string) => {
      try {const next = await adm<Screen>('device_screen', {project, operation, fields: {device: device.id}}); if (live) setScreen(next);}
      catch (reason) {if (live) setError(String(reason));}
      if (live) timer = setTimeout(() => void poll('status'), 2000);
    };
    void poll('open');
    return () => {live = false; clearTimeout(timer);};
  }, [project, device.id]);
  const ready = screen?.input === 'ready';
  return <div className="device-screen">
    {(error || screen?.problem) && <p className="error" role="alert">{error || screen?.problem}</p>}
    {!screen && !error && <p role="status">Opening the screen…</p>}
    {screen?.state === 'closed' && <p>The screen closed. <button onClick={() => run('open')}>Open again</button></p>}
    {screen?.state === 'open' && <>
      <div className="actions" role="group" aria-label={device.name + ' controls'}>
        <button disabled={!ready} onClick={() => run('button', {name: 'home'})}>Home</button>
        {device.platform === 'android' && <><button onClick={() => run('button', {name: 'back'})}>Back</button>
          <button onClick={() => run('button', {name: 'recents'})}>Recent apps</button></>}
        <button disabled={!ready} onClick={() => {setTurned(!turned); run('rotate', {orientation: turned ? 'portrait' : 'landscape'});}}>Rotate</button>
        <button aria-pressed={screen.recording} onClick={() => run('record', {on: !screen.recording})}>{screen.recording ? 'Stop video' : 'Record video'}</button>
        <button aria-expanded={!!logs} onClick={() => logs ? setLogs(undefined) : void call('logs').then(result => setLogs(result.lines ?? [])).catch(() => undefined)}>{logs ? 'Hide logs' : 'App logs'}</button>
      </div>
      {screen.recording && <small role="status">Recording. It stops after three minutes.</small>}
      {screen.saved && !screen.recording && <small role="status">Saved to {screen.saved}</small>}
      {screen.input === 'starting' && <p role="status">Preparing touch. The first start on a simulator can take a few minutes.</p>}
      {!ready && screen.input !== 'starting' && <p className="error" role="alert">{screen.input}</p>}
      {screen.view && <LiveView src={screen.view} label={'Screen of ' + device.name} size={screen.size?.[0] ? screen.size : [390, 844]} send={call}/>}
      <Scenarios project={project} target={device.id} ready={ready}/>
      {logs && <pre className="device-receipt">{logs.join('\n') || 'No recent log lines from the app.'}</pre>}
    </>}
  </div>;
}

export function Devices({project}: {project: Project}) {
  const [data, setData] = useState<Status>();
  const [viewing, setViewing] = useState<string[]>([]);
  const [app, setApp] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const refresh = useCallback(async () => setData(await adm<Status>('devices_status', {project: project.id})), [project.id]);
  const change = useCallback(async (operation: () => Promise<unknown>, success = '') => {
    setBusy(true); setError(''); setNotice('');
    try {await operation(); await refresh(); setNotice(success);}
    catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  }, [refresh]);
  useEffect(() => {void change(async () => undefined);}, [change]);

  const assigned = data?.devices.filter(device => device.assigned) ?? [];
  const assign = (devices: string[]) => void change(() => adm('devices_assign', {project: project.id, devices}), 'Assignment saved.');
  const run = (device: Device, operation: string, fields = {}) =>
    void change(() => adm('devices_control', {project: project.id, device: device.id, operation, fields}), `${device.name}: ${done[operation]}.`);
  const handOver = async () => {
    if (!data || !data.agents && !await confirmAction(`Let agents control ${assigned.map(device => device.name).join(', ')}? They can tap, type, take screenshots and read app logs in your app, with the account signed in there. They cannot use other apps or password screens.`)) return;
    await change(() => adm('devices_agents', {project: project.id, allowed: !data.agents}), data.agents ? 'You have control. Agents can no longer see or use the devices.' : 'Agents can now control the assigned devices.');
  };

  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Live screens" icon="Monitor"/><small>{project.name}</small></div>
      <button disabled={busy} onClick={() => void change(async () => undefined)}>Refresh devices</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!data && !error && <p role="status">Looking for devices…</p>}
    {data && !data.devices.length && <p className="muted">No devices found. Connect a phone, or add an emulator in Android Studio or a simulator in Xcode.</p>}
    {assigned.length > 0 && <div className="actions">
      <button className={data?.agents ? 'primary' : undefined} disabled={busy} onClick={() => void handOver()}>{data?.agents ? 'Take control back' : 'Let agents control'}</button>
      <small>{data?.agents ? 'Agents can use the assigned devices.' : 'Only you can use the assigned devices.'}</small>
    </div>}
    {[...(data?.devices ?? [])].sort((a, b) => Number(b.assigned) - Number(a.assigned) || Number(b.booted) - Number(a.booted)).map(device => <article key={device.id}>
      <div className="project-row">
        <div className="project-identity"><b>{device.name}</b>
          <small>{kinds[device.kind]} · {device.runtime} · {device.booted ? device.started_by_adm ? 'Running, started by ADM' : 'Running, started outside ADM' : 'Off'}</small></div>
        <button disabled={busy} aria-label={(device.assigned ? 'Remove ' : 'Assign ') + device.name + ', ' + device.runtime}
          onClick={() => assign(device.assigned ? assigned.filter(other => other.id !== device.id).map(other => other.id) : [...assigned.map(other => other.id), device.id])}>
          {device.assigned ? 'Remove assignment' : 'Assign to project'}</button>
      </div>
      {device.assigned && <div className="actions shell-settings">
        {!device.booted && <button disabled={busy} onClick={() => run(device, 'boot')}>Start</button>}
        {device.booted && <>
          <button aria-expanded={viewing.includes(device.id)} onClick={() => setViewing(old => old.includes(device.id) ? old.filter(id => id !== device.id) : [...old, device.id])}>
            {viewing.includes(device.id) ? 'Hide screen' : 'Show screen'}</button>
          <button disabled={busy} onClick={() => run(device, 'launch')}>Open app</button>
          <button disabled={busy} onClick={() => run(device, 'terminate')}>Close app</button>
          {device.platform === 'ios' && <>
            <button disabled={busy} onClick={() => run(device, 'appearance', {style: 'light'})}>Light</button>
            <button disabled={busy} onClick={() => run(device, 'appearance', {style: 'dark'})}>Dark</button></>}
          {device.started_by_adm && <button disabled={busy} onClick={() => run(device, 'shutdown')}>Shut down</button>}
        </>}
      </div>}
      {device.assigned && device.booted && <details><summary>Install an app build</summary>
        <form className="actions" onSubmit={event => {event.preventDefault(); run(device, 'install', {path: app});}}>
          <input aria-label="App file" placeholder={device.platform === 'ios' ? '/path/to/MyApp.app' : '/path/to/app.apk'} value={app} onChange={event => setApp(event.target.value)}/>
          <button disabled={busy || !app}>Install</button></form>
        <small>Use this project’s own app{device.platform === 'ios' ? ', built for the simulator' : ''}. Its data and sign-ins stay.</small></details>}
      {device.assigned && device.booted && viewing.includes(device.id) && <DeviceScreen project={project.id} device={device}/>}
    </article>)}
  </section>;
}
