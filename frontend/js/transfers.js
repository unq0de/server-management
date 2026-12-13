// Übertragungs-Manager: Uploads, Downloads und Kopier-Vorgänge laufen unabhängig von der Seite (unten rechts, wie bei Mega).
// - Uploads: mehrere Dateien gleichzeitig (MAX_UP); ein Ordner-Upload ist EINE Gruppe mit Gesamtfortschritt
// - Downloads: Streaming direkt in eine Datei (Chrome/Edge); in anderen Browsern übernimmt der Browser den Download
// - Kopieren/Verschieben: laufen auf dem Server, die Oberfläche zeigt den Fortschritt
window.transfersMixin = () => {
  const MAX_UP = 4;
  const files = new Map();   // Gruppe -> { jobs, q, doneBytes, running:Set, last, cancelled }: bewusst NICHT im reaktiven State (File-Objekte dürfen nicht geproxyt werden)
  const dls = new Map();
  let seq = 0, timer = null, poll = null, lastTick = 0, lastRefresh = 0, resumed = false;

  return {
    tx: { open: false, tab: 'all', items: [] },

    txGrp(id) { return this.tx.items.find(x => x.id === id) },
    txActive(g) { return g.state === 'wait' || g.state === 'run' },
    txActiveCount() { return this.tx.items.filter(g => this.txActive(g)).length },
    txRunning() { let n = 0; for (const r of files.values()) n += r.running.size; return n },
    txHasActive() { return this.txActiveCount() > 0 },
    txShown() { const t = this.tx.tab; return this.tx.items.filter(g => t === 'all' || (t === 'up' ? g.type === 'up' : t === 'down' ? g.type === 'down' : false)) },
    txPct(g) {
      if (g.state === 'done') return 100;
      if (g.size > 0) return Math.min(100, Math.round(g.loaded / g.size * 100));
      return g.type === 'up' && g.count ? Math.round((g.done + g.skipped) / g.count * 100) : 0;
    },
    txIndeterminate(g) { return g.type === 'down' && g.state === 'run' && !g.size },
    txOverall() {
      let l = 0, s = 0; for (const g of this.tx.items) if (this.txActive(g) && g.size > 0) { l += g.loaded; s += g.size }
      return s ? Math.min(100, Math.round(l / s * 100)) : 0;
    },
    txSpeed() { return this.tx.items.reduce((n, g) => n + (this.txActive(g) ? g.speed || 0 : 0), 0) },
    txSummary() {
      const n = this.txActiveCount(); if (!n) return T(this.tx.items.some(g => g.state === 'err' || g.state === 'attention') ? 'Fertig, einige brauchen Aufmerksamkeit' : 'Alle Übertragungen abgeschlossen');
      const sp = this.txSpeed(); return `${T('{n} aktiv', { n })}${this.txOverall() ? ' · ' + this.txOverall() + ' %' : ''}${sp > 1024 ? ' · ' + this.rate(sp) : ''}`;
    },
    txIcon(g) { return g.type === 'down' ? 'download' : g.type === 'copy' ? (['zip', 'extract'].includes(g.op) ? 'package' : 'copy') : g.isDir ? 'folder' : 'upload' },
    txSub(g) {
      const B = this.bytes, rate = g.speed > 1024 ? ' · ' + this.rate(g.speed) : '';
      if (g.type === 'up') {
        const fl = g.count > 1 ? T('{a} von {b} Dateien · ', { a: g.done + g.skipped, b: g.count }) : '';
        return { wait: T('wartet …'), run: `${fl}${T('{a} von {b}', { a: B(g.loaded), b: B(g.size) })}${rate}`,
          done: `${g.count > 1 ? T('{n} Dateien · ', { n: g.count }) : ''}${T('{s} hochgeladen', { s: B(g.size) })}${g.skipped ? T(', {n} übersprungen', { n: g.skipped }) : ''}`,
          attention: T(g.exists === 1 ? '{n} Datei existiert bereits' : '{n} Dateien existieren bereits', { n: g.exists }), err: T('{f} fehlgeschlagen, {d} fertig', { f: g.failed, d: g.done }),
          cancel: T('abgebrochen, {d} von {c} fertig', { d: g.done, c: g.count }) }[g.state];
      }
      if (g.type === 'down') {
        return { run: g.size ? `${T('{a} von {b}', { a: B(g.loaded), b: B(g.size) })}${rate}` : `${B(g.loaded)}${rate}`, done: T('{s} gespeichert', { s: B(g.loaded) }), err: g.err || T('fehlgeschlagen'),
          cancel: T('abgebrochen'), native: T('An den Browser übergeben') }[g.state];
      }
      return { run: g.size ? `${T('{a} von {b}', { a: B(g.loaded), b: B(g.size) })} · ${T('{a} von {b} Dateien', { a: g.done, b: g.count })}` : T('zähle Dateien …'), done: T('{a} von {b} Dateien', { a: g.done, b: g.count }),
        err: (g.errors[0] && g.errors[0].err) || T('fehlgeschlagen'), cancel: T('abgebrochen') }[g.state];
    },

    txStartTimer() {
      if (timer) return; lastTick = performance.now();
      timer = setInterval(() => this.txTick(), 400);
    },
    txTick() {
      const now = performance.now(), dt = Math.max(0.05, (now - lastTick) / 1000); lastTick = now;
      let keep = false;
      for (const g of this.tx.items) {
        if (g.type === 'up') {
          const r = files.get(g.id);
          if (r && this.txActive(g)) {
            let l = r.doneBytes; for (const j of r.running) l += j.loaded;
            g.speed = Math.round(g.speed * 0.6 + Math.max(0, (l - r.last) / dt) * 0.4); r.last = l; g.loaded = l;
          }
        } else if (g.type === 'down') {
          const d = dls.get(g.id);
          if (d && g.state === 'run') { g.speed = Math.round(g.speed * 0.6 + Math.max(0, (d.loaded - (d.last || 0)) / dt) * 0.4); d.last = d.loaded; g.loaded = d.loaded }
        }
        if (this.txActive(g)) keep = true;
      }
      const t = Date.now();
      const rest = this.tx.items.filter(g => !((g.state === 'done' || g.state === 'native') && g.finished && t - g.finished > 12000));
      if (rest.length !== this.tx.items.length) { this.tx.items = rest; if (!rest.length) this.tx.open = false }
      if (this.view === 'files' && t - lastRefresh > 4000 && this.tx.items.some(g => g.type === 'up' && this.txActive(g) && g.dir === this.fs.path)) { lastRefresh = t; this.fLoad(this.fs.path, true) }
      window.onbeforeunload = keep ? e => { e.preventDefault(); e.returnValue = '' } : null;
      if (!keep && !this.tx.items.some(g => g.finished && (g.state === 'done' || g.state === 'native'))) { clearInterval(timer); timer = null }
    },
    txAdd(g) { this.tx.items.unshift(g); this.tx.open = true; this.txStartTimer(); return this.txGrp(g.id) },

    txAddUpload(list, dir) {
      if (!list.length) return;
      const id = ++seq, tops = new Set(list.map(x => x.rel ? x.rel.split('/')[0] : ''));
      const isDir = list.some(x => x.rel), one = tops.size === 1 ? [...tops][0] : '';
      const jobs = list.map(({ f, rel }) => ({ f, name: f.name, rel, size: f.size, mtime: Math.floor(f.lastModified / 1000), loaded: 0, state: 'wait', over: false, xhr: null }));
      files.set(id, { jobs, q: jobs.slice(), doneBytes: 0, running: new Set(), last: 0, cancelled: false });
      this.txAdd({ id, type: 'up', name: one || (list.length === 1 ? list[0].f.name : `${list.length} Dateien`), isDir, dir, count: list.length, done: 0, failed: 0, exists: 0, skipped: 0,
        size: jobs.reduce((n, j) => n + j.size, 0), loaded: 0, speed: 0, state: 'wait', errors: [], expanded: false, finished: 0 });
      this.txPump();
    },
    txPump() {
      let running = 0; for (const r of files.values()) running += r.running.size;
      for (const g of [...this.tx.items].reverse()) {
        if (g.type !== 'up' || !this.txActive(g)) continue;
        const r = files.get(g.id);
        while (running < MAX_UP && r.q.length) { this.txStart(g.id, r.q.shift()); running++ }
        if (running >= MAX_UP) break;
      }
    },
    txStart(gid, j) {
      const r = files.get(gid), g = this.txGrp(gid);
      if (!r || !g || j.state !== 'wait') return;
      j.state = 'run'; j.loaded = 0; r.running.add(j);
      if (g.state === 'wait') g.state = 'run';
      const x = j.xhr = new XMLHttpRequest();
      x.open('PUT', `/api/files/upload?path=${encodeURIComponent(g.dir)}&name=${encodeURIComponent(j.name)}&mtime=${j.mtime}${j.rel ? '&rel=' + encodeURIComponent(j.rel) : ''}${j.over ? '&overwrite=true' : ''}`);
      x.setRequestHeader('X-Lang', i18n.state.lang);
      x.upload.onprogress = e => { if (e.lengthComputable) j.loaded = e.loaded };
      const end = (state, err = '') => {
        if (j.state !== 'run') return;
        r.running.delete(j); j.xhr = null; j.state = state;
        const gg = this.txGrp(gid);
        if (gg) {
          if (state === 'done') { gg.done++; r.doneBytes += j.size; j.loaded = j.size; j.f = null }
          else if (state === 'exists') gg.exists++;
          else if (state === 'err') { gg.failed++; if (gg.errors.length < 50) gg.errors.push({ name: j.rel ? j.rel + '/' + j.name : j.name, err }) }
        }
        this.txSettle(gid); this.txPump();
      };
      x.onload = () => {
        if (x.status >= 200 && x.status < 300) return end('done');
        if (x.status === 401) { this.sessionExpired(); return end('err', T('Sitzung abgelaufen')) }
        let d = ''; try { d = JSON.parse(x.responseText).detail } catch { }
        end(x.status === 409 && !j.over && /existiert bereits|already exists/.test(d) ? 'exists' : 'err', d || T('Fehler {n}', { n: x.status }));
      };
      x.onerror = () => end('err', T('Verbindung unterbrochen'));
      x.onabort = () => end('cancel');
      x.send(j.f);
    },
    txSettle(gid) {
      const r = files.get(gid), g = this.txGrp(gid);
      if (!r || !g || r.running.size || r.q.length) return;
      g.loaded = r.doneBytes; g.speed = 0; g.finished = Date.now();
      g.state = r.cancelled ? 'cancel' : g.failed ? 'err' : g.exists ? 'attention' : 'done';
      if (g.state === 'done') files.delete(gid);
      else if (g.state === 'cancel') for (const j of r.jobs) j.f = null;
      if (this.user && this.view === 'files' && g.dir === this.fs.path) this.fLoad(this.fs.path, true);
    },
    txRequeue(g, from, patch) {
      const r = files.get(g.id); if (!r) return 0;
      let n = 0; for (const j of r.jobs) if (j.state === from) { patch(j); n++; if (j.state === 'wait') r.q.push(j) }
      return n;
    },
    txRetry(g) {
      const n = this.txRequeue(g, 'err', j => { j.state = 'wait'; j.loaded = 0 }); if (!n) return;
      g.failed = 0; g.errors = []; g.state = 'wait'; g.finished = 0; files.get(g.id).cancelled = false; this.txStartTimer(); this.txPump();
    },
    txOverwrite(g) {
      const n = this.txRequeue(g, 'exists', j => { j.state = 'wait'; j.over = true; j.loaded = 0 }); if (!n) return;
      g.exists = 0; g.state = 'wait'; g.finished = 0; this.txStartTimer(); this.txPump();
    },
    txSkip(g) {
      const n = this.txRequeue(g, 'exists', j => { j.state = 'skip'; j.f = null }); g.skipped += n; g.exists = 0; this.txSettle(g.id);
    },

    async txDownload(url, name, opts = {}) {
      if (!window.showSaveFilePicker) { // Firefox/Safari: der Browser verwaltet den Download selbst
        const a = document.createElement('a'); a.href = url; if (!opts.zip) a.download = name; document.body.appendChild(a); a.click(); a.remove();
        this.txAdd({ id: ++seq, type: 'down', name, state: 'native', size: 0, loaded: 0, speed: 0, finished: Date.now(), err: '', errors: [] }); return;
      }
      let handle; // muss direkt im Klick geöffnet werden (Benutzeraktion)
      try { handle = await window.showSaveFilePicker({ suggestedName: name }) } catch (e) { if (e && e.name === 'AbortError') return; return this.txDownloadNative(url, name, opts) }
      const id = ++seq, ac = new AbortController(), d = { loaded: 0, last: 0, ac }; dls.set(id, d);
      const g = this.txAdd({ id, type: 'down', name, state: 'run', size: 0, loaded: 0, speed: 0, finished: 0, err: '', errors: [], zip: !!opts.zip });
      let w;
      try {
        const res = await fetch(url, { signal: ac.signal, headers: { 'X-Lang': i18n.state.lang } });
        if (res.status === 401) { this.sessionExpired(); throw new Error(T('Sitzung abgelaufen')) }
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || T('Fehler {n}', { n: res.status }));
        g.size = +res.headers.get('content-length') || 0;
        w = await handle.createWritable();
        const rd = res.body.getReader();
        for (;;) { const { done, value } = await rd.read(); if (done) break; await w.write(value); d.loaded += value.length }
        await w.close(); w = null;
        g.loaded = d.loaded; g.speed = 0; g.state = 'done'; g.finished = Date.now();
      } catch (e) {
        try { w && await w.abort() } catch { }
        try { handle.remove && await handle.remove() } catch { }
        g.speed = 0; g.finished = Date.now();
        if (ac.signal.aborted) g.state = 'cancel'; else { g.state = 'err'; g.err = (e && e.message) || T('fehlgeschlagen') }
      }
      dls.delete(id);
    },
    txDownloadNative(url, name, opts) { const a = document.createElement('a'); a.href = url; if (!opts.zip) a.download = name; document.body.appendChild(a); a.click(); a.remove() },

    txAddCopy(job) {
      if (this.tx.items.some(x => x.type === 'copy' && x.jobId === job.id)) return;
      this.txAdd({ id: ++seq, type: 'copy', jobId: job.id, name: '', op: job.op, state: 'run', size: 0, loaded: 0, count: 0, done: 0, skipped: 0, speed: 0, errors: [], finished: 0, dir: job.dest });
      this.txApplyJob(this.tx.items.find(x => x.jobId === job.id), job); this.txStartPoll();
    },
    txApplyJob(g, j) {
      const w = T({ move: 'Verschieben', zip: 'Komprimieren', extract: 'Entpacken' }[j.op] || 'Kopieren|Vorgang');
      g.name = `${w}: ${j.total_items > 1 && j.op !== 'zip' ? T('{n} Einträge', { n: j.total_items }) : (j.name || '…')}`;
      g.size = j.total_bytes; g.loaded = j.done_bytes; g.count = j.total_files; g.done = j.done_files; g.errors = (j.errors || []).map(e => ({ name: e.name, err: e.error }));
      const prev = g.state;
      g.state = { scan: 'run', running: 'run', done: g.errors.length ? 'err' : 'done', cancelled: 'cancel', error: 'err' }[j.state] || 'run';
      if (prev === 'run' && g.state !== 'run') {
        g.finished = Date.now(); g.speed = 0; this.txStartTimer();
        if (g.state === 'done') this.toast(j.op === 'zip' ? T('„{n}“ erstellt', { n: j.name }) : j.op === 'extract' ? T('Entpackt nach „{n}“', { n: j.name }) : T(j.op === 'move' ? '{n} verschoben' : '{n} kopiert', { n: j.done_items }));
        if (this.view === 'files') { this.fs.sel = {}; this.fLoad(this.fs.path, true) }
      }
    },
    txStartPoll() {
      if (poll) return;
      poll = setInterval(async () => {
        const run = this.tx.items.filter(g => g.type === 'copy' && g.state === 'run');
        if (!run.length) { clearInterval(poll); poll = null; return }
        for (const g of run) {
          const r = await this.api(`/api/files/jobs/${g.jobId}`, 'GET', undefined, true);
          if (r.ok) this.txApplyJob(g, r.data); else { g.state = 'err'; g.errors = [{ name: '', err: T('Vorgang nicht mehr vorhanden') }]; g.finished = Date.now() }
        }
      }, 1000);
    },
    async txJobsResume() {
      if (resumed) return; resumed = true;
      const r = await this.api('/api/files/jobs', 'GET', undefined, true);
      if (r.ok) r.data.filter(j => ['scan', 'running'].includes(j.state)).forEach(j => this.txAddCopy(j));
    },

    txCancel(g) {
      if (g.type === 'up') {
        const r = files.get(g.id); if (!r) return;
        r.cancelled = true; for (const j of r.q) { j.state = 'cancel'; j.f = null } r.q.length = 0;
        const run = [...r.running]; if (run.length) run.forEach(j => j.xhr && j.xhr.abort()); else this.txSettle(g.id);
      } else if (g.type === 'down') { const d = dls.get(g.id); d && d.ac.abort() }
      else if (g.type === 'copy') this.api(`/api/files/jobs/${g.jobId}/cancel`, 'POST', undefined, true);
    },
    txCancelAll() { this.tx.items.filter(g => this.txActive(g)).forEach(g => this.txCancel(g)) },
    txRemove(g) { files.delete(g.id); this.tx.items = this.tx.items.filter(x => x.id !== g.id); if (!this.tx.items.length) this.tx.open = false },
    txClearDone() { this.tx.items.filter(g => !this.txActive(g)).forEach(g => files.delete(g.id)); this.tx.items = this.tx.items.filter(g => this.txActive(g)); if (!this.tx.items.length) this.tx.open = false },
    txReset() {
      for (const r of files.values()) { r.cancelled = true; r.q.length = 0; for (const j of [...r.running]) { try { j.xhr && j.xhr.abort() } catch { } } }
      for (const d of dls.values()) { try { d.ac.abort() } catch { } }
      files.clear(); dls.clear(); this.tx = { open: false, tab: 'all', items: [] }; resumed = false;
      clearInterval(timer); timer = null; clearInterval(poll); poll = null; window.onbeforeunload = null;
    },
  };
};
