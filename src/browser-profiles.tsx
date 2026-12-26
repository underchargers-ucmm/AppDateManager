import {useCallback, useEffect, useState} from 'react';
import {actionFeedback, confirmAction} from './action-feedback';
import {adm, type Project} from './adm';
import {ModuleTitle} from './module-guide';
import {ChromeWindows} from './chrome-windows';
import {WebBrowser} from './web-browser';

type Who = 'owner' | 'claude' | 'agents';
type Service = 'github' | 'supabase';
type Account = {title: string; active: string | null; at: number | null; expected: string | null; wrong: boolean};
export type Profile = {id: string; name: string; project: string | null; who: Who; first: boolean; in_use: boolean; downloads: string; accounts: Record<Service, Account>};
type Listing = {revision: number; profiles: Profile[]; saved?: string};
type Draft = {id: string | null; name: string; project: string; who: Who; github: string; supabase: string};
const people: Record<Who, string> = {owner: 'Only you', claude: 'You and Claude', agents: 'You, Claude and ChatGPT'};

function Accounts({accounts}: {accounts: Record<Service, Account>}) {
  return <dl className="account-row" aria-label="Active accounts">{Object.entries(accounts).map(([key, account]) => <div key={key} className={account.wrong ? 'wrong' : ''}>
    <dt>{account.title}</dt><dd>{account.active ?? 'Not signed in'}{account.wrong && <strong> Wrong account. This profile uses {account.expected}.</strong>}
      {!account.active && account.expected && <small> Expects {account.expected}</small>}</dd></div>)}</dl>;
}

/** Choose, add and change browser profiles, with the chosen one's browser below. */
export function BrowserProfiles({projects, project}: {projects: Project[]; project?: Project}) {
  const [listing, setListing] = useState<Listing>();
  const [picked, setPicked] = useState('');
  const [draft, setDraft] = useState<Draft>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    try {setListing(await adm<Listing>('browser_profiles'));} catch (reason) {setError(String(reason));}
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => {if (!document.hidden) void load();}, 5000);
    return () => clearInterval(timer);
  }, [load]);
  if (!listing) return <section className="panel" aria-label="Browser profiles"><p role="status">{error || 'Loading browser profiles…'}</p></section>;
  const named = (id: string | null) => projects.find(item => item.id === id)?.name;
  const mine = listing.profiles.filter(item => project && item.project === project.id);
  const rest = listing.profiles.filter(item => !project || item.project !== project.id);
  const current = listing.profiles.find(item => item.id === picked) ?? mine.find(item => item.in_use) ?? rest.find(item => !item.project) ?? rest[0];
  const act = async (work: () => Promise<Listing>, done: string) => {
    setBusy(true); setError('');
    try {const next = await work(); setListing(next); if (next.saved) setPicked(next.saved); setDraft(undefined); actionFeedback(done);}
    catch (reason) {setError(String(reason)); void load();} finally {setBusy(false);}
  };
  const label = (item: Profile) => [item.name, item.accounts.github.active, item.accounts.supabase.active].filter(Boolean).join(' · ') + (item.in_use && project ? ' (in use)' : '');
  const edit = (item?: Profile) => setDraft(item ? {id: item.id, name: item.name, project: item.project ?? '', who: item.who,
    github: item.accounts.github.expected ?? '', supabase: item.accounts.supabase.expected ?? ''}
    : {id: null, name: '', project: project?.id ?? '', who: 'owner', github: '', supabase: ''});
  const save = (value: Draft) => act(() => adm('browser_profile_save', {profile: value.id, revision: listing.revision, fields: {name: value.name, project: value.project || null,
    who: value.project ? value.who : 'owner', expected: {github: value.github, supabase: value.supabase}}}), 'Profile saved.');
  const remove = async (item: Profile) => {
    if (await confirmAction(`Delete the profile ${item.name}? Its sign-ins, cookies and extensions are deleted for good. Downloaded files stay.`))
      await act(() => adm('browser_profile_delete', {profile: item.id, revision: listing.revision, confirmed: true}), 'Profile deleted.');
  };
  const pin = current && (['github', 'supabase'] as const).some(key => current.accounts[key].active && !current.accounts[key].expected);
  return <>
    <ChromeWindows project={project}/>
    <section className="panel" aria-label="Browser profiles">
      <div className="section-heading"><ModuleTitle topic="Browser profiles" icon="Browser"/>
        <div className="actions"><button disabled={busy} onClick={() => edit()}>New profile</button></div></div>
      {error && <p className="error" role="alert">{error}</p>}
      <label className="ai-field">Profile<select aria-label="Profile" value={current?.id ?? ''} onChange={event => {setPicked(event.target.value); setDraft(undefined);}}>
        {!!mine.length && <optgroup label={project!.name}>{mine.map(item => <option key={item.id} value={item.id}>{label(item)}</option>)}</optgroup>}
        {!!rest.length && <optgroup label={project ? 'Other profiles' : 'All profiles'}>{rest.map(item => <option key={item.id} value={item.id}>{label(item)}{item.project ? `, ${named(item.project)}` : ', personal'}</option>)}</optgroup>}
      </select></label>
      {current && <><Accounts accounts={current.accounts}/>
        <div className="actions"><small>{current.project ? `Linked to ${named(current.project)}` : 'Personal, not linked to a project'}. {people[current.who]} can use it.</small>
          {current.project && !current.in_use && <button className="primary" disabled={busy} onClick={() => void act(() => adm('browser_profile_choose', {project: current.project, profile: current.id,
            revision: listing.revision}), `${named(current.project)} uses ${current.name} now.`)}>Use for {named(current.project)}</button>}
          {pin && <button disabled={busy} onClick={() => void save({id: current.id, name: current.name, project: current.project ?? '', who: current.who,
            github: current.accounts.github.expected ?? current.accounts.github.active ?? '', supabase: current.accounts.supabase.expected ?? current.accounts.supabase.active ?? ''})}>Keep these accounts for this profile</button>}
          <button disabled={busy} onClick={() => edit(current)}>Edit</button>
          {!current.first && <button className="danger" disabled={busy} onClick={() => void remove(current)}>Delete</button>}</div></>}
      {draft && <form className="fields" aria-label={draft.id ? 'Edit profile' : 'New profile'} onSubmit={event => {event.preventDefault(); void save(draft);}}>
        <label>Name<input required maxLength={40} autoFocus value={draft.name} placeholder="Client A" onChange={event => setDraft({...draft, name: event.target.value})}/></label>
        <label>Project<select value={draft.project} disabled={listing.profiles.find(item => item.id === draft.id)?.first} onChange={event => setDraft({...draft, project: event.target.value})}>
          <option value="">Personal</option>{projects.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>Who can use it<select value={draft.project ? draft.who : 'owner'} disabled={!draft.project} onChange={event => setDraft({...draft, who: event.target.value as Who})}>
          {Object.entries(people).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select>
          <small>An AI also needs you to hand over the browser each time.</small></label>
        <label>GitHub account<input value={draft.github} spellCheck={false} autoCapitalize="off" placeholder="Any" onChange={event => setDraft({...draft, github: event.target.value})}/></label>
        <label>Supabase account<input value={draft.supabase} spellCheck={false} autoCapitalize="off" placeholder="Any" onChange={event => setDraft({...draft, supabase: event.target.value})}/>
          <small>If another account is signed in, ADM warns you and AIs stop on that site.</small></label>
        <div className="actions editor-footer"><button type="button" onClick={() => setDraft(undefined)}>Cancel</button><button className="primary" disabled={busy || !draft.name.trim()}>Save profile</button></div>
      </form>}
    </section>
    {current && <WebBrowser key={current.id} profile={current} project={current.in_use ? projects.find(item => item.id === current.project) : undefined}/>}
  </>;
}
