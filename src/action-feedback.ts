// Local operator confirmation. No browser-native prompt and no remotely addressable control.
let openReview = false;
let feedbackTimer: ReturnType<typeof setTimeout> | undefined;
export function actionFeedback(message: string) {
  let node = document.getElementById('adm-action-feedback');
  if (!node) {
    node = document.createElement('div'); node.id = 'adm-action-feedback';
    node.setAttribute('role', 'status'); node.setAttribute('aria-live', 'polite');
    Object.assign(node.style, {position:'fixed', bottom:'20px', right:'20px', maxWidth:'360px', zIndex:'20', padding:'12px 16px', background:'var(--surface, #fff)', color:'var(--ink, #252525)', border:'1px solid var(--border, #aaa)', borderRadius:'9px', boxShadow:'0 4px 18px #0002', pointerEvents:'none'});
    document.body.append(node);
  }
  node.textContent = message;
  clearTimeout(feedbackTimer); feedbackTimer = setTimeout(() => node?.remove(), 5000);
}
export function confirmAction(message: string): Promise<boolean> {
  if (openReview) return Promise.resolve(false);
  openReview = true;
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'panel dialog';
    dialog.setAttribute('aria-label','Review action');
    dialog.style.maxWidth = 'min(480px, 90vw)';
    dialog.style.margin = 'auto';
    const title = document.createElement('h2'); title.textContent = 'Confirm action';
    const detail = document.createElement('p'); detail.textContent = message; detail.style.whiteSpace = 'pre-wrap';
    const controls = document.createElement('div'); controls.className = 'actions editor-footer';
    const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = 'Cancel';
    const approve = document.createElement('button'); approve.type = 'button'; approve.className = 'primary'; approve.textContent = 'Confirm';
    controls.append(cancel, approve); dialog.append(title, detail, controls);
    document.body.append(dialog);
    let finished = false;
    const finish = (accepted: boolean) => {
      if (finished) return; finished = true;
      dialog.remove(); openReview = false;
      if (!accepted) actionFeedback('Action cancelled. No request submitted.');
      resolve(accepted);
    };
    cancel.addEventListener('click', () => finish(false));
    approve.addEventListener('click', event => {if (event.isTrusted) finish(true);});
    dialog.addEventListener('cancel', event => {event.preventDefault(); finish(false);});
    dialog.addEventListener('close', () => finish(false));
    try {dialog.showModal(); cancel.focus();}
    catch {finish(false); actionFeedback('Unable to open the confirmation. No request submitted.');}
  });
}
