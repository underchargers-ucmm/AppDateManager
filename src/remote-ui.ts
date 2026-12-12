export const remotePages = ['Dashboard', 'Projects', 'Build Queue', 'Live Logs', 'Build History', 'Artifacts', 'Device Lab', 'Environment'];
export const visualPages = new Set(['Dashboard', 'Build Queue', 'Live Logs', 'Build History', 'Artifacts']);
export const targetName = (page: string) => 'nav-' + page.toLowerCase().replaceAll(' ', '-');

export type UiCommand = {
  id: string; operation: string; value?: string; target?: string; text?: string;
  region?: string; pixels?: number; key?: string; source?: string;
};

const elements = () => [...document.querySelectorAll<HTMLElement>('[data-adm-target]')];
const target = (id?: string) => elements().find(el => el.dataset.admTarget === id && el.getClientRects().length > 0);
const surface = (region?: string) => document.querySelector<HTMLElement>(region === 'logs' ? '.terminal' : '.app-shell main');

export function inspectUi() {
  return {viewport: [innerWidth, innerHeight], controls: elements().slice(0, 120).flatMap(el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) return [];
    return [{target: el.dataset.admTarget, role: el.tagName.toLowerCase(),
      bounds: [r.x, r.y, r.width, r.height].map(Math.round), enabled: !el.matches(':disabled')}];
  })};
}

export function interact(cmd: UiCommand, pickJob: (id: number) => boolean) {
  if (document.querySelector('dialog[open], [aria-modal="true"]')) return false;
  if (cmd.operation === 'click') {
    const el = target(cmd.target);
    if (!el || el.matches(':disabled')) return false;
    if (el instanceof HTMLInputElement) el.focus();
    else el.click();
    return true;
  }
  if (cmd.operation === 'drag') {
    const source = target(cmd.source), destination = target(cmd.target);
    if (!source || !destination) return false;
    return pickJob(Number(cmd.source?.slice(4)));
  }
  if (cmd.operation === 'scroll') {
    const el = surface(cmd.region);
    if (!el) return false;
    el.scrollBy({top: cmd.pixels, behavior: 'instant'});
    return true;
  }
  if (cmd.operation === 'shortcut') {
    if (cmd.key === 'find') {
      const input = target('log-filter');
      if (!input) return false;
      input.focus();
      return document.activeElement === input;
    }
    if (cmd.key === 'escape') {
      if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
      return true;
    }
    const el = surface(surface('logs') ? 'logs' : 'content');
    if (!el) return false;
    el.scrollTop = cmd.key === 'home' ? 0 : el.scrollHeight;
    return true;
  }
  return false;
}
