import {useCallback, useEffect, useRef, useState} from 'react';
import {adm, sentence, stamp, type Project} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {NavIcon} from './nav-icon';
import {ApproveAll, ClearChats, choiceNames, decide, outcomes, results, type Choice, type Policy, type Request} from './permission-rules';

type Config = {enabled: boolean; chat_send_enabled: boolean; review_mode: string; chat_url: string; browser_profile: string; daily_limit: number; rules: string; revision: number};
type Usage = {limit: number; used: number; remaining: number; next_place_at: number | null; all_free_at: number | null};
type Question = {project: string; request_id: string; request_sha256: string; state: string; created: number; updated: number; policy_current: boolean; owner_approval_required: boolean; approval_note?: string;
  request: {question: string; evidence: string; options?: string[]}; dispatch: {result: string; explanation: string} | null;
  response: {recommendation: string; reason: string; next_safe_steps: string[]; choice?: string; reused?: number} | null};
export type Chats = {projects: Record<string, {config: Config; usage: Usage; requests: Question[]}>; policy: Policy};
type Item = {at: number; question?: Question; approval?: Request};

const forOwner = ['deferred', 'failed', 'owner_notified'];
const atChatGPT = ['running', 'awaiting_chat', 'chat_sending', 'chat_sent', 'chat_uncertain'];
const open = (item: Item) => item.question ? [...forOwner, ...atChatGPT].includes(item.question.state) && item.question.state !== 'running' && item.question.state !== 'chat_sending' : item.approval?.state === 'pending';
/** Waits for the owner, and not only for ChatGPT. An old question of a chat that is long gone does not count. */
const needsYou = (item: Item) => item.question ? item.question.policy_current && (item.question.owner_approval_required || Date.now() / 1000 - item.at < 86400)
  && (forOwner.includes(item.question.state) || atChatGPT.includes(item.question.state) && item.question.owner_approval_required) : item.approval?.state === 'pending';
const left = ({limit, remaining, next_place_at}: Usage) => `${remaining.toLocaleString()} of ${limit.toLocaleString()} questions left.` + (next_place_at ? ` The next place opens ${stamp(next_place_at)}.` : ' Each place opens again after 24 hours.');
const text = (value: unknown) => typeof value === 'string' ? value : JSON.stringify(value);
const agent = ({client, agent: connection, session}: Request) => /chatgpt|openai/i.test(client) ? 'ChatGPT' : session === 'claude-app' || /claude/i.test(client) ? 'Claude' : client || connection;

function waiting(row: Question) {
  if (!row.policy_current) return 'The settings changed since. This question is closed.';
  if (row.state === 'chat_uncertain') return `ChatGPT may not have got this. ${row.dispatch?.explanation ?? ''}`;
  if (row.state === 'awaiting_chat' && row.dispatch && row.dispatch.result !== 'CLICKED') return `Not sent to ChatGPT yet. ${row.dispatch.explanation}`;
  if (row.owner_approval_required) return 'Only you can decide this.';
  if (atChatGPT.includes(row.state)) return row.state === 'chat_sent' ? 'ChatGPT is answering. You can also answer it yourself.' : 'On its way to ChatGPT. You can also answer it yourself.';
  return row.response?.reason && row.response.recommendation === 'defer_owner' ? row.response.reason : 'Waiting for you.';
}

function QuestionBubble({row, answer, clear, busy}: {row: Question; answer: (row: Question, fields: Record<string, unknown>) => void; clear: (row: Question) => void; busy: boolean}) {
  const live = open({at: 0, question: row}) && row.policy_current;
  const done = ['answered', 'owner_reviewed'].includes(row.state) && row.response;
  const mine = row.state === 'owner_reviewed';
  return <>
    <article className="bubble" aria-label="Question from Claude"><small>Claude · {stamp(row.created)}</small>
      <p>{row.request.question}</p>
      {row.request.evidence && <details><summary>Details</summary><p>{row.request.evidence}</p></details>}
      {live && row.request.options && <div className="bubble-choices" role="group" aria-label="Choose an answer">{row.request.options.map(option =>
        <button key={option} disabled={busy} onClick={event => {if (event.isTrusted) answer(row, {choice: option});}}>{option}</button>)}</div>}
      {row.approval_note && <small>{row.approval_note}</small>}
      {!done && <small className="bubble-state">{waiting(row)}</small>}
      {live && row.state === 'awaiting_chat' && row.dispatch?.result === 'DRAFT_EXISTS' &&
        <button disabled={busy} onClick={event => {if (event.isTrusted) clear(row);}}>Clear the box and send</button>}
    </article>
    {done && <article className="bubble mine" aria-label={mine ? 'Your answer' : 'Answer from ChatGPT'}>
      <small>{mine ? row.response!.reused ? `You, on ${stamp(row.response!.reused)}` : 'You' : 'ChatGPT'} · {stamp(row.updated)}</small>
      <p>{row.response!.choice ?? row.response!.reason}</p>
      {!mine && row.response!.choice && row.response!.reason !== row.response!.choice && <small>{row.response!.reason}</small>}
      {!mine && !!row.response!.next_safe_steps.length && <ul>{row.response!.next_safe_steps.map((step, index) => <li key={index}>{step}</li>)}</ul>}
      {row.response!.reused && <small>ADM used your earlier answer to the same question.</small>}
    </article>}
  </>;
}

/** What an AI wants to do on a website in the owner's Chrome, word for word but not as code. */
function WebSteps({row}: {row: Request}) {
  const {profile, fields} = row.arguments as {profile?: string; fields: {page?: string; url?: string; reason?: string; steps?: {do: string; name: string; text?: string}[]}};
  return <><p>{fields.reason ?? 'Open this address. It may do more than show a page.'}</p>
    <p><small>In Chrome{profile && `, profile ${profile}`}: {fields.page ?? fields.url}</small></p>
    {fields.steps && <ol>{fields.steps.map((step, index) => <li key={index}>{step.do === 'fill' ? <>Write in {step.name || 'a field without a name'}: <b className="step-text">{step.text || '(empty)'}</b></> : <>Press <b>{step.name || 'an element without a name'}</b></>}</li>)}</ol>}</>;
}

function ApprovalBubble({row, choose, busy}: {row: Request; choose: (row: Request, choice: Choice) => void; busy: boolean}) {
  const live = row.state === 'pending', web = row.tool === 'use_chrome' && !row.hidden && typeof row.arguments.fields === 'object';
  return <>
    <article className="bubble" aria-label={`Approval for ${agent(row)}: ${sentence(row.operation)}`}><small>{agent(row)} · {stamp(row.created)}</small>
      <p><b>{web ? 'Change a website' : sentence(row.operation)}</b></p>
      {web ? <WebSteps row={row}/> : <p>{row.reason || row.proposed}</p>}
      {row.hidden && <p className="error">Part of a value is hidden because it looks like a secret or is very long. It would run exactly as the agent sent it. Reject it if you did not expect this.</p>}
      {live && !web && !!Object.keys(row.arguments).length && <dl className="permission-values">{Object.entries(row.arguments).map(([name, value]) => <div key={name}><dt>{name}</dt><dd><code>{text(value)}</code></dd></div>)}</dl>}
      {live && !web && <small>{row.consequence} {row.recovery}</small>}
      {live && <div className="bubble-choices">{row.choices.map(choice => <button key={choice} disabled={busy} className={choice === row.recommendation ? 'primary' : ''}
        onClick={event => {if (event.isTrusted) choose(row, choice);}}>{choiceNames[choice]}</button>)}</div>}
      <details><summary>More about this</summary><dl className="permission-facts">
        <div><dt>Connection</dt><dd>{row.agent}, calls itself {row.client}</dd></div><div><dt>Tool</dt><dd><code>{row.tool}</code></dd></div>
        {row.reason && <div><dt>What happens</dt><dd>{row.proposed}</dd></div>}<div><dt>Now</dt><dd>{row.current}</dd></div>
        <div><dt>Risk</dt><dd>{sentence(row.risk)}</dd></div><div><dt>Ends</dt><dd>{stamp(row.expires)}</dd></div></dl></details>
    </article>
    {!live && <article className={row.choice ? 'bubble mine' : 'bubble note'}><p>{row.choice ? row.choice === 'reject' ? 'Rejected' : choiceNames[row.choice] : outcomes[row.state] ?? sentence(row.state)}</p>
      {row.state === 'completed' && row.receipt && <small>{sentence(results[row.receipt.result] ?? 'result unknown')}</small>}</article>}
  </>;
}

/** One chat for each project: questions, their answers and approvals, oldest first. */
export function ProjectChats({projects, selected, choose, setup}: {projects: Project[]; selected?: string; choose: (id: string) => void; setup: () => void}) {
  const [data, setData] = useState<Chats>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [words, setWords] = useState('');
  const thread = useRef<HTMLDivElement>(null);
  const load = useCallback(async () => setData(await adm<Chats>('ai_bridge_chats')), []);
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      if (!document.hidden) try {const next = await adm<Chats>('ai_bridge_chats'); if (live) setData(next);} catch (reason) {if (live) setError(String(reason));}
      if (live) timer = setTimeout(poll, 3000);
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, []);
  const act = async (work: () => Promise<string | null>) => {
    setBusy(true); setError('');
    try {const done = await work(); await load(); if (done) actionFeedback(done);} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  };
  const known = new Set(projects.map(project => project.id));
  const rows = [...projects.map(project => ({id: project.id, name: project.name})), ...(data?.policy.requests.some(row => !known.has(row.project)) ? [{id: '', name: 'This Mac'}] : [])].map(chat => {
    const items: Item[] = [...(data?.projects[chat.id]?.requests ?? []).map(question => ({at: question.created, question})),
      ...(data?.policy.requests ?? []).filter(row => chat.id ? row.project === chat.id : !known.has(row.project)).map(approval => ({at: approval.created, approval}))].sort((a, b) => a.at - b.at);
    return {...chat, items, waiting: items.filter(needsYou).length, last: items[items.length - 1]};
  }).sort((a, b) => Number(b.waiting > 0) - Number(a.waiting > 0) || (b.last?.at ?? 0) - (a.last?.at ?? 0));
  const [local, setLocal] = useState<string>();
  const chat = rows.find(row => row.id === (local ?? selected)) ?? rows[0];
  const config = chat && data?.projects[chat.id]?.config;
  const askable = chat?.items.filter(item => item.question?.policy_current && open(item)) ?? [];
  const asked = (askable.filter(needsYou).pop() ?? askable[askable.length - 1])?.question;
  const count = chat?.items.length ?? 0;
  useEffect(() => {const box = thread.current; if (box) box.scrollTop = box.scrollHeight;}, [chat?.id, count]);
  const answer = (row: Question, fields: Record<string, unknown>) => act(async () => {
    await adm('ai_bridge_owner_note', {project: row.project, request_id: row.request_id, request_sha256: row.request_sha256, ...fields, confirmed: true});
    setWords('');
    return 'Answered.';
  });
  const clear = (row: Question) => act(async () => {
    if (!await confirmAction('Delete the unsent text in this ChatGPT conversation and send this question? If you were writing something there, copy it first.')) return null;
    const sent = await adm<{dispatch_result?: string; dispatch_note?: string}>('ai_bridge_clear_send', {project: row.project, request_id: row.request_id, request_sha256: row.request_sha256, confirmed: true});
    if (sent.dispatch_result !== 'CLICKED') throw new Error(sent.dispatch_note);
    return 'Sent to ChatGPT.';
  });
  const last = (item?: Item) => item?.question ? item.question.response?.choice ?? item.question.request.question : item?.approval ? sentence(item.approval.operation) : 'No messages yet';
  if (!data) return <section className="panel"><p role="status">{error || 'Loading chats…'}</p></section>;
  return <section className="chats" aria-label="Chats" data-adm-private>
    <div className="chats-list"><ApproveAll policy={data.policy} changed={load}/><ClearChats changed={load}/>
      <nav aria-label="Projects">{rows.map(row => <button key={row.id} className={row.id === chat?.id ? 'picked' : ''} aria-current={row.id === chat?.id} onClick={() => {setLocal(row.id); setWords(''); if (row.id) choose(row.id);}}>
        <span className="avatar" aria-hidden="true">{row.name.slice(0, 1).toUpperCase()}</span><span className="chat-line"><b>{row.name}</b><small>{last(row.last)}</small></span>
        {row.waiting > 0 ? <span className="count" aria-label={`${row.waiting} waiting for you`}>{row.waiting}</span> : row.last && <small>{stamp(row.last.at).split(',')[0]}</small>}</button>)}</nav></div>
    {chat && <div className="chat">
      <header><b>{chat.name}</b><small>{!chat.id ? 'Approvals outside a project' : config?.enabled && config.chat_send_enabled ? 'ChatGPT answers what it knows, you get the rest' : config?.enabled ? 'ChatGPT answers when Claude sends the question' : 'ChatGPT answers are off'}{config?.enabled && ` · ${data.projects[chat.id].usage.remaining.toLocaleString()} left`}</small>
        {chat.id && <button onClick={setup}><NavIcon label="Settings" size={15}/> Set up</button>}</header>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="thread" ref={thread} role="log" aria-label={`Messages of ${chat.name}`} tabIndex={0}>
        {!count && <p className="muted">Questions of Claude and approvals for {chat.name} appear here.{chat.id && !config?.enabled && ' Press Set up to let Claude ask.'}</p>}
        {chat.items.map(item => item.question ? <QuestionBubble key={item.question.request_id} row={item.question} busy={busy} answer={(row, fields) => void answer(row, fields)} clear={row => void clear(row)}/>
          : <ApprovalBubble key={item.approval!.id} row={item.approval!} busy={busy} choose={(row, choice) => void act(() => decide(row, choice))}/>)}</div>
      <form className="chat-write" onSubmit={event => {event.preventDefault(); if (asked && words.trim()) void answer(asked, {instruction: words.trim()});}}>
        {asked && <small>Answer to: {asked.request.question}</small>}
        <div><input aria-label="Your own answer" maxLength={3500} disabled={!asked || busy} value={words} placeholder={asked ? 'Write your own answer' : 'You can write when Claude asks something'} onChange={event => setWords(event.target.value)}/>
          <button className="primary" disabled={!asked || busy || !words.trim()}>Send</button></div></form>
    </div>}
  </section>;
}

type ChromeProfile = {id: string; name: string};

/** The one switch for ChatGPT's answers, for each project. */
export function ChatGptAnswers({projects, selected}: {projects: Project[]; selected?: string}) {
  const [data, setData] = useState<Chats>();
  const [profiles, setProfiles] = useState<ChromeProfile[]>([]);
  const [id, setId] = useState(selected ?? projects[0]?.id ?? '');
  const [draft, setDraft] = useState<Partial<Config>>({});
  const [checks, setChecks] = useState<{ready: boolean; checks: {label: string; ok: boolean | null; detail: string}[]}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(async () => setData(await adm<Chats>('ai_bridge_chats')), []);
  useEffect(() => {
    load().catch(reason => setError(String(reason)));
    if (id) adm<ChromeProfile[]>('ai_bridge_browser_profiles', {project: id}).then(setProfiles).catch(reason => setError(String(reason)));
  }, [load, id]);
  const saved = data?.projects[id]?.config;
  if (!projects.length) return null;
  if (!saved) return <section className="panel"><p role="status">{error || 'Loading…'}</p></section>;
  const value = {...saved, ...draft}, on = saved.enabled && saved.chat_send_enabled && saved.review_mode === 'chat';
  const name = projects.find(project => project.id === id)?.name;
  const others = projects.filter(project => project.id !== id && value.chat_url && data!.projects[project.id]?.config.chat_url === value.chat_url).map(project => project.name);
  const act = async (work: () => Promise<unknown>) => {setBusy(true); setError(''); try {await work();} catch (reason) {setError(String(reason));} finally {setBusy(false);}};
  const save = async (next: boolean) => {
    if (next && !await confirmAction(`Let ChatGPT answer Claude's questions about ${name}? ADM types them by itself into the conversation you chose, in your Chrome, at most ${value.daily_limit} a day. `
      + 'ChatGPT and Claude get the four permissions for questions and answers in this project, and nothing else. What only you can decide still comes to you.'
      + (others.length ? ` ${others.join(' and ')} uses the same conversation.` : ''))) return;
    await act(async () => {
      await adm('ai_bridge_connect', {project: id, on: next, revision: saved.revision, confirmed: true, chat_url: value.chat_url, browser_profile: value.browser_profile,
        daily_limit: value.daily_limit, rules: value.rules, share_chat: others.length > 0});
      setDraft({}); setChecks(undefined); await load(); actionFeedback(next ? 'ChatGPT answers are on.' : 'ChatGPT answers are off.');
    });
  };
  return <section className="panel" aria-label="ChatGPT answers">
    <div className="section-heading"><h2>ChatGPT answers for Claude</h2><button role="switch" aria-checked={on} aria-label="ChatGPT answers" disabled={busy || !on && (!value.chat_url || !value.browser_profile)} onClick={() => void save(!on)}>{on ? 'On' : 'Off'}</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {saved.enabled && <p role="status">{left(data!.projects[id].usage)}</p>}
    <p className="muted">Claude asks in ADM. The same question gets your earlier answer. Otherwise ADM asks ChatGPT in a conversation that knows your decisions, and only the rest comes to you.</p>
    {projects.length > 1 && <label className="ai-field">Project<select value={id} onChange={event => {setId(event.target.value); setDraft({}); setChecks(undefined);}}>{projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>}
    <label className="ai-field">Link of the ChatGPT conversation<input type="url" maxLength={300} value={value.chat_url} placeholder="https://chatgpt.com/c/…" onChange={event => setDraft({...draft, chat_url: event.target.value.trim()})}/>
      <small>Open the conversation in Chrome and copy its address. ChatGPT must be connected to ADM there.</small></label>
    <label className="ai-field">Chrome profile that is signed in to ChatGPT<select value={value.browser_profile} onChange={event => setDraft({...draft, browser_profile: event.target.value})}><option value="">Choose a profile</option>
      {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}</select></label>
    <details><summary>More options</summary>
      <label className="ai-field">Most questions in 24 hours, up to 2,000<input type="number" min={1} max={2000} value={value.daily_limit} onChange={event => setDraft({...draft, daily_limit: Number(event.target.value)})}/></label>
      <label className="ai-field">Rules that go with every question<textarea rows={3} maxLength={4000} value={value.rules} placeholder="None. Every word here costs ChatGPT tokens." onChange={event => setDraft({...draft, rules: event.target.value})}/></label></details>
    <div className="actions">{on && <button className="primary" disabled={busy || !Object.keys(draft).length} onClick={() => void save(true)}>Save changes</button>}
      <button disabled={busy || !!Object.keys(draft).length} onClick={() => void act(async () => setChecks(await adm('ai_bridge_check', {project: id})))}>Test the connection</button></div>
    {checks && <><ul className="checks">{checks.checks.map(row => <li key={row.label}><span className={'status ' + (row.ok ? 'success' : row.ok === null ? '' : 'failed')}><i/>{row.ok ? 'OK' : row.ok === null ? 'Not tested' : 'Fix'}</span><strong>{row.label}</strong><span>{row.detail}</span></li>)}</ul>
      <small>Nothing was sent.</small></>}
  </section>;
}
