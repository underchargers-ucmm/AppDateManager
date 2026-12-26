import {useEffect, useRef, useState, type ReactNode} from 'react';
import {adm, androidAdapters, managedSource, sourceType, sourceTypes, sentence, stamp, type Job, type Project, type SourceStatus} from './adm';
import {actionFeedback, confirmAction} from './action-feedback';
import {NavIcon} from './nav-icon';
import {Field, adapters, platforms} from './project';

export function Sha({value}: {value?: string | null}) {
  if (!value) return <span className="muted">Not fetched yet</span>;
  return <span className="sha" data-adm-private><code title={value}>{value.slice(0, 8)}</code>
    <button type="button" className="quiet" aria-label={'Copy full revision ' + value.slice(0, 8)} title="Copy the full revision"
      onClick={() => void navigator.clipboard.writeText(value).then(() => actionFeedback('Full revision copied.'),
        () => actionFeedback('Copy failed. Select the full revision under Source details.'))}>Copy</button></span>;
}

const chip = (tone: string, label: string) => <span className={'status ' + tone}><i/>{label}</span>;
const jobState: Record<string, [string, string]> = {
  queued: ['queued', 'Queued'], running: ['running', 'Running'], success: ['success', 'Succeeded'],
  failed: ['failed', 'Failed'], cancelled: ['cancelled', 'Cancelled'],
};

function Facts({rows}: {rows: [string, ReactNode][]}) {
  return <dl className="diagnostics">{rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

/** A card in the list, or everything about the source and its actions when full. */
export function ProjectCard({project: p, jobs, busy, full, work, edit, open, saved}: {
  project: Project; jobs: Job[]; busy: boolean; full: boolean; edit: () => void; saved: () => Promise<void>;
  work: (kind: string, fields?: Record<string, unknown>) => void; open: (target: 'details' | 'files' | 'artifacts' | 'updates' | 'logs', job?: number) => void;
}) {
  const [status, setStatus] = useState<SourceStatus>();
  const [choice, setChoice] = useState('');
  const [older, setOlder] = useState('');
  const [path, setPath] = useState('');
  const [checksum, setChecksum] = useState('');
  const [problem, setProblem] = useState('');
  const [notice, setNotice] = useState('');
  const [working, setWorking] = useState('');
  const inFlight = useRef(false);
  const managed = managedSource(p), type = sourceType(p);
  const archived = type === 'git_bundle' || type === 'zip_archive';
  const fetchJob = jobs.find(job => job.kind === 'fetch');
  const buildJob = jobs.find(job => job.kind === 'build' || job.kind === 'auto');
  const refreshing = fetchJob?.state === 'queued' || fetchJob?.state === 'running';
  const locked = busy || !!working || refreshing;
  const pending = status?.pending;
  const selected = status?.revisions.find(item => item.sha === choice) ?? status?.revisions.find(item => item.sha === status.head);
  const sha = selected?.sha ?? p.remote_sha;

  useEffect(() => {
    let live = true;
    void adm<SourceStatus>('source_status', {project: p.id, sha: choice || undefined}).then(
      result => {if (live) setStatus(result);}, error => {if (live) setProblem(String(error));});
    return () => {live = false;};
  }, [p.id, p.revision, p.remote_sha, p.poll_error, fetchJob?.id, fetchJob?.state, choice]);

  async function change(action: string, label: string, fields: Record<string, unknown>, success: string, review?: string) {
    if (inFlight.current || locked) return false;
    inFlight.current = true;
    try {
      if (review && !await confirmAction(review)) return false;
      setWorking(label); setProblem(''); setNotice('');
      setStatus(await adm<SourceStatus>(action, {project: p.id, ...(action === 'source_status' ? {} : {confirmed: true}), ...fields}));
      if (action === 'source_apply') {setChoice(''); setPath(''); setChecksum('');}
      setNotice(success);
      if (action !== 'source_status') await saved();
      return true;
    } catch (error) {setProblem(error instanceof Error ? error.message : String(error)); return false;}
    finally {inFlight.current = false; setWorking('');}
  }

  const review = pending?.replacement;
  const approved = !managed || !!selected?.approved;
  const blocked = !!pending || !!status?.replaced || !!p.poll_error;
  // One reason, one recommended action. Everything else explains itself through this block.
  const blocker: {title: string; detail: ReactNode; next?: string; action?: ReactNode; tone?: string} | null = pending ? null
    : status?.replaced ? {title: 'This Git repository needs your review',
      detail: 'The folder at the enrolled path no longer matches the one you last approved, so ADM stopped importing from it.',
      next: 'Refresh is paused, and only revisions with their own approval can run, until you approve the replacement.',
      action: <button className="primary" disabled={locked} onClick={() => void change('source_stage', 'Comparing the repository…',
        {expected_sha: status.head}, 'Comparison ready. Nothing has changed yet.')}>Review repository replacement</button>}
    : p.poll_error ? {title: 'Source refresh failed', detail: <span data-adm-private>{p.poll_error}</span>,
      next: 'The last accepted revision is still in use. Fix the cause, then try again.',
      action: <button className="primary" disabled={locked} onClick={() => work('fetch')}>Try refresh again</button>}
    : managed && selected && !approved ? {title: 'Approve this revision to run it', tone: 'info',
      detail: 'Tests and builds run commands from this source, so they stay off until you approve this exact revision.',
      action: <button className="primary" disabled={locked} onClick={() => void change('source_approve', 'Approving…', {sha: selected.sha},
        'Execution approved for this revision.',
        'Approve dependencies, tests and build commands for the exact source revision ' + selected.sha + '?')}>Approve execution</button>}
    : null;

  const android = androidAdapters.has(p.adapter) && (!p.platforms?.length || p.platforms.includes('android'));
  const ios = p.adapter === 'ios' || (['expo', 'react-native'].includes(p.adapter) &&
    (p.platforms?.length ? p.platforms.includes('ios') : !!p.env.IOS_BUNDLE_IDENTIFIER));
  const off = locked || !approved;
  const why = !off ? undefined : !status ? 'Loading source status…' : locked ? 'Wait for the current action to finish.' : blocker?.title ?? 'Approve this revision first.';
  const run = (label: string, kind: string, fields: Record<string, unknown> = {}, primary = false) =>
    <button key={label} className={primary && !blocked && approved ? 'primary' : ''} disabled={off} title={why}
      onClick={() => work(kind, {sha: sha ?? undefined, ...fields})}>{label}</button>;
  const groups: [string, ReactNode][] = [
    ['Source', <>
      <button disabled={locked || !!pending || !!status?.replaced} title={status?.replaced ? blocker?.title : undefined}
        onClick={() => work('fetch')}>{refreshing ? 'Refreshing source…' : 'Refresh source'}</button>
      <button disabled={locked} title="A separate copy that AI tools may edit" onClick={() => work('prepare_workspace', {sha: sha ?? undefined})}>Prepare copy for AI</button></>],
    ['Validate', <>
      {(!ios || android) && run('Preflight', 'preflight')}
      {ios && run('iOS preflight', 'preflight', {format: 'ios-app'})}
      {run('Run tests', 'tests')}</>],
    ['Build', <>
      {(android || !ios || (p.adapter === 'ios' && p.commands.build.length > 0)) && run(android ? 'Build APK' : 'Build', 'build', {}, true)}
      {android && run('Build AAB', 'build', {format: 'aab'})}
      {ios && run('Build iOS development app', 'build', {format: 'ios-app'})}</>],
    ['Deliver', <>
      <button onClick={() => open('artifacts')}>Artifacts</button>
      <button onClick={() => open('files')}>Files</button>
      {p.adapter === 'expo' && <button onClick={() => open('updates')}>App updates</button>}</>],
  ];
  const source: [string, string] = refreshing ? ['running', 'Refreshing'] : pending ? ['queued', 'Review waiting']
    : status?.replaced || p.poll_error ? ['failed', 'Blocked'] : p.remote_sha ? ['success', 'Up to date'] : ['', 'Not fetched'];

  if (!full) return <article className="panel project-card" aria-label={p.name} aria-busy={locked}>
    <button className="project-open" onClick={() => open('details')}><h2 data-adm-private>{p.name}</h2><NavIcon label="Arrow" size={16}/></button>
    <div className="project-meta"><span>{sourceTypes[type]}</span>{p.branch && <span data-adm-private><NavIcon label="Branch" size={14}/>{p.branch}</span>}
      <span>{adapters[p.adapter as keyof typeof adapters] ?? p.adapter}</span></div>
    <div className="project-meta">{blocker || pending ? chip(blocker?.tone === 'info' ? 'queued' : 'failed', 'Needs you') : chip(...source)}
      {buildJob ? chip(...(jobState[buildJob.state] ?? ['uncertain', sentence(buildJob.state)])) : <span>No builds yet</span>}</div>
    {problem && <p className="error" role="alert" data-adm-private>{problem}</p>}
    <div className="card-actions">
      <button disabled={locked || !!pending || !!status?.replaced} title={blocker?.title} onClick={() => work('fetch')}>{refreshing ? 'Refreshing…' : 'Refresh source'}</button>
      {run('Run tests', 'tests')}
      {ios && !android && !p.commands.build.length ? run('Build iOS app', 'build', {format: 'ios-app'}) : run(android ? 'Build APK' : 'Build', 'build')}
      <button onClick={() => open('files')}>Files</button></div>
  </article>;

  return <article className="panel project-card" aria-label={p.name} aria-busy={locked}>
    <header className="section-heading">
      <div><h2 data-adm-private>{p.name}</h2>
        <div className="project-meta"><span>{sourceTypes[type]}</span>
          {p.branch && <span data-adm-private><NavIcon label="Branch" size={14}/>{p.branch}</span>}
          <span>{adapters[p.adapter as keyof typeof adapters] ?? p.adapter}</span>
          {p.platforms?.map(item => <span className="tag" key={item}>{platforms[item as keyof typeof platforms] ?? item}</span>)}</div></div>
      <button className="quiet" disabled={busy} onClick={edit}><NavIcon label="Edit" size={15}/> Edit</button>
    </header>
    <dl className="project-facts">
      <div><dt>{choice && choice !== status?.head ? 'Selected revision' : 'Revision'}</dt><dd><Sha value={sha}/></dd></div>
      <div><dt>Source</dt><dd>{chip(...source)}<small>{p.auto || p.source_refresh === 'automatic' ? 'Checks automatically' : 'Manual refresh'}</small></dd></div>
      <div><dt>Last build</dt><dd>{buildJob ? <>{chip(...(jobState[buildJob.state] ?? ['uncertain', sentence(buildJob.state)]))}
        <button className="quiet" onClick={() => open('logs', buildJob.id)}>{stamp(buildJob.finished ?? buildJob.queued)} · Logs</button></>
        : <span className="muted">No builds yet</span>}</dd></div>
    </dl>

    {blocker && <section className={'project-blocker ' + (blocker.tone ?? '')} role={blocker.tone ? undefined : 'alert'}>
      <div><h3>{blocker.title}</h3><p>{blocker.detail}</p>{blocker.next && <p>{blocker.next}</p>}</div>{blocker.action}</section>}

    {pending && <section className="project-blocker info" aria-label={review ? 'Repository replacement review' : 'Incoming source review'} data-adm-private>
      <div><h3>{review ? 'Review repository replacement' : 'Review the incoming source'}</h3>
        <p>Nothing changes until you approve. Project settings, credentials, signing, devices, builds and artifacts stay as they are.</p>
        <Facts rows={[
          ['Accepted', <Sha value={pending.previous}/>], ['Incoming', <Sha value={pending.sha}/>],
          ...(review ? [
            ['History', review.commits ? `${review.commits} new commit${review.commits === 1 ? '' : 's'} on top of the accepted revision` : 'No new commits'],
            ['Repository', review.after[0] === review.before[0] ? review.after[0] : review.before[0] + ' → ' + review.after[0]],
            ['Folder ID', review.before[2] === review.after[2] ? 'Unchanged (' + review.after[2] + ')' : review.before[2] + ' → ' + review.after[2]],
            ['Branch', p.branch], ['App directory', p.directory],
          ] as [string, ReactNode][] : []),
          ['Changes', pending.changes || 'No file changes'],
          ...(pending.sha256 ? [['SHA-256', <code>{pending.sha256}</code>] as [string, ReactNode]] : []),
        ]}/>
        {!!review?.log.length && <details><summary>Incoming commits</summary><ul className="commits">{review.log.map(line => <li key={line}>{line}</li>)}</ul>
          {review.commits > review.log.length && <small>Showing the latest {review.log.length} of {review.commits}.</small>}</details>}
        {review && <ul className="warnings">{review.warnings.map(item => <li key={item}>{item}</li>)}</ul>}</div>
      <div className="actions">
        <button className="primary" disabled={locked} onClick={() => void change('source_apply', 'Applying the approved source…',
          {sha: pending.sha, checksum: pending.sha256, expected_sha: pending.previous, review: pending.review},
          review ? 'Replacement approved. ADM is refreshing the source to verify it.' : 'Source revision applied.',
          review ? `Trust the repository at ${review.after[0]} for ${p.name}?\n\nThe accepted revision moves from ${pending.previous.slice(0, 8)} to ${pending.sha.slice(0, 8)} on ${p.branch}. ADM applies only this reviewed revision and stops if the repository changed since.`
            : 'Replace the current source ' + pending.previous + ' with the verified revision ' + pending.sha + '?')}>
          {review ? 'Approve replacement' : 'Apply verified revision'}</button>
        {review && <button disabled={locked} onClick={() => void change('source_stage', 'Comparing the repository…', {expected_sha: pending.previous},
          'Comparison updated.')}>Compare again</button>}
        <button disabled={locked} onClick={() => void change('source_reject', 'Rejecting…', {review: pending.review},
          'Rejected. The accepted revision is unchanged.', 'Reject this incoming source? The accepted revision stays in use.')}>Reject</button>
      </div>
    </section>}

    {working && <p role="status"><span className="loading-ring"/> {working}</p>}
    {problem && <p className="error" role="alert" data-adm-private>{problem}</p>}
    {notice && !working && <p role="status">{notice}</p>}

    <div className="action-groups">{groups.map(([label, buttons]) => <div key={label} role="group" aria-label={label}>
      <span>{label}</span><div className="actions">{buttons}</div></div>)}</div>

    <details className="project-source"><summary>Source details</summary>
      <Facts rows={([
        ['Location', <span data-adm-private>{p.repo}</span>], ['App directory', <span data-adm-private>{p.directory}</span>],
        ['Current revision', <code data-adm-private>{status?.head ?? p.remote_sha ?? 'Not fetched yet'}</code>],
        status?.source_head && ['Local Git HEAD at import', <code data-adm-private>{status.source_head}</code>],
        status?.previous && ['Previous revision', <code data-adm-private>{status.previous}</code>],
        status?.changes && ['Last change', <span data-adm-private>{status.changes}</span>],
        !!status?.branches?.length && ['Imported branches', <span data-adm-private>{status.branches.join(', ')}</span>],
        status?.sha256 && ['Source SHA-256', <code data-adm-private>{status.sha256}</code>],
        status?.detected_adapter && ['Detected project type', status.detected_adapter],
        !!status?.replacements?.length && ['Approved replacements', <span data-adm-private>{status.replacements.map(item =>
          `${stamp(item.approved)} (${item.from_sha.slice(0, 8)} → ${item.to_sha.slice(0, 8)})`).join(', ')}</span>],
      ] as ([string, ReactNode] | false | undefined | null | '')[]).filter((row): row is [string, ReactNode] => !!row)}/>
      {managed && selected && <div className="fields">
        <Field label="Revision to use"><select value={selected.sha} disabled={locked} onChange={e => setChoice(e.target.value)}>
          {status?.revisions.map(item => <option key={item.sha} value={item.sha}>
            {item.sha.slice(0, 12)}{item.sha === status.head ? ' · current' : ''}{item.approved ? ' · approved' : ''}</option>)}
        </select></Field>
        <Field label="Older revision by full SHA"><input value={older} spellCheck={false} onChange={e => setOlder(e.target.value)}/></Field>
        <div><button disabled={locked || !/^[a-f0-9]{40}$/.test(older.trim())} onClick={() => {
          void change('source_status', 'Finding the revision…', {sha: older.trim()}, 'Revision selected.').then(found => {if (found) setChoice(older.trim());});
        }}>Select revision</button></div>
      </div>}
    </details>
    {archived && <details className="project-source"><summary>Import a newer {type === 'zip_archive' ? 'ZIP archive' : 'Git bundle'}</summary><div className="fields">
      <Field label="Replacement source file"><input placeholder="/absolute/path" value={path} onChange={e => setPath(e.target.value)}/></Field>
      <Field label="Expected SHA-256 (optional)"><input value={checksum} onChange={e => setChecksum(e.target.value)}/></Field>
      <div><button disabled={locked || !path.trim() || !status?.head} onClick={() => void change('source_stage', 'Verifying the file…',
        {path: path.trim(), checksum: checksum.trim(), expected_sha: status?.head}, 'Candidate verified and ready for review.',
        'Verify and import the candidate from ' + path.trim() + '?')}>Verify candidate</button></div>
    </div></details>}
  </article>;
}
