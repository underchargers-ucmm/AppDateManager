import {useCallback, useEffect, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {actionFeedback, chooseAction, confirmAction} from './action-feedback';
import {AgentTerminal} from './agent-terminal';
import {ModuleTitle} from './module-guide';
import {RemoteApprovals} from './remote-approvals';

type Mode = 'allow' | 'ask' | 'local' | 'deny';
type Rule = {id: string; mode: Mode; project: string; agent: string; operation: string; resource: string; environment: string;
  session: string; expires: number | null; active: boolean; source: string};
export type Choice = 'once' | 'session' | 'project' | 'window' | 'reject' | 'all';
export type Request = {id: string; review_digest: string; kind: string; agent: string; client: string; session: string; project_name: string; project: string; operation: string;
  tool: string; arguments: Record<string, unknown>; reason: string; current: string; proposed: string; consequence: string; recovery: string;
  risk: string; hidden: boolean; recommendation: Choice; created: number; expires: number; state: string; choices: Choice[]; choice?: Choice; channel?: string;
  receipt: {result: string} | null};
export type Policy = {rolled_back: boolean; allow_all: boolean; rules: Rule[]; requests: Request[]; agents: string[]; operations: string[]; environments: string[]};
type Channel = {state: 'off' | 'connected' | 'waiting_for_owner' | 'pairing_expired'; bot?: string; linked?: number; last_error?: string | null};

const modes: Record<Mode, string> = {allow: 'Allow', ask: 'Ask me', local: 'Ask me on this Mac', deny: 'Deny'};
export const choiceNames: Record<Choice, string> = {once: 'Allow once', session: 'Allow for this session', project: 'Always allow in this project', window: 'Allow for 1 hour', reject: 'Reject', all: 'Approve all'};
const channels: Record<string, string> = {trusted_agent: 'Trusted Agent Mode, not you', local_owner: 'this Mac', telegram: 'Telegram', adm_cloud: 'your approval page'};
export const outcomes: Record<string, string> = {approved: 'Approved, not used yet', allowed: 'Allowed by rule', executing: 'Started, result unknown',
  completed: 'Used', rejected: 'Rejected', expired: 'Expired', void: 'Withdrawn after an access change'};
export const results: Record<string, string> = {returned: 'the call returned; check its job or output', error: 'the call failed'};
const draft = {mode: 'ask' as Mode, project: '*', agent: '*', operation: '', environment: '*', resource: '', days: ''};

/** Null when the owner changed his mind. */
export async function decide(row: Request, choice: Choice) {
  const lasting = choice === 'project' || choice === 'session' || choice === 'window';
  if (lasting && !await confirmAction(`${choiceNames[choice]}: ${sentence(row.operation)} in ${row.project_name}, for ${row.agent}. `
    + 'This covers every call of this operation, not only the one shown.' + (choice === 'session' ? ' It ends with this connection, or after 12 hours.' : choice === 'window' ? ' For one hour this agent can run anything your macOS user can, except change ADM, your Keychain or startup items.' : ''))) return null;
  await adm('policy_decide', {id: row.id, review_digest: row.review_digest, choice});
  return choice === 'reject' ? 'Rejected. The agent was told not to repeat it.' : `${choiceNames[choice]}. Saved.`;
}

export function ApproveAll({policy, changed}: {policy?: Pick<Policy, 'allow_all'>; changed: () => Promise<void>}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = async (on: boolean) => {
    if (on && !await confirmAction('Turn on Trusted Agent Mode? It stays on until you turn it off. Claude, ChatGPT and every other connected agent then work without asking, each in the projects it is connected to. '
      + 'That includes pushing to main, deploying, changing live databases and deleting files anywhere on this Mac. Some of that cannot be undone. '
      + 'It also includes store releases and updates for your users, sudo (macOS may still ask for Touch ID), routine settings of ADM, and updates of ADM itself. ADM still asks before a payment it recognizes, and before an agent gets more access than it has. A rule that says Deny still holds. The activity record says what ran because of this mode, not that you approved it.')) return;
    setBusy(true); setError('');
    try {
      await adm('policy_allow_all', {on, confirmed: true}); await changed();
      actionFeedback(on ? 'Everything is approved until you turn it off.' : 'Agents ask you again. Background commands that ran because of it were stopped.');
    } catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  return <div className="approve-all"><div><b>Trusted Agent Mode</b><small>{policy?.allow_all ? 'On, until you turn it off' : 'Off: agents ask you'}</small></div>
    <button role="switch" aria-checked={policy?.allow_all ?? false} aria-label="Trusted Agent Mode" disabled={busy || !policy} onClick={() => void set(!policy?.allow_all)}>{policy?.allow_all ? 'On' : 'Off'}</button>
    {error && <p className="error" role="alert">{error}</p>}</div>;
}

export function ClearChats({changed}: {changed: () => Promise<void>}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const clear = async () => {
    if (!await confirmAction('Clear all chats? Every request that waits is cancelled and cannot be approved any more. Open questions end without an answer. '
      + 'Your permissions and Trusted Agent Mode stay as they are. The activity record on this Mac keeps what was done.')) return;
    setBusy(true); setError('');
    try {await adm('policy_clear', {confirmed: true}); await changed(); actionFeedback('All chats are cleared.');}
    catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  return <div className="approve-all"><small>Cancels all that waits</small><button disabled={busy} onClick={() => void clear()}>Clear all chats</button>
    {error && <p className="error" role="alert">{error}</p>}</div>;
}

export function PermissionRules({projects}: {projects: Project[]}) {
  const [policy, setPolicy] = useState<Policy>();
  const [rule, setRule] = useState(draft);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const load = useCallback(async () => setPolicy(await adm<Policy>('policy_status')), []);
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {const next = await adm<Policy>('policy_status'); if (live) setPolicy(next);}
      catch (reason) {if (live) setError(String(reason));}
      finally {if (live) timer = setTimeout(poll, 5000);}
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, []);

  const run = async (id: string, work: () => Promise<string | null>) => {
    if (busy) return;
    setBusy(id); setError('');
    try {
      const done = await work();
      if (done) {await load(); actionFeedback(done);}
    } catch (reason) {setError(String(reason));} finally {setBusy('');}
  };
  const save = () => run('save', async () => {
    const scope = `${rule.operation === '*' ? 'every operation' : sentence(rule.operation)} in ${nameOf(rule.project)}`;
    if (!await confirmAction(`${modes[rule.mode]}: ${scope}, for ${rule.agent === '*' ? 'every agent' : rule.agent}.`)) return null;
    const {days, resource, ...fields} = rule;
    await adm('policy_save', {confirmed: true, rule: {...fields, resource: resource.trim() || '*',
      expires: days ? Date.now() / 1000 + Number(days) * 86400 : null}});
    setRule(draft);
    return 'Rule saved.';
  });
  const remove = (item: Rule) => run(item.id, async () => {
    if (!await confirmAction(`Remove this rule? ${sentence(item.operation === '*' ? 'every operation' : item.operation)} will follow the remaining rules and grants.`)) return null;
    await adm('policy_remove', {id: item.id, confirmed: true});
    return 'Rule removed.';
  });
  const restore = () => run('restore', async () => {
    if (!await confirmAction('Restore the access agents had before the rollback? Your permission rules apply again.')) return null;
    await adm('policy_restore', {confirmed: true});
    return 'Earlier access restored.';
  });
  const nameOf = (id: string) => id === '*' ? 'all projects' : projects.find(p => p.id === id)?.name ?? 'a removed project';
  const set = (name: keyof typeof draft) => (event: {target: {value: string}}) => setRule(previous => ({...previous, [name]: event.target.value}));
  const broadAllow = rule.mode === 'allow' && (rule.project === '*' || rule.operation === '*');

  return <>
    {policy?.rolled_back && <section className="panel" aria-label="Access after rollback"><div className="setting-row"><div><b>Access is limited after a rollback</b>
      <small>The older version could not follow your rules, so ADM removed every permission that needs you.</small></div>
      <button disabled={!!busy} onClick={() => void restore()}>Restore earlier access</button></div></section>}
    <section className="panel" aria-label="Permission rules">
      <div className="section-heading"><ModuleTitle topic="Permission rules" icon="Shield"/></div>
      {error && <p className="error" role="alert">{error}</p>}
      {policy && !policy.rules.length && <p className="muted">No rules. Every granted operation runs without asking.</p>}
      {!!policy?.rules.length && <ul className="attention">{policy.rules.map(item => <li key={item.id}><div>
        <strong>{modes[item.mode]}</strong><small>{item.operation === '*' ? 'Every operation' : sentence(item.operation)}</small>
        <span>{sentence(nameOf(item.project))} · {item.agent === '*' ? 'every agent' : item.agent}
          {item.environment !== '*' && ` · ${item.environment}`}{item.resource !== '*' && ` · ${item.resource}`}{item.session !== '*' && ' · one session'}
          {item.expires && ` · until ${stamp(item.expires)}`}{!item.active && ' · inactive: expired, or project access changed'}
          {item.source !== 'local_owner' && ` · from ${channels[item.source] ?? item.source}`}</span></div>
        <button disabled={!!busy} aria-label={`Remove rule: ${modes[item.mode]} ${sentence(item.operation === '*' ? 'every operation' : item.operation)} in ${nameOf(item.project)}`}
          onClick={() => void remove(item)}>Remove</button></li>)}</ul>}
      <form onSubmit={event => {event.preventDefault(); void save();}}>
        <h3>Add a rule</h3>
        <div className="fields">
          <label>When an agent wants to<select value={rule.operation} onChange={set('operation')}><option value="" disabled>Choose an operation</option><option value="*">Use any operation</option>
            {policy?.operations.map(op => <option key={op} value={op}>{sentence(op)}</option>)}</select></label>
          <label>In<select value={rule.project} onChange={set('project')}><option value="*">All projects</option>
            {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label>Then<select value={rule.mode} onChange={set('mode')}>{Object.entries(modes).map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select></label>
        </div>
        <details><summary>Limit by agent, environment, resource or time</summary><div className="fields">
          <label>Agent connection<select value={rule.agent} onChange={set('agent')}><option value="*">Every agent</option>
            {policy?.agents.map(name => <option key={name}>{name}</option>)}</select></label>
          <label>Environment<select value={rule.environment} onChange={set('environment')}><option value="*">Any</option>
            {policy?.environments.map(name => <option key={name} value={name}>{sentence(name)}</option>)}</select></label>
          <label>Folder, device or exact command<input value={rule.resource} placeholder="/Users/me/project/**" maxLength={1000} onChange={set('resource')}/></label>
          <label>Expires after (days)<input type="number" min={1} max={365} value={rule.days} placeholder="Never" onChange={set('days')}/></label>
        </div></details>
        {broadAllow && <p className="muted">An Allow rule needs one operation and one project.</p>}
        <div className="actions"><button className="primary" disabled={!!busy || !policy || !rule.operation || broadAllow}>{busy === 'save' ? 'Saving…' : 'Save rule'}</button></div>
      </form>
    </section>
    <AgentTerminal projects={projects}/>
    <RemoteApprovals/>
    <OwnerChannel/>
  </>;
}

function OwnerChannel() {
  const [channel, setChannel] = useState<Channel>();
  const [token, setToken] = useState('');
  const [pairing, setPairing] = useState<{url: string; code: string; bot: string}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    const read = () => void adm<Channel>('owner_channel_status').then(value => {
      if (!live) return;
      setChannel(value);
      if (value.state === 'connected') setPairing(undefined);
    }).catch(reason => {if (live) setError(String(reason));});
    read();
    const timer = setInterval(read, 4000);
    return () => {live = false; clearInterval(timer);};
  }, []);
  const act = async (work: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setError('');
    try {await work(); setChannel(await adm<Channel>('owner_channel_status'));}
    catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const connect = () => act(async () => {
    if (!await confirmAction('Send approval requests to Telegram? Messages include the project name, tool and the exact values an agent wants to use, with known secrets hidden. '
      + 'Telegram bot chats are not end-to-end encrypted. Requests set to this Mac only are announced without details.')) return;
    setPairing(await adm('owner_channel_link', {token: token.trim(), confirmed: true}));
    setToken('');
  });
  const disconnect = () => act(async () => {
    if (await chooseAction('ADM will delete the saved bot token. Pending requests stay here.', [{label: 'Disconnect', value: 'yes', primary: true}], 'Disconnect Telegram') !== 'yes') return;
    await adm('owner_channel_unlink', {confirmed: true});
    setPairing(undefined);
  });
  return <section className="panel" aria-label="Approve in Telegram" data-adm-private>
    <div className="section-heading"><ModuleTitle topic="Approve in Telegram" icon="Monitor"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {channel?.last_error && <p className="error" role="alert">{channel.last_error}</p>}
    {!channel && !error && <p role="status">Checking the connection…</p>}
    {channel?.state === 'connected' && <div className="setting-row"><div><b>Connected to @{channel.bot}</b>
      <small>Only the paired Telegram account can decide. New access to Terminal, host files and ADM maintenance stays on this Mac.</small></div>
      <button disabled={busy} onClick={() => void disconnect()}>Disconnect</button></div>}
    {channel?.state === 'waiting_for_owner' && <>{pairing ? <><p>On your phone, open the bot @{pairing.bot} and send this message within 10 minutes:</p>
      <p><code>/start {pairing.code}</code></p></> : <p>Pairing is open for @{channel.bot}. Start again if you no longer have the code.</p>}
      <button disabled={busy} onClick={() => void disconnect()}>Cancel pairing</button></>}
    {channel && (channel.state === 'off' || channel.state === 'pairing_expired') && <form onSubmit={event => {event.preventDefault(); void connect();}}>
      <p>{channel.state === 'off' ? 'Create a bot with @BotFather in Telegram, then paste its token. The token is stored in macOS Keychain.' : 'The pairing code expired. Paste the bot token to get a new one.'}</p>
      <div className="fields"><label>Bot token<input type="password" autoComplete="off" value={token} disabled={busy} onChange={event => setToken(event.target.value)}/></label></div>
      <div className="actions"><button className="primary" disabled={busy || !token.trim()}>{busy ? 'Connecting…' : 'Connect Telegram'}</button></div>
    </form>}
  </section>;
}
