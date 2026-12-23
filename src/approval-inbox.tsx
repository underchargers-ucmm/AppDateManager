import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type Item = {project: string | null; kind: 'source' | 'release' | 'question' | 'settings' | 'permission'; title: string};
const targets = {
  source: ['Source', 'Projects'], release: ['Release', 'Artifacts'], question: ['Claude’s question', 'AI Workspace'], settings: ['Settings', 'Settings', 'MCP access'],
  permission: ['Permission', 'Settings', 'Approvals'],
} as const;

export function ApprovalInbox({projects, open}: {
  projects: Project[]; open: (page: typeof targets[keyof typeof targets][1], project: string | null, section?: 'MCP access' | 'Approvals') => void;
}) {
  const [items, setItems] = useState<Item[]>();
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const next = await adm<Item[]>('attention');
        if (live) {setItems(next); setError('');}
      } catch (reason) {if (live) setError(String(reason));}
      finally {if (live) timer = setTimeout(poll, 5000);}
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, []);
  return <section className="panel" aria-label="Approval inbox">
    <div className="section-heading"><h2>Needs you{items?.length ? ` (${items.length})` : ''}</h2></div>
    {error && <p className="error" role="alert" data-adm-private>The approval inbox could not load. {error}</p>}
    {!items && !error && <p role="status">Checking for approvals…</p>}
    {items && !items.length && <p className="muted">Nothing is waiting for your approval.</p>}
    <ul className="attention" data-adm-private>{items?.map((item, index) => {
      const [label, page, section] = targets[item.kind];
      const name = projects.find(p => p.id === item.project)?.name ?? 'All projects';
      return <li key={index}><div><strong>{name}</strong><small>{label}</small><span>{item.title}</span></div>
        <button aria-label={`Review ${label} for ${name}`} onClick={() => open(page, item.project, section)}>Review</button></li>;
    })}</ul>
  </section>;
}
