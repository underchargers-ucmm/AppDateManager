import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {adm, active, stamp, type Job, type Project} from './adm';

type Recovery = {candidates: {job: number; sha: string; files: string[]; source: string}[];
  history: {id: number; source_job: number; state: string; detail: string}[]};
export function ArtifactRecovery({project, queue}: {project: Project; queue: (job: number) => void}) {
  const [info, setInfo] = useState<Recovery>();
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {const value = await adm<Recovery>('artifact_recovery', {project: project.id}); if (live) setInfo(value);}
      catch (reason) {if (live) setError(String(reason));}
      finally {if (live) timer = setTimeout(refresh, 2600);}
    };
    void refresh();
    return () => {live = false; clearTimeout(timer);};
  }, [project.id]);
  return <section className="panel">
    <div className="section-heading"><ModuleTitle topic="APK recovery" icon="Refresh"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {info?.candidates.map(item => <article className="project-row" key={item.job}>
      <div className="project-identity"><b>{item.files.join(', ')}</b><small>Failed job #{item.job} · {item.sha.slice(0, 8)}</small></div>
      <button disabled={info.history.some(row => row.source_job === item.job && (active.has(row.state) || row.state === 'success'))}
        onClick={async () => {
          try {queue(await adm<number>('queue', {project: project.id, kind: 'recover_apk', source_job: item.job}));}
          catch (reason) {setError(String(reason));}
        }}>Verify and recover</button>
    </article>)}
    {info?.candidates.length === 0 && <p className="muted">No compiled APKs are available for recovery.</p>}
    {info?.history.map(item => <article className="project-row" key={item.id}><b>Recovery #{item.id} · {item.state}</b><small>{item.detail}</small></article>)}
  </section>;
}

type Approval = {id: string; kind: string; request: Record<string, unknown>; state: string; created: number; job?: number};
export function ReleaseApprovals({project, onJob}: {project: Project; onJob: (job: number) => void}) {
  const [requests, setRequests] = useState<Approval[]>([]);
  const [deciding, setDeciding] = useState(false);
  const [decisionNotice, setDecisionNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {const rows = await adm<Approval[]>('development_approvals', {project: project.id}); if (live) setRequests(rows);}
      catch (reason) {if (live) setError(String(reason));}
      finally {if (live) timer = setTimeout(poll, 2600);}
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [project.id]);
  const decide = async (item: Approval, approved: boolean) => {
    if (deciding) return;
    if (approved && !await confirmAction(`Approve ${item.kind} for ${project.name} with the displayed target?`)) return;
    setDeciding(true); setError(''); setDecisionNotice('');
    try {
      const number = await adm<number | null>('development_approval_decide', {project: project.id, id: item.id, approved});
      setRequests(old => old.map(row => row.id === item.id ? {...row, state: approved ? 'approved' : 'declined'} : row));
      if (number) onJob(number);
      setDecisionNotice(approved ? 'Approved' + (number ? ' · queued job #' + number : '') : 'Request declined.');
    } catch (reason) {setError(String(reason));} finally {setDeciding(false);}
  };
  return <section className="panel">
    <div className="section-heading"><ModuleTitle topic="Release approvals" icon="Shield"/></div>
    {error && <p className="error" role="alert">{error}</p>}
    {deciding && <p role="status">Submitting decision…</p>}{decisionNotice && <p role="status">{decisionNotice}</p>}
    {!requests.length && <p className="muted">No release approvals requested through MCP.</p>}
    {requests.map(item => <article className="project-row" key={item.id}>
      <div className="project-identity"><b>{item.kind} · {item.state}</b><small>{stamp(item.created)}{item.job ? ' · Job #' + item.job : ''}</small>
        {Object.entries(item.request).map(([key, value]) => <small className="mono" key={key}>{key} {String(value)}</small>)}</div>
      {item.state === 'pending' && <div className="actions">
        <button className="primary" disabled={deciding} onClick={() => void decide(item, true)}>Approve and queue</button>
        <button disabled={deciding} onClick={() => void decide(item, false)}>Decline</button>
      </div>}
    </article>)}
  </section>;
}

type Classification = {source_sha: string; classification: string; candidate?: {runtime: string}};
export function OtaClassification({project, jobs}: {project: Project; jobs: Job[]}) {
  const [sha, setSha] = useState(project.remote_sha ?? '');
  const [selected, setSelected] = useState(0);
  const [result, setResult] = useState<Classification>();
  const [error, setError] = useState('');
  const job = jobs.find(row => row.id === selected);
  const state = job?.state;
  useEffect(() => {
    if (state !== 'success') return;
    let live = true;
    void adm<Classification>('ota_classification', {project: project.id, id: selected}).then(value => {
      if (live) setResult(value);
    }).catch(reason => {if (live) setError(String(reason));});
    return () => {live = false;};
  }, [state, selected, project.id]);
  return <section className="panel">
    <div className="section-heading"><ModuleTitle topic="OTA compatibility" icon="OTA Updates"/></div>
    <div className="actions">
      <input aria-label="OTA source commit" placeholder="Full source commit SHA" value={sha} onChange={e => setSha(e.target.value)}/>
      <button disabled={!project.remote_sha} onClick={() => setSha(project.remote_sha ?? '')}>Use latest fetched commit</button>
      <button disabled={!/^[a-f0-9]{40}$/.test(sha) || active.has(state ?? '')} onClick={async () => {
        try {setResult(undefined); setError(''); setSelected(await adm<number>('queue', {project: project.id, kind: 'classify_ota', sha}));}
        catch (reason) {setError(String(reason));}
      }}>Compare installed runtime</button>
    </div>
    {job && <small>Job #{job.id} · {job.state} · {job.detail}</small>}
    {error && <p className="error" role="alert">{error}</p>}
    {result && <p>{result.classification === 'ota_compatible' ? 'OTA compatible' : 'Native rebuild required'}
      {result.candidate ? ' · ' + result.candidate.runtime : ''}</p>}
  </section>;
}
