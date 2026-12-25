import {useCallback, useEffect, useRef, type KeyboardEvent, type PointerEvent, type ReactNode} from 'react';

export type Send = (operation: string, fields: Record<string, unknown>) => Promise<unknown>;
const named = new Set(['Enter', 'Tab', 'Backspace', 'Delete', 'Escape', 'ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown']);

/** A streamed screen that takes mouse, touch, scrolling and keyboard. Actions are sent one at a time, in order. */
export function LiveView({src, label, size, send, children}: {src: string; label: string; size: [number, number]; send: Send; children?: ReactNode}) {
  const image = useRef<HTMLImageElement>(null);
  const start = useRef<{x: number; y: number} | null>(null);
  const line = useRef<Promise<unknown>>(Promise.resolve());
  const typed = useRef('');
  const wheel = useRef<{x: number; y: number; dx: number; dy: number} | null>(null);
  const push = useCallback((operation: string, fields: Record<string, unknown>) => {
    line.current = line.current.then(() => send(operation, fields)).catch(() => undefined);  // send reports its own errors.
  }, [send]);
  const flush = useCallback(() => {
    const text = typed.current;
    typed.current = '';
    if (text) push('type', {text});
  }, [push]);
  const point = (event: {clientX: number; clientY: number}) => {
    const box = image.current!.getBoundingClientRect();
    const scale = (value: number, length: number, limit: number) => Math.max(0, Math.min(limit - 1, Math.round(value / length * limit)));
    return {x: scale(event.clientX - box.left, box.width, size[0]), y: scale(event.clientY - box.top, box.height, size[1])};
  };
  const release = (event: PointerEvent) => {
    const from = start.current;
    start.current = null;
    if (!from) return;
    flush();
    const to = point(event);
    if (Math.abs(to.x - from.x) + Math.abs(to.y - from.y) < 8) push('click', from);
    else push('drag', {...from, x2: to.x, y2: to.y});
  };
  const key = (event: KeyboardEvent) => {
    if (event.key === 'Escape' && event.shiftKey) {  // Tab belongs to the page, so leaving needs its own key.
      event.preventDefault();
      event.currentTarget.closest('section')?.querySelector<HTMLElement>('button:not(:disabled), input')?.focus();
      return;
    }
    if (event.nativeEvent.isComposing) return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'a') {event.preventDefault(); flush(); push('key', {key: 'SelectAll'}); return;}
    if (event.metaKey || event.ctrlKey) return;  // Paste arrives as its own event. Other shortcuts stay with ADM.
    if (named.has(event.key)) {event.preventDefault(); flush(); push('key', {key: event.key});}
    else if ([...event.key].length === 1) {
      event.preventDefault();
      if (!typed.current) setTimeout(flush, 60);
      typed.current += event.key;
    }
  };
  useEffect(() => {
    const element = image.current;
    if (!element) return;
    // React attaches wheel listeners as passive, which cannot stop ADM's own page from scrolling.
    const scroll = (event: WheelEvent) => {
      event.preventDefault();
      if (!wheel.current) setTimeout(() => {
        const total = wheel.current;
        wheel.current = null;
        const limit = (value: number) => Math.max(-5000, Math.min(5000, Math.round(value)));
        if (total) push('scroll', {x: total.x, y: total.y, dx: limit(total.dx), dy: limit(total.dy)});
      }, 80);
      wheel.current = {...point(event), dx: (wheel.current?.dx ?? 0) + event.deltaX, dy: (wheel.current?.dy ?? 0) + event.deltaY};
    };
    element.addEventListener('wheel', scroll, {passive: false});
    return () => element.removeEventListener('wheel', scroll);
  });
  return <div className="live-view">
    <div className="live-screen" tabIndex={0} role="application" aria-label={label + '. Press Shift and Escape to leave.'} onKeyDown={key}
      onPaste={event => {const text = event.clipboardData.getData('text').slice(0, 10000); event.preventDefault(); flush(); if (text) push('type', {text});}}>
      <img ref={image} src={src} alt="" draggable={false} referrerPolicy="no-referrer" width={size[0]} height={size[1]}
        onPointerDown={event => {if (event.button === 0) {start.current = point(event); event.currentTarget.setPointerCapture(event.pointerId);}}}
        onPointerUp={release} onPointerCancel={() => {start.current = null;}} onContextMenu={event => event.preventDefault()}/>
    </div>
    {children}
  </div>;
}
