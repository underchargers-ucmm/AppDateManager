// Opens every page of the installed app, takes a picture of it, and collects what it says went wrong. Needs WebView2 with a debugging port (see windows-smoke.ps1).
import {writeFileSync} from 'node:fs';
const wait = seconds => new Promise(done => setTimeout(done, seconds * 1000));
let target;
for (let i = 0; i < 30 && !target; i++) {
  target = await fetch('http://127.0.0.1:9333/json').then(answer => answer.json()).then(pages => pages.find(page => page.type === 'page')).catch(() => undefined);
  if (!target) await wait(1);
}
if (!target) throw new Error('The app window cannot be reached');
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(done => socket.addEventListener('open', done, {once: true}));
let number = 0;
const waiting = new Map(), problems = [];
socket.addEventListener('message', ({data}) => {
  const message = JSON.parse(data);
  if (message.id) waiting.get(message.id)(message.result ?? message);
  else if (message.method === 'Runtime.exceptionThrown') problems.push(message.params.exceptionDetails.exception?.description ?? message.params.exceptionDetails.text);
});
const send = (method, params = {}) => new Promise(done => { waiting.set(++number, done); socket.send(JSON.stringify({id: number, method, params})); });
const run = async expression => (await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true})).result?.value;
await send('Runtime.enable');
const pages = await run(`[...document.querySelectorAll('nav[aria-label="Workspace"] button')].map(b => b.innerText.trim())`);
console.log('pages:', pages.join(', '));
let failed = pages.length < 10;
for (const [index, name] of pages.entries()) {
  await run(`document.querySelectorAll('nav[aria-label="Workspace"] button')[${index}].click()`);
  await wait(name === 'Terminal' ? 9 : 5);
  const said = await run(`[...document.querySelectorAll('[role=alert], .error')].map(e => e.innerText.trim()).filter(Boolean)`);
  const {data} = await send('Page.captureScreenshot', {format: 'png'});
  writeFileSync(`smoke/${String(index).padStart(2, '0')}-${name.replace(/\W+/g, '-')}.png`, Buffer.from(data, 'base64'));
  const text = (await run(`document.querySelector('main')?.innerText.replace(/\\s+/g, ' ').slice(0, 260)`)) ?? '';
  console.log(`${name}: ${text}`);
  for (const line of said) console.log(`   SAYS: ${line}`);
  if (!text) failed = true;
}
for (const problem of problems) console.log('   BROKE:', problem.slice(0, 400));
socket.close();
if (failed || problems.length) process.exit(1);
