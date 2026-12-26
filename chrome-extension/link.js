// ADM opens this page in one Chrome profile, so that the extension learns which profile it is in. Websites cannot open it.
const given = new URLSearchParams(location.hash.slice(1)), profile = given.get('profile'), site = given.get('site');
const text = document.querySelector('#text'), button = document.querySelector('#allow');

if (/^(Default|Profile \d+)$/.test(profile ?? '')) {
  await chrome.storage.local.set({profile});
  text.textContent = 'This Chrome profile is connected to ADM. You can close this page.';
}
if (/^[a-z0-9.-]+\.[a-z]+$/.test(site ?? '')) {
  const origins = [`https://${site}/*`];
  if (await chrome.permissions.contains({origins})) text.textContent = `ADM can use ${site} here. You can close this page.`;
  else {
    text.textContent = `You allowed ${site} in ADM. Chrome asks you once too.`;
    button.textContent = `Allow ${site}`;
    button.hidden = false;
    button.addEventListener('click', async () => {
      if (!await chrome.permissions.request({origins})) return;
      button.hidden = true;
      text.textContent = `Done. You can close this page.`;
    });
  }
}
