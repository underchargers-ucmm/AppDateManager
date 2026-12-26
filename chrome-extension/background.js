// ADM decides everything. This only types one prepared message into one exact ChatGPT conversation and reports a code.
// No page content is read out: the answer returns through ChatGPT's own connection to ADM.

let port;

function connect() {
  if (port) return;
  port = chrome.runtime.connectNative('com.underchargers.adm');  // An open port also keeps this worker alive.
  port.onMessage.addListener(async ({id, url, prompt, find}) => port?.postMessage({id, result: await send(url, prompt, find)}));
  port.onDisconnect.addListener(() => {void chrome.runtime.lastError; port = undefined;});  // ADM is not set up or was updated. The alarm tries again.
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

// Runs in the page. Until something is typed every problem has its own code. After that any doubt is UNCERTAIN, so ADM never sends twice.
async function type(url, prompt, find) {
  const one = selector => document.querySelector(selector);
  const flat = text => text.replace(/\s+/g, ' ').trim();
  const box = one(find.box);
  const value = () => flat(box.value ?? box.innerText);
  if (location.href !== url) return 'WRONG_TAB';
  if (!box || !(box.isContentEditable || box.tagName === 'TEXTAREA')) return 'NO_COMPOSER';
  if (one(find.stop)) return 'BUSY';
  if (value() || one(find.attachment) || [...document.querySelectorAll('input[type="file"]')].some(input => input.files?.length)) return 'DRAFT_EXISTS';
  if (!prompt) return 'OPEN';
  const message = flat(prompt);
  box.focus();
  if (!document.execCommand('insertText', false, message)) return 'UNCERTAIN';
  for (let tries = 0; tries < 20; tries++) {
    await new Promise(resolve => setTimeout(resolve, 250));
    if (location.href !== url || !box.isConnected || value() !== message || one(find.stop)) return 'UNCERTAIN';
    const button = one(find.send);
    if (button && !button.disabled && button.getAttribute('aria-disabled') !== 'true') {
      button.click();
      return 'CLICKED';
    }
  }
  return 'UNCERTAIN';
}

chrome.alarms.create('connect', {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(connect);
chrome.runtime.onStartup.addListener(connect);
connect();
