// ADM decides everything. This types one prepared message into one exact ChatGPT conversation, and works on the websites the owner allowed,
// only in tabs that ADM opened itself. ADM sends the allowed websites with every command, so an unchecked one is closed at once.

import {act, look, type} from './page.js';

let port;
const mine = new Set();  // Tabs ADM opened. Gone when Chrome restarts, so a new tab of the owner never counts as one.

const tell = async () => {const {profile = null} = await chrome.storage.local.get('profile'); port?.postMessage({profile});};

function connect() {
  if (port) return;
  port = chrome.runtime.connectNative('com.underchargers.adm');  // An open port also keeps this worker alive.
  port.onMessage.addListener(async message => {
    if (message.reload) return chrome.runtime.reload();  // ADM was updated.
    port?.postMessage({id: message.id, result: await answer(message)});
  });
  port.onDisconnect.addListener(() => {void chrome.runtime.lastError; port = undefined;});  // ADM is not set up or was updated. The alarm tries again.
  void tell();
}

async function answer(message) {
  if ('prompt' in message) return send(message.url, message.prompt, message.find);
  try {
    return Object.hasOwn(work, message.do) ? await work[message.do](message) : {problem: 'UPDATE'};
  } catch (error) {
    return {problem: 'FAILED', detail: String(error?.message ?? error).slice(0, 200)};
  }
}

async function send(url, prompt, find) {
  const tabs = (await chrome.tabs.query({url: 'https://chatgpt.com/*'})).filter(tab => tab.url === url);
  if (!tabs.length) return 'NO_TAB';
  if (tabs.length > 1) return 'DUPLICATE_TABS';
  if (tabs[0].discarded || tabs[0].status !== 'complete') return 'NO_COMPOSER';
  try {
    const [done] = await chrome.scripting.executeScript({target: {tabId: tabs[0].id}, func: type, args: [url, prompt, find]});
    return done?.result ?? 'UNCERTAIN';
  } catch {
    return 'UNCERTAIN';
  }
}

const pause = time => new Promise(resolve => setTimeout(resolve, time));
const allowed = site => chrome.permissions.contains({origins: [`https://${site}/*`]});
const run = async (tab, func, ...args) => (await chrome.scripting.executeScript({target: {tabId: tab}, func, args}))[0]?.result ?? {problem: 'FAILED'};

async function view(tab, sites) {
  for (let tries = 0; tries < 48 && (await chrome.tabs.get(tab)).status !== 'complete'; tries++) await pause(250);
  await pause(700);  // These sites draw their page after it has loaded.
  const {url} = await chrome.tabs.get(tab);  // Empty for a site this extension may not see.
  if (!url || !sites.includes(new URL(url).hostname)) return {tab, problem: 'OTHER_SITE'};
  return {tab, ...await run(tab, look, sites)};
}

const work = {
  async state({sites}) {
    const found = {};
    for (const site of sites) found[site] = {allowed: await allowed(site), account: null};
    if (found['github.com']?.allowed) {
      const page = await fetch('https://github.com/', {signal: AbortSignal.timeout(8000)}).then(reply => reply.text()).catch(() => null);
      found['github.com'].account = page === null ? null : page.match(/<meta name="user-login" content="([\w-]*)"/)?.[1] ?? '';
    }
    return {sites: found};
  },
  async open({url, sites}) {
    if (!await allowed(new URL(url).hostname)) return {problem: 'NOT_ALLOWED_IN_CHROME'};
    if (mine.size >= 10) return {problem: 'TOO_MANY_TABS'};
    const window = (await chrome.windows.getAll({windowTypes: ['normal']}))[0];
    const tab = window ? await chrome.tabs.create({url, active: false, windowId: window.id}) : (await chrome.windows.create({url, focused: false})).tabs[0];
    mine.add(tab.id);
    return view(tab.id, sites);
  },
  tabs: () => ({tabs: [...mine]}),
  async read({tab, sites}) {return mine.has(tab) ? view(tab, sites) : {problem: 'NO_TAB'};},
  async go({tab, url, sites}) {
    if (!mine.has(tab)) return {problem: 'NO_TAB'};
    await chrome.tabs.update(tab, {url});
    await pause(300);
    return view(tab, sites);
  },
  async act({tab, sites, page, steps, harmless}) {
    if (!mine.has(tab)) return {problem: 'NO_TAB'};
    const {url} = await chrome.tabs.get(tab);
    if (!url || !sites.includes(new URL(url).hostname)) return {problem: 'OTHER_SITE'};
    const done = await Promise.race([run(tab, act, sites, page, steps, harmless), pause(8000).then(() => ({problem: 'UNCERTAIN'}))]);
    if (done.problem || done.link) return done;
    await pause(1200);
    return mine.has(tab) ? view(tab, sites) : {closed: true};
  },
  async close({tab}) {
    if (!mine.has(tab)) return {problem: 'NO_TAB'};
    await chrome.tabs.remove(tab);
    return {closed: true};
  }
};

chrome.tabs.onRemoved.addListener(tab => mine.delete(tab));
chrome.storage.onChanged.addListener(tell);  // link.html saved the profile.
chrome.alarms.create('connect', {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(connect);
chrome.runtime.onStartup.addListener(connect);
connect();
