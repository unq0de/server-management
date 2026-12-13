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
    ...window.viewsMixin(),
    ...window.transfersMixin(),
    serverName: localStorage.getItem('serverName') || 'Server Management', _host: '',
    booting: true, user: null, view: 'overview', menu: false, theme: document.documentElement.dataset.theme,
    login: { username: '', password: '', error: '', busy: false },
    sess: { exp: 0, idle: 1800, warn: false, left: 0 }, lastAct: Date.now(), _syncAt: 0, _refreshing: false,
    s: null, live: false, es: null, hist: { cpu: [], ram: [], rx: [], tx: [] },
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
      this.$watch('view', v => this.onView(v));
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
      await this.loadMe(); this.booting = false;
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
    async loadMe() {
      const r = await fetch('/api/auth/me').catch(() => null);
      if (r && r.ok) { this.user = await r.json(); this.setServerName(this.user); this.sessSet(this.user); const old = this.view; this.route(); this.connect(); if (this.view === old) this.onView(this.view) }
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
        if (r.ok) { l.password = ''; await this.loadMe(); bc && bc.postMessage('login') }
        else l.error = (await r.json().catch(() => ({}))).detail || T('Anmeldung fehlgeschlagen');
      } catch { l.error = T('Server nicht erreichbar') }
      l.busy = false;
    },
    async logout() { await fetch('/api/auth/logout', { method: 'POST' }); bc && bc.postMessage('logout'); this.drop() },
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
      const s = this.sess, now = Date.now(), idleMs = s.idle * 1000, left = s.exp - now;
      const busy = now - this.lastAct < 15000 || this.txHasActive();
      if (busy && left < idleMs - Math.min(300000, idleMs / 6)) return this.sessionRefresh();
      if (!busy && left < Math.min(120000, idleMs / 4)) {
        if (now - this._syncAt > 5000) return this.sessionSync();
        if (left <= 0) return this.sessionExpired();
        s.warn = true; s.left = Math.max(0, Math.ceil(left / 1000));
      } else if (s.warn) s.warn = false;
    },
    drop() { this.sess.warn = false; this.closeTerm(); clearInterval(this._poll); clearInterval(this._hpoll); this.disconnect(); this.fReset(); this.user = null; this.s = null; location.hash = '' },
    toggleTheme() { this.theme = this.theme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = this.theme; localStorage.setItem('theme', this.theme); this.setTermTheme() },
    toast(msg, type = 'ok') {
      if (!window.sonner) return console.warn(msg);
      sonner.toast[type === 'err' ? 'error' : 'success'](msg, { id: msg, duration: type === 'err' ? 7000 : 4500 });
    },
    renderToaster() {
      if (!window.sonner) return;
      const up = this.user && this.tx.items.length > 0;
      sonner.render({ theme: this.theme, position: 'bottom-right', closeButton: true, gap: 8,
        offset: { bottom: up ? 90 : 16, right: 16 }, mobileOffset: { bottom: up ? 84 : 16, left: 16, right: 16 },
        containerAriaLabel: T('Benachrichtigungen'), toastOptions: { closeButtonAriaLabel: T('Schließen') } });
    },
    connect() {
      this.disconnect();
      const es = this.es = new EventSource('/api/system/stream');
      es.onopen = () => this.live = true;
      es.onmessage = e => this.push(JSON.parse(e.data));
      es.onerror = async () => {
        this.live = false;
        const r = await fetch('/api/auth/me').catch(() => null);
        if (r && r.status === 401) this.sessionExpired()
      };
    },
    disconnect() { this.es && this.es.close(); this.es = null; this.live = false; this.hist = { cpu: [], ram: [], rx: [], tx: [] } },
    push(d) {
      this.s = d; const h = this.hist;
      [['cpu', d.cpu.percent], ['ram', d.ram.percent], ['rx', d.net.rx_bps], ['tx', d.net.tx_bps]].forEach(([k, v]) => { h[k].push(v); if (h[k].length > N) h[k].shift() });
    },
    tone: p => p >= 90 ? 'err' : p >= 75 ? 'warn' : '',
    spark(a, max, area) {
      if (!a || a.length < 2) return '';
      const m = max || Math.max(...a, 1) * 1.2, w = 120, h = 40;
      const p = a.map((v, i) => (i * w / (a.length - 1)).toFixed(1) + ',' + (h - 2 - Math.min(v / m, 1) * (h - 4)).toFixed(1));
      return 'M' + p.join(' L') + (area ? ` L${w},${h} L0,${h} Z` : '');
    },
    bytes: B, rate: b => B(b) + '/s', date: ts => ts ? new Date(ts * 1000).toLocaleString(i18n.locale()) : '–',
    uptime(sec) { const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60); return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min` },
    get cards() {
      const s = this.s, h = this.hist; if (!s) return [];
      const d = s.disks.find(x => x.mount === '/') || s.disks[0];
      return [
        { key: 'cpu', label: 'CPU', val: s.cpu.percent.toFixed(0) + '%', sub: T('{n} Kerne · Load {l}', { n: s.cpu.cores, l: s.load.join(' · ') }), pct: s.cpu.percent, h: [h.cpu], smax: 100 },
        { key: 'ram', label: T('Arbeitsspeicher'), val: s.ram.percent.toFixed(0) + '%', sub: T('{a} von {b}', { a: B(s.ram.used), b: B(s.ram.total) }), pct: s.ram.percent, h: [h.ram], smax: 100 },
        { key: 'disk', label: T('Festplatte'), val: d ? d.percent.toFixed(0) + '%' : '–', sub: d ? T('{a} von {b} · {m}', { a: B(d.used), b: B(d.total), m: d.mount }) : T('kein Laufwerk'), pct: d ? d.percent : 0 },
        { key: 'net', label: T('Netzwerk'), val: '↓ ' + this.rate(s.net.rx_bps), sub: '↑ ' + this.rate(s.net.tx_bps), h: [h.rx, h.tx], smax: Math.max(...h.rx, ...h.tx, 1024) * 1.2 },
      ].filter(Boolean);
    },
  };
}));
