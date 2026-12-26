import {useCallback, useEffect, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {actionFeedback, chooseAction, confirmAction} from './action-feedback';
import {AgentTerminal} from './agent-terminal';
import {ModuleTitle} from './module-guide';
import {RemoteApprovals} from './remote-approvals';

type Mode = 'allow' | 'ask' | 'local' | 'deny';
type Rule = {id: string; mode: Mode; project: string; agent: string; operation: string; resource: string; environment: string;
  session: string; expires: number | null; active: boolean; source: string};
type Choice = 'once' | 'session' | 'project' | 'window' | 'reject' | 'all';
type Request = {id: string; review_digest: string; kind: string; agent: string; client: string; project_name: string; operation: string;
  tool: string; arguments: Record<string, unknown>; reason: string; current: string; proposed: string; consequence: string; recovery: string;
  risk: string; hidden: boolean; recommendation: Choice; created: number; expires: number; state: string; choices: Choice[]; choice?: Choice; channel?: string;
  receipt: {result: string} | null};
type Policy = {rolled_back: boolean; allow_all: number | null; rules: Rule[]; requests: Request[]; agents: string[]; operations: string[]; environments: string[]};
type Channel = {state: 'off' | 'connected' | 'waiting_for_owner' | 'pairing_expired'; bot?: string; linked?: number; last_error?: string | null};

const modes: Record<Mode, string> = {allow: 'Allow', ask: 'Ask me', local: 'Ask me on this Mac', deny: 'Deny'};
const choiceNames: Record<Choice, string> = {once: 'Allow once', session: 'Allow for this session', project: 'Always allow in this project', window: 'Allow for 1 hour', reject: 'Reject', all: 'Allow all'};
const times: [number, string][] = [[30, '30 minutes'], [60, '1 hour'], [240, '4 hours'], [480, '8 hours'], [1440, '24 hours']];
const channels: Record<string, string> = {local_owner: 'this Mac', telegram: 'Telegram', adm_cloud: 'your approval page'};
const outcomes: Record<string, string> = {approved: 'Approved, not used yet', allowed: 'Allowed by rule', executing: 'Started, result unknown',
  completed: 'Used', rejected: 'Rejected', expired: 'Expired', void: 'Withdrawn after an access change'};
const results: Record<string, string> = {returned: 'the call returned; check its job or output', error: 'the call failed'};
const draft = {mode: 'ask' as Mode, project: '*', agent: '*', operation: '', environment: '*', resource: '', days: ''};
const text = (value: unknown) => typeof value === 'string' ? value : JSON.stringify(value);

export function PermissionRules({projects}: {projects: Project[]}) {
  const [policy, setPolicy] = useState<Policy>();
  const [rule, setRule] = useState(draft);
  const [minutes, setMinutes] = useState(60);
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
  const decide = (row: Request, choice: Choice) => run(row.id, async () => {
    const lasting = choice === 'project' || choice === 'session' || choice === 'window';
    if (lasting && !await confirmAction(`${choiceNames[choice]}: ${sentence(row.operation)} in ${row.project_name}, for ${row.agent}. `
      + 'This covers every call of this operation, not only the one shown.' + (choice === 'session' ? ' It ends with this connection, or after 12 hours.' : choice === 'window' ? ' For one hour this agent can run anything your macOS user can, except change ADM, your Keychain or startup items.' : ''))) return null;
    await adm('policy_decide', {id: row.id, review_digest: row.review_digest, choice});
    return choice === 'reject' ? 'Rejected. The agent was told not to repeat it.' : `${choiceNames[choice]}. Saved.`;
  });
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
  const allowAll = (on: boolean) => run('all', async () => {
    const time = times.find(([value]) => value === minutes)![1];
    if (!await confirmAction(on ? `Allow all requests for ${time}? Claude, ChatGPT and every other connected agent then work without asking, each in the projects it is connected to. `
      + 'That includes pushing to main, deploying, changing live databases and deleting files anywhere on this Mac. Some of that cannot be undone. '
      + 'ADM still asks for sudo, store releases, payments and updates of ADM itself. A rule that says Deny still holds.'
      : 'Stop allowing all requests? Background commands that run because of it stop, and agents ask you again.')) return null;
    await adm('policy_allow_all', {minutes: on ? minutes : null, confirmed: true});
    return on ? `All requests are allowed for ${time}.` : 'Agents ask you again.';
  });
  const restore = () => run('restore', async () => {
    if (!await confirmAction('Restore the access agents had before the rollback? Your permission rules apply again.')) return null;
    await adm('policy_restore', {confirmed: true});
    return 'Earlier access restored.';
  });
  const nameOf = (id: string) => id === '*' ? 'all projects' : projects.find(p => p.id === id)?.name ?? 'a removed project';
  const set = (name: keyof typeof draft) => (event: {target: {value: string}}) => setRule(previous => ({...previous, [name]: event.target.value}));
  const broadAllow = rule.mode === 'allow' && (rule.project === '*' || rule.operation === '*');
  const pending = policy?.requests.filter(row => row.state === 'pending') ?? [];
  const past = policy?.requests.filter(row => row.state !== 'pending') ?? [];

  return <>
    {policy?.rolled_back && <section className="panel" aria-label="Access after rollback"><div className="setting-row"><div><b>Access is limited after a rollback</b>
      <small>The older version could not follow your rules, so ADM removed every permission that needs you.</small></div>
      <button disabled={!!busy} onClick={() => void restore()}>Restore earlier access</button></div></section>}
    <section className="panel" aria-label="Allow all requests">
      <div className="setting-row"><div><b>Allow all requests</b>
        <small>{policy?.allow_all ? `On until ${stamp(policy.allow_all)}, for Claude, ChatGPT and other agents. Then agents ask you again.`
          : 'For a time you choose, no agent asks you. ADM still asks for sudo, store releases, payments and its own updates.'}</small></div>
        <div className="actions">{policy?.allow_all ? <button className="danger" disabled={!!busy} onClick={() => void allowAll(false)}>Stop now</button>
          : <><select aria-label="For how long" value={minutes} disabled={!!busy} onChange={event => setMinutes(Number(event.target.value))}>
              {times.map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select>
            <button disabled={!!busy || !policy} onClick={() => void allowAll(true)}>Allow all</button></>}</div></div>
    </section>
    <section className="panel" aria-label="Agent requests" data-adm-private>
      <div className="section-heading"><h2>Agent requests{pending.length ? ` (${pending.length})` : ''}</h2></div>
      {error && <p className="error" role="alert">{error}</p>}
      {!policy && !error && <p role="status">Loading requests…</p>}
      {policy && !pending.length && <p className="muted">No agent is waiting for you. A request appears here when a rule says Ask me, or when an agent needs an operation it lacks.</p>}
      {pending.map(row => <article key={row.id} className="permission-request" aria-label={`${row.project_name}: ${sentence(row.operation)}`}>
        <h3>{row.project_name} · {sentence(row.operation)}</h3>
        <p>{row.proposed}</p>
        {row.hidden && <p className="error">Part of a value is hidden because it looks like a secret or is very long. It would run exactly as the agent sent it. Reject it if you did not expect this.</p>}
        {row.reason && <p>Agent’s reason: {row.reason}</p>}
        {!!Object.keys(row.arguments).length && <dl className="permission-values"><div><dt>Tool</dt><dd><code>{row.tool}</code></dd></div>
          {Object.entries(row.arguments).map(([name, value]) => <div key={name}><dt>{name}</dt><dd><code>{text(value)}</code></dd></div>)}</dl>}
        <dl className="permission-facts">
          <div><dt>Agent</dt><dd>{row.agent} (calls itself {row.client})</dd></div>
          <div><dt>Now</dt><dd>{row.current}</dd></div>
          <div><dt>Effect</dt><dd>{row.consequence}</dd></div>
          <div><dt>Undo</dt><dd>{row.recovery}</dd></div>
          <div><dt>Risk</dt><dd>{sentence(row.risk)}. Suggested: {choiceNames[row.recommendation].toLowerCase()}.</dd></div>
          <div><dt>Expires</dt><dd>{stamp(row.expires)}</dd></div>
        </dl>
        <div className="actions">{row.choices.map(choice => <button key={choice} disabled={!!busy}
          className={choice === row.recommendation ? 'primary' : ''} onClick={event => {if (event.isTrusted) void decide(row, choice);}}>{choiceNames[choice]}</button>)}</div>
      </article>)}
      {!!past.length && <details><summary>Past requests ({past.length})</summary>
        <ul className="attention">{past.map(row => <li key={row.id}><div><strong>{row.project_name}</strong><small>{sentence(row.operation)}</small>
          <span>{outcomes[row.state] ?? sentence(row.state)}{row.state === 'completed' && row.receipt ? ` · ${results[row.receipt.result] ?? 'result unknown'}` : ''}
            {row.channel ? ` · decided on ${channels[row.channel] ?? row.channel}` : ''} · {stamp(row.created)}</span></div></li>)}</ul></details>}
    </section>

    <section className="panel" aria-label="Permission rules">
      <div className="section-heading"><ModuleTitle topic="Permission rules" icon="Shield"/></div>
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
