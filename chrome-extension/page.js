// These functions run inside a page, so each one must be complete in itself.

// Runs in the page. Until something is typed every problem has its own code. After that any doubt is UNCERTAIN, so ADM never sends twice.
export async function type(url, prompt, find, mine, clear) {
  const one = selector => document.querySelector(selector);
  const flat = text => text.replace(/\s+/g, ' ').trim();
  if (location.href !== url) return 'WRONG_TAB';
  const pause = () => new Promise(resolve => setTimeout(resolve, 250));
  let box, until = Date.now() + 6000;  // By the clock: Chrome slows the timers of a tab in the background, and ADM waits 18 seconds in all.
  while (!(box = one(find.box)) && Date.now() < until) await pause();  // ChatGPT draws its page after it has loaded.
  const value = () => flat(box.value ?? box.innerText);
  if (location.href !== url) return 'WRONG_TAB';
  if (!box || !(box.isContentEditable || box.tagName === 'TEXTAREA')) return 'NO_COMPOSER';
  if (one(find.stop)) return 'BUSY';
  if (one(find.attachment) || [...document.querySelectorAll('input[type="file"]')].some(input => input.files?.length)) return 'DRAFT_EXISTS';
  if (value()) {
    if (!prompt || !clear && !mine.some(text => flat(text) === value())) return 'DRAFT_EXISTS';
    box.focus();  // ADM's own unsent question, unchanged, or the owner pressed the button in ADM.
    if (box.isContentEditable) getSelection().selectAllChildren(box); else box.select();
    document.execCommand('delete');
    until = Date.now() + 2000;
    do {await pause(); box = one(find.box) ?? box;} while (value() && Date.now() < until);
    if (location.href !== url) return 'WRONG_TAB';
    if (value()) return 'DRAFT_EXISTS';
  }
  if (!prompt) return 'OPEN';
  const message = flat(prompt);
  box.focus();
  document.execCommand('insertText', false, message);  // Its answer is not used: ChatGPT's editor may write the text itself, a moment later.
  until = Date.now() + 5000;
  while (Date.now() < until) {
    await pause();
    if (location.href !== url) return 'UNCERTAIN';
    const button = one(find.send);
    if ((box = one(find.box)) && value() === message && !one(find.stop) && button && !button.disabled && button.getAttribute('aria-disabled') !== 'true') {
      button.click();
      until = Date.now() + 3000;
      while (Date.now() < until) {  // Sent only when ChatGPT has taken it out of the box.
        await pause();
        if (location.href !== url) return 'UNCERTAIN';
        if ((box = one(find.box)) && !value()) return 'CLICKED';
      }
      return 'UNCERTAIN';
    }
  }
  return 'UNCERTAIN';
}

// What an AI sees of a page. Sign-in, code, card and CAPTCHA pages give nothing.
export function look(sites) {
  if (location.protocol !== 'https:' || !sites.includes(location.hostname)) return {problem: 'OTHER_SITE'};
  const seen = e => {const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none';};
  const closed = [...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code],input[autocomplete^=cc-],input[autocomplete$=password]')].some(seen)
    || [...document.querySelectorAll('iframe')].some(f => {const r = f.getBoundingClientRect(); return seen(f) && r.width >= 200 && r.height >= 50
      && /recaptcha|hcaptcha|challenges\.cloudflare|arkoselabs|js\.stripe\.com|accounts\.google\.com/.test(f.src);});
  const page = location.origin + location.pathname;
  if (closed) return {problem: 'SIGN_IN', page};
  const own = l => {const copy = l.cloneNode(true); copy.querySelectorAll('select,textarea,button').forEach(e => e.remove()); return copy.textContent;};  // Without the choices of a list inside it.
  const label = e => ((e.getAttribute('aria-label') || [...(e.labels || [])].map(own).join(' ') || (e.matches('input,textarea,select') ? '' : e.innerText)
    || e.placeholder || e.title || (e.matches('input[type=submit],input[type=button]') ? e.value : '') || '') + '').trim().replace(/\s+/g, ' ').slice(0, 80);
  const list = [...document.querySelectorAll('a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=option],[contenteditable]:not([contenteditable=false])')].filter(seen);
  globalThis.admSeen = list.slice(0, 300);  // Only this extension can see it, not the page.
  let account = document.querySelector('meta[name=user-login]')?.content || null;
  if (location.hostname === 'supabase.com') for (const key of Object.keys(localStorage)) if (/auth/.test(key)) try {account = JSON.parse(localStorage[key]).user.email || account;} catch {}
  const text = document.body?.innerText ?? '';
  return {page, address: location.href, title: document.title.slice(0, 200), account, text: text.slice(0, 20000), more: text.length > 20000 || list.length > 300,
    elements: globalThis.admSeen.map((e, ref) => ({ref, kind: e.getAttribute('role') || e.getAttribute('type') || e.tagName.toLowerCase(), name: label(e), ...(e.disabled ? {disabled: true} : {})}))};
}

// Every step is checked before the first one runs: the address and the names are what the owner saw in the request.
export async function act(sites, page, steps, harmless) {
  if (location.protocol !== 'https:' || !sites.includes(location.hostname)) return {problem: 'OTHER_SITE'};
  if (location.origin + location.pathname !== page) return {problem: 'PAGE_CHANGED'};
  if (document.querySelector('input[type=password],input[autocomplete=one-time-code],input[autocomplete^=cc-]')?.offsetParent) return {problem: 'SIGN_IN'};
  const own = l => {const copy = l.cloneNode(true); copy.querySelectorAll('select,textarea,button').forEach(e => e.remove()); return copy.textContent;};  // Without the choices of a list inside it.
  const label = e => ((e.getAttribute('aria-label') || [...(e.labels || [])].map(own).join(' ') || (e.matches('input,textarea,select') ? '' : e.innerText)
    || e.placeholder || e.title || (e.matches('input[type=submit],input[type=button]') ? e.value : '') || '') + '').trim().replace(/\s+/g, ' ').slice(0, 80);
  const found = steps.map(step => globalThis.admSeen?.[step.ref]);
  if (found.some((e, index) => !e?.isConnected || label(e) !== steps[index].name)) return {problem: 'PAGE_CHANGED'};
  if (steps.some((step, index) => step.do === 'fill' && !found[index].matches('textarea,select,[contenteditable]:not([contenteditable=false]),input:not([type=password],[type=file],[type=hidden],[type=submit],[type=button],[type=checkbox],[type=radio])')))
    return {problem: 'NOT_A_FIELD'};
  if (harmless) {
    const e = found[0], link = e.closest('a[href]');
    if (link) return {link: link.href};  // ADM checks the address and opens it, so nothing else of the link runs.
    if (!e.matches('summary,[role=tab],[aria-haspopup],[aria-expanded]') || e.matches('[type=submit]')) return {problem: 'NEEDS_CHANGE'};
  }
  for (const [index, step] of steps.entries()) {
    const e = found[index];
    if (!e.isConnected || e.disabled) return {problem: 'STOPPED', detail: `Step ${index + 1} was not possible. The steps before it are done.`};
    e.scrollIntoView({block: 'center'});
    if (step.do === 'click') e.click();
    else if (e.isContentEditable) {
      e.focus();
      getSelection().selectAllChildren(e);
      document.execCommand(step.text ? 'insertText' : 'delete', false, step.text);
    } else {
      const value = e.tagName === 'SELECT' ? [...e.options].find(option => option.text.trim() === step.text)?.value : step.text;
      if (value === undefined) return {problem: 'STOPPED', detail: `Step ${index + 1}: no such choice. The steps before it are done.`};
      e.focus();
      Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value').set.call(e, value);  // The page's own framework notices only this way.
      e.dispatchEvent(new Event('input', {bubbles: true}));
      e.dispatchEvent(new Event('change', {bubbles: true}));
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return {done: true};
}
