import {useCallback, useEffect, useState} from 'react';
import {actionFeedback, confirmAction} from './action-feedback';
import {adm} from './adm';
import {ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';

type Access = 'write' | 'read' | 'none';
type Row = {id: string; name: string; repository: string | null; account: string | null; own_token: boolean};
type Status = {accounts: {id: string; name: string}[]; projects: Row[];
  sign_in: {state: 'waiting' | 'done' | 'failed' | null; code: string | null; error: string | null; account: string | null}};
const page = 'https://github.com/login/device';
const can: Record<Access, string> = {write: 'can push', read: 'can only read', none: 'no access'};

/** Sign in to any number of GitHub accounts, and choose the one each project uses. */
export function GithubAccounts() {
  const [status, setStatus] = useState<Status>();
  const [access, setAccess] = useState<Record<string, Record<string, Access>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const accounts = status?.accounts.map(item => item.id).join(',');
  const waiting = status?.sign_in.state === 'waiting';
  const load = useCallback(async () => {
    try {setStatus(await adm<Status>('github_status'));} catch (reason) {setError(String(reason));}
  }, []);
  useEffect(() => {void load();}, [load]);
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => void load(), 1500);
    return () => clearInterval(timer);
  }, [waiting, load]);
  useEffect(() => {
    if (accounts) void adm<typeof access>('github_access').then(setAccess).catch(reason => setError(String(reason)));
  }, [accounts]);
  const act = async (action: string, data: Record<string, unknown>, done?: string) => {
    setBusy(true); setError('');
    try {setStatus(await adm<Status>(action, data)); if (done) actionFeedback(done);}
    catch (reason) {setError(String(reason)); void load();}
    finally {setBusy(false);}
  };
  const copy = (text: string, done: string) => navigator.clipboard.writeText(text).then(() => actionFeedback(done)).catch(reason => setError(String(reason)));
  const named = (id: string | null) => status?.accounts.find(item => item.id === id)?.name;
  const choose = (row: Row, account: string | null) => act('github_choose', {project: row.id, account}, `${row.name} uses ${named(account) ?? 'this Mac’s own login'} now.`);
  const remove = async (id: string) => {
    if (await confirmAction(`Remove the login of ${named(id)} from ADM? Your account on GitHub stays as it is.`)) await act('github_remove', {account: id, confirmed: true}, 'Login removed.');
  };
  return <section className="panel" aria-label="GitHub accounts">
    <div className="section-heading"><div><ModuleTitle topic="GitHub accounts" icon="Key Manager"/><small>One login for each project, also for Claude</small></div>
      <div className="actions"><button className="primary" disabled={busy || !status || waiting} onClick={() => void act('github_sign_in', {})}><NavIcon label="Plus" size={15}/> Add account</button></div></div>
    {error && <p className="error" role="alert" data-adm-private>{error}</p>}
    {!status && !error && <p role="status">Loading GitHub accounts…</p>}
    {waiting && <div className="notice github-sign-in" role="status" data-adm-private>
      {status.sign_in.code ? <><p>1. Open this link in the browser where the account you want to add is signed in:<br/><strong className="github-link">{page}</strong></p>
        <p>2. Enter this code there: <strong className="github-code">{status.sign_in.code}</strong></p></> : <p>Asking GitHub for a code…</p>}
      <div className="actions">
        {status.sign_in.code && <><button className="primary" onClick={() => void copy(page, 'Link copied.')}>Copy link</button>
          <button onClick={() => void copy(status.sign_in.code!, 'Code copied.')}>Copy code</button></>}
        <button className="quiet" disabled={busy} onClick={() => void act('github_cancel', {})}>Cancel</button></div></div>}
    {status?.sign_in.state === 'failed' && <p className="error" role="alert">{status.sign_in.error}</p>}
    {status?.sign_in.state === 'done' && <p role="status" data-adm-private>{status.sign_in.account} is signed in. Choose its projects below.</p>}
    {status && !status.accounts.length && !waiting && <p className="muted">No accounts yet. Every project uses this Mac’s own GitHub login.</p>}
    <ul className="attention" aria-label="Signed-in accounts" data-adm-private>{status?.accounts.map(item => {
      const used = status.projects.filter(row => row.account === item.id);
      return <li key={item.id}><div><strong>{item.name}</strong><small>{used.length ? 'Used by ' + used.map(row => row.name).join(', ') : 'Not used yet'}</small></div>
        <button disabled={busy || !!used.length} title={used.length ? 'First choose another login for its projects.' : undefined} aria-label={`Remove ${item.name}`} onClick={() => void remove(item.id)}>Remove</button></li>;
    })}</ul>
    {!!status?.accounts.length && <><h3>Projects</h3><div className="fields" data-adm-private>{status.projects.map(row => {
      const known = access[row.id] ?? {};
      const fits = status.accounts.filter(item => known[item.id] === 'write');
      return <label key={row.id}>{row.name}
        <select aria-label={`GitHub account for ${row.name}`} disabled={busy} value={row.account ?? (row.own_token ? 'key' : '')} onChange={event => void choose(row, event.target.value || null)}>
          <option value="">This Mac’s own login</option>
          {row.own_token && <option value="key" disabled>A token from Key Manager</option>}
          {status.accounts.map(item => <option key={item.id} value={item.id} disabled={known[item.id] === 'none'}>{item.name}{known[item.id] && ' · ' + can[known[item.id]]}</option>)}
        </select>
        <small>{row.repository ?? 'No GitHub repository found'}{!row.account && !row.own_token && fits.length === 1 && ` · Suggested: ${fits[0].name}`}</small></label>;
    })}</div></>}
  </section>;
}
