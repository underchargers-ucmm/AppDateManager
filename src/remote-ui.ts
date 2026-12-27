export const remotePages = ['Dashboard', 'Projects', 'Builds', 'Testing', 'Browser', 'AI Workspace', 'Settings'];
// Files, Terminal and Accounts stay local: agents have their own tools for the first two, and Accounts is where the owner signs in.
export const visualPages = new Set(remotePages);
const slug = (label: string) => label.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
export const targetName = (page: string) => 'nav-' + slug(page);
export const tabName = (label: string) => 'tab-' + slug(label);

export type UiCommand = {
  id: string; operation: string; value?: string; target?: string; text?: string;
  region?: string; pixels?: number; key?: string; source?: string;
};

const elements = () => [...document.querySelectorAll<HTMLElement>('[data-adm-target]')];
const target = (id?: string) => elements().find(el => el.dataset.admTarget === id && el.getClientRects().length > 0);
const surface = (region?: string) => document.querySelector<HTMLElement>(region === 'logs' ? '.terminal' : '.app-shell main');
export const modalOpen = () => !!document.querySelector('dialog[open], [aria-modal="true"]:not(dialog)');

export function inspectUi() {
  const panel = document.querySelector<HTMLElement>('[data-adm-project-state]');
  const hierarchyOnly = [...document.querySelectorAll<HTMLElement>('[data-adm-hierarchy]')];
  return {viewport: [innerWidth, innerHeight], projectState: panel?.dataset.admProjectState,
    sourceType: panel?.dataset.admSourceType, controls: [...elements(), ...hierarchyOnly].slice(0, 120).flatMap(el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) return [];
    return [{target: el.dataset.admTarget ?? el.dataset.admHierarchy, role: el.getAttribute('role') ?? el.tagName.toLowerCase(), selected: el.ariaSelected === 'true' || el.ariaCurrent === 'page',
      localOnly: !!el.dataset.admHierarchy,
      bounds: [r.x, r.y, r.width, r.height].map(Math.round), enabled: !el.matches(':disabled')}];
  })};
}

export function interact(cmd: UiCommand, pickJob: (id: number) => boolean) {
  if (modalOpen()) return false;
  if (cmd.operation === 'click') {
    const el = target(cmd.target);
    if (!el || el.matches(':disabled')) return false;
    if (el instanceof HTMLInputElement || el instanceof HTMLSelectElement) el.focus();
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

export async function redactEvidence(page: string, capture: () => Promise<unknown>) {
  const root = document.documentElement;
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  root.classList.add('adm-project-evidence');
  root.classList.toggle('adm-page-evidence', ['Testing', 'Browser', 'AI Workspace', 'Settings'].includes(page));
  try {
    await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    return await capture();
  } finally {root.classList.remove('adm-project-evidence', 'adm-page-evidence');}
}
