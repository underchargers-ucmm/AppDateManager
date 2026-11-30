import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type NodeStatus = {
  revision: string; selected: string | null; effective: string | null;
  releases: {version: string; installed: boolean}[];
};

export function NodeToolchain({project, choose, busy}: {
  project: Project; choose: (version: string, revision: string) => void; busy: boolean;
}) {
  const [status, setStatus] = useState<NodeStatus>();
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const {id, node_version} = project;
  useEffect(() => {
    let live = true;
    setStatus(undefined);
    setError('');
    void adm<NodeStatus>('project_toolchain', {project: id}).then(result => {
      if (live) setStatus(result);
    }, reason => {
      if (live) setError(String(reason));
    });
    return () => {live = false;};
  }, [id, node_version, refresh]);
  return <section className="panel">
    <div className="section-heading"><div><h2>Project Node.js</h2><small>{project.name}</small></div>
      <button disabled={busy} onClick={() => setRefresh(value => value + 1)}>Refresh</button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {status && <>
      <p>Selected {status.selected ?? 'system default'} · Active {status.effective ?? 'unavailable'}</p>
      {status.releases.length ? <div className="actions">{status.releases.map(({version, installed}) =>
        <button key={version} disabled={busy} onClick={() => choose(version, status.revision)}>
          {installed ? 'Select Node' : 'Install Node'} {version}
        </button>)}</div> : <p className="muted">Managed Node releases are unavailable for this host.</p>}
    </>}
  </section>;
}
