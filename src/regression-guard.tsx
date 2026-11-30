import {useEffect, useState} from 'react';
import {adm, type Project} from './adm';

type Feature = {id: string; parent_id: string | null; name: string; contract: string; protection: 'unlocked' | 'protected' | 'locked'; paths: string[]};
type Registry = {revision: number; features: Feature[]; baseline?: {sha:string; revision:number} | null};
const empty = {parent_id: null as string | null, name: '', contract: '', protection: 'unlocked' as Feature['protection'], paths: [] as string[]};

export function RegressionGuard({project}: {project: Project}) {
  const [registry, setRegistry] = useState<Registry>();
  const [edit, setEdit] = useState<Omit<Feature,'id'> & {id?: string}>(empty);
  const [pathText,setPathText] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [review,setReview] = useState(false);
  const load = async () => {
    const state = await adm<Registry>('regression_status',{project:project.id});
    setRegistry(state); setReview(false);
  };
  useEffect(() => {void load().catch(e=>setError(String(e)));}, [project.id]);
  const select = (feature?: Feature) => {
    setEdit(feature ?? empty); setPathText(feature?.paths.join('\n') ?? ''); setReview(false);
  };
  const save = async () => {
    if (!registry || !review) return;
    setBusy(true);setError('');
    try {
      setRegistry(await adm<Registry>('regression_save_local',{project:project.id,expected_revision:registry.revision,
        feature:{...edit, paths:pathText.split('\n').map(x=>x.trim()).filter(Boolean)},approved:true}));
      select();
    } catch(e){setError(String(e));}
    finally{setBusy(false);}
  };
  return <section className="panel">
    <div className="section-heading"><div><h2>Regression Guard</h2><small>{project.name} · Feature and subfeature contracts</small></div>
      <button disabled={busy} onClick={()=>void load().catch(e=>setError(String(e)))}>Refresh</button></div>
    <p>Protected paths block ADM file writes and terminal recipes. Build, test and OTA pipelines compare protected files with the locally reviewed Git baseline. External edits are not intercepted at their source.</p>
    {registry && <div className="setting-row"><div><b>Reviewed source baseline</b><p>{registry.baseline?.sha ?? 'Not pinned'} {registry.baseline && registry.baseline.revision!==registry.revision ? ' · Review required after registry change' : ''}</p>
      <small>Fetch the latest project head and review its source before pinning. This is a source integrity check, not proof that tests pass.</small></div>
      <button disabled={busy||!project.remote_sha} onClick={async()=>{if(!project.remote_sha||!window.confirm('Approve exact reviewed source baseline '+project.remote_sha+'?'))return;setBusy(true);setError('');try{await adm('regression_pin_baseline',{project:project.id,sha:project.remote_sha,expected_revision:registry.revision,approved:true});await load();}catch(e){setError(String(e));}finally{setBusy(false);}}}>Pin reviewed head</button></div>}
    {error && <p role="alert" className="error">{error}</p>}
    {registry && <>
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
        <label>Protection<select value={edit.protection} onChange={e=>{setEdit({...edit,protection:e.target.value as Feature['protection']});setReview(false);}}>
          <option value="unlocked">Unlocked</option><option value="protected">Protected</option><option value="locked">Locked</option></select></label>
        <label className="toggle"><input type="checkbox" checked={review} onChange={e=>setReview(e.target.checked)}/>I approve this local contract and protection change</label>
        <button className="primary" disabled={busy || !review}>Save contract</button>
      </form>
    </>}
  </section>;
}
