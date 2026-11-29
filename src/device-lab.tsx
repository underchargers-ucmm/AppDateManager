import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type Role = 'client' | 'tasker';
type Pair = Record<Role, {avd: string; serial: string}>;
type Inventory = {devices: {serial: string; state: string; virtual: boolean}[]; avds: string[]; pair: Pair | null;
  verification: {name: string; status: string; detail: string}[]};
const roles: Role[] = ['client', 'tasker'];
const defaults: Pair = {client: {avd: '', serial: 'emulator-5554'}, tasker: {avd: '', serial: 'emulator-5556'}};

export function DeviceLab({project, edit}: {project: Project; edit: () => void}) {
  const [inventory, setInventory] = useState<Inventory>();
  const [pair, setPair] = useState<Pair>(defaults);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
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
    try {setInventory(await adm<Inventory>('device_lab_inventory', {project: project.id}));}
    catch (err) {setError(String(err));} finally {setBusy(false);}
  };
  const save = async () => {
    setBusy(true); setError(''); setMessage('');
    try {const saved = await adm<Pair>('device_lab_save_pair', {project: project.id, pair}); setPair(saved); setMessage('Assignments saved locally.');}
    catch (err) {setError(String(err));} finally {setBusy(false);}
  };
  return <>
    <section className="panel">
      <div className="section-heading"><div><h2>Android verification</h2><small>{project.name} · Current fetched source and local build receipts</small></div>
        <div className="actions"><button onClick={edit}>Project settings</button><button disabled={busy} onClick={() => void refresh()}>Refresh checks</button></div></div>
      {error && <p className="error" role="alert">{error}</p>}
      {busy && <p role="status">Checking local Android tools…</p>}
      <div className="table-scroll"><table><thead><tr><th>Requirement</th><th>Status</th><th>Evidence / next action</th></tr></thead><tbody>
        {inventory?.verification.map(row => <tr key={row.name}><td>{row.name}</td><td><span className={'status ' + (row.status === 'passed' ? 'success' : row.status === 'blocked' ? 'failed' : 'uncertain')}><i/>{row.status}</span></td><td>{row.detail}</td></tr>)}
      </tbody></table></div>
      <small>Passed artifact checks refer to recorded successful builds of the fetched SHA, not a new inspection of the APK file. Backend verification remains independent.</small>
    </section>
    <section className="panel"><h2>Two-device test identities</h2>
      <p>Create two distinct Google Play AVDs in Android Studio and sign in manually using dedicated Google test accounts. No passwords or tokens are stored in ADM.</p>
      {message && <p role="status">{message}</p>}
      <div className="lab-grid">{roles.map(role => {
        const device = inventory?.devices.find(d => d.serial === pair[role].serial);
        return <div className="lab-device" key={role}>
          <h2>{role === 'client' ? 'Client · Device 01' : 'Tasker · Device 02'}</h2>
          <small>{device?.state ?? 'Not detected'} · {pair[role].serial}</small>
          <label>Virtual device<select value={pair[role].avd} disabled={busy} onChange={e => setPair(p => ({...p, [role]: {...p[role], avd: e.target.value}}))}>
            <option value="">Select AVD</option>{Array.from(new Set([...(inventory?.avds ?? []), ...(pair[role].avd ? [pair[role].avd] : [])])).map(avd => <option key={avd}>{avd}</option>)}
          </select></label>
          <label>Emulator serial<input value={pair[role].serial} disabled={busy} onChange={e => setPair(p => ({...p, [role]: {...p[role], serial: e.target.value}}))}/></label>
        </div>;
      })}</div>
      <button className="primary" disabled={busy || !inventory || !pair.client.avd || !pair.tasker.avd} onClick={() => void save()}>Save assignments</button>
    </section>
    <section className="panel"><h2>Connected devices</h2>
      {inventory?.devices.length ? inventory.devices.map(d => <div className="project-row" key={d.serial}><b>{d.serial}</b><small>{d.virtual ? 'Virtual' : 'Physical'} · {d.state}</small></div>) : <p>No devices detected.</p>}
      <small>Inventory and pairing only. Remote controls, coordinated tests and screen streaming are not implemented.</small>
    </section>
  </>;
}
