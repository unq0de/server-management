// Auswahllisten und Hinweise im Stil der übrigen Oberfläche. Die <select>-Elemente bleiben echte Formularfelder;
// nur die aufgeklappte Liste wird selbst gezeichnet. Auf Touch-Geräten bleibt die Liste des Systems.
(() => {
  const icon = n => `<svg class="i" aria-hidden="true"><use href="vendor/icons.svg#${n}"/></svg>`;
  const touch = () => matchMedia('(pointer:coarse)').matches;
  let sel, list, act = -1, typed = '', typedAt = 0;

  const items = () => [...list.children];
  const usable = i => i && i.getAttribute('aria-disabled') !== 'true';
  function mark(i, scroll = true) {
    const all = items(); if (!usable(all[i])) return;
    all[act]?.classList.remove('on'); act = i; all[i].classList.add('on'); list.setAttribute('aria-activedescendant', all[i].id);
    if (scroll) all[i].scrollIntoView({ block: 'nearest' });
  }
  function step(d) { const all = items(); for (let i = act + d; i >= 0 && i < all.length; i += d) if (usable(all[i])) return mark(i) }
  function close(focus = true) {
    if (!list) return;
    const s = sel; list.remove(); s.classList.remove('open'); list = sel = null; act = -1;
    if (focus && s.isConnected) s.focus({ preventScroll: true });
  }
  function pick(i) {
    const s = sel, o = s.options[i]; if (!o || o.disabled) return;
    const changed = s.selectedIndex !== i; close();
    if (!changed) return;
    s.selectedIndex = i;
    s.dispatchEvent(new Event('input', { bubbles: true })); s.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function open(s) {
    close(false); hideTip();
    sel = s; s.classList.add('open');
    list = document.createElement('div'); list.className = 'pop sel'; list.tabIndex = -1; list.setAttribute('role', 'listbox');
    list.setAttribute('aria-label', s.getAttribute('aria-label') || s.labels?.[0]?.textContent.trim() || '');
    [...s.options].forEach((o, i) => {
      const d = document.createElement('div'); d.className = 'opt-i'; d.id = 'sel-opt-' + i; d.setAttribute('role', 'option');
      d.setAttribute('aria-selected', i === s.selectedIndex); if (o.disabled) d.setAttribute('aria-disabled', 'true');
      d.innerHTML = '<span></span>' + icon('check'); d.firstChild.textContent = o.textContent; list.append(d);
      d.addEventListener('mousemove', () => mark(i, false)); d.addEventListener('click', () => pick(i));
    });
    document.body.append(list);
    const r = s.getBoundingClientRect(), gap = 4, edge = 8;
    list.style.minWidth = r.width + 'px'; list.style.maxWidth = `min(${Math.max(r.width, 420)}px, calc(100vw - ${2 * edge}px))`;
    const below = innerHeight - r.bottom - gap - edge, above = r.top - gap - edge, h = list.offsetHeight, up = h > below && above > below;
    if (h > (up ? above : below)) list.style.maxHeight = Math.max(80, up ? above : below) + 'px';
    list.style.left = Math.max(edge, Math.min(r.left, innerWidth - list.offsetWidth - edge)) + 'px';
    list.style.top = (up ? r.top - gap - list.offsetHeight : r.bottom + gap) + 'px';
    list.style.transformOrigin = up ? 'bottom' : 'top';
    list.addEventListener('keydown', key); list.focus({ preventScroll: true });
    mark(Math.max(0, s.selectedIndex));
  }
  function key(e) {
    e.stopPropagation();
    if (e.key === 'Tab') { close(); return }
    if (e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const n = items().length;
    if (e.key === 'Escape') close();
    else if (e.key === 'Enter' || e.key === ' ') pick(act);
    else if (e.key === 'ArrowDown') step(1);
    else if (e.key === 'ArrowUp') step(-1);
    else if (e.key === 'Home') { act = act < 0 ? 0 : act; mark(items().findIndex(usable)) }
    else if (e.key === 'End') { for (let i = n - 1; i >= 0; i--) if (usable(items()[i])) { mark(i); break } }
    else if (e.key.length === 1) {
      const now = Date.now(); typed = now - typedAt > 700 ? e.key : typed + e.key; typedAt = now;
      const i = items().findIndex(x => usable(x) && x.textContent.trim().toLowerCase().startsWith(typed.toLowerCase())); if (i >= 0) mark(i);
    }
  }
  const own = e => { const s = e.target.closest?.('select'); return s && !s.disabled && !s.multiple && !touch() ? s : null };
  addEventListener('mousedown', e => {
    const s = own(e);
    if (s && e.button === 0) { e.preventDefault(); sel === s ? close() : open(s); return }
    if (list && !list.contains(e.target)) close(false);
  }, true);
  addEventListener('keydown', e => { const s = own(e); if (s && !list && [' ', 'Enter', 'ArrowDown', 'ArrowUp'].includes(e.key)) { e.preventDefault(); open(s) } }, true);
  addEventListener('scroll', e => { if (list && e.target !== list) close(false); hideTip() }, true);
  addEventListener('resize', () => close(false));
  addEventListener('hashchange', () => { close(false); hideTip() });

  let tipEl, tipFor, tipTimer, tipLast = 0;
  const watch = new MutationObserver(() => { const v = tipFor?.getAttribute('title'); if (v) { tipFor.dataset.tip = v; tipFor.removeAttribute('title'); if (tipEl) tipEl.textContent = v } });
  function hideTip() {
    clearTimeout(tipTimer); watch.disconnect();
    if (tipEl) { tipEl.remove(); tipEl = null; tipLast = Date.now() }
    if (tipFor) { if (tipFor.dataset.tip && !tipFor.title) tipFor.title = tipFor.dataset.tip; delete tipFor.dataset.tip; tipFor = null }
  }
  function showTip() {
    if (!tipFor?.isConnected) return hideTip();
    tipEl = document.createElement('div'); tipEl.className = 'tip'; tipEl.setAttribute('role', 'tooltip'); tipEl.textContent = tipFor.dataset.tip;
    document.body.append(tipEl);
    const r = tipFor.getBoundingClientRect(), w = tipEl.offsetWidth, h = tipEl.offsetHeight;
    tipEl.style.left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 8)) + 'px';
    tipEl.style.top = (r.top - h - 6 < 8 ? r.bottom + 6 : r.top - h - 6) + 'px';
  }
  function aim(el) {
    hideTip(); if (!el) return;
    tipFor = el; el.dataset.tip = el.title; el.removeAttribute('title'); watch.observe(el, { attributeFilter: ['title'] });
    tipTimer = setTimeout(showTip, Date.now() - tipLast < 300 ? 0 : 500);
  }
  addEventListener('pointerover', e => { if (e.pointerType !== 'mouse' || tipFor?.contains(e.target)) return; aim(e.target.closest?.('[title]:not(input,select,iframe)')) });
  addEventListener('focusin', e => { if (e.target.matches?.('button[title]:focus-visible,a[title]:focus-visible')) aim(e.target) });
  addEventListener('focusout', hideTip);
  addEventListener('pointerdown', hideTip, true);
  addEventListener('keydown', e => e.key === 'Escape' && hideTip(), true);
})();
