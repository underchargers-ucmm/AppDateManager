// The session lives in this page's memory only. Closing the page signs out of this device.
const URL_BASE = 'https://noxnlmaiozclakrvfjyg.supabase.co', KEY = 'sb_publishable_6_a7v69KD9zeW78fCvbvMQ_CoLSeBtN';
const names = {once: 'Allow once', session: 'Allow this session', project: 'Always allow in project', window: 'Allow for 1 hour', reject: 'Reject', apply: 'Apply'};
const $ = id => document.getElementById(id);
let token = '', busy = false;

async function call(path, body, method = 'POST') {
  const reply = await fetch(URL_BASE + path, {method, cache: 'no-store',
    headers: {apikey: KEY, Authorization: 'Bearer ' + (token || KEY), 'Content-Type': 'application/json'},
    body: method === 'GET' ? undefined : JSON.stringify(body)});
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(data.message || data.msg || data.error_description || 'ADM Cloud did not accept this. Try again.');
  return data;
}
const say = text => {$('status').textContent = text;};
async function run(work) {
  if (busy) return;
  busy = true; $('error').hidden = true;
  document.querySelectorAll('button').forEach(button => {button.disabled = true;});
  try {await work();} catch (error) {
    $('error').textContent = error instanceof TypeError ? 'No connection to ADM Cloud. Check your network and try again.' : error.message;
    $('error').hidden = false;
  } finally {
    busy = false;
    document.querySelectorAll('button').forEach(button => {button.disabled = false;});
  }
}

let factorId = '';
$('signin').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target;
  void run(async () => {
    const session = await call('/auth/v1/token?grant_type=password', {email: form.email.value.trim(), password: form.password.value});
    form.password.value = '';
    token = session.access_token;
    const factor = (session.user.factors ?? []).find(item => item.status === 'verified' && item.factor_type === 'totp');
    if (!factor) {token = ''; throw new Error('This account has no authenticator app yet. Add one before approving from here.');}
    factorId = factor.id;
    form.hidden = true; $('factor').hidden = false; $('factor').code.focus();
  });
});
$('factor').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target;
  void run(async () => {
    const challenge = await call(`/auth/v1/factors/${factorId}/challenge`, {});
    const session = await call(`/auth/v1/factors/${factorId}/verify`, {challenge_id: challenge.id, code: form.code.value.trim()});
    token = session.access_token;
    form.hidden = true;
    await load();
    setInterval(() => {if (!busy && !document.hidden) void load().catch(() => say('Not updating. Check your connection.'));}, 8000);
  });
});

async function load() {
  const rows = await call(`/rest/v1/adm_approvals?select=id,digest,body,choices,expires_at&choice=is.null&outcome=is.null&expires_at=gt.${new Date().toISOString()}&order=created_at`, null, 'GET');
  say(rows.length ? `${rows.length} waiting for you` : 'Nothing is waiting for you. New requests appear here.');
  const list = $('requests'), shown = new Map([...list.children].map(node => [node.dataset.id, node]));
  for (const row of rows) {
    if (shown.delete(row.id)) continue;  // Leave what you are reading where it is.
    const card = document.createElement('article'), text = document.createElement('pre'), actions = document.createElement('div');
    card.dataset.id = row.id;
    text.textContent = row.body;
    actions.className = 'actions';
    for (const choice of row.choices) {
      const button = document.createElement('button');
      button.type = 'button'; button.textContent = names[choice] ?? choice;
      button.addEventListener('click', () => void run(async () => {
        await call('/rest/v1/rpc/adm_approval_decide', {p_id: row.id, p_digest: row.digest, p_choice: choice});
        await load();
        say(`${names[choice]}. Your Mac applies it within a few seconds.`);
      }));
      actions.append(button);
    }
    card.append(text, actions); list.append(card);
  }
  shown.forEach(node => node.remove());
}
