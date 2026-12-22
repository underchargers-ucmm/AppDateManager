import {useEffect, useRef, useState} from 'react';
import {adm, type Project} from './adm';
import {confirmAction} from './action-feedback';
import type {ChromeProfile, Workspace} from './ai-workspace';

const grants = ['ask_ai_supervisor', 'read_ai_supervisor', 'send_ai_chat_prompt', 'submit_ai_decision'];
const exactChat = /^https:\/\/chatgpt\.com\/(?:g\/[A-Za-z0-9_-]+\/)?c\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
type Tunnel = {revision: number; projects?: Record<string,string[]>; development_profiles?: Record<string,{profile:string|null}>};
type Session = {revision:number; chat_url:string};

export function AiSessionSetup({projects, values, profiles, onSaved}: {
  projects: Project[]; values: Record<string, Workspace>; profiles: ChromeProfile[]; onSaved: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [profile, setProfile] = useState('homebrew-arm');
  const [access, setAccess] = useState<Tunnel>();
  const [draft, setDraft] = useState<Record<string, Session>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [share, setShare] = useState(false);
  const request = useRef(0);
  const load = async (name = profile) => {
    const generation = ++request.current;
    setAccess(undefined);
    try {const next=await adm<Tunnel>('mcp_permissions_status', {profile:name});if(generation===request.current)setAccess(next);}
    catch(e) {if(generation===request.current)setError(String(e));}
  };
  useEffect(() => {if (open) void load(profile);}, [open,profile]);
  const entries = Object.entries(draft);
  const reason = (p: Project) => {
    const c = values[p.id]?.config;
    if (!c?.enabled || !c.browser_enabled || c.review_mode !== 'chat' || !profiles.some(x=>x.id===c.browser_profile))
      return 'Enable the shared reviewer and select an existing Chrome profile first.';
    if (!access?.projects || !Object.hasOwn(access.projects,p.id)) return 'Not enrolled in this saved MCP profile.';
    if (['read_only','standard_development'].includes(access.development_profiles?.[p.id]?.profile ?? ''))
      return 'The existing access profile restricts AI reviewer grants.';
    return '';
  };
  const valid = entries.length > 0 && entries.every(([id,v]) => exactChat.test(v.chat_url) && !reason(projects.find(p=>p.id===id)!));
  const routeOf = (p: Project) => (draft[p.id]?.chat_url ?? values[p.id]?.config.chat_url ?? '').split('/').at(-1)?.toLowerCase();
  const sharing = projects.filter(p => routeOf(p) && projects.some(other => other.id !== p.id && routeOf(other) === routeOf(p)));
  const duplicate = !share && sharing.some(p => draft[p.id]);
  const save = async () => {
    if (!access || !valid || duplicate || busy) return;
    const reviewed = entries.map(([id,v])=>projects.find(p=>p.id===id)?.name + ': '+v.chat_url).join('\n');
    if (!await confirmAction('Save these exact QA sessions and allow ADM to send prepared QA questions to their assigned conversations?\n\n'+reviewed+(sharing.length ? '\n\nShared conversation: '+sharing.map(p=>p.name).join(', ')+'. Every prompt names its own project.' : '')+'\n\nMCP profile: '+profile+'\nAdd only '+grants.join(', ')+'. Existing project membership, other grants and shared settings are unchanged. Pending decisions with a changed configuration become stale. Confirm the chats are open in their selected Chrome profiles. No owner approval is delegated.')) return;
    setBusy(true);setError('');setNotice('');
    try {
      await adm('ai_bridge_setup_sessions',{profile,permission_revision:access.revision,sessions:draft,confirmed:true,share_chats:share});
      setDraft({});setNotice('Sessions saved. Reconnect both AI clients to refresh the tools; then send one harmless test question per project.');
      await onSaved();await load();
    } catch(e){setError(String(e));}
    finally{setBusy(false);}
  };
  return <section className="panel ai-session-setup">
    <div className="section-heading"><div><h2>QA session setup</h2><small>{projects.filter(p=>values[p.id]?.config.chat_send_enabled).length} / {projects.length} projects have sending consent</small></div>
      <button onClick={()=>setOpen(v=>!v)} disabled={busy}>{open?'Hide setup':'Set up sessions'}</button></div>
    {notice && <p role="status" className="banner notice">{notice}</p>}
    {open && <>
      <p>Open the existing conversation in your signed-in Chrome profile and paste its URL. Related projects, such as an app and its admin site, can share one.</p>
      <label className="ai-field">MCP connection profile<select value={profile} disabled={busy || entries.length>0} onChange={e=>{setError('');setProfile(e.target.value);}}><option value="homebrew-arm">Homebrew · Apple silicon</option><option value="homebrew-intel">Homebrew · Intel</option></select></label>
      {error && <p role="alert" className="banner error">{error}</p>}
      {!access && !error && <p role="status">Loading saved permissions…</p>}
      {access && <div className="ai-session-grid">{projects.map(p=>{
        const c=values[p.id]?.config;
        const why=reason(p);
        const chosen=!!draft[p.id];
        return <div className="ai-session-row" key={p.id}>
          <label className="toggle ai-check"><input type="checkbox" checked={chosen} disabled={busy || !!why}
            onChange={e=>setDraft(old=>{const next={...old};if(e.target.checked)next[p.id]={revision:c!.revision,chat_url:c!.chat_url};else delete next[p.id];return next;})}/><strong>{p.name}</strong></label>
          <small>{profiles.find(x=>x.id===c?.browser_profile)?.name ?? 'No existing profile selected'} · {c?.chat_send_enabled?'Sending allowed':c?.chat_url?'Chat assigned':'Not assigned'}</small>
          {why ? <p>{why}</p>:<label className="ai-field">Conversation URL<input type="url" aria-label={p.name+' conversation URL'} placeholder="https://chatgpt.com/c/…" maxLength={300} disabled={busy} value={draft[p.id]?.chat_url ?? c?.chat_url ?? ''}
              onChange={e=>setDraft(old=>({...old,[p.id]:{revision:old[p.id]?.revision ?? c!.revision,chat_url:e.target.value.trim()}}))}/></label>}
        </div>;
      })}</div>}
      {sharing.length > 0 && <label className="toggle ai-check"><input type="checkbox" checked={share} disabled={busy} onChange={e=>setShare(e.target.checked)}/>
        Share one conversation between {sharing.map(p=>p.name).join(', ')}</label>}
      <small>Saving selected sessions permits only the four AI review operations on this existing MCP profile. It never grants new membership or changes approval boundaries. One eligible request at a time per project; no idle inference.</small>
      <div className="actions ai-save"><button disabled={busy} onClick={()=>{setDraft({});setError('');void load();}}>Discard & reload</button><button className="primary" disabled={!access || !valid || duplicate || busy} onClick={()=>void save()}>Save all sessions ({entries.length})</button></div>
    </>}
  </section>;
}
