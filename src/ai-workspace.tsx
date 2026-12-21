import {useCallback, useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';
import {confirmAction} from './action-feedback';
import {NavIcon} from './nav-icon';
import {BrowserLab} from './browser-lab';

type Config = {enabled: boolean; browser_enabled: boolean; browser_profile: string; review_mode: "chat" | "codex"; chat_url: string; chat_send_enabled: boolean; daily_limit: number; rules: string; revision: number};
type ChromeProfile = {id: string; name: string};
type Decision = {project: string; request_id: string; request_sha256: string; state: string; created: number; policy_current: boolean; chat_prompt?: string; chat_url?: string;
  request: {kind: string; question: string; evidence: string; requires_owner: boolean; sha?: string};
  response?: {recommendation: string; reason: string; next_safe_steps: string[]}};
type Workspace = {config: Config; codex_available: boolean; requests: Decision[]};

export function AiWorkspace({project}: {project: Project}) {
  const [value, setValue] = useState<Workspace>();
  const [draft, setDraft] = useState<Config>();
  const [profiles, setProfiles] = useState<ChromeProfile[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const load = useCallback(async (reset = false) => {
    const next = await adm<Workspace>('ai_bridge_status', {project: project.id});
    setValue(next);
    if (reset) {
      setDraft(next.config);
      setProfiles(await adm<ChromeProfile[]>('ai_bridge_browser_profiles', {project: project.id}));
    }
  }, [project.id]);
  useEffect(() => {void load(true).catch(e => setError(String(e)));}, [load]);
  const running = value?.requests.some(item => ['running','awaiting_chat','chat_sending','chat_sent','chat_uncertain'].includes(item.state)) ?? false;
  // Local receipt reads only; never call the reviewer on an interval.
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void load().catch(e => setError(String(e))), 4000);
    return () => window.clearInterval(timer);
  }, [running, load]);
  const act = async (action: string, data: Record<string, unknown>, message: string, reset = false) => {
    setBusy(true); setError(''); setNotice('');
    try {
      await adm(action, {project: project.id, ...data});
      await load(reset); setNotice(message);
    } catch (e) {setError(String(e));}
    finally {setBusy(false);}
  };
  const save = async () => {
    if (!draft) return;
    const selected = profiles.find(profile => profile.id === draft.browser_profile);
    const browser = draft.browser_enabled && selected
      ? 'Chrome opens the existing profile ' + selected.name + ' (' + selected.id + ').'
      : 'Chrome uses its dedicated project profile.';
    const mode = draft.review_mode === 'chat'
      ? 'ChatGPT conversation: ' + (draft.chat_url || 'not assigned') + '. '
        + (draft.chat_send_enabled ? 'Allow the fixed-purpose prompt sender in this exact conversation only. Check that it is open in the selected profile. Chrome Automation and JavaScript permissions must be approved locally. No transcript reads.' : 'Prepared prompts only; no automatic browser send.')
      : 'Use the legacy independent Codex CLI reviewer, without conversation history.';
    if (!await confirmAction('Authorize this project only? Owner-only requests remain deferred. ' + browser + ' ' + mode)) return;
    await act('ai_bridge_configure', {...draft, confirmed: true}, 'Project permissions saved.', true);
  };
  const record = async (item: Decision) => {
    const instruction = notes[item.request_id]?.trim();
    if (!instruction || !await confirmAction('Record your instruction for this exact request? This does not execute a change or replace required provider approvals.')) return;
    await act('ai_bridge_owner_note', {request_id: item.request_id, request_sha256: item.request_sha256,
      instruction, confirmed: true}, 'Owner instruction recorded.');
  };
  return <section className="panel" data-adm-private>
    <div className="section-heading">
      <div><h2><NavIcon label="AI Workspace"/> AI Workspace</h2><small>{project.name} · on-demand reviewer and ChatGPT browser</small></div>
      <button disabled={busy} onClick={() => void load(true).catch(e => setError(String(e)))}>Refresh</button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!value || !draft ? <p>Loading local permissions…</p> : <>
      <div className="setting-row">
        <div><strong>On-demand QA reviewer</strong><p>{running ? 'A decision is pending.' : 'Idle — no background inference.'} {draft.review_mode === 'codex' ? (value.codex_available ? 'Legacy Codex CLI available.' : 'Legacy Codex CLI not detected.') : 'Existing ChatGPT conversation; no CLI inference.'}</p>
          <p>Routine source fixes, local ADM builds, QA and authorized synthetic fixtures only. Other decisions wait for the owner.</p></div>
        <label className="toggle"><input type="checkbox" checked={draft.enabled} disabled={busy}
          onChange={e => setDraft({...draft, enabled:e.target.checked, chat_send_enabled:e.target.checked && draft.chat_send_enabled})}/> Enable reviewer</label>
      </div>
      <label>Reviewer mode
        <select value={draft.review_mode} disabled={busy}
          onChange={e => setDraft({...draft, review_mode:e.target.value as Config['review_mode'], chat_send_enabled:false})}>
          <option value="chat">Existing ChatGPT conversation</option>
          <option value="codex">Independent Codex CLI (legacy, no chat history)</option>
        </select>
      </label>
      <div className="setting-row">
        <div><strong>ChatGPT browser</strong><p>Use your existing signed-in Chrome profile or a dedicated project profile. Claude connects through ADM's MCP tools, not a separate browser.</p>
          <p>ADM does not read your messages or cookies. With separate consent, it can send only a prepared QA question to the exact assigned chat. Claude reads the structured decision in ADM.</p></div>
        <label className="toggle"><input type="checkbox" checked={draft.browser_enabled} disabled={busy}
          onChange={e => setDraft({...draft, browser_enabled:e.target.checked, chat_send_enabled:e.target.checked && draft.chat_send_enabled})}/> Allow browser</label>
      </div>
      <label>Chrome profile
        <select value={draft.browser_profile} disabled={busy || !draft.browser_enabled}
          onChange={e => setDraft({...draft, browser_profile:e.target.value, chat_send_enabled:false})}>
          <option value="">Dedicated profile for this project</option>
          {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name} ({profile.id})</option>)}
          {draft.browser_profile && !profiles.some(profile => profile.id === draft.browser_profile)
            && <option value={draft.browser_profile} disabled>Selected profile unavailable — choose again</option>}
        </select>
      </label>
      {draft.review_mode === 'chat' && <>
        <label>Existing ChatGPT conversation URL
          <input type="url" value={draft.chat_url} maxLength={300} disabled={busy}
            placeholder="https://chatgpt.com/c/…" onChange={e => setDraft({...draft, chat_url:e.target.value.trim(), chat_send_enabled:false})}/>
        </label>
        <p>Assign a different conversation to each project. Open it in the selected signed-in Chrome profile. The answer is returned through submit_ai_decision, not read from the page.</p>
        <label className="toggle"><input type="checkbox" checked={draft.chat_send_enabled}
          disabled={busy || !draft.enabled || !draft.browser_enabled || !draft.browser_profile || !draft.chat_url}
          onChange={e => setDraft({...draft, chat_send_enabled:e.target.checked})}/> Allow sending prepared prompts to this exact chat</label>
      </>}
      <label>Maximum reviews per rolling 24 hours
        <input type="number" min={1} max={30} value={draft.daily_limit} disabled={busy}
          onChange={e => setDraft({...draft, daily_limit:Number(e.target.value)})}/>
      </label>
      <label>Project-specific owner rules (no secrets or personal data)
        <textarea rows={4} value={draft.rules} disabled={busy} maxLength={4000}
          onChange={e => setDraft({...draft,rules:e.target.value})}
          placeholder="e.g. ADM only, no store build, keep all unapproved features disabled."/>
      </label>
      <div className="actions">
        <button className="primary" disabled={busy || JSON.stringify(draft)===JSON.stringify(value.config)} onClick={() => void save()}>Save permissions</button>
        <button disabled={busy || !value.config.browser_enabled} onClick={() => void act('ai_bridge_browser',{target:'chatgpt'},'Chrome launch requested for this project.')}>Open ChatGPT browser</button>
        <button disabled={busy || !value.config.browser_enabled} onClick={() => void act('ai_bridge_browser',{target:'extensions'},'Extension manager launch requested. Review extension permissions locally.')}>Manage browser extensions</button>
      </div>
      <h3>Decision inbox</h3>
      <p>Claude asks via ask_ai_supervisor, sends the prepared question via send_ai_chat_prompt, and reads get_ai_supervisor. ChatGPT returns the answer via submit_ai_decision. Each is separately granted; owner-only requests remain deferred.</p>
      {!value.requests.length && <p className="empty">No submitted questions.</p>}
      {value.requests.map(item => <div className="setting-row" key={item.request_id}>
        <div>
          <strong>{item.request.kind.replaceAll('_',' ')} — {item.state.replaceAll('_',' ')}</strong>
          <small> · {stamp(item.created)} · {item.request.sha ?? 'No revision'}</small>
          <p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{item.request.question}</p>
          {item.request.evidence && <details><summary>Evidence</summary><p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{item.request.evidence}</p></details>}
          {!item.policy_current && <p><strong>Policy changed — do not rely on the earlier recommendation.</strong></p>}
          {item.chat_prompt && <details>
            <summary>Prepared ChatGPT prompt</summary>
            <textarea readOnly rows={5} value={item.chat_prompt} aria-label="Prepared ChatGPT prompt"/>
            <button disabled={busy} onClick={() => void navigator.clipboard.writeText(item.chat_prompt!).then(() => setNotice('Prepared prompt copied. Paste into the assigned conversation only.')).catch(e => setError(String(e)))}>Copy prompt</button>
            {item.state === 'chat_uncertain' && <p>Send status uncertain. Check the conversation before doing anything; never automatically resend.</p>}
          </details>}
          {item.response && <><strong>{item.response.recommendation.replaceAll('_',' ')}</strong><p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{item.response.reason}</p>
            <ul>{item.response.next_safe_steps.map((step,index) => <li key={index}>{step}</li>)}</ul></>}
          {['deferred','failed'].includes(item.state) && <>
            <label>Owner instruction<textarea maxLength={3500} rows={3} value={notes[item.request_id] ?? ''} disabled={busy}
              onChange={e => setNotes(previous => ({...previous,[item.request_id]:e.target.value}))}/></label>
            <button disabled={busy || !notes[item.request_id]?.trim()} onClick={() => void record(item)}>Record instruction</button>
          </>}
        </div>
      </div>)}
    </>}
    <details><summary>Authorized synthetic browser manipulation</summary><BrowserLab project={project}/></details>
  </section>;
}

