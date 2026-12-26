import {useCallback, useEffect, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {confirmAction} from './action-feedback';
import {NavIcon} from './nav-icon';
import {BrowserLab} from './browser-lab';

export type Config = {enabled: boolean; browser_enabled: boolean; browser_profile: string; review_mode: "chat" | "codex"; chat_url: string; chat_send_enabled: boolean; daily_limit: number; rules: string; revision: number};
export type ChromeProfile = {id: string; name: string};
export type Decision = {project: string; request_id: string; request_sha256: string; state: string; created: number; policy_current: boolean; owner_approval_required?: boolean; chat_prompt?: string; chat_url?: string;
  request: {kind: string; question: string; evidence: string; requires_owner: boolean; sha?: string; options?: string[]};
  dispatch?: {result: string; explanation: string; at: number} | null;
  response?: {recommendation: string; reason: string; next_safe_steps: string[]; choice?: string}};
type Connection = {ready: boolean; tested: number; checks: {label: string; ok: boolean | null; detail: string}[]};
export type SharedReviewer = Partial<Pick<Config, "enabled"|"browser_enabled"|"browser_profile"|"review_mode"|"daily_limit"|"rules">>;
export type Workspace = {config: Config; codex_available: boolean; requests: Decision[]; shared?: {defaults: SharedReviewer; revision: number; overrides: string[]}};
export const pending = new Set(['running','awaiting_chat','chat_sending','chat_sent','chat_uncertain']);
export const needsOwner = (item: Decision) => ['deferred','failed','owner_notified'].includes(item.state);
const states: Record<string, [string, string]> = {
  running: ['Reviewing', 'running'], awaiting_chat: ['Awaiting ChatGPT', 'running'],
  chat_sending: ['Sending question', 'running'], chat_sent: ['Waiting for reply', 'running'],
  chat_uncertain: ['Send uncertain', 'uncertain'], deferred: ['Deferred', 'queued'],
  owner_notified: ['Owner question sent · confirmation pending', 'queued'],
  failed: ['Failed', 'failed'], answered: ['Answered', 'success'], owner_reviewed: ['Owner reviewed', 'success'],
};
export const stateLabel = (item: Decision) => !item.policy_current ? ['Policy changed','uncertain']
  : item.state === 'deferred' && item.owner_approval_required ? ['Needs your decision', 'queued'] : states[item.state] ?? [sentence(item.state),''];

const answerable = (item: Decision) => needsOwner(item) || ['awaiting_chat','chat_sent','chat_uncertain'].includes(item.state);

/** The answer so far, and the owner's own: one click on a choice, or his own words. */
export function Answer({item, done}: {item: Decision; done: (message: string) => Promise<void>}) {
  const [words, setWords] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const send = async (answer: {choice: string} | {instruction: string}) => {
    setBusy(true); setError('');
    try {
      await adm('ai_bridge_owner_note', {project: item.project, request_id: item.request_id, request_sha256: item.request_sha256, ...answer, confirmed: true});
      await done('Answered: ' + ('choice' in answer ? answer.choice : answer.instruction));
    } catch (e) {setError(String(e));}
    finally {setBusy(false);}
  };
  const open = answerable(item);
  return <>
    {item.request.options && !open && <ul className="ai-options">{item.request.options.map(option => <li key={option} className={option === item.response?.choice ? 'chosen' : ''}>
      {option}{option === item.response?.choice && ' ✓'}</li>)}</ul>}
    {open && <div className="ai-owner-note">
      {item.request.options && <div className="ai-choices" role="group" aria-label="Choose an answer">{item.request.options.map(option =>
        <button key={option} disabled={busy} onClick={event => {if (event.isTrusted) void send({choice: option});}}>{option}</button>)}</div>}
      <form onSubmit={event => {event.preventDefault(); void send({instruction: words.trim()});}}>
        <input aria-label="Your own answer" placeholder={item.request.options ? 'Or write your own answer' : 'Write your answer'} maxLength={3500} value={words} disabled={busy}
          onChange={e => setWords(e.target.value)}/>
        <button disabled={busy || !words.trim()}>Answer</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
    </div>}
  </>;
}

export function AiWorkspace({project}: {project: Project}) {
  const [value, setValue] = useState<Workspace>();
  const [draft, setDraft] = useState<Config>();
  const [profiles, setProfiles] = useState<ChromeProfile[]>([]);
  const [filter, setFilter] = useState('all');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [share, setShare] = useState(false);
  const [connection, setConnection] = useState<Connection>();
  const load = useCallback(async (reset = false) => {
    const next = await adm<Workspace>('ai_bridge_status', {project: project.id});
    setValue(next);
    if (reset) {
      setDraft(next.config);
      setProfiles(await adm<ChromeProfile[]>('ai_bridge_browser_profiles', {project: project.id}));
    }
  }, [project.id]);
  useEffect(() => {void load(true).catch(e => setError(String(e)));}, [load]);
  const running = value?.requests.some(item => pending.has(item.state)) ?? false;
  // Local receipt reads only while a request is pending; no inference on a timer.
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void load().catch(e => setError(String(e))), 4000);
    return () => window.clearInterval(timer);
  }, [running, load]);
  const dirty = !!draft && !!value && JSON.stringify(draft) !== JSON.stringify(value.config);
  const refresh = async () => {
    setBusy(true); setError(''); setNotice('');
    try {await load(!dirty); setNotice(dirty ? 'Inbox refreshed. Unsaved settings kept.' : 'Workspace refreshed.');}
    catch (e) {setError(String(e));}
    finally {setBusy(false);}
  };
  const act = async (action: string, data: Record<string, unknown>, message: string, reset = false) => {
    setBusy(true); setError(''); setNotice('');
    try {
      await adm(action, {project: project.id, ...data});
      await load(reset); setNotice(message);
    } catch (e) {setError(String(e));}
    finally {setBusy(false);}
  };
  const test = async () => {
    setBusy(true); setError(''); setNotice(''); setConnection(undefined);
    try {setConnection(await adm<Connection>('ai_bridge_check', {project: project.id}));}
    catch (e) {setError(String(e));}
    finally {setBusy(false);}
  };
  const save = async () => {
    if (!draft) return;
    const selected = profiles.find(profile => profile.id === draft.browser_profile);
    const browser = !draft.browser_enabled ? 'Browser access is off.' : selected
      ? 'Chrome opens the existing profile ' + selected.name + ' (' + selected.id + ').'
      : 'Chrome uses its dedicated project profile.';
    const mode = draft.review_mode === 'chat'
      ? 'Conversation: ' + (draft.chat_url || 'not assigned') + (share ? '. It may be shared with another project; every prompt names its own project.\n' : '.\n')
        + (draft.chat_send_enabled ? 'Allow prepared QA questions in this exact chat only. Confirm it is open in the selected profile. Chrome Automation and JavaScript permissions require local approval. No transcript reads.' : 'Prepared prompts only; no automatic browser send.')
      : 'Use the independent Codex CLI reviewer without conversation history.';
    if (!await confirmAction('Save permissions for ' + project.name + ' only? Owner-only requests remain deferred.\n\n' + browser + '\n' + mode)) return;
    await act('ai_bridge_configure', {...draft, confirmed: true, as_override:true, share_chat:share}, 'Project permissions saved.', true);
    setConnection(undefined);
  };
  const inherit = async () => {
    if (!value?.shared || !await confirmAction('Use the saved shared reviewer settings for this project? The conversation URL stays assigned. A changed browser or reviewer mode can require sending consent again.')) return;
    await act('ai_bridge_inherit', {revision:value.config.revision, shared_revision:value.shared.revision, confirmed:true}, 'Shared settings restored.', true);
  };
  const requests = value?.requests ?? [];
  const waiting = requests.filter(item => pending.has(item.state));
  const deferred = requests.filter(needsOwner);
  const resolved = requests.filter(item => !pending.has(item.state) && !needsOwner(item));
  const shown = filter === 'pending' ? waiting : filter === 'owner' ? deferred : filter === 'resolved' ? resolved : requests;
  const saved = value?.config;
  const configStatus = !saved?.enabled ? ['Reviewer off',''] :
    saved.review_mode === 'chat' && !saved.chat_url ? ['Chat not assigned','queued'] :
    running ? ['Review pending','running'] : ['Configured · idle','success'];
  return <section className="ai-workspace" data-adm-private>
    <div className="panel ai-toolbar">
      <div>
        <h2>{project.name}</h2>
        {saved && <div className="ai-meta"><span className={'status '+configStatus[1]}><i/>{configStatus[0]}</span>
          <span>{saved.review_mode === 'chat' ? 'ChatGPT conversation' : 'Independent Codex CLI'}</span></div>}
      </div>
      <div className="actions">
        <button disabled={busy || !saved || dirty} title={dirty ? 'Save or discard your changes first.' : undefined} onClick={() => void test()}>Test connection</button>
        <button disabled={busy || !saved?.browser_enabled} onClick={() => void act('ai_bridge_browser',{target:'chatgpt'},'Chrome launch requested for this project.')}>Open ChatGPT <NavIcon label="Arrow" size={15}/></button>
        <button disabled={busy} onClick={() => void refresh()}><NavIcon label="Refresh" size={15}/> Refresh</button>
      </div>
    </div>
    {error && <div className="banner error" role="alert">{error}<button onClick={() => setError('')}>Dismiss</button></div>}
    {notice && <div className="banner notice" role="status">{notice}<button onClick={() => setNotice('')}>Dismiss</button></div>}
    {busy && <p className="ai-working" role="status"><span className="loading-ring"/> Working…</p>}
    {connection && <section className="panel" aria-label="Connection test" role="status">
      <div className="section-heading"><h2>{connection.ready ? 'Ready to route questions' : 'Routing is not ready'}</h2>
        <button className="quiet" onClick={() => setConnection(undefined)}>Close</button></div>
      <ul className="checks">{connection.checks.map(item => <li key={item.label}>
        <span className={'status ' + (item.ok ? 'success' : item.ok === null ? '' : 'failed')}><i/>{item.ok ? 'OK' : item.ok === null ? 'Not tested' : 'Fix'}</span>
        <strong>{item.label}</strong><span>{item.detail}</span></li>)}</ul>
      <small>No message was sent. This checks the route, not whether a signed-in model will answer.</small></section>}
    {!value || !draft ? <section className="panel"><p className="empty" role="status">{error ? 'Unable to load local permissions. Refresh to try again.' : 'Loading local permissions…'}</p></section> :
    <div className="ai-layout">
      <section className="panel ai-inbox">
        <div className="section-heading">
          <div><h2>Decision inbox</h2><small>{waiting.length} pending · {deferred.length} need you</small></div>
          <select aria-label="Filter decisions" value={filter} onChange={e=>setFilter(e.target.value)}>
            <option value="all">All ({requests.length})</option>
            <option value="pending">Pending ({waiting.length})</option>
            <option value="owner">Needs you ({deferred.length})</option>
            <option value="resolved">Resolved ({resolved.length})</option>
          </select>
        </div>
        {shown.length === 0 && <p className="empty">{requests.length ? 'No questions in this view.' : 'No questions yet. Claude can submit a QA request when the reviewer is enabled.'}</p>}
        {shown.map(item => {
          const [label,tone] = stateLabel(item);
          return <article className="ai-request" key={item.request_id}>
            <div className="ai-request-head"><span className={'status '+tone}><i/>{label}</span><time dateTime={new Date(item.created*1000).toISOString()}>{stamp(item.created)}</time></div>
            <h3>{item.request.question}</h3>
            <small>{item.request.kind.replaceAll('_',' ')}{item.request.sha ? ' · '+item.request.sha.slice(0,7) : ' · No revision'}</small>
            {!item.policy_current && <p className="ai-warning">Local policy changed. Do not rely on the earlier recommendation.</p>}
            {item.request.evidence && <details><summary>Evidence</summary><p className="ai-text">{item.request.evidence}</p></details>}
            {item.chat_prompt && <details>
              <summary>Prepared prompt</summary>
              <textarea readOnly rows={5} value={item.chat_prompt} aria-label="Prepared ChatGPT prompt"/>
              {item.state === 'awaiting_chat' && <button disabled={busy} onClick={() => void navigator.clipboard.writeText(item.chat_prompt!).then(() => setNotice('Prompt copied. Paste into the assigned conversation only.')).catch(e => setError(String(e)))}>Copy prompt</button>}
            </details>}
            {['awaiting_chat','chat_uncertain'].includes(item.state) && item.dispatch && <p className="ai-warning"><strong>Not routed.</strong> {item.dispatch.explanation}</p>}
            {needsOwner(item) && item.owner_approval_required && <p className="ai-warning">Only you can authorize this. An answer from ChatGPT, or a note here, does not approve it with the provider. Until you decide, Claude skips this item and continues other QA.</p>}
            {item.response && <div className="ai-response">
              <strong>{item.response.recommendation === 'defer_owner' ? 'Left for you to decide' : sentence(item.response.recommendation)}</strong>
              <p className="ai-text">{item.response.reason}</p>
              {item.response.next_safe_steps.length > 0 && <ul>{item.response.next_safe_steps.map((step,index) => <li key={index}>{step}</li>)}</ul>}
            </div>}
            <Answer item={item} done={async message => {await load(); setNotice(message);}}/>
          </article>;
        })}
      </section>
      <section className="panel ai-settings">
        <div className="section-heading"><h2>Reviewer setup</h2>{dirty && <span className="status queued">Unsaved</span>}</div>
        {!!Object.keys(value.shared?.defaults ?? {}).length && <div className="ai-settings-group">
          <small>{value.shared?.overrides.length ? 'Project override · '+value.shared.overrides.length+' custom settings' : 'Shared reviewer defaults'}</small>
          <button disabled={busy || dirty || (!value.shared?.overrides.length && Object.entries(value.shared?.defaults ?? {}).every(([key,val]) => value.config[key as keyof Config] === val))} onClick={() => void inherit()}>Use shared settings</button>
        </div>}
        <label className="toggle ai-check"><input type="checkbox" checked={draft.enabled} disabled={busy}
          onChange={e => setDraft({...draft, enabled:e.target.checked, chat_send_enabled:e.target.checked && draft.chat_send_enabled})}/> Enable reviewer</label>
        <p>Routine, reversible QA only. No model requests while idle.</p>
        <label className="ai-field">Reviewer mode
          <select value={draft.review_mode} disabled={busy}
            onChange={e => setDraft({...draft, review_mode:e.target.value as Config['review_mode'], chat_send_enabled:false})}>
            <option value="chat">Existing ChatGPT conversation</option>
            <option value="codex">Independent Codex CLI (legacy)</option>
          </select>
        </label>
        {draft.review_mode === 'codex' && <p>{value.codex_available ? 'Codex CLI available.' : 'Codex CLI not detected.'} Does not use your chat history.</p>}
        <div className="ai-settings-group">
          <h3>Browser</h3>
          <label className="toggle ai-check"><input type="checkbox" checked={draft.browser_enabled} disabled={busy}
            onChange={e => setDraft({...draft, browser_enabled:e.target.checked, chat_send_enabled:e.target.checked && draft.chat_send_enabled})}/> Allow browser access</label>
          <label className="ai-field">Chrome profile
            <select value={draft.browser_profile} disabled={busy || !draft.browser_enabled}
              onChange={e => setDraft({...draft, browser_profile:e.target.value, chat_send_enabled:false})}>
              <option value="">Dedicated project profile</option>
              {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name} ({profile.id})</option>)}
              {draft.browser_profile && !profiles.some(profile => profile.id === draft.browser_profile)
                && <option value={draft.browser_profile} disabled>Selected profile unavailable</option>}
            </select>
          </label>
          {draft.review_mode === 'chat' && <>
            <label className="ai-field">ChatGPT conversation URL
              <input type="url" value={draft.chat_url} maxLength={300} disabled={busy}
                placeholder="https://chatgpt.com/c/…" onChange={e => setDraft({...draft, chat_url:e.target.value.trim(), chat_send_enabled:false})}/>
            </label>
            <p>Keep this chat open in the selected Chrome profile.</p>
            <label className="toggle ai-check"><input type="checkbox" checked={share} disabled={busy || draft.chat_url === value.config.chat_url}
              onChange={e => setShare(e.target.checked)}/> Allow sharing this conversation with another project</label>
            <label className="toggle ai-check"><input type="checkbox" checked={draft.chat_send_enabled}
              disabled={busy || !draft.enabled || !draft.browser_enabled || !draft.browser_profile || !draft.chat_url}
              onChange={e => setDraft({...draft, chat_send_enabled:e.target.checked})}/> Allow sending prepared prompts to this chat</label>
            <small>Requires local Chrome Automation permission. ADM does not read replies or cookies.</small>
          </>}
          <button className="quiet ai-extension" disabled={busy || !saved?.browser_enabled} onClick={() => void act('ai_bridge_browser',{target:'extensions'},'Extension manager launch requested. Review extension permissions locally.')}>Manage extensions <NavIcon label="Arrow" size={14}/></button>
        </div>
        <div className="ai-settings-group">
          <h3>Review limits and rules</h3>
          <label className="ai-field">Maximum reviews per 24 hours
            <input type="number" min={1} max={30} value={draft.daily_limit} disabled={busy}
              onChange={e => setDraft({...draft, daily_limit:Number(e.target.value)})}/>
          </label>
          <label className="ai-field">Project-specific owner rules
            <textarea rows={4} value={draft.rules} disabled={busy} maxLength={4000}
              onChange={e => setDraft({...draft,rules:e.target.value})}
              placeholder="ADM builds only. No unapproved hosted changes."/>
          </label>
          <small>No secrets or personal data.</small>
        </div>
        <div className="ai-save actions">
          <button disabled={busy || !dirty} onClick={() => setDraft(value.config)}>Discard changes</button>
          <button className="primary" disabled={busy || !dirty} onClick={() => void save()}>Save permissions</button>
        </div>
        <details className="ai-help"><summary>Connection tools</summary><p>Claude: <code>ask_ai_supervisor</code>, <code>send_ai_chat_prompt</code>, <code>get_ai_supervisor</code>. ChatGPT: <code>submit_ai_decision</code>. Grant the required operations separately. Owner-only questions can be sent as notifications to the authorized chat; a sent notification is not an approval. A decision is advisory, not release or database authorization.</p></details>
      </section>
    </div>}
    <details className="panel ai-browser-lab"><summary>Browser Lab · authorized synthetic tests</summary><BrowserLab project={project}/></details>
  </section>;
}
