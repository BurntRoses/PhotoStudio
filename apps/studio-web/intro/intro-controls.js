export function sceneScrollDistance(delta, viewport, scenes) {
  if (delta <= 0) return delta;
  let distance = delta;
  for (const { top, bottom, progress, holding } of scenes) {
    const approach = Math.max(0, top - viewport * .20);
    if (approach >= delta || bottom <= viewport * .32) continue;
    const rate = holding ? .25 : .19 + .35 * progress ** 2;
    distance = Math.min(distance, approach + Math.min((delta - approach) * rate, viewport * (holding ? .10 : .08)));
  }
  return distance;
}

export function setupReadingMotion(scroller, listen, isReduced) {
  const active = '[data-playing="true"], #space-stage [data-playback-state]:not([data-playback-state="complete"]), [data-playback-hold-until]';
  let remainder = 0;

  function adjust(delta) {
    if (!(delta > 0) || isReduced() || document.hidden) return delta;
    const viewport = scroller.clientHeight;
    const origin = scroller.getBoundingClientRect().top;
    const now = performance.now();
    const scenes = [];
    for (const stage of scroller.querySelectorAll(active)) {
      const holding = Number(stage.dataset.playbackHoldUntil) > now;
      const state = stage.dataset.playbackState;
      if (!holding && state !== 'playing' && !(state === 'dormant' && stage.matches('#space-stage *'))) continue;
      if (stage.closest('.immersive-stage, .film-stage')) continue;
      const bounds = stage.getBoundingClientRect();
      const progress = Math.max(0, Math.min(1, Number(stage.dataset.playhead) || 0));
      scenes.push({ top: bounds.top - origin, bottom: bounds.bottom - origin, progress, holding });
    }
    return sceneScrollDistance(delta, viewport, scenes);
  }

  listen(scroller, 'wheel', event => {
    if (!event.cancelable || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const mode = event.deltaMode;
    if (Math.abs(event.deltaX) >= Math.abs(event.deltaY)) return;
    const delta = event.deltaY * (mode === 1 ? 16 : mode === 2 ? scroller.clientHeight : 1);
    const distance = adjust(delta);
    if (distance === delta) { remainder = 0; return; }
    event.preventDefault();
    remainder += distance;
    const step = Math.trunc(remainder);
    if (step) { scroller.scrollBy({ top: step, behavior: 'instant' }); remainder -= step; }
  }, { passive: false });
  return adjust;
}

export function setupChapterMenu(button, nav, listen) {
  const rail = nav.closest('.chapter-rail');
  const root = document.documentElement;
  const open = () => button.getAttribute('aria-expanded') === 'true';
  function place() {
    if (!open()) return;
    const anchor = button.getBoundingClientRect();
    const width = rail.offsetWidth;
    const left = Math.max(12, Math.min(anchor.right - width, root.clientWidth - width - 12));
    const top = anchor.bottom + 8;
    rail.style.setProperty('--rail-left', `${left}px`);
    rail.style.setProperty('--rail-top', `${top}px`);
    rail.style.setProperty('--rail-height', `${Math.max(80, root.clientHeight - top - 12)}px`);
  }
  function close(restoreFocus = false) {
    if (!open()) return;
    button.setAttribute('aria-expanded', 'false');
    delete root.dataset.menu;
    if (restoreFocus) button.focus({ preventScroll: true });
  }
  listen(button, 'click', () => {
    if (open()) { close(); return; }
    button.setAttribute('aria-expanded', 'true');
    root.dataset.menu = 'open';
    place();
    (nav.querySelector('[aria-current]') || nav.querySelector('a'))?.focus({ preventScroll: true });
  });
  listen(window, 'resize', place);
  listen(document, 'pointerdown', event => {
    if (!button.contains(event.target) && !rail.contains(event.target)) close();
  });
  listen(document, 'keydown', event => {
    if (event.key === 'Escape' && open()) { event.preventDefault(); close(true); }
  });
  listen(window, 'pagehide', () => close());
  return { close, place };
}
