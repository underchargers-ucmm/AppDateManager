import {useCallback, useEffect, useState} from 'react';
import {confirmAction} from './action-feedback';
import {adm, stamp, type Project} from './adm';
import {ModuleTitle} from './module-guide';

type Task = {id: string; title: string; files: string[]; note: string; state: 'open' | 'doing' | 'blocked' | 'done'; agent: string | null; to: string | null; at: number; abandoned: boolean};
type Team = {lead: string | null; tasks: Task[]; log: {at: number; agent: string; what: string}[]};
const names: Record<string, string> = {claude: 'Claude', chatgpt: 'ChatGPT', owner: 'You'};
const who = (id: string | null) => id ? names[id] ?? id : '';
const states = {open: 'Open', doing: 'In progress', blocked: 'Blocked', done: 'Done'};

export function TeamTasks({project}: {project: Project}) {
  const [team, setTeam] = useState<Team>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = useCallback(async (action: string, fields: Record<string, unknown> = {}) => {
    setBusy(true); setError('');
    try {setTeam(await adm<Team>(action, {project: project.id, ...fields}));} catch (reason) {setError(String(reason));} finally {setBusy(false);}
  }, [project.id]);
  useEffect(() => {void run('team');}, [run]);
  const status = (task: Task) => task.abandoned ? `${who(task.agent)} stopped working on it` : task.agent ? `${states[task.state]}, ${who(task.agent)}`
    : task.to && task.state === 'open' ? `Handed to ${who(task.to)}` : states[task.state];
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Shared tasks" icon="AI Workspace"/><small>{project.name}</small></div>
      <button disabled={busy} onClick={() => void run('team')}>Refresh tasks</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {team && <>
      <label>Who leads this project <select disabled={busy} value={team.lead ?? ''} onChange={event => void run('team_lead', {agent: event.target.value})}>
        <option value="">Nobody: each AI takes tasks</option><option value="claude">Claude</option><option value="chatgpt">ChatGPT</option></select></label>
      <small>{team.lead ? `${who(team.lead)} hands out the tasks. Others change files only within a task they hold.` : 'An AI cannot change files that another one has taken for a task.'}</small>
      {team.tasks.length ? <div className="table-scroll"><table><caption>Tasks</caption>
        <thead><tr><th>Task</th><th>Status</th><th>Files</th><th>Changed</th><th>Action</th></tr></thead>
        <tbody>{[...team.tasks].reverse().map(task => <tr key={task.id}><td>{task.title}{task.note && <small>{task.note}</small>}</td><td>{status(task)}</td>
          <td>{task.files.length ? task.files.map(file => <code key={file}>{file} </code>) : 'Whole project'}</td><td>{stamp(task.at)}</td>
          <td>{task.agent && task.state !== 'done' && <button disabled={busy} aria-label={'Free ' + task.title} onClick={async () => {
            if (await confirmAction(`Free “${task.title}”? ${who(task.agent)} may still be working on it.`)) void run('team_free', {task: task.id});}}>Free it</button>}</td></tr>)}</tbody></table></div>
        : <p className="muted">No tasks yet. AIs add them here when they share this project.</p>}
      {!!team.log.length && <details><summary>Recent changes</summary><ul>{[...team.log].reverse().map((row, index) => <li key={index}>{stamp(row.at)}: {who(row.agent)} {row.what}</li>)}</ul></details>}
    </>}
  </section>;
}
