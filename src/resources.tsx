import {useEffect, useState} from 'react';
import {adm, sentence, type Project} from './adm';
import {ModuleTitle} from './module-guide';

type Work = {id: number; project: string; kind: string; detail: string};
type Resources = {disk: {total_gib: number; free_gib: number} | null; memory: {total_gib: number; available_gib: number} | null;
  cpu: {cores: number; load_1m: number}; running: Work[]; waiting: Work[]; waiting_commands: {id: string; project: string; name: string; detail: string}[]; host_jobs_running: number;
  estimates: {project: string; minimum_free_gib: number; builds: number; peak_disk_gib: number | null; typical_minutes: number | null}[]};
type Folder = {name: string; class: string; gib: number | null};
const classes: Record<string, string> = {regenerable: 'Rebuilt when needed', protected: 'Keep', source: 'Source code', qa_evidence: 'QA evidence',
  emulator_data: 'Test device data', active_build: 'Build workspace'};
const size = (gib: number) => gib >= 1 ? `${gib.toFixed(1)} GiB` : gib * 1024 < 1 ? 'Under 1 MiB' : `${Math.round(gib * 1024)} MiB`;

export function ResourceStatus({projects}: {projects: Project[]}) {
  const [data, setData] = useState<Resources>();
  const [folders, setFolders] = useState<Folder[]>();
  const [measuring, setMeasuring] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {const next = await adm<Resources>('resources'); if (live) {setData(next); setError('');}}
      catch (reason) {if (live) setError(String(reason));}
      finally {if (live) timer = setTimeout(poll, 5000);}
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, []);
  const measure = async () => {
    setMeasuring(true); setError('');
    try {setFolders(await adm<Folder[]>('resources', {storage: true}));}
    catch (reason) {setError(String(reason));} finally {setMeasuring(false);}
  };
  const name = (id: string) => projects.find(p => p.id === id)?.name ?? 'Removed project';
  return <section className="panel" aria-label="Mac resources">
    <div className="section-heading"><ModuleTitle topic="Mac resources" icon="Monitor"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {!data && !error && <p role="status">Reading resources…</p>}
    {data && <>
      <dl className="diagnostics">
        <div><dt>Free disk</dt><dd>{data.disk ? `${data.disk.free_gib} of ${data.disk.total_gib} GiB` : 'Unavailable'}</dd></div>
        <div><dt>Available memory</dt><dd>{data.memory ? `${data.memory.available_gib} of ${data.memory.total_gib} GiB` : 'Unavailable'}</dd></div>
        <div><dt>CPU load</dt><dd>{data.cpu.load_1m} on {data.cpu.cores} cores</dd></div>
        <div><dt>Commands outside the queue</dt><dd>{data.host_jobs_running}</dd></div>
      </dl>
      {data.waiting.map(job => <p key={job.id} role="status"><strong>{name(job.project)} · job {job.id}</strong> {job.detail}</p>)}
      {data.waiting_commands.map(job => <p key={job.id} role="status"><strong>{name(job.project)} · {job.name || 'command'}</strong> {job.detail}</p>)}
      <h3>Build needs</h3>
      <div className="table-scroll"><table><thead><tr><th>Project</th><th>Starts at</th><th>Most disk used</th><th>Typical time</th></tr></thead>
        <tbody>{data.estimates.map(row => <tr key={row.project}><td>{name(row.project)}</td><td>{row.minimum_free_gib} GiB free</td>
          <td>{row.peak_disk_gib === null ? 'No builds measured' : row.peak_disk_gib < 0.1 ? 'Under 0.1 GiB' : `${row.peak_disk_gib} GiB`}</td><td>{row.typical_minutes === null ? '—' : row.typical_minutes < 1 ? 'Under 1 min' : `${row.typical_minutes} min`}</td></tr>)}</tbody></table></div>
    </>}
    <div className="actions editor-footer"><button disabled={measuring} onClick={() => void measure()}>{measuring ? 'Measuring…' : 'Measure storage'}</button></div>
    {folders && <div className="table-scroll"><table><thead><tr><th>Folder</th><th>Type</th><th>Size</th></tr></thead>
      <tbody>{folders.map(row => <tr key={row.name}><td>{row.name}</td><td>{classes[row.class] ?? sentence(row.class)}</td>
        <td>{row.gib === null ? 'Took too long' : size(row.gib)}</td></tr>)}</tbody></table></div>}
  </section>;
}
