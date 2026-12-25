import {useCallback, useEffect, useRef, useState} from 'react';
import {confirmAction} from './action-feedback';
import {adm, type Project} from './adm';
import {ModuleTitle} from './module-guide';

type Simulator = {id: string; name: string; runtime: string; state: string; booted: boolean; assigned: boolean; started_by_adm: boolean};
type Status = {simulators: Simulator[]; agents: boolean};
type Screen = {png: string; width: number; height: number};
const done: Record<string, string> = {boot: 'started', shutdown: 'shut down', launch: 'opened the app', terminate: 'closed the app', appearance: 'changed its appearance'};

function LiveScreen({project, simulator}: {project: string; simulator: Simulator}) {
  const frame = useRef<HTMLDivElement>(null);
  const [screen, setScreen] = useState<Screen>();
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      // Hidden tabs stay mounted. Do not capture a screen nobody is looking at.
      if (!document.hidden && frame.current?.offsetParent) {
        try {
          const next = await adm<Screen>('simulators_control', {project, device: simulator.id, operation: 'screenshot'});
          if (live) {setScreen(next); setError('');}
        } catch (reason) {if (live) setError(String(reason));}
      }
      if (live) timer = setTimeout(poll, 1000);
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [project, simulator.id]);
  return <div ref={frame}>
    {error && <p className="error" role="alert">{error}</p>}
    {screen ? <img className="physical-preview" src={'data:image/png;base64,' + screen.png} width={screen.width} height={screen.height}
      alt={'Screen of ' + simulator.name}/> : !error && <p role="status">Loading the screen…</p>}
    <small>Updates about once a second. To tap or type, use the Simulator app.</small>
  </div>;
}

export function Simulators({project}: {project: Project}) {
  const [data, setData] = useState<Status>();
  const [viewing, setViewing] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const refresh = useCallback(async () => setData(await adm<Status>('simulators_status', {project: project.id})), [project.id]);
  const change = useCallback(async (operation: () => Promise<unknown>, success = '') => {
    setBusy(true); setError(''); setNotice('');
    try {await operation(); await refresh(); setNotice(success);}
    catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  }, [refresh]);
  useEffect(() => {void change(async () => undefined);}, [change]);

  const assigned = data?.simulators.filter(s => s.assigned) ?? [];
  const assign = (simulators: string[]) => void change(() => adm('simulators_assign', {project: project.id, simulators}), 'Assignment saved. You have control.');
  const run = (simulator: Simulator, operation: string, fields = {}) =>
    void change(() => adm('simulators_control', {project: project.id, device: simulator.id, operation, fields}), `${simulator.name}: ${done[operation]}.`);
  const handOver = async () => {
    if (!data || !data.agents && !await confirmAction(`Let agents control ${assigned.map(s => s.name).join(', ')}? They can start it, open your app and take screenshots. Take control back before you sign in or show personal data.`)) return;
    await change(() => adm('simulators_agents', {project: project.id, allowed: !data.agents}), data.agents ? 'You have control. Agents can no longer see or use the simulators.' : 'Agents can now control the assigned simulators.');
  };

  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="iPhone simulators" icon="Phone"/><small>{project.name}</small></div>
      <button disabled={busy} onClick={() => void change(async () => undefined)}>Refresh simulators</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!data && !error && <p role="status">Looking for simulators…</p>}
    {data && !data.simulators.length && <p className="muted">No iPhone simulators found. Add one in Xcode under Window → Devices and Simulators.</p>}
    {assigned.length > 0 && <div className="actions">
      <button className={data?.agents ? 'primary' : undefined} disabled={busy} onClick={() => void handOver()}>{data?.agents ? 'Take control back' : 'Let agents control'}</button>
      <small>{data?.agents ? 'Agents can use the assigned simulators.' : 'Only you can use the assigned simulators.'}</small>
    </div>}
    {[...(data?.simulators ?? [])].sort((a, b) => Number(b.assigned) - Number(a.assigned)).map(simulator => <article key={simulator.id}>
      <div className="project-row">
        <div className="project-identity"><b>{simulator.name}</b>
          <small>{simulator.runtime} · {simulator.booted ? simulator.started_by_adm ? 'Running, started by ADM' : 'Running, started outside ADM' : 'Off'}</small></div>
        <button disabled={busy} aria-label={(simulator.assigned ? 'Remove ' : 'Assign ') + simulator.name + ', ' + simulator.runtime}
          onClick={() => assign(simulator.assigned ? assigned.filter(s => s.id !== simulator.id).map(s => s.id) : [...assigned.map(s => s.id), simulator.id])}>
          {simulator.assigned ? 'Remove assignment' : 'Assign to project'}</button>
      </div>
      {simulator.assigned && <div className="actions shell-settings">
        {!simulator.booted && <button disabled={busy} onClick={() => run(simulator, 'boot')}>Start</button>}
        {simulator.booted && <>
          <button disabled={busy} aria-expanded={viewing === simulator.id} onClick={() => setViewing(viewing === simulator.id ? '' : simulator.id)}>
            {viewing === simulator.id ? 'Hide screen' : 'Show screen'}</button>
          <button disabled={busy} onClick={() => run(simulator, 'launch')}>Open app</button>
          <button disabled={busy} onClick={() => run(simulator, 'terminate')}>Close app</button>
          <button disabled={busy} onClick={() => run(simulator, 'appearance', {style: 'light'})}>Light</button>
          <button disabled={busy} onClick={() => run(simulator, 'appearance', {style: 'dark'})}>Dark</button>
          {simulator.started_by_adm && <button disabled={busy} onClick={() => run(simulator, 'shutdown')}>Shut down</button>}
        </>}
      </div>}
      {simulator.assigned && simulator.booted && viewing === simulator.id && <LiveScreen project={project.id} simulator={simulator}/>}
    </article>)}
  </section>;
}
