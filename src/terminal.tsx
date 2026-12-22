import {ModuleTitle} from './module-guide';
import {useEffect, useState} from 'react';
import {active, adm, sentence, type Log, type Project} from './adm';

type Session = {id: number; state: string; detail: string; recipe: string; sha: string | null};
type Inventory = {workspace_ready: boolean; recipes: string[]; sessions: Session[]};
type Page = {state: string; detail: string; exit_code: number | null; prompts: string[]; output: Log[]; cursor: number};
const labels: Record<string, string> = {enter: 'Enter', yes: 'Yes', no: 'No'};

export function Terminal({project, prepare, edit}: {project: Project; prepare: () => void; edit: () => void}) {
  const [inventory, setInventory] = useState<Inventory>();
  const [job, setJob] = useState(0);
  const [recipe, setRecipe] = useState('');
  const [output, setOutput] = useState<Log[]>([]);
  const [receipt, setReceipt] = useState<Page>();
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const {id} = project;

  useEffect(() => {
    let live = true, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await adm<Inventory>('terminal_inventory', {project: id});
        if (live) {setInventory(result); setJob(value => value || result.sessions[0]?.id || 0);}
      } catch (reason) {
        if (live) setError(String(reason));
      } finally {
        if (live) timer = setTimeout(poll, 1500);
      }
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [id]);

  useEffect(() => {
    setOutput([]); setReceipt(undefined); setSearch('');
    if (!job) return;
    let live = true, cursor = 0, timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const page = await adm<Page>('terminal_read', {project: id, job, after: cursor, limit: 120});
        if (!live) return;
        setReceipt(page);
        if (page.output.length) setOutput(previous => [...previous, ...page.output]);
        cursor = page.cursor;
        if (active.has(page.state) || page.output.length === 120)
          timer = setTimeout(poll, page.output.length === 120 ? 25 : 600);
      } catch (reason) {
        if (live) setError(String(reason));
      }
    };
    void poll();
    return () => {live = false; clearTimeout(timer);};
  }, [id, job]);

  const act = async (operation: () => Promise<void>) => {
    setBusy(true); setError('');
    try {await operation();}
    catch (reason) {setError(String(reason));}
    finally {setBusy(false);}
  };
  const start = () => act(async () => {
    setJob(await adm<number>('queue', {project: id, kind: 'terminal', recipe, approved: true}));
  });
  const stop = () => act(async () => {await adm('cancel', {id: job});});
  const prompt = (answer: string) => act(async () => {await adm('terminal_input', {project: id, job, answer});});

  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Terminal recipes" icon="Terminal">Terminal recipes</ModuleTitle><small>{project.name}</small></div>
      <button onClick={edit}>Project settings</button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {inventory && !inventory.workspace_ready && <button className="primary" onClick={prepare}>Prepare development checkout</button>}
    {inventory?.workspace_ready && <>
      <div className="actions">
        <label>Approved recipe<select value={recipe} onChange={event => setRecipe(event.target.value)}>
          <option value="">Choose a recipe</option>
          {inventory.recipes.map(name => <option key={name}>{name}</option>)}
        </select></label>
        <button disabled={busy || !recipe} className="primary" onClick={() => void start()}>Start terminal</button>
      </div>
      {!inventory.recipes.length && <p className="muted">Add a named recipe in Projects → Pipeline.</p>}
    </>}
    {!!inventory?.sessions.length && <div className="tabs" aria-label="Terminal sessions">
      {inventory.sessions.map(session => <button key={session.id} type="button" className={job === session.id ? 'selected' : ''}
        onClick={() => setJob(session.id)}>{session.recipe} #{session.id} · {active.has(session.state) ? 'Active' : sentence(session.state)}</button>)}
    </div>}
    {receipt && <>
      <div className="actions">
        <span className={'status ' + receipt.state}><i/>{active.has(receipt.state) ? 'Active' : sentence(receipt.state)}{receipt.exit_code !== null && ' · Exit ' + receipt.exit_code}</span>
        {active.has(receipt.state) && <button disabled={busy} className="danger" onClick={() => void stop()}>Stop</button>}
        {receipt.prompts.map(answer => <button key={answer} disabled={busy} onClick={() => void prompt(answer)}>{labels[answer]}</button>)}
        <input aria-label="Search terminal output" placeholder="Search output" value={search} onChange={event => setSearch(event.target.value)}/>
      </div>
      <pre className="terminal-output" tabIndex={0} aria-label="Terminal output">{output
        .filter(line => line.message.toLowerCase().includes(search.toLowerCase())).map(line => line.message).join('\n')}</pre>
      {receipt.detail && <p role="status">{receipt.detail}</p>}
    </>}
  </section>;
}
