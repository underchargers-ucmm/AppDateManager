import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type Feature = {id: string; parent_id: string | null; name: string; contract: string; protection: 'unlocked' | 'protected' | 'locked'; paths: string[]; dependencies?: string[]; checks?: string[]};
type Registry = {revision: number; features: Feature[]; baseline?: {sha:string; revision:number} | null;
  history?: {operation: string; at: number; sha?: string; job?: number; after?: Feature; checks?: string[]}[]};
const empty = {parent_id: null as string | null, name: '', contract: '', protection: 'unlocked' as Feature['protection'], paths: [] as string[]};

export function RegressionGuard({project}: {project: Project}) {
  const [registry, setRegistry] = useState<Registry>();
  const [edit, setEdit] = useState<Omit<Feature,'id'> & {id?: string}>(empty);
  const [pathText,setPathText] = useState('');
  const [dependencyText,setDependencyText] = useState('');
  const [validationJob,setValidationJob] = useState<number>();
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [review,setReview] = useState(false);
  const load = async () => {
    const state = await adm<Registry>('regression_status',{project:project.id});
    setRegistry(state); setReview(false);
  };
  useEffect(() => {void load().catch(e=>setError(String(e)));}, [project.id]);
  const select = (feature?: Feature) => {
    setEdit(feature ?? empty); setPathText(feature?.paths.join('\n') ?? '');
    setDependencyText(feature?.dependencies?.join('\n') ?? ''); setReview(false);
  };
  const save = async () => {
    if (!registry || !review) return;
    setBusy(true);setError('');
    try {
      setRegistry(await adm<Registry>('regression_save_local',{project:project.id,expected_revision:registry.revision,
        feature:{...edit, paths:pathText.split('\n').map(x=>x.trim()).filter(Boolean),
          dependencies:dependencyText.split('\n').map(x=>x.trim()).filter(Boolean)},approved:true}));
      select();
    } catch(e){setError(String(e));}
    finally{setBusy(false);}
  };
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Regression Guard" icon="Shield"/><small>{project.name} · Feature and subfeature contracts</small></div>
      <button disabled={busy} onClick={()=>void load().catch(e=>setError(String(e)))}>Refresh</button></div>
    <p>Build and release jobs compare protected paths and dependencies with the reviewed Git baseline. Approve the exact fetched head to run its required checks before pinning it.</p>
    {registry && <div className="setting-row"><div><b>Reviewed source baseline</b><p>{registry.baseline?.sha ?? 'Not pinned'} {registry.baseline && registry.baseline.revision!==registry.revision ? ' · Review required after registry change' : ''}</p>
      {validationJob && <small>Validation queued in job #{validationJob}. Refresh for the result.</small>}</div>
      <div className="actions">
      <button disabled={busy||!project.remote_sha} onClick={async()=>{
        if(!project.remote_sha||!await confirmAction('Run configured Regression Guard checks on ' + project.remote_sha + '?')) return;
        setBusy(true);setError('');
        try {setValidationJob(await adm<number>('regression_validate_head',{project:project.id,sha:project.remote_sha,
          expected_revision:registry.revision,approved:true}));}
        catch(e){setError(String(e));}
        finally{setBusy(false);}
      }}>Validate reviewed head</button>
      <button disabled={busy||!project.remote_sha} onClick={async()=>{if(!project.remote_sha||!await confirmAction('Approve exact reviewed source baseline '+project.remote_sha+'?'))return;setBusy(true);setError('');try{await adm('regression_pin_baseline',{project:project.id,sha:project.remote_sha,expected_revision:registry.revision,approved:true});await load();}catch(e){setError(String(e));}finally{setBusy(false);}}}>Pin reviewed head</button></div></div>}
    {busy && <p role="status">Processing request…</p>}{error && <p role="alert" className="error">{error}</p>}
    {registry && <>
      {!!registry.history?.length && <details><summary>Feature and validation history</summary><ul>
        {registry.history.map((entry, index) => <li key={entry.at + ':' + index}>
          {entry.operation} · {entry.after?.name ?? entry.sha} {entry.job && ' · Job #' + entry.job}
          {entry.checks?.length && ' · ' + entry.checks.join(', ')}
        </li>)}
      </ul></details>}
      <div className="table-scroll"><table><thead><tr><th>Feature</th><th>Parent</th><th>Protection</th></tr></thead><tbody>
        {registry.features.map(f=><tr key={f.id}><td><button disabled={busy} onClick={()=>select(f)}>{f.name}</button></td>
          <td>{registry.features.find(x=>x.id===f.parent_id)?.name ?? '—'}</td><td>{f.protection}</td></tr>)}
      </tbody></table></div>
      <button disabled={busy} onClick={()=>select()}>New feature</button>
      <form className="fields" onSubmit={e=>{e.preventDefault();void save();}}>
        <label>Feature name<input required maxLength={160} value={edit.name} onChange={e=>{setEdit({...edit,name:e.target.value});setReview(false);}}/></label>
        <label>Parent feature<select value={edit.parent_id ?? ''} onChange={e=>{setEdit({...edit,parent_id:e.target.value || null});setReview(false);}}>
          <option value="">None</option>{registry.features.filter(f=>f.id!==edit.id).map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
        <label className="wide">Preserved behavior / acceptance contract<textarea required rows={5} value={edit.contract} onChange={e=>{setEdit({...edit,contract:e.target.value});setReview(false);}}/></label>
        <label className="wide">Protected relative paths (one per line; folder ends in /)<textarea rows={4} value={pathText} onChange={e=>{setPathText(e.target.value);setReview(false);}}/></label>
        <label className="wide">Dependency paths<textarea rows={3} value={dependencyText}
          onChange={e=>{setDependencyText(e.target.value);setReview(false);}}/></label>
        <fieldset className="wide"><legend>Required checks</legend>{(['unit', 'integration', 'ui'] as const).map(check =>
          <label className="toggle" key={check}><input type="checkbox" checked={edit.checks?.includes(check) ?? false} onChange={e=>{
            const previous = edit.checks ?? [];
            setEdit({...edit,checks:e.target.checked ? [...previous,check] : previous.filter(item=>item!==check)});setReview(false);
          }}/>{check}</label>)}</fieldset>
        <label>Protection<select value={edit.protection} onChange={e=>{setEdit({...edit,protection:e.target.value as Feature['protection']});setReview(false);}}>
          <option value="unlocked">Unlocked</option><option value="protected">Protected</option><option value="locked">Locked</option></select></label>
        <label className="toggle"><input type="checkbox" checked={review} onChange={e=>setReview(e.target.checked)}/>I approve this local contract and protection change</label>
        <button className="primary" disabled={busy || !review}>Save contract</button>
      </form>
    </>}
  </section>;
}
