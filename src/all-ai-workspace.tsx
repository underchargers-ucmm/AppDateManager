import {useCallback, useEffect, useState} from 'react';
import {adm, stamp, type Project} from './adm';
import {confirmAction} from './action-feedback';
import {AiSessionSetup} from './ai-session-setup';
import {Answer, pending, needsOwner, stateLabel, type Config, type Workspace, type ChromeProfile} from './ai-workspace';

type Shared = Pick<Config, 'enabled' | 'browser_enabled' | 'browser_profile' | 'review_mode' | 'daily_limit' | 'rules'>;
type Workspaces = Record<string, Workspace>;
const mixed = '__mixed__';

export function AllAiWorkspace({projects, choose}: {projects: Project[]; choose: (id: string) => void}) {
  const ids = projects.map(p => p.id).sort().join(',');
  const [values, setValues] = useState<Workspaces>();
  const [profiles, setProfiles] = useState<ChromeProfile[]>([]);
  const [changes, setChanges] = useState<Partial<Shared>>({});
  const [reviewedRevisions, setReviewedRevisions] = useState<Record<string,number>>();
  const [reviewedSharedRevision, setReviewedSharedRevision] = useState<number>();
  const [filter, setFilter] = useState('all');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const load = useCallback(async (includeProfiles = false) => {
    const scope = ids.split(',').filter(Boolean);
    const result = await Promise.all(scope.map(async id => [id, await adm<Workspace>('ai_bridge_status', {project:id})] as const));
    setValues(Object.fromEntries(result));
    if (includeProfiles && scope.length) setProfiles(await adm<ChromeProfile[]>('ai_bridge_browser_profiles', {project:scope[0]}));
  }, [ids]);
  useEffect(() => {void load(true).catch(e => setError(String(e)));}, [load]);
  const entries = Object.values(values ?? {});
  const requests = entries.flatMap(item => item.requests).sort((a,b) => b.created - a.created);
  const waiting = requests.filter(item => pending.has(item.state));
  const deferred = requests.filter(needsOwner);
  const resolved = requests.filter(item => !pending.has(item.state) && !needsOwner(item));
  const running = waiting.length > 0;
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void load().catch(e => setError(String(e))), 4000);
    return () => clearInterval(timer);
  }, [running,load]);
  const shown = filter === 'pending' ? waiting : filter === 'owner' ? deferred : filter === 'resolved' ? resolved : requests;
  const common = <K extends keyof Shared>(key: K): Shared[K] | undefined => {
    if (Object.hasOwn(changes, key)) return changes[key];
    const inherited = entries[0]?.shared?.defaults[key];
    if (inherited !== undefined) return inherited;
    const first = entries[0]?.config[key];
    return entries.every(item => item.config[key] === first) ? first : undefined;
  };
  const set = <K extends keyof Shared>(key: K, value: Shared[K]) => {
    if (!reviewedRevisions && values) {setReviewedRevisions(Object.fromEntries(Object.entries(values).map(([id,w]) => [id,w.config.revision])));setReviewedSharedRevision(entries[0]?.shared?.revision ?? 0);}
    setChanges(previous => ({...previous, [key]:value}));
  };
  const bool = (key: 'enabled'|'browser_enabled') => <select disabled={busy} value={common(key) === undefined ? mixed : String(common(key))}
    onChange={e => set(key, e.target.value === 'true')}>
    {common(key) === undefined && <option value={mixed} disabled>Different settings</option>}
    <option value="true">Enabled</option><option value="false">Disabled</option>
  </select>;
  const dirty = Object.keys(changes).length > 0;
  const defaults = Object.fromEntries((['enabled','browser_enabled','browser_profile','review_mode','daily_limit','rules'] as const).flatMap(key=>common(key) === undefined ? [] : [[key,common(key)]]));
  const save = async () => {
    if (!values || !Object.keys(defaults).length || busy) return;
    if (!await confirmAction(`Save these shared reviewer settings for all ${projects.length} configured projects? Explicit project overrides will be retained. Existing chat URLs and their permissions stay separate. Changing the Chrome profile or reviewer mode, or disabling the reviewer/browser, turns off automatic sending until reapproved for each affected chat.`)) return;
    setBusy(true); setError(''); setNotice('');
    try {
      await adm('ai_bridge_configure_all', {revisions:reviewedRevisions ?? Object.fromEntries(Object.entries(values).map(([id,w]) => [id,w.config.revision])),
        changes:defaults, shared_revision:reviewedSharedRevision ?? entries[0]?.shared?.revision ?? 0, confirmed:true});
      await load(true); setChanges({}); setReviewedRevisions(undefined); setReviewedSharedRevision(undefined); setNotice('Shared settings saved for all projects.');
    } catch(e) {setError(String(e));}
    finally {setBusy(false);}
  };
  const refresh = async () => {
    setBusy(true); setError(''); setNotice('');
    try {await load(true); setNotice(dirty ? 'Inbox refreshed. Unsaved shared settings kept.' : 'All projects refreshed.');}
    catch(e) {setError(String(e));}
    finally {setBusy(false);}
  };
  return <section className="ai-workspace" data-adm-private>
    <div className="panel ai-toolbar"><div><h2>All projects</h2><small>{projects.length} projects · shared reviewer settings</small></div>
      <button disabled={busy} onClick={() => void refresh()}>Refresh</button></div>
    {error && <p className="banner error" role="alert">{error}</p>}
    {notice && <p className="banner notice" role="status">{notice}</p>}
    {busy && <p role="status">Working…</p>}
    {values && <AiSessionSetup projects={projects} values={values} profiles={profiles} onSaved={()=>load(true)}/>}
    {!values ? <section className="panel"><p className="empty">Loading project settings…</p></section> : <div className="ai-layout">
      <section className="panel ai-inbox"><div className="section-heading"><div><h2>Decision inbox</h2><small>{waiting.length} pending · {deferred.length} need you</small></div>
        <select aria-label="Filter decisions" value={filter} onChange={e => setFilter(e.target.value)}><option value="all">All ({requests.length})</option><option value="pending">Pending ({waiting.length})</option><option value="owner">Needs you ({deferred.length})</option><option value="resolved">Resolved ({resolved.length})</option></select>
      </div>
      {!shown.length && <p className="empty">No questions in this view.</p>}
      {shown.map(item => {const [label,tone] = stateLabel(item); return <article className="ai-request" key={item.project+':'+item.request_id}>
        <div className="ai-request-head"><span className={'status '+tone}><i/>{label}</span><time>{stamp(item.created)}</time></div>
        <small>{projects.find(p => p.id === item.project)?.name}</small><h3>{item.request.question}</h3>
        {item.response && <p className="ai-text">{item.response.reason}</p>}
        <Answer item={item} done={async message => {await load(); setNotice(message);}}/>
        <button className="quiet" onClick={() => choose(item.project)}>Open project inbox</button>
      </article>;})}
      </section>
      <section className="panel ai-settings">
        <div className="section-heading"><h2>Shared reviewer settings</h2>{dirty && <span className="status queued">Unsaved</span>}</div>
        <p>Save these defaults once for all projects. Individual overrides remain in effect until you choose Use shared settings. Unresolved mixed values are left unchanged.</p>
        <label className="ai-field">Reviewer{bool('enabled')}</label>
        <label className="ai-field">Reviewer mode<select value={common('review_mode') ?? mixed} disabled={busy} onChange={e => set('review_mode',e.target.value as Shared['review_mode'])}>
          {common('review_mode') === undefined && <option value={mixed} disabled>Different settings</option>}<option value="chat">Existing ChatGPT conversation</option><option value="codex">Independent Codex CLI (legacy)</option></select></label>
        <div className="ai-settings-group"><h3>Browser</h3>
          <label className="ai-field">Browser access{bool('browser_enabled')}</label>
          <label className="ai-field">Chrome profile<select value={common('browser_profile') ?? mixed} disabled={busy} onChange={e => set('browser_profile',e.target.value)}>
            {common('browser_profile') === undefined && <option value={mixed} disabled>Different settings</option>}
            <option value="">Dedicated per-project profile</option>
            {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name} ({profile.id})</option>)}
            {!!common('browser_profile') && !profiles.some(p => p.id === common('browser_profile')) && <option value={common('browser_profile')} disabled>Selected profile unavailable</option>}
          </select></label>
        </div>
        <div className="ai-settings-group"><h3>Review limits and rules</h3>
          <label className="ai-field">Maximum reviews per project per 24 hours<input type="number" min={1} max={30} disabled={busy} value={common('daily_limit') ?? ''} placeholder="Different settings" onChange={e => set('daily_limit',Number(e.target.value))}/></label>
          <label className="ai-field">Owner rules<textarea rows={4} maxLength={4000} disabled={busy} value={common('rules') ?? ''} placeholder={common('rules') === undefined ? 'Different settings' : 'No additional rules'} onChange={e => set('rules',e.target.value)}/></label>
        </div>
        <div className="actions ai-save"><button disabled={!dirty || busy} onClick={() => {setChanges({});setReviewedRevisions(undefined);setReviewedSharedRevision(undefined);}}>Discard changes</button>
          <button className="primary" disabled={!Object.keys(defaults).length || busy || !projects.length || (changes.daily_limit !== undefined && (changes.daily_limit < 1 || changes.daily_limit > 30 || !Number.isInteger(changes.daily_limit)))} onClick={() => void save()}>Save for all projects</button></div>
        <div className="ai-settings-group"><h3>Conversation routing</h3><p>Assign one conversation per project, or share one between related projects.</p>
          {projects.map(p => <div className="project-row" key={p.id}><div className="project-identity"><strong>{p.name}</strong><small>{values[p.id]?.shared?.overrides.length ? 'Custom override · ' : ''}{values[p.id]?.config.chat_url ? values[p.id].config.chat_send_enabled ? 'Chat assigned · sending allowed' : 'Chat assigned · sending off' : 'Chat not assigned'}{values[p.id]?.config.chat_url && projects.some(other => other.id !== p.id && values[other.id]?.config.chat_url === values[p.id].config.chat_url) ? ' · shared' : ''}</small></div><button disabled={busy} onClick={() => choose(p.id)}>Configure</button></div>)}
        </div>
      </section>
    </div>}
  </section>;
}
