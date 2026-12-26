import {useEffect, useState, type ReactNode} from 'react';
import {adm, sentence, type Job, type Project} from './adm';
import {NavIcon} from './nav-icon';

/** The GitHub owner of a project, or this Mac for a source without one. */
const owner = (project: Project) => /github\.com[/:]([^/]+)\//.exec(project.repo)?.[1] ?? 'Only on this Mac';
const place = (project: Project) => project.repo.replace(/^.*github\.com[/:]/, '').replace(/\.git$/, '');

export function ProjectState({project, job}: {project: Project; job?: Job}) {
  const [tone, text] = project.poll_error ? ['failed', 'Needs you'] : !job ? ['', 'No builds yet'] : [job.state, 'Build ' + sentence(job.state).toLowerCase()];
  return <span className={'status ' + tone}><i/>{text}</span>;
}

export function Dashboard({projects, jobs, artifacts, active, recent, openProject, openFiles, openArtifacts, history}: {
  projects: Project[]; jobs: Job[]; artifacts: number; active: ReactNode; recent: ReactNode;
  openProject: (id: string) => void; openFiles: (id: string) => void; openArtifacts: () => void; history: () => void;
}) {
  const [folders, setFolders] = useState<Record<string, string[]>>({});
  const [error, setError] = useState('');
  const ids = projects.map(project => project.id).join();
  useEffect(() => {
    let live = true;
    void adm<{projects: {id: string; folders: string[]}[]}>('full_terminal_status').then(
      value => {if (live) {setFolders(Object.fromEntries(value.projects.map(row => [row.id, row.folders]))); setError('');}},
      reason => {if (live) setError(String(reason));});
    return () => {live = false;};
  }, [ids]);
  const owners = [...new Set(projects.map(owner))].sort((a, b) => Number(a.startsWith('Only')) - Number(b.startsWith('Only')) || a.localeCompare(b));
  return <div className="dashboard-layout">
    <div>
      <section className="panel" aria-label="Projects"><div className="section-heading"><h2>Projects</h2></div>
        <div className="project-links">{projects.map(project => <button key={project.id} onClick={() => openProject(project.id)}>
          <b>{project.name}</b><ProjectState project={project} job={jobs.find(job => job.project === project.id && ['build', 'auto'].includes(job.kind))}/></button>)}</div>
      </section>
      <section className="panel" aria-label="Directories"><div className="section-heading"><h2>Directories</h2></div>
        {error && <p className="error" role="alert" data-adm-private>The folders on this Mac could not load. {error}</p>}
        {owners.map(name => <div className="directory" key={name}><h3>{name}</h3>
          {projects.filter(project => owner(project) === name).sort((a, b) => place(a).localeCompare(place(b))).map(project =>
            <button key={project.id} className="quiet" onClick={() => openFiles(project.id)}><NavIcon label="Projects" size={16}/>
              <span><b>{project.name}</b><small data-adm-private>{folders[project.id]?.join(', ') || place(project)}</small></span></button>)}
        </div>)}
      </section>
    </div>
    <div>
      <button type="button" className="metric" onClick={openArtifacts}><span className="icon-tile"><NavIcon label="Artifacts" size={18}/></span>
        <span className="metric-name">Artifacts</span><strong>{artifacts}</strong><small>Built apps and files</small></button>
      <section className="panel compact-jobs" aria-label="Recent activity"><div className="section-heading"><h2>Recent activity</h2>
        <button className="quiet" onClick={history}>View all <NavIcon label="Arrow" size={15}/></button></div>{recent}</section>
      {active}
    </div>
  </div>;
}
