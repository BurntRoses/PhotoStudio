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

export function setupMediaCredits(button, dialog) {
  button.addEventListener('click', () => dialog.showModal());
  dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener('close', () => button.focus({ preventScroll: true }));
}
