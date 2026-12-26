import {useCallback, useEffect, useState} from 'react';
import {actionFeedback, confirmAction} from './action-feedback';
import {adm} from './adm';
import {ModuleTitle} from './module-guide';
import {NavIcon} from './nav-icon';

type Service = 'github' | 'supabase';
type Access = 'write' | 'read' | 'open' | 'none';
type Row = {id: string; name: string; place: string | null; account: string | null; own_token: boolean};
type Status = {accounts: {id: string; name: string}[]; projects: Row[];
  sign_in: {state: 'waiting' | 'done' | 'failed' | null; code: string | null; error: string | null; account: string | null}};
const services = {
  github: {title: 'GitHub', page: 'https://github.com/login/device', missing: 'No GitHub repository found'},
  supabase: {title: 'Supabase', page: 'https://supabase.com/dashboard/account/tokens', missing: 'No linked Supabase project found'},
} as const;
const can: Record<Access, string> = {write: 'can push', read: 'can only read', open: 'can open it', none: 'no access'};

/** Add any number of accounts of a service, and choose the one each project uses. */
export function Accounts({service, project}: {service: Service; project?: string}) {
  const {title, page, missing} = services[service];
  const [token, setToken] = useState<string>();
  const [status, setStatus] = useState<Status>();
  const [access, setAccess] = useState<Record<string, Record<string, Access>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const accounts = status?.accounts.map(item => item.id).join(',');
  const waiting = status?.sign_in.state === 'waiting';
  const load = useCallback(async () => {
    try {setStatus(await adm<Status>('accounts_status', {service}));} catch (reason) {setError(String(reason));}
  }, [service]);
  useEffect(() => {void load();}, [load]);
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => void load(), 1500);
    return () => clearInterval(timer);
  }, [waiting, load]);
  useEffect(() => {
    if (accounts) void adm<typeof access>('accounts_access', {service}).then(setAccess).catch(reason => setError(String(reason)));
  }, [accounts, service]);
  const act = async (action: string, data: Record<string, unknown>, done?: string) => {
    setBusy(true); setError('');
    try {setStatus(await adm<Status>(action, {service, ...data})); if (done) actionFeedback(done); return true;}
    catch (reason) {setError(String(reason)); void load(); return false;}
    finally {setBusy(false);}
  };
  const copy = (text: string, done: string) => navigator.clipboard.writeText(text).then(() => actionFeedback(done)).catch(reason => setError(String(reason)));
  const named = (id: string | null) => status?.accounts.find(item => item.id === id)?.name;
  const choose = (row: Row, account: string | null) => act('accounts_choose', {project: row.id, account}, `${row.name} uses ${named(account) ?? 'this Mac’s own login'} now.`);
  const remove = async (id: string) => {
    if (await confirmAction(`Remove the login of ${named(id)} from ADM? Your account on ${title} stays as it is.`)) await act('accounts_remove', {account: id, confirmed: true}, 'Login removed.');
  };
  return <section className="panel" aria-label={title + ' accounts'}>
    <div className="section-heading"><div><ModuleTitle topic={`${title} accounts` as const} icon="Accounts"/><small>One login for each project, also for Claude</small></div>
      <div className="actions" hidden={!!project}><button className="primary" disabled={busy || !status || waiting || token !== undefined} onClick={() => {if (service === 'github') void act('accounts_sign_in', {}); else setToken('');}}><NavIcon label="Plus" size={15}/> Add account</button></div></div>
    {error && <p className="error" role="alert" data-adm-private>{error}</p>}
    {!status && !error && <p role="status">Loading {title} accounts…</p>}
    {waiting && <div className="notice account-sign-in" role="status" data-adm-private>
      {status.sign_in.code ? <><p>1. Open this link in the browser where the account you want to add is signed in:<br/><strong className="account-link">{page}</strong></p>
        <p>2. Enter this code there: <strong className="account-code">{status.sign_in.code}</strong></p></> : <p>Asking GitHub for a code…</p>}
      <div className="actions">
        {status.sign_in.code && <><button className="primary" onClick={() => void copy(page, 'Link copied.')}>Copy link</button>
          <button onClick={() => void copy(status.sign_in.code!, 'Code copied.')}>Copy code</button></>}
        <button className="quiet" disabled={busy} onClick={() => void act('accounts_cancel', {})}>Cancel</button></div></div>}
    {token !== undefined && <form className="notice account-sign-in" aria-label={`Add a ${title} account`} data-adm-private onSubmit={event => {
      event.preventDefault(); void act('accounts_add', {value: token}, 'Account added.').then(ok => {if (ok) setToken(undefined);});}}>
      <p>1. Open this link in the browser where the account you want to add is signed in, and generate a token:<br/><strong className="account-link">{page}</strong><br/>
        Give it the permissions Organizations and Project settings, both at least Read only. An AI can do with this token what you allow here.</p>
      <label>2. Paste it here<input type="password" autoComplete="off" spellCheck={false} placeholder="sbp_…" value={token} disabled={busy} onChange={event => setToken(event.target.value)}/></label>
      <div className="actions"><button type="button" onClick={() => void copy(page, 'Link copied.')}>Copy link</button>
        <button className="primary" disabled={busy || !token.trim()}>Add</button>
        <button type="button" className="quiet" disabled={busy} onClick={() => setToken(undefined)}>Cancel</button></div></form>}
    {status?.sign_in.state === 'failed' && <p className="error" role="alert">{status.sign_in.error}</p>}
    {status?.sign_in.state === 'done' && <p role="status" data-adm-private>{status.sign_in.account} is signed in. Choose its projects below.</p>}
    {status && !status.accounts.length && !waiting && <p className="muted">No accounts yet. {project ? 'This project uses' : 'Every project uses'} this Mac’s own {title} login.{project && ' Add an account on the Accounts page.'}</p>}
    <ul className="attention" aria-label="Signed-in accounts" data-adm-private hidden={!!project}>{status?.accounts.map(item => {
      const used = status.projects.filter(row => row.account === item.id);
      return <li key={item.id}><div><strong>{item.name}</strong><small>{used.length ? 'Used by ' + used.map(row => row.name).join(', ') : 'Not used yet'}</small></div>
        <button disabled={busy || !!used.length} title={used.length ? 'First choose another login for its projects.' : undefined} aria-label={`Remove ${item.name}`} onClick={() => void remove(item.id)}>Remove</button></li>;
    })}</ul>
    {!!status?.accounts.length && <>{!project && <h3>Projects</h3>}<div className="fields" data-adm-private>{status.projects.filter(row => !project || row.id === project).map(row => {
      const known = access[row.id] ?? {};
      const fits = status.accounts.filter(item => ['write', 'open'].includes(known[item.id]));
      return <label key={row.id}>{row.name}
        <select aria-label={`${title} account for ${row.name}`} disabled={busy} value={row.account ?? (row.own_token ? 'key' : '')} onChange={event => void choose(row, event.target.value || null)}>
          <option value="">This Mac’s own login</option>
          {row.own_token && <option value="key" disabled>A token from Key Manager</option>}
          {status.accounts.map(item => <option key={item.id} value={item.id} disabled={known[item.id] === 'none'}>{item.name}{known[item.id] && ' · ' + can[known[item.id]]}</option>)}
        </select>
        <small>{row.place ?? missing}{!row.account && !row.own_token && fits.length === 1 && ` · Suggested: ${fits[0].name}`}</small></label>;
    })}</div></>}
  </section>;
}
