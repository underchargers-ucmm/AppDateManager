import {useState} from 'react';
import {adm, type Project} from './adm';

type Targets = {devices: {serial: string; state: string; transport: string}[]; packages: string[]};
type Receipt = {serial: string; package: string; expires: number};

export function StandaloneQA({project}: {project: Project}) {
  const [devices, setDevices] = useState<Targets['devices']>([]);
  const [packages, setPackages] = useState<string[]>([]);
  const [serial, setSerial] = useState('');
  const [pkg, setPkg] = useState('');
  const [minutes, setMinutes] = useState(30);
  const [receipt, setReceipt] = useState<Receipt>();
  const [review, setReview] = useState<{serial: string; package: string; minutes: number}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const run = async (task: () => Promise<void>) => {
    setBusy(true); setError(''); setMessage(''); setReview(undefined);
    try { await task(); } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };
  return <section className="panel">
    <div className="section-heading"><div><h3>Standalone App Testing</h3>
      <small>Test installed Android apps without a repository or APK build.</small></div></div>
    <p>Use a dedicated QA project, a test account and an unlocked test device. Open the target app manually, hide notifications and avoid sensitive screens. Only the selected app and device are authorized.</p>
    <button disabled={busy} onClick={() => void run(async () => {
      const found = await adm<Targets>('standalone_qa_targets', {project: project.id});
      setDevices(found.devices); setSerial(''); setPackages([]); setPkg('');
      setMessage(found.devices.length ? 'Select a connected device.' : 'No authorized devices found.');
    })}>Discover connected devices</button>
    <div className="setting-row"><label>Device <select value={serial} disabled={busy} onChange={e => {
      setSerial(e.target.value); setPackages([]); setPkg(''); setReview(undefined);
    }}><option value="">Select device</option>{devices.map(d =>
      <option key={d.serial} value={d.serial}>{d.serial} · {d.transport}</option>)}</select></label>
      <button disabled={busy || !serial} onClick={() => void run(async () => {
        const found = await adm<Targets>('standalone_qa_targets', {project: project.id, serial});
        setPackages(found.packages); setPkg('');
      })}>Find installed apps</button></div>
    <div className="setting-row"><label>Application <select value={pkg} disabled={busy} onChange={e => {setPkg(e.target.value); setReview(undefined);}}>
      <option value="">Select installed package</option>{packages.map(p => <option key={p} value={p}>{p}</option>)}
    </select></label></div>
    <div className="setting-row"><label>Session duration (minutes) <input type="number" min={1} max={60}
      value={minutes} disabled={busy} onChange={e => {setMinutes(Number(e.target.value)); setReview(undefined);}}/></label></div>
    <div className="actions">
      <button className="primary" disabled={busy || !serial || !pkg || !Number.isInteger(minutes) || minutes < 1 || minutes > 60}
        onClick={() => {setError(''); setMessage(''); setReview({serial, package: pkg, minutes});}}>Approve test session</button>
      <button disabled={busy} onClick={() => void run(async () => {
        await adm('standalone_qa_revoke', {project: project.id});
        setReceipt(undefined); setMessage('Standalone QA access revoked.');
      })}>Revoke session</button>
    </div>
    {review && <div className="setting-row" role="group" aria-label="Review test session"><div>
      <strong>Confirm standalone QA access</strong>
      <p>Device: {review.serial} · App: {review.package} · Duration: {review.minutes} minutes</p>
      <p>Allow the connected MCP agent to view this app screen and perform test input. Use synthetic data; do not perform real payments or expose sensitive information.</p>
      <div className="actions">
        <button className="primary" disabled={busy} onClick={() => {
          const target = review;
          void run(async () => {
            setReceipt(await adm<Receipt>('standalone_qa_approve', {project: project.id, ...target, confirmed: true}));
            setMessage('Local consent recorded. Grant run_standalone_qa for this project in Settings → MCP access.');
          });
        }}>Confirm and authorize</button>
        <button disabled={busy} onClick={() => setReview(undefined)}>Cancel</button>
      </div></div></div>}
    {receipt && <p>Approved: {receipt.package} · expires {new Date(receipt.expires * 1000).toLocaleTimeString()}</p>}
    {message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}
    <p className="muted">App installs, data clearing, system settings, permissions, GPS changes and payment operations are not provided by this runner. Leaving the approved app foreground stops remote actions.</p>
  </section>;
}
