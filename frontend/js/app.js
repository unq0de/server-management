document.documentElement.dataset.theme = localStorage.getItem('theme') || 'dark';
document.addEventListener('alpine:init', () => Alpine.data('app', () => {
  const bc = window.BroadcastChannel ? new BroadcastChannel('sm') : null;
  const N = 60, RANK = { viewer: 0, operator: 1, admin: 2 };
  const B = b => { if (b == null) return '–'; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (b >= 1024 && i < 4) { b /= 1024; i++ } return (i && b < 100 ? b.toFixed(1) : b.toFixed(0)) + ' ' + u[i] };
  const NAV = [
    { key: 'overview', label: 'Übersicht', icon: 'layout-dashboard', min: 'viewer', group: '' },
    { key: 'files', label: 'Dateien', icon: 'folder', min: 'operator', group: 'Speicher|Gruppe' },
    { key: 'shares', feat: 'shares', label: 'Freigaben', icon: 'share-2', min: 'admin', group: 'Speicher|Gruppe' },
    { key: 'services', label: 'Services', icon: 'server-cog', min: 'viewer', group: 'System' },
    { key: 'vms', feat: 'vms', label: 'VM-Steuerung', icon: 'monitor', min: 'admin', group: 'System' },
    { key: 'terminal', label: 'Terminal', icon: 'terminal', min: 'admin', group: 'System' },
    { key: 'maintenance', label: 'Systemwartung', icon: 'package', min: 'admin', group: 'System' },
    { key: 'power', label: 'Energie', icon: 'power', min: 'operator', group: 'System' },
    { key: 'firewall', feat: 'firewall', label: 'Firewall', icon: 'brick-wall', min: 'admin', group: 'Netzwerk' },
    { key: 'tunnel', feat: 'tunnel', label: 'VS Code Tunnel', icon: 'code-xml', min: 'admin', group: 'Netzwerk' },
    { key: 'users', label: 'Benutzer', icon: 'users', min: 'admin', group: 'Verwaltung' },
    { key: 'audit', label: 'Audit-Log', icon: 'scroll-text', min: 'admin', group: 'Verwaltung' }];
  return {
    ...window.loadMixin(),
    ...window.viewsMixin(),
    ...window.transfersMixin(),
    serverName: localStorage.getItem('serverName') || 'Server Management', _host: '',
    booting: true, bootErr: false, user: null, view: 'overview', menu: false, theme: document.documentElement.dataset.theme,
    login: { username: '', password: '', error: '', busy: false },
    sess: { exp: 0, idle: 1800, warn: false, left: 0 }, lastAct: Date.now(), _syncAt: 0, _refreshing: false, _histAt: 0, _lostT: 0, qrReady: false,
    s: null, lost: false, es: null, hist: { cpu: [], ram: [], rx: [], tx: [] },
    get lang() { return i18n.state.lang },
    t: (text, vars) => T(text, vars),
    setLang(l) { i18n.set(l) },
    get locale() { return i18n.locale() },
    get nav() { return NAV.filter(n => this.user && RANK[this.user.role] >= RANK[n.min] && (!n.feat || this.feat(n.feat))).map(n => ({ ...n, label: T(n.label), group: T(n.group) })) },
    get navGroups() {
      const out = []; for (const n of this.nav) { let g = out.find(x => x.title === n.group); if (!g) out.push(g = { title: n.group, items: [] }); g.items.push(n) } return out },
    feat(f) { return !this.user?.features || !!this.user.features[f] }, // ältere Backends ohne Liste: alles zeigen
    get cur() { return this.nav.find(n => n.key === this.view) },
    async init() {
      addEventListener('hashchange', () => this.route());
      this.$watch('view', v => { this.onView(v); scrollTo(0, 0) });
      const title = () => document.title = (this.cur ? this.cur.label + ' · ' : '') + this.serverName;
      this.$watch('cur', title); this.$watch('serverName', title); title();
      this.$watch('pop', (v, old) => { if (!v && old !== 'ctx') this.popReturn() ; if (this.sideMenu()) this.popShown(() => this.sidePlace()) });
      this.$watch('dlg.kind', (k, old) => this.dlgFocus(k, old));
      if (bc) bc.onmessage = e => {
        if (e.data?.serverName) this.setServerName(e.data.serverName);
        else if (e.data === 'logout' && this.user) { this.drop(); this.toast(T('In einem anderen Fenster abgemeldet')) }
        else if (e.data === 'login' && !this.user) this.loadMe();
      };
      addEventListener('storage', e => {
        if (e.key === 'theme' && e.newValue) { this.theme = e.newValue; document.documentElement.dataset.theme = e.newValue; this.setTermTheme() }
        if (e.key === 'lang' && e.newValue) i18n.set(e.newValue);
      });
      document.addEventListener('visibilitychange', () => {
        if (document.hidden || !this.user) return;
        this.onView(this.view); if (!this.es || this.es.readyState === 2) this.connect();
      });
      const act = () => { this.lastAct = Date.now(); if (this.user && this.sess.warn) this.sessionRefresh() };
      ['pointerdown', 'keydown', 'wheel', 'touchstart', 'scroll'].forEach(ev => addEventListener(ev, act, { passive: true, capture: true }));
      let mv = 0; addEventListener('mousemove', () => { const n = Date.now(); if (n - mv > 2000) { mv = n; act() } }, { passive: true });
      setInterval(() => this.sessionTick(), 1000);
      this.renderToaster();
      this.$watch('theme', () => this.renderToaster());
      this.$watch('lang', () => this.renderToaster());
      this.$watch('user && tx.items.length > 0', () => this.renderToaster());
      try { const h = JSON.parse(sessionStorage.getItem('hist')); if (h && Date.now() - h.at < 15000) { this.hist = h.hist; this._histAt = h.at } } catch { }
      addEventListener('pagehide', () => { try { this.user ? sessionStorage.setItem('hist', JSON.stringify({ at: this._histAt, hist: this.hist })) : sessionStorage.removeItem('hist') } catch { } });
      document.documentElement.classList.add('warm'); setTimeout(() => document.documentElement.classList.remove('warm'), 2500);
      while (!await this.loadMe()) { this.bootErr = true; await new Promise(r => setTimeout(r, 3000)) }
      this.bootErr = false; this.booting = false; document.querySelector('.boot')?.remove();
      setTimeout(() => { this.lib('qrcode.js').then(() => this.qrReady = true).catch(() => { }); if (this.user?.role === 'admin') this.lib('xterm.js', 'addon-fit.js').catch(() => { }) }, 2500);
    },
    route() {
      const m = location.hash.match(/^#\/(\w+)(?:\/(.*))?$/) || [], k = m[1] || 'overview';
      this.view = this.nav.some(n => n.key === k) ? k : 'overview';
      if (this.view === 'files') {
        let p = m[2] || ''; try { p = decodeURIComponent(p) } catch { p = '' }
        this.fLoad(p === '~' ? '' : p || this.fs.path);
        this.txJobsResume();
      }
    },
    async loadMe() {  // false: the server did not answer, so nobody knows yet whether you are signed in
      const r = await fetch('/api/auth/me', { signal: AbortSignal.timeout(10000) }).catch(() => null);
      if (!r || r.status >= 500) return false;
      if (!r.ok) localStorage.removeItem('shell');
      else { this.user = await r.json(); this.setServerName(this.user); this.sessSet(this.user); const old = this.view; this.route(); this.connect(); if (this.view === old) this.onView(this.view) }
      return true;
    },
    setServerName(d) {  // remembered per browser: the sign-in page shows it without the server telling strangers
      this.serverName = d.server_name || d.hostname || 'Server Management'; this._host = d.hostname;
      localStorage.setItem('serverName', this.serverName);
    },
    openServerName() { this.f = { name: this.serverName === this._host ? '' : this.serverName }; this.dlg = { kind: 'srvname' }; this.focusDlg() },
    async saveServerName() {
      const r = await this.api('/api/server-name', 'PUT', { name: this.f.name });
      if (!r.ok) { if (r.err) this.toast(r.err, 'err'); return }
      this.setServerName(r.data); bc && bc.postMessage({ serverName: r.data }); this.dlg = { kind: null }; this.toast(T('Servername geändert'));
    },
    async doLogin() {
      const l = this.login; l.busy = true; l.error = '';
      try {
        const r = await fetch('/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Lang': this.lang }, body: JSON.stringify({ username: l.username, password: l.password }) });
        if (r.ok) { if (await this.loadMe()) { l.password = ''; bc && bc.postMessage('login') } else l.error = T('Server nicht erreichbar') }
        else l.error = (await r.json().catch(() => ({}))).detail || T('Anmeldung fehlgeschlagen');
      } catch { l.error = T('Server nicht erreichbar') }
      l.busy = false;
    },
    async logout() { const r = await fetch('/api/auth/logout', { method: 'POST' }).catch(() => null); if (!r) return this.toast(T('Server nicht erreichbar'), 'err'); bc && bc.postMessage('logout'); this.drop() },
    sessSet(d) { if (d.expires_in == null) return; this.sess.exp = Date.now() + d.expires_in * 1000; this.sess.idle = d.idle_seconds || 1800; this.sess.warn = false; this._syncAt = Date.now() },
    sessionExpired(msg = T('Sitzung abgelaufen, bitte neu anmelden')) { if (!this.user) return; this.drop(); this.toast(msg, 'err') },
    async sessionRefresh() {
      if (this._refreshing || !this.user) return; this._refreshing = true;
      try { const r = await fetch('/api/auth/refresh', { method: 'POST' }); if (r.ok) this.sessSet(await r.json()); else if (r.status === 401) this.sessionExpired() } catch { } finally { this._refreshing = false }
    },
    async sessionSync() {
      this._syncAt = Date.now();
      try { const r = await fetch('/api/auth/me'); if (r.ok) this.sessSet(await r.json()); else if (r.status === 401) this.sessionExpired() } catch { }
    },
    async sessionTick() {
      if (!this.user) return;
      this.noteSizes();
      const s = this.sess, now = Date.now(), idleMs = s.idle * 1000, left = s.exp - now;
      const busy = now - this.lastAct < 15000 || this.txHasActive();
      if (busy && left < idleMs - Math.min(300000, idleMs / 6)) return this.sessionRefresh();
      if (!busy && left < Math.min(120000, idleMs / 4)) {
        if (now - this._syncAt > 5000) return this.sessionSync();
        if (left <= 0) return this.sessionExpired();
        s.warn = true; s.left = Math.max(0, Math.ceil(left / 1000));
      } else if (s.warn) s.warn = false;
    },
    drop() { this.sess.warn = false; this.closeTerm(); clearInterval(this._poll); clearInterval(this._hpoll); this.disconnect(); this.fReset(); this.user = null; this.s = null; location.hash = '';
      // nothing of this account stays behind for the next one, not even answers that are still on their way
      this._ep++; this.hist = { cpu: [], ram: [], rx: [], tx: [] }; this.errs = {}; this.ovLate = false; localStorage.removeItem('shell'); sessionStorage.removeItem('hist');
      Object.assign(this, { svcs: null, users: null, audit: null, power: null, vms: null, vmHost: null, vmIsos: null, vmErr: '', tunnel: null, tunnelErr: '', updates: null, updErr: '', job: null, jobKnown: false, termUsers: [], termUser: '', termErr: '', _vmInfo: {} });
      Object.assign(this.fw, { st: null, svcs: null, log: null, err: '', sel: null }); this.hx.data = null; this.vmd.name = null; this.drv.list = null; Object.assign(this.pk, { res: null, sel: '', info: null, err: '' });
    },
    toggleTheme() { this.theme = this.theme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = this.theme; localStorage.setItem('theme', this.theme); this.setTermTheme() },
    toast(msg, type = 'ok') {
      if (!window.sonner) return console.warn(msg);
      sonner.toast[type === 'err' ? 'error' : 'success'](msg, { id: msg, duration: type === 'err' ? 7000 : 4500 });
    },
    renderToaster() {
      if (!window.sonner) return;
      const up = this.user && this.tx.items.length > 0;
      sonner.render({ theme: this.theme, position: 'bottom-right', closeButton: true, gap: 8,
        offset: { bottom: up ? 68 : 16, right: 16 }, mobileOffset: { bottom: up ? 60 : 16, left: 16, right: 16 },
        containerAriaLabel: T('Benachrichtigungen'), toastOptions: { closeButtonAriaLabel: T('Schließen') } });
    },
    connect() {
      clearTimeout(this._esT); if (this.es) this.es.close();
      if (Date.now() - this._histAt > 15000) this.hist = { cpu: [], ram: [], rx: [], tx: [] }; // after a gap the line would lie
      const es = this.es = new EventSource('/api/system/stream');
      es.onopen = () => { clearTimeout(this._lostT); this._lostT = 0; this.lost = false };
      es.onmessage = e => this.push(JSON.parse(e.data));
      es.onerror = async () => {
        if (!this._lostT && !this.lost) this._lostT = setTimeout(() => { this._lostT = 0; this.lost = true }, 3000); // short hiccups stay silent
        if (es.readyState === 2) { clearTimeout(this._esT); this._esT = setTimeout(() => { if (this.user && this.es === es) this.connect() }, 3000) } // the browser gave up
        const r = await fetch('/api/auth/me').catch(() => null);
        if (r && r.status === 401) this.sessionExpired()
      };
    },
    disconnect() { this.es && this.es.close(); this.es = null; clearTimeout(this._esT); clearTimeout(this._lostT); this._lostT = 0; this.lost = false },
    push(d) {
      this.s = d; this._histAt = Date.now(); const h = this.hist;
      [['cpu', d.cpu.percent], ['ram', d.ram.percent], ['rx', d.net.rx_bps], ['tx', d.net.tx_bps]].forEach(([k, v]) => { h[k].push(v); if (h[k].length > N) h[k].shift() });
    },
    livePath(a, max) {  // newest value on the right; the line grows to the left until the window is full
      if (!a || a.length < 2) return '';
      return 'M' + a.map((v, i) => (600 - (a.length - 1 - i) * 600 / (N - 1)).toFixed(1) + ',' + (99 - Math.min(v / max, 1) * 98).toFixed(1)).join(' L');
    },
    graphs() {
      const s = this.s, h = this.hist, r = s.ram, list = a => a.filter(Boolean).join(', ');
      return [
        { key: 'cpu', label: 'CPU', pct: s.cpu.percent, vals: [s.cpu.percent.toFixed(0) + ' %'], data: [h.cpu], max: 100, cores: true, text: list([T('{n} Kerne', { n: s.cpu.cores }), T('Load {l}', { l: s.load.join(' / ') })]) },
        { key: 'ram', label: T('Arbeitsspeicher'), pct: r.percent, vals: [r.percent.toFixed(0) + ' %'], data: [h.ram], max: 100, text: list([T('{a} von {b}', { a: B(r.used), b: B(r.total) }), T('{a} im Cache', { a: B(r.cached) })]) },
        { key: 'net', label: T('Netzwerk'), vals: ['↓ ' + this.rate(s.net.rx_bps), '↑ ' + this.rate(s.net.tx_bps)], data: [h.rx, h.tx], max: Math.max(...h.rx, ...h.tx, 1024) * 1.1, text: T('Letzte 2 Minuten') },
      ];
    },
    tone: p => p >= 90 ? 'err' : p >= 75 ? 'warn' : '',
    bytes: B, rate: b => B(b) + '/s', date: ts => ts ? new Date(ts * 1000).toLocaleString(i18n.locale()) : '–',
    uptime(sec) { const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60); return d ? `${d} d` + (h ? ` ${h} h` : '') : h ? `${h} h ${m} min` : `${m} min` },
    problems() {
      const s = this.s; if (!s) return [];
      const failed = (this.svcs || []).filter(x => x.state === 'failed').map(x => ({ key: x.name, cls: 'err', text: T('{n} ist fehlgeschlagen', { n: this.short(x) }), href: '#/services', go: () => { this.sf.mode = 'failed'; this.sf.q = '' } }));
      const disks = s.disks.filter(d => this.tone(d.percent)).map(d => ({ key: 'disk' + d.mount, cls: this.tone(d.percent), text: T(d.percent >= 90 ? '{m} ist fast voll' : '{m} wird voll', { m: d.mount }) }));
      const reboot = s.power?.reboot_required ? [{ key: 'reboot', cls: 'warn', text: T('Neustart erforderlich'), href: this.canOp() ? '#/power' : '' }] : [];
      return [...failed, ...disks, ...reboot];
    },
    drives() {  // boot partitions are small and never change much: only shown when they fill up
      return this.s.disks.filter(d => !/^\/(boot|efi)(\/|$)/.test(d.mount) || this.tone(d.percent)).map(d => {
        // total - used includes blocks reserved for root; the percentage does not, so it gives the space that is really usable
        const rest = d.total - d.used, free = d.percent >= 5 ? Math.max(0, Math.min(rest, d.used * (100 / d.percent - 1))) : rest;
        return { mount: d.mount, name: d.mount === '/' ? 'System' : d.mount.split('/').pop(), pct: d.percent, free: T('{f} frei', { f: B(free) }), used: T('{a} von {b} belegt', { a: B(d.used), b: B(d.total) }) };
      });
    },
    temps() {  // one reading per device, the hottest sensor counts; labels are "<driver> <sensor>"
      const name = d => /^(coretemp|k10temp|zenpower|cpu_thermal)$/.test(d) ? 'CPU' : /^(nouveau|amdgpu|radeon)$/.test(d) ? T('Grafik')
        : d === 'nvme' ? 'NVMe' : d === 'drivetemp' ? T('Laufwerke') : d === 'acpitz' ? T('Mainboard') : /^iwlwifi/.test(d) ? T('WLAN') : d;
      const by = new Map();
      this.s.temps.forEach(x => { const n = name(x.label.split(' ')[0]); by.set(n, Math.max(by.get(n) ?? -Infinity, x.current)) });
      return [...by].map(([label, v]) => ({ label, val: v.toFixed(0) + ' °C' }));
    },
    vals() {
      const s = this.s, r = s.ram;
      return [
        r.swap_total && { key: 'swap', label: 'Swap', pct: r.swap_percent, text: T('{a} von {b}', { a: B(r.swap_used), b: B(r.swap_total) }) },
        { key: 'io', label: T('Datenträger'), text: T('{a} lesen, {b} schreiben', { a: this.rate(s.io.read_bps), b: this.rate(s.io.write_bps) }) },
        s.temps.length && { key: 'temp', label: T('Temperatur'), items: this.temps() },
      ].filter(Boolean);
    },
  };
}));
