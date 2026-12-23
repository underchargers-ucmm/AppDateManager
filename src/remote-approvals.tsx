import {useEffect, useState} from 'react';
import {adm} from './adm';
import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';

type Status = {enabled: boolean; page?: string | null; signed_in: boolean; last_error?: string | null};

export function RemoteApprovals() {
  const [status, setStatus] = useState<Status>();
  const [page, setPage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    const read = () => void adm<Status>('remote_approvals_status').then(value => {if (live) setStatus(value);})
      .catch(reason => {if (live) setError(String(reason));});
    read();
    const timer = setInterval(read, 5000);
    return () => {live = false; clearInterval(timer);};
  }, []);
  const save = async (enabled: boolean) => {
    if (busy || !await confirmAction(enabled
      ? 'Send approval requests to your ADM Cloud account? They include the project name, tool and exact values, with known secrets hidden. Requests that must stay on this Mac are not sent.'
      : 'Stop sending approval requests to ADM Cloud? Pending requests stay here.')) return;
    setBusy(true); setError('');
    try {setStatus(await adm<Status>('remote_approvals_save', {enabled, page: enabled ? page.trim() || null : null, confirmed: true}));}
    catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  return <section className="panel" aria-label="Approve from your phone" data-adm-private>
    <div className="section-heading"><ModuleTitle topic="Approve from your phone" icon="Cloud"/></div>
    {(error || status?.last_error) && <p className="error" role="alert">{error || status?.last_error}</p>}
    {!status && !error && <p role="status">Checking the connection…</p>}
    {status?.enabled && <div className="setting-row"><div><b>On</b><small>{status.page ? `Review requests at ${status.page}` : 'No approval page address is saved.'}</small></div>
      <button disabled={busy} onClick={() => void save(false)}>Turn off</button></div>}
    {status && !status.enabled && !status.signed_in && <p className="muted">Sign in under Settings → Cloud first. The account needs a second factor.</p>}
    {status && !status.enabled && status.signed_in && <form onSubmit={event => {event.preventDefault(); void save(true);}}>
      <div className="fields"><label>Approval page address<input type="url" value={page} placeholder="https://" disabled={busy} onChange={event => setPage(event.target.value)}/>
        <small>Agents include this link when they tell you a request is waiting.</small></label></div>
      <div className="actions"><button className="primary" disabled={busy}>{busy ? 'Checking…' : 'Turn on'}</button></div>
    </form>}
  </section>;
}
