// Loading: placeholders with the size of the last visit, requests where the newest answer wins, scripts on demand.
window.loadMixin = () => {
  const seqs = {}, libs = {}, read = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) || d } catch { return d } };
  const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch { } };
  const width = () => innerWidth < 600 ? 's:' : innerWidth < 1100 ? 'm:' : 'l:';
  let seen = read('seen', {});
  return {
    errs: {}, net: 0, saving: false, re: {}, _ep: 0,
    // GET for a page: a newer request for the same thing makes the older answer worthless (err '' = say nothing)
    async get(path, key) {
      const n = seqs[key] = (seqs[key] || 0) + 1, r = await this.api(path, 'GET', undefined, true);
      if (n !== seqs[key]) return { ok: false, err: '', stale: true };
      if (r.ok) { if (this.errs[key]) this.errs = { ...this.errs, [key]: '' } } else if (r.err) this.errs = { ...this.errs, [key]: r.err };
      return r;
    },
    // Repeat, but never start a round while the last one is still waiting for its answer or nobody is looking
    every(fn, ms) { let run = false; return setInterval(async () => { if (run || document.hidden) return; run = true; try { await fn() } finally { run = false } }, ms) },
    async refresh(key, fn) {  // refresh button: turns long enough to be seen
      if (this.re[key]) return; this.re = { ...this.re, [key]: true };
      try { await Promise.all([fn(), new Promise(r => setTimeout(r, 400))]) } finally { this.re = { ...this.re, [key]: false } }
    },
    lib(...files) {
      return Promise.all(files.map(f => libs[f] ||= new Promise((ok, no) => {
        const s = document.createElement('script'); s.src = 'vendor/' + f; s.onload = ok; s.onerror = () => { delete libs[f]; s.remove(); no(new Error(f)) }; document.head.append(s);
      })));
    },
    fadeIn(el) { el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 160, easing: 'ease-out' }) },
    // Sizes from the last visit, so the content that arrives fits where the placeholder was
    seenN: (k, d = 0) => seen[k] ?? d,
    setN(k, v) { if (seen[k] !== v) { seen[k] = v; save('seen', seen) } },
    skH: (k, d) => seen[width() + k] ?? d,
    skN: h => Math.max(1, Math.ceil(h / 44)),
    skPage: (v, d) => seen[width() + 'page:' + v] ?? d,
    noteSizes() {
      if (!this.user || document.hidden || this.termFull || this.vmc.full) return;
      const shows = e => e.offsetHeight > 0, sec = [...document.querySelectorAll('.page>section')].find(shows); if (!sec) return;
      if ([...sec.querySelectorAll('.skels')].some(shows)) return;
      const w = width(), next = { ...seen }, max = innerHeight;
      let left = max;
      const cards = [...sec.querySelectorAll('.card,.tabs')].filter(e => shows(e) && !e.parentElement.closest('.card'));
      next[w + 'page:' + this.view] = cards.map(e => Math.round(e.offsetHeight)).filter(h => { const ok = left > 0; left -= h + 16; return ok });
      const head = document.querySelector('.app .page-head'); if (head && !this.subWait()) next[w + 'head:' + this.view] = head.offsetHeight;
      sec.querySelectorAll('[data-sk]').forEach(e => { if (shows(e)) next[w + e.dataset.sk] = Math.min(Math.round(e.offsetHeight), max) });
      if (JSON.stringify(next) !== JSON.stringify(seen)) save('seen', seen = next);
      const shell = { user: this.user.username, nav: this.navGroups.map(g => ({ t: g.title, i: g.items.map(n => [n.key, n.icon, n.label]) })) };
      if (JSON.stringify(shell) !== localStorage.getItem('shell')) save('shell', shell);
    },
    subWait() {  // the line under the page title is still on its way
      const s = this.s, v = this.view, e = this.errs;
      return v === 'overview' ? !s : v === 'power' ? !s || !this.power && !e.power : v === 'shares' ? !this.shr.status && !this.shr.err
        : v === 'firewall' ? !this.fw.st && !this.fw.err : v === 'vms' ? !this.vmHost && !e.vmhost : false;
    },
    headH() { return this.subWait() ? `min-height:${seen[width() + 'head:' + this.view] || 0}px` : '' },
    ovLate: false,
    ov() { return !!this.s && (!!this.svcs || !!this.errs.services || this.ovLate) },
  };
};
