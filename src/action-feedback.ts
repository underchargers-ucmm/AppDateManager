// Local operator confirmation. No browser-native prompt and no remotely addressable control.
let openReview = false;
let feedbackTimer: ReturnType<typeof setTimeout> | undefined;
export function actionFeedback(message: string) {
  let node = document.getElementById('adm-action-feedback');
  if (!node) {
    node = document.createElement('div'); node.id = 'adm-action-feedback';
    node.setAttribute('role', 'status'); node.setAttribute('aria-live', 'polite');
    Object.assign(node.style, {position:'fixed', bottom:'16px', left:'50%', transform:'translateX(-50%)', maxWidth:'min(360px, 90vw)', fontSize:'13px', zIndex:'20', padding:'8px 14px', background:'var(--surface, #fff)', color:'var(--ink, #252525)', border:'1px solid var(--border, #aaa)', borderRadius:'9px', boxShadow:'0 4px 18px #0002', pointerEvents:'none'});
    document.body.append(node);
  }
  node.textContent = message;
  clearTimeout(feedbackTimer); feedbackTimer = setTimeout(() => node?.remove(), 4000);
}
export function confirmAction(message: string): Promise<boolean> {
  return chooseAction(message, [{label: 'Confirm', value: 'confirm', primary: true}]).then(choice => choice === 'confirm');
}
/** Local review with Cancel (default focus, Escape) plus choices that each need a trusted local click. */
export function chooseAction(message: string, choices: {label: string; value: string; primary?: boolean}[],
  heading = 'Confirm action', cancelLabel = 'Cancel', cancelNote = 'Action cancelled. No request submitted.'): Promise<string | null> {
  if (openReview) return Promise.resolve(null);
  openReview = true;
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'panel dialog';
    dialog.setAttribute('aria-label', heading === 'Confirm action' ? 'Review action' : heading);
    dialog.style.maxWidth = 'min(480px, 90vw)';
    dialog.style.margin = 'auto';
    const title = document.createElement('h2'); title.textContent = heading;
    const detail = document.createElement('p'); detail.textContent = message; detail.style.whiteSpace = 'pre-wrap';
    const controls = document.createElement('div'); controls.className = 'actions editor-footer';
    const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = cancelLabel;
    controls.append(cancel); dialog.append(title, detail, controls);
    document.body.append(dialog);
    let finished = false;
    const finish = (choice: string | null) => {
      if (finished) return; finished = true;
      dialog.remove(); openReview = false;
      if (choice === null && cancelNote) actionFeedback(cancelNote);
      resolve(choice);
    };
    for (const item of choices) {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = item.label;
      if (item.primary) button.className = 'primary';
      button.addEventListener('click', event => {if (event.isTrusted) finish(item.value);});
      controls.append(button);
    }
    cancel.addEventListener('click', () => finish(null));
    dialog.addEventListener('cancel', event => {event.preventDefault(); finish(null);});
    dialog.addEventListener('close', () => finish(null));
    try {dialog.showModal(); cancel.focus();}
    catch {finish(null); actionFeedback('Unable to open the confirmation. No request submitted.');}
  });
}
