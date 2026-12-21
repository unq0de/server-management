window.viewsMixin = () => {
  const once = fn => async function (...a) { if (this.saving) return; this.saving = true; try { return await fn.apply(this, a) } finally { this.saving = false } }; // a second click must not send twice
  let fSeq = 0, fSearchSeq = 0;
  const fScroll = new Map(); // folder -> scroll position, for the way back up
  let term, fit, ws; // bewusst ausserhalb des reaktiven State (xterm-Objekte nicht proxyen)
  let rfb; // noVNC-Verbindung der VM-Konsole (ebenfalls nicht reaktiv)
  const PAST = { start: '{n} gestartet', stop: '{n} gestoppt', restart: '{n} neu gestartet' };
  const STALE = () => T('Der Server läuft noch mit einer älteren Version dieser Funktion. Bitte im Projektordner „sudo ./install.sh“ ausführen (startet den Dienst neu).');
  const ACT = { login: 'Anmeldung', server_name: 'Servername geändert', shell: 'Web-Shell', service_start: 'Service starten', service_stop: 'Service stoppen', service_restart: 'Service neu starten', user_create: 'Benutzer angelegt', user_role: 'Rolle geändert', user_password: 'Passwort zurückgesetzt', user_delete: 'Benutzer gelöscht', service_enable: 'Autostart eingeschaltet', service_disable: 'Autostart ausgeschaltet', power_reboot: 'Neustart ausgelöst', power_poweroff: 'Herunterfahren ausgelöst', power_cancel: 'Geplante Aktion abgebrochen', vm_start: 'VM starten', vm_shutdown: 'VM herunterfahren', vm_reboot: 'VM neu starten', vm_destroy: 'VM hart ausschalten', 'vm_autostart-on': 'VM-Autostart einschalten', 'vm_autostart-off': 'VM-Autostart ausschalten', code_tunnel_start: 'Code-Tunnel starten', code_tunnel_stop: 'Code-Tunnel stoppen', code_tunnel_restart: 'Code-Tunnel neu starten', apt_update: 'APT-Paketlisten aktualisieren', apt_upgrade: 'Pakete aktualisieren', apt_install: 'Paket installieren', apt_remove: 'Paket entfernen', file_upload: 'Datei hochgeladen', file_download: 'Datei heruntergeladen', file_mkdir: 'Ordner angelegt', file_rename: 'Umbenannt', file_delete: 'Gelöscht', file_move: 'Verschoben', file_copy: 'Kopiert', share_set: 'Freigabe gespeichert', share_remove: 'Freigabe beendet', share_user_set: 'Freigabe-Passwort gesetzt', share_user_del: 'Freigabe-Benutzer entfernt', share_firewall: 'Firewall für Freigaben geöffnet', file_zip: 'ZIP heruntergeladen', link_create: 'Download-Link erstellt', link_delete: 'Download-Link gelöscht', link_download: 'Über Link heruntergeladen', drive_mount: 'Externes Laufwerk eingebunden', drive_eject: 'Externes Laufwerk ausgeworfen', file_create: 'Datei angelegt', file_edit: 'Datei bearbeitet', file_compress: 'Als ZIP komprimiert', file_extract: 'Archiv entpackt', fw_rule_add: 'Firewall-Regel angelegt', fw_rule_delete: 'Firewall-Regel gelöscht', fw_enable: 'Firewall eingeschaltet', fw_disable: 'Firewall ausgeschaltet', fw_default: 'Firewall-Standardregel geändert', fw_logging: 'Firewall-Protokollierung geändert', fw_access: 'Firewall: Zugriff geändert' };
  const mix = {
    svcs: null, busy: {}, users: null, audit: null, dlg: { kind: null }, f: {}, termState: 'idle', _poll: null,
    canOp() { return ['operator', 'admin'].includes(this.user?.role) },
    async api(path, method = 'GET', body, silent = false) {
      const headers = { 'X-Lang': i18n.state.lang }, ep = this._ep; if (body) headers['Content-Type'] = 'application/json';
      if (!silent) this.net++;
      const r = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined, signal: silent && method === 'GET' ? AbortSignal.timeout(60000) : undefined }).catch(() => null);
      if (!r) { if (!silent) { this.net--; this.toast(T('Server nicht erreichbar'), 'err') } return { ok: false, err: T('Server nicht erreichbar') } }
      const data = await r.json().catch(() => ({}));
      if (!silent) this.net--;
      if (ep !== this._ep) return { ok: false, err: '', stale: true };
      if (r.status === 401) { this.sessionExpired(); return { ok: false, err: '' } }
      if (r.status === 404 && path.startsWith('/api/')) return { ok: false, data, err: STALE() };
      const d = data.detail;
      return { ok: r.ok, status: r.status, data, err: Array.isArray(d) ? T('Ungültige Eingabe (Benutzername 3–32 Zeichen, Passwort mind. 10 Zeichen)') : d || T('Fehler') };
    },
    onView(v) {
      clearInterval(this._poll); clearInterval(this._hpoll);
      if (!this.user) return; // nach dem Abmelden (drop() setzt den Hash zurück): keine Daten laden, keine Timer starten
      if (v === 'overview') { this.loadHistory(); this._hpoll = this.every(() => this.loadHistory(), 60000); clearTimeout(this._ovT); this._ovT = setTimeout(() => this.ovLate = true, 2000) }
      if (v === 'services' || v === 'overview') { this.loadServices(); this._poll = this.every(() => this.loadServices(), v === 'services' ? 5000 : 15000) }
      if (v === 'power') { this.loadPower(); this._poll = this.every(() => this.loadPower(), 15000) }
      if (v === 'vms') { this.vmLoadAll(); this._poll = this.every(() => Promise.all([this.loadVms(), this.vmd.name && !this.vmd.busy && this.vmLoadInfo(true)]), 10000) } else if (this.vmc.name) this.closeConsole();
      if (v === 'tunnel') { this.loadTunnel(); this._poll = this.every(() => this.tunnelWait || this.loadTunnel(), 5000) }
      if (v === 'maintenance') { this.loadUpdates(); this.pollJob(); this._poll = this.every(() => this.pollJob(), 1500) }
      if (this.pop === 'ctx') this.pop = null;
      if (v === 'files') {
        this.loadDrives(); this._poll = this.every(() => this.loadDrives(), 5000);
        if (!this._ctxL) { this._ctxL = () => { if (this.pop === 'ctx' || this.sideMenu()) this.pop = null }; ['resize', 'blur'].forEach(n => addEventListener(n, this._ctxL)); addEventListener('scroll', this._ctxL, true) }
      }
      if (v === 'shares') this.loadShares();
      if (v === 'firewall') this.loadFw();
      if (v === 'users') this.loadUsers();
      if (v === 'audit') this.loadAudit();
      if (v === 'terminal') this.$nextTick(() => this.openTerm());
    },
    FW_PRESETS: [{ id: 'jellyfin', name: 'Jellyfin', ports: '8096', proto: 'tcp' }, { id: 'plex', name: 'Plex', ports: '32400', proto: 'tcp' },
      { id: 'minecraft', name: 'Minecraft', ports: '25565', proto: 'tcp' }, { id: 'ha', name: 'Home Assistant', ports: '8123', proto: 'tcp' },
      { id: 'wireguard', name: 'WireGuard', ports: '51820', proto: 'udp' }, { id: 'web', name: 'Web (HTTP/HTTPS)', ports: '80,443', proto: 'tcp' }],
    fw: { st: null, svcs: null, log: null, err: '', busy: '', sel: null, logAll: false, open: { preset: 'jellyfin', port: '', proto: 'tcp', name: '', level: 'lan' },
      form: { action: 'allow', port: '', proto: 'tcp', source: 'lan', ip: '', comment: '' } },
    async loadFw() {
      this.loadFwLog();
      const [a, b] = await Promise.all([this.get('/api/firewall/status', 'fw'), this.get('/api/firewall/services', 'fwsvc')]);
      if (a.stale || b.stale) return;
      if (a.ok) { this.fw.st = a.data; this.fw.err = '' } else this.fw.err = a.err || T('Fehler');
      if (b.ok) this.fw.svcs = b.data.services; else if (a.ok) this.fw.err = b.err || T('Fehler');
    },
    async loadFwLog() { const r = await this.get('/api/firewall/log?n=100', 'fwlog'); if (r.ok) this.fw.log = r.data; else if (r.err && this.fw.st) this.toast(r.err, 'err') },
    fwPorts(p) { const [a, b] = p.split('/'); return a.replace(/:/g, '–').replace(/,/g, ', ') + (b ? '/' + b.toUpperCase() : '') },
    fwSvcSub(sv) {
      const port = sv.name === 'Port ' + sv.ports ? (sv.proto === 'any' ? 'TCP + UDP' : sv.proto.toUpperCase()) : this.fwPorts(sv.ports + (sv.proto !== 'any' ? '/' + sv.proto : ''));
      const words = sv.name.toLowerCase().split(/[^a-z0-9]+/).filter(w => w.length > 2);
      const procs = sv.procs.filter(p => !words.some(w => p.toLowerCase().startsWith(w) || w.startsWith(p.toLowerCase())));
      return [port, procs.join(', '), sv.listening ? '' : T('läuft gerade nicht'), sv.editable && sv.level === 'custom' && this.fw.st?.active ? T('teilweise offen') : ''].filter(Boolean).join(' · ');
    },
    fwSel(sv) { if (this.fw.st?.active) this.fw.sel = this.fw.sel === sv.key ? null : sv.key },
    fwSet(sv, level) { if (sv.level !== level) this.fwRun('/api/firewall/access', { ports: sv.ports, proto: sv.proto, level, name: sv.name }, T('{n}: {l}', { n: T(sv.name), l: { blocked: T('Gesperrt'), lan: T('Nur Heimnetz'), any: T('Überall') }[level] })) },
    fwOpenDlg() { this.fw.open = { preset: 'jellyfin', port: '', proto: 'tcp', name: '', level: 'lan' }; this.dlg = { kind: 'fwopen' }; this.focusDlg() },
    async fwOpenSave() {
      const o = this.fw.open, p = this.FW_PRESETS.find(x => x.id === o.preset);
      const body = p ? { ports: p.ports, proto: p.proto, name: p.name, level: o.level } : { ports: o.port.replace(/\s/g, ''), proto: o.proto, name: o.name.trim() || T('Port {p}', { p: o.port.trim() }), level: o.level };
      if (!body.ports) return;
      this.dlg = { kind: null };
      await this.fwRun('/api/firewall/access', body, T('{n} freigegeben', { n: body.name }));
    },
    fwRules() { return (this.fw.st?.rules || []).filter(r => !r.twin_of) },
    fwSvcRules(sv) { return this.fwRules().filter(r => (sv.rules || []).includes(r.number)) },
    fwOtherRules() { const own = new Set((this.fw.svcs || []).flatMap(s => s.rules || [])); return this.fwRules().filter(r => !own.has(r.number)) },
    fwRuleText(r, sv) {
      const to = r.to.replace(' (v6)', ''), from = r.from.replace(' (v6)', '').replace(' (out)', '');
      const v = { p: to === 'Anywhere' ? T('Alle Ports|Satz') : /^[\d,:]+(\/\w+)?$/.test(to) ? this.fwPorts(to) : to, f: from === 'Anywhere' ? T('überall') : from };
      const own = sv && (to === sv.ports || to === sv.ports + '/' + sv.proto);
      let s;
      if (r.direction !== 'in') {
        if (from !== 'Anywhere') v.p = T('{p} von {f}', v);
        s = r.direction === 'out'
          ? { allow: T('Ausgehend erlauben: {p}', v), limit: T('Ausgehend begrenzt erlauben: {p}', v), deny: T('Ausgehend sperren: {p}', v), reject: T('Ausgehend ablehnen: {p}', v) }
          : { allow: T('Weiterleiten erlauben: {p}', v), limit: T('Weiterleiten begrenzt erlauben: {p}', v), deny: T('Weiterleiten sperren: {p}', v), reject: T('Weiterleiten ablehnen: {p}', v) };
      } else s = own
        ? { allow: T('Von {f} erlauben', v), limit: T('Von {f} begrenzt erlauben', v), deny: T('Von {f} sperren', v), reject: T('Von {f} ablehnen', v) }
        : { allow: T('{p} von {f} erlauben', v), limit: T('{p} von {f} begrenzt erlauben', v), deny: T('{p} von {f} sperren', v), reject: T('{p} von {f} ablehnen', v) };
      return s[r.action] + (r.v6 ? ' (IPv6)' : '');
    },
    fwRuleNote(r, sv) { return sv && [sv.name, T(sv.name)].includes(r.comment) ? '' : r.comment },
    fwLogRows() { const e = this.fw.log?.entries || []; return this.fw.logAll ? e : e.slice(0, 10) },
    fwRuleOpen(sv) {
      this.fw.form = { action: 'allow', port: sv ? sv.ports : '', proto: sv && !(sv.proto === 'any' && sv.ports.includes(',')) ? sv.proto : 'tcp', source: 'lan', ip: '', comment: '' };
      this.dlg = { kind: 'fwrule', title: sv ? T('Regel für {n}', { n: T(sv.name) }) : T('Eigene Regel') }; this.focusDlg();
    },
    async fwRun(url, body, okMsg, confirmed = false) {
      this.fw.busy = url;
      const r = await this.api(url, 'POST', confirmed ? { ...body, confirm: true } : body);
      this.fw.busy = '';
      if (r.status === 428) {
        this.fw.st = { ...this.fw.st }; this.fw.svcs = [...(this.fw.svcs || [])];
        this.ask(r.data.detail || T('Diese Änderung kann dich aussperren'), (r.data.risk || []).map(x => '• ' + x).join('\n') + '\n\n' + T('Nur fortfahren, wenn du weißt, wie du sonst wieder an den Server kommst (z. B. Bildschirm und Tastatur).'),
          T('Trotzdem ausführen'), () => this.fwRun(url, body, okMsg, true), T('JA'), true);
        return false;
      }
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); this.loadFw(); return false }
      this.toast(okMsg || r.data.message || T('Gespeichert')); await this.loadFw(); return true;
    },
    async fwAdd() {
      const f = this.fw.form, source = f.source === 'ip' ? f.ip.trim() : f.source;
      if (!f.port.trim() || !source) return;
      if (await this.fwRun('/api/firewall/rules', { action: f.action, port: f.port.trim(), proto: f.proto, source, comment: f.comment.trim() }, T('Regel angelegt'))) this.dlg = { kind: null };
    },
    fwDelete(r) {
      this.ask(T('Regel löschen?'), this.fwRuleText(r) + (r.comment ? ' · ' + r.comment : '') + (r.twin ? '\n' + T('Die zugehörige IPv6-Regel wird mit gelöscht.') : ''),
        T('Löschen'), () => this.fwRun('/api/firewall/rules/delete', { number: r.number, match: r.line }, T('Regel gelöscht')), '', true);
    },
    fwToggle() { const on = this.fw.st?.active; this.fwRun(on ? '/api/firewall/disable' : '/api/firewall/enable', {}, on ? T('Firewall ausgeschaltet') : T('Firewall eingeschaltet')) },
    fwDefault(direction, policy) { this.fwRun('/api/firewall/default', { direction, policy }, T('Standardregel gesetzt')) },
    fwLogging(level) { this.fwRun('/api/firewall/logging', { level }, T('Protokollierung geändert')) },
    ask(title, text, ok, fn, need = '', danger = false) { this.dlg = { kind: 'confirm', title, text, ok, fn, need, typed: '', danger }; this.focusDlg() },
    focusDlg() { // Fokus in den Dialog setzen; bei gefährlichen Aktionen auf "Abbrechen", damit ein versehentliches Enter nichts auslöst
      setTimeout(() => { // erst nach dem Einblenden (x-show/x-transition), sonst ist der Dialog noch nicht fokussierbar
        const els = [...document.querySelectorAll('.modal input, .modal select, .modal button:not(.modal-x)')].filter(e => e.offsetParent !== null);
        const pick = els.find(e => e.tagName === 'INPUT') || (this.dlg.danger ? els.find(e => 'cancel' in e.dataset) : els.find(e => e.classList.contains('primary')));
        (pick || els[0])?.focus();
      }, 40);
    },
    dlgFocus(kind, old) { // Fokus merken und nach dem Schließen zurückgeben; Titel als Name des Dialogs
      if (kind && !old) this._dlgBtn = document.activeElement;
      if (kind) return setTimeout(() => { const m = document.querySelector('.modal'), h = [...m.querySelectorAll('h2')].find(x => x.offsetParent); if (h) m.setAttribute('aria-label', h.textContent.trim()) }, 40);
      const b = this._dlgBtn; this._dlgBtn = null; if (b?.isConnected && b.offsetParent) b.focus({ preventScroll: true });
    },
    dlgTab(ev) {
      const m = ev.currentTarget, els = [...m.querySelectorAll('a[href], button, input, select, textarea, summary, video, audio')].filter(e => !e.disabled && e.offsetParent);
      const first = els[0], last = els[els.length - 1], a = document.activeElement;
      if (ev.shiftKey && a === first) { ev.preventDefault(); last.focus() } else if (!ev.shiftKey && a === last) { ev.preventDefault(); first.focus() }
    },
    confirmOk() { if (this.dlg.need && this.dlg.typed.trim().toLowerCase() !== this.dlg.need.toLowerCase()) return; const fn = this.dlg.fn; this.dlg = { kind: null }; fn() },
    sf: { q: '', mode: 'active' }, ON: ['active', 'activating', 'reloading'],
    async loadServices() { const r = await this.get('/api/services', 'services'); if (!r.ok) return; this.svcs = r.data; ['active', 'failed', 'fav', 'all'].forEach(m => this.setN('svc:' + m, this.count(m))) },
    match(s, m) { return m === 'all' || (m === 'fav' ? s.fav : m === 'failed' ? s.state === 'failed' : this.ON.includes(s.state)) },
    filtered() { const q = this.sf.q.trim().toLowerCase(); return (this.svcs || []).filter(s => this.match(s, this.sf.mode) && (!q || s.name.toLowerCase().includes(q) || (s.label || '').toLowerCase().includes(q))) },
    count(m) { return (this.svcs || []).filter(s => this.match(s, m)).length },
    acts(s) { if (s.protected) return []; return this.ON.includes(s.state) ? (s.can_stop ? ['restart', 'stop'] : ['restart']) : ['start'] },
    canBoot(s) { return !s.protected && ['enabled', 'disabled'].includes(s.boot) },
    bootLabel: b => ({ enabled: T('an'), disabled: T('aus') }[b] || '–'),
    toggleBoot(s) {
      const on = s.boot !== 'enabled', key = s.name + ':boot';
      const go = async () => {
        if (this.busy[key]) return;
        this.busy = { ...this.busy, [key]: 1 };
        const r = await this.api(`/api/services/${s.name}/${on ? 'enable' : 'disable'}`, 'POST');
        const { [key]: _, ...rest } = this.busy; this.busy = rest;
        if (r.ok && r.data.ok) { this.toast(T(on ? '{n}: Autostart eingeschaltet' : '{n}: Autostart ausgeschaltet', { n: this.short(s) })); this.svcs = this.svcs.map(x => x.name === s.name ? { ...x, boot: r.data.boot } : x) }
        else if (r.err !== '') this.toast(`${this.short(s)}: ${r.ok ? (r.data.message || T('Fehler')) : r.err}`, 'err');
        this.loadServices();
      };
      on ? go() : this.ask(T('Autostart für „{n}“ ausschalten?', { n: this.short(s) }), T('Der Dienst startet beim nächsten Neustart des Servers nicht mehr automatisch.'), T('Ausschalten'), go);
    },
    power: null, offline: null, pw: { reboot: { when: 'now', time: '' }, poweroff: { when: 'now', time: '' } },
    pwActs: () => [
      { k: 'reboot', title: T('Neustart'), icon: 'rotate-cw', btn: T('Neustarten'), plan: T('Neustart planen'), danger: false, text: T('Startet den Server neu. Alle Verbindungen brechen kurz ab, Dienste mit Autostart laufen danach von selbst wieder an.') },
      { k: 'poweroff', title: T('Herunterfahren'), icon: 'power', btn: T('Herunterfahren'), plan: T('Herunterfahren planen'), danger: true, text: T('Schaltet den Server komplett aus. Einschalten geht danach nur direkt am Gerät oder per Wake-on-LAN.') }],
    async loadPower() { const r = await this.get('/api/power', 'power'); if (r.ok) this.power = r.data },
    pwReboot() {
      if (!this.s?.power?.reboot_required) return T('Kein Neustart nötig.');
      const p = this.power?.reboot_pkgs || []; return p.length ? T('Neustart erforderlich wegen {l}.', { l: p.join(', ') }) : T('Neustart erforderlich.');
    },
    whenValue(k) { const p = this.pw[k]; return p.when === 'time' ? p.time : p.when },
    whenLabel(k) { const w = this.whenValue(k); return w === 'now' ? T('sofort') : w.startsWith('+') ? T('in {n} Min.', { n: w.slice(1) }) : T('um {t} Uhr', { t: w }) },
    powerAsk(a) {
      const w = this.whenValue(a.k);
      if (!w) return this.toast(T('Bitte eine Uhrzeit wählen'), 'err');
      this.ask(T('{a} {w}?', { a: a.title, w: this.whenLabel(a.k) }), a.text, a.btn, () => this.powerRun(a, w), '', true);
    },
    async powerRun(a, when) {
      const r = await this.api(`/api/power/${a.k}`, 'POST', { when });
      if (!r.ok) { if (r.err) this.toast(r.err, 'err'); return }
      if (!r.data.ok) return this.toast(r.data.message || T('Fehler'), 'err');
      if (when === 'now') return this.goOffline(a.k);
      this.toast(T('{a} geplant ({w})', { a: a.title, w: this.whenLabel(a.k) }));
    },
    async powerCancel() {
      const r = await this.api('/api/power/cancel', 'POST');
      if (r.ok && r.data.ok) this.toast(T('Geplante Aktion abgebrochen')); else if (r.err !== '') this.toast(r.ok ? (r.data.message || T('Fehler')) : r.err, 'err');
    },
    goOffline(mode) {
      this.offline = { mode }; this.disconnect(); clearInterval(this._poll);
      let failed = false;
      const t = setInterval(async () => {
        const r = await fetch('/api/auth/me', { cache: 'no-store' }).catch(() => null);
        if (!(r && (r.ok || r.status === 401))) failed = true; else if (failed) { clearInterval(t); location.reload() }
      }, 3000);
    },
    modeLabel: m => ({ reboot: T('Neustart'), poweroff: T('Herunterfahren'), halt: T('Anhalten') }[m] || m),
    schedText() {
      const p = this.s?.power?.scheduled; if (!p) return '';
      return T('{m} geplant für {t} Uhr (in {n} Min.)', { m: this.modeLabel(p.mode), t: new Date(p.at * 1000).toLocaleString(i18n.locale(), { weekday: 'short', hour: '2-digit', minute: '2-digit' }), n: Math.max(0, Math.round((p.at - this.s.ts) / 60)) });
    },
    vms: null, vmBusy: {}, vmErr: '',
    async loadVms() {
      const r = await this.get('/api/admin/vms', 'vms');
      if (r.ok && r.data.ok) {
        this.vms = r.data.domains; this.vmErr = ''; this._vmF = 0;
        const c = this.vmc.name && this.vms.find(d => d.name === this.vmc.name);
        if (c && c.state.toLowerCase() !== 'running' && rfb) { rfb.disconnect(); this.vmc.msg = T('Die VM läuft nicht mehr.') }
      }
      else if (r.err !== '' && (!this.vms || ++this._vmF > 1)) this.vmErr = r.ok ? (r.data.error || r.data.detail || T('VM-Liste konnte nicht geladen werden')) : r.err;
    },
    vmc: { name: null, state: '', msg: '', scale: true, full: false },
    async openConsole(vm) {
      if (rfb) { try { rfb.disconnect() } catch { } rfb = null }
      Object.assign(this.vmc, { name: vm.name, state: 'connecting', msg: '' });
      await this.$nextTick();
      this.$refs.vnc?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      let RFB;
      try { ({ default: RFB } = await import(new URL('vendor/novnc/core/rfb.js', document.baseURI).href)) }
      catch { Object.assign(this.vmc, { state: 'error', msg: T('noVNC konnte nicht geladen werden.') }); return }
      const el = this.$refs.vnc; el.replaceChildren();
      const url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/vm/' + encodeURIComponent(vm.name) + '/vnc';
      const c = rfb = new RFB(el, url, { wsProtocols: ['binary'] });
      c.scaleViewport = this.vmc.scale; c.focusOnClick = true; c.background = 'transparent';
      c.addEventListener('connect', () => { if (rfb !== c) return; this.vmc.state = 'connected'; this.vmc.msg = ''; c.focus() });
      c.addEventListener('disconnect', e => {
        if (rfb !== c) return; rfb = null;
        const wasUp = this.vmc.state === 'connected';
        this.vmc.state = 'closed';
        if (!this.vmc.msg) this.vmc.msg = e.detail.clean ? '' : wasUp ? T('Verbindung zur Konsole unterbrochen.') : T('Konsole nicht erreichbar. Läuft die VM?');
      });
      c.addEventListener('securityfailure', () => { if (rfb === c) this.vmc.msg = T('Die VNC-Konsole hat die Verbindung abgelehnt.') });
    },
    closeConsole() {
      const c = rfb; rfb = null;
      if (c) { try { c.disconnect() } catch { } }
      Object.assign(this.vmc, { name: null, state: '', msg: '', full: false });
    },
    consoleCAD() { if (rfb) { rfb.sendCtrlAltDel(); rfb.focus() } },
    consoleScale() { this.vmc.scale = !this.vmc.scale; if (rfb) rfb.scaleViewport = this.vmc.scale },
    vmStateLabel: st => ({ running: T('läuft'), 'shut off': T('ausgeschaltet'), paused: T('pausiert'), 'in shutdown': T('fährt herunter'), crashed: T('abgestürzt'), pmsuspended: 'Standby', idle: T('bereit') }[st.toLowerCase()] || st),
    vmIsRunning(vm) { return ['running', 'paused', 'in shutdown', 'pmsuspended'].includes(vm.state.toLowerCase()) },
    vmCores: n => n === 1 ? T('1 Kern') : T('{n} Kerne', { n }),
    vmStateCls(state) { const s = state.toLowerCase(); return s === 'running' || s === 'shut off' ? '' : s === 'crashed' ? 'errtxt' : 'warntxt' },
    vmWhen(created) {
      const d = new Date(String(created || '').replace(' ', 'T').replace(/ ([+-]\d\d)(\d\d)$/, '$1:$2'));
      return isNaN(d) ? (created || '') : d.toLocaleString(i18n.locale(), { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
    },
    askVm(vm, action) {
      const label = T({ shutdown: 'geordnet herunterfahren', reboot: 'neustarten', destroy: 'hart ausschalten' }[action]);
      const warning = T(action === 'destroy' ? 'Die VM wird sofort ausgeschaltet; nicht gespeicherte Daten können verloren gehen.' : 'Die Aktion wird an das Betriebssystem der VM gesendet.');
      this.ask(T('„{n}“ {a}?', { n: vm.name, a: label, A: label.charAt(0).toUpperCase() + label.slice(1) }), warning, label, () => this.runVm(vm, action), '', action === 'destroy');
    },
    async runVm(vm, action) {
      if (this.vmBusy[vm.name]) return;
      this.vmBusy = { ...this.vmBusy, [vm.name]: action };
      const r = await this.api(`/api/admin/vms/${encodeURIComponent(vm.name)}/${action}`, 'POST');
      const { [vm.name]: _, ...rest } = this.vmBusy; this.vmBusy = rest;
      if (r.ok && r.data.ok) this.toast(r.data.message || T('{n}: Aktion ausgeführt', { n: vm.name }));
      else if (r.err !== '') this.toast(r.ok ? (r.data.error || T('VM-Aktion fehlgeschlagen')) : r.err, 'err');
      this.loadVms();
    },
    _vmF: 0, _vmInfo: {}, vmHost: null, vmIsos: null, vmDl: [], vmUp: null,
    vmd: { name: null, info: null, busy: '', cpus: 1, memGb: 1, snap: '', media: {} },
    vmLoadAll() { this.loadVms(); this.vmLoadHost(); this.vmLoadIsos(); this.vmLoadDl() },
    async vmLoadHost() { const r = await this.get('/api/vm/host', 'vmhost'); if (r.ok && r.data.ok) this.vmHost = r.data; else if (r.ok) this.errs = { ...this.errs, vmhost: T('Fehler') } },
    async vmLoadIsos() { const r = await this.get('/api/vm/isos', 'isos'); if (r.ok && r.data.ok) this.vmIsos = r.data.isos; else if (r.ok) this.errs = { ...this.errs, isos: r.data.error || T('Fehler') } },
    async vmLoadDl() {
      const r = await this.get('/api/vm/isos/downloads', 'isodl'); if (!r.ok) return;
      const before = this.vmDl.filter(d => d.state === 'running').map(d => d.id);
      this.vmDl = r.data.downloads.sort((a, b) => b.started - a.started);
      for (const d of this.vmDl) if (before.includes(d.id) && d.state !== 'running') {
        const target = (this.vmHost?.iso_dir || '/var/lib/libvirt/iso') + '/' + d.name;
        if (d.state === 'done') { this.toast(T('„{n}“ heruntergeladen', { n: d.name })); this.vmLoadIsos().then(() => this.vmIsoReady(target)) }
        else { this.vmIsoWait(null); if (d.state === 'error') this.toast(T('Download von „{n}“ fehlgeschlagen: {e}', { n: d.name, e: d.error }), 'err') }
      }
      clearTimeout(this._dlt);
      if (this.view === 'vms' && this.vmDl.some(d => d.state === 'running')) this._dlt = setTimeout(() => this.vmLoadDl(), 1000);
    },
    vmGb: mb => Math.round(mb / 1024 * 10) / 10,
    vmNetLabel(n) {
      if (n.type === 'network') return n.source === 'default' ? T('NAT (über den Server)') : T('Netzwerk {n}', { n: n.source });
      if (n.type === 'direct') return T('Direkt im Heimnetz ({n})', { n: n.source });
      if (n.type === 'bridge') return T('Brücke {n}', { n: n.source });
      return n.type;
    },
    async vmOpen(vm) {
      if (this.vmd.name === vm.name) { this.vmd.name = null; return }
      const i = this._vmInfo[vm.name] || null; // known details at once, fresh ones as soon as they are here
      Object.assign(this.vmd, { name: vm.name, info: i?.state === vm.state ? i : null, busy: '', snap: '', media: {} });
      if (this.vmd.info) { this.vmd.cpus = i.cpus; this.vmd.memGb = this.vmGb(i.memory_mb); return this.vmLoadInfo(true) }
      await this.vmLoadInfo();
      this.$nextTick(() => document.querySelector('.item.open')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
    },
    async vmLoadInfo(keepForm = false) {
      const name = this.vmd.name; if (!name) return;
      const r = await this.api(`/api/vm/${encodeURIComponent(name)}/info`, 'GET', undefined, true);
      if (this.vmd.name !== name) return;
      if (r.ok && r.data.ok) {
        const i = this.vmd.info = this._vmInfo[name] = r.data;
        if (!keepForm) { this.vmd.cpus = i.cpus; this.vmd.memGb = this.vmGb(i.memory_mb) }
      } else if (r.err !== '' && !(keepForm && !r.status)) { this.toast(r.ok ? r.data.error : r.err, 'err'); this.vmd.name = null }
    },
    vmOff() { return this.vmd.info?.state === 'shut off' },
    async vmPost(path, body, busy, okMsg) {
      this.vmd.busy = busy;
      const r = await this.api(path, 'POST', body);
      this.vmd.busy = '';
      if (r.ok && r.data.ok) this.toast(okMsg || r.data.message || T('Gespeichert'));
      else if (r.err !== '') this.toast(r.ok ? (r.data.error || T('VM-Aktion fehlgeschlagen')) : r.err, 'err');
      this.loadVms(); this.vmLoadIsos(); if (this.vmd.name) this.vmLoadInfo();
      return r.ok && r.data.ok;
    },
    vmBase() { return '/api/vm/' + encodeURIComponent(this.vmd.name) },
    vmSaveHw() {
      const d = this.vmd;
      this.vmPost(this.vmBase() + '/settings', { cpus: +d.cpus, memory_mb: Math.round(+d.memGb * 1024) }, 'hw');
    },
    vmMedia(disk) {
      const iso = this.vmd.media[disk.target]; if (!iso) return;
      this.vmPost(this.vmBase() + '/media', { target: disk.target, iso }, 'media:' + disk.target);
    },
    vmEject(disk) { this.vmPost(this.vmBase() + '/media', { target: disk.target, iso: null }, 'media:' + disk.target) },
    vmAddCd() { const iso = this.vmd.media.new; if (iso) this.vmPost(this.vmBase() + '/media', { target: 'new', iso }, 'media:new') },
    vmSnap(action, name) {
      const go = () => this.vmPost(this.vmBase() + '/snapshot', { action, name }, 'snap').then(ok => { if (ok && action === 'create') this.vmd.snap = '' });
      if (action === 'create') return go();
      if (action === 'revert') return this.ask(T('Auf Snapshot „{n}“ zurücksetzen?', { n: name }), T('Der aktuelle Zustand der VM geht dabei verloren, wenn er nicht selbst als Snapshot gespeichert ist.'), T('Zurücksetzen'), go, '', true);
      this.ask(T('Snapshot „{n}“ löschen?', { n: name }), T('Der gespeicherte Zustand kann danach nicht mehr wiederhergestellt werden.'), T('Löschen'), go, '', true);
    },
    vmSnapName() { const d = new Date(), p = n => String(n).padStart(2, '0'); return `snap-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}` },
    vmResizeOpen(disk) { this.f = { target: disk.target, cur: Math.ceil(disk.size / 1073741824), gb: Math.ceil(disk.size / 1073741824) + 10, busy: false }; this.dlg = { kind: 'vmresize' }; this.focusDlg() },
    async vmResize() {
      const f = this.f; f.busy = true;
      if (await this.vmPost(this.vmBase() + '/resize', { target: f.target, size_gb: +f.gb }, 'disk')) this.dlg = { kind: null };
      f.busy = false;
    },
    vmCloneOpen(vm) { const src = vm?.name || this.vmd.name; this.f = { src, name: src + (i18n.state.lang === 'de' ? '-kopie' : '-copy'), busy: false }; this.dlg = { kind: 'vmclone' }; this.focusDlg() },
    async vmClone() {
      const f = this.f; f.busy = true;
      const ok = await this.vmPost('/api/vm/' + encodeURIComponent(f.src) + '/clone', { name: f.name.trim() }, 'clone');
      f.busy = false; if (ok) this.dlg = { kind: null };
    },
    vmDeleteOpen(vm) { this.f = { name: vm?.name || this.vmd.name, disks: true, typed: '', busy: false }; this.dlg = { kind: 'vmdelete' }; this.focusDlg() },
    async vmDelete() {
      const f = this.f; if (f.typed.trim() !== f.name) return; f.busy = true;
      const ok = await this.vmPost('/api/vm/' + encodeURIComponent(f.name) + '/delete', { disks: f.disks }, 'delete');
      f.busy = false; if (ok) { this.dlg = { kind: null }; if (this.vmd.name === f.name) this.vmd.name = null }
    },
    vmNewOpen() {
      const h = this.vmHost || { cpus: 2, memory_mb: 4096 };
      this.f = { name: '', os: 'linux', iso: (this.vmIsos || [])[0]?.path || '', isoWait: null, cpus: Math.min(2, h.cpus), memGb: Math.min(4, Math.max(1, Math.floor(h.memory_mb / 1024 / 2))),
        disk_gb: 32, network: 'nat', firmware: 'bios', autostart: false, busy: false };
      this._vmNewF = null;
      this.dlg = { kind: 'vmnew' }; this.focusDlg(); this.vmLoadHost(); this.vmLoadIsos();
    },
    vmNewClose() { this._vmNewF = null; this.dlg = { kind: null } },
    vmNewWait() {
      const w = this.f?.isoWait; if (!w) return '';
      const p = this.vmProgress().find(x => x.target === w && x.running);
      return p ? T('{n} wird bereitgestellt … {p}', { n: p.name, p: p.pct == null ? '' : p.pct + ' %' }) : '';
    },
    vmBack() {
      if (this._vmNewF) { this.f = this._vmNewF; this._vmNewF = null; this.dlg = { kind: 'vmnew' } } else this.dlg = { kind: null };
    },
    vmIsoReady(path) {
      const f = this.dlg.kind === 'vmnew' ? this.f : this._vmNewF;
      if (f && f.isoWait === path) { f.iso = path; f.isoWait = null }
    },
    vmIsoWait(path) { const f = this.dlg.kind === 'vmnew' ? this.f : this._vmNewF; if (f && 'isoWait' in f) f.isoWait = path },
    vmNewOs(os) {
      const f = this.f, h = this.vmHost || {}; f.os = os;
      if (os === 'windows') { f.firmware = h.tpm && h.uefi ? 'uefi-tpm' : h.uefi ? 'uefi' : 'bios'; f.disk_gb = Math.max(f.disk_gb, 64); f.memGb = Math.max(f.memGb, Math.min(4, Math.floor((h.memory_mb || 8192) / 1024 / 2))) }
      else f.firmware = 'bios';
    },
    async vmCreate() {
      const f = this.f; if (f.busy) return; f.busy = true;
      const body = { name: f.name.trim(), os: f.os, iso: f.iso, cpus: +f.cpus, memory_mb: Math.round(+f.memGb * 1024), disk_gb: +f.disk_gb, network: f.network, firmware: f.firmware, autostart: f.autostart };
      const r = await this.api('/api/vm/create', 'POST', body);
      f.busy = false;
      if (r.ok && r.data.ok) {
        this.dlg = { kind: null }; this._vmNewF = null; this.toast(r.data.message); await this.loadVms(); this.vmLoadIsos();
        this.openConsole({ name: body.name });
      } else if (r.err !== '') this.toast(r.ok ? (r.data.error || T('VM konnte nicht angelegt werden')) : r.err, 'err');
    },
    vmIsoPick(ev) {
      const file = ev.target.files?.[0]; ev.target.value = ''; if (!file) return;
      if (!/\.iso$/i.test(file.name)) { this.toast(T('Bitte eine .iso-Datei wählen'), 'err'); return }
      if (this.vmUp) { this.toast(T('Es läuft bereits ein Upload'), 'err'); return }
      const name = file.name.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^A-Za-z0-9._ +()-]/g, '-').replace(/^[^A-Za-z0-9]+/, '') || 'image.iso';
      const target = (this.vmHost?.iso_dir || '/var/lib/libvirt/iso') + '/' + name;
      const up = this.vmUp = { name, target, loaded: 0, total: file.size, xhr: new XMLHttpRequest() }, x = up.xhr;
      this.vmIsoWait(target);
      x.open('PUT', '/api/vm/isos/upload?name=' + encodeURIComponent(name)); x.setRequestHeader('X-Lang', i18n.state.lang);
      x.upload.onprogress = e => { if (e.lengthComputable && this.vmUp) this.vmUp.loaded = e.loaded };
      x.onload = () => {
        this.vmUp = null; let d = {}; try { d = JSON.parse(x.responseText) } catch { }
        if (x.status === 401) return this.sessionExpired();
        if (x.status >= 200 && x.status < 300) { this.toast(d.message || T('Hochgeladen')); this.vmLoadIsos().then(() => this.vmIsoReady(d.path || target)) }
        else { this.vmIsoWait(null); this.toast(d.detail || T('Upload fehlgeschlagen'), 'err') }
      };
      x.onerror = () => { this.vmUp = null; this.vmIsoWait(null); this.toast(T('Upload fehlgeschlagen'), 'err') };
      x.onabort = () => { this.vmUp = null; this.vmIsoWait(null); this.toast(T('Upload abgebrochen')) };
      x.send(file);
    },
    vmIsoCancel() { this.vmUp?.xhr.abort() },
    vmFind: { list: null, q: '', busy: false, truncated: false }, vmImp: [],
    async vmFindOpen() {
      if (this.dlg.kind === 'vmnew') this._vmNewF = this.f;
      this.vmFind = { list: null, q: '', busy: false, truncated: false };
      this.dlg = { kind: 'vmfind' };
      const r = await this.api('/api/vm/isos/find', 'GET');
      if (r.ok && r.data.ok) Object.assign(this.vmFind, { list: r.data.isos, truncated: r.data.truncated });
      else { this.vmFind.list = []; if (r.err !== '') this.toast(r.ok ? r.data.error : r.err, 'err') }
    },
    vmFindList() { const q = this.vmFind.q.trim().toLowerCase(); return (this.vmFind.list || []).filter(i => !q || i.path.toLowerCase().includes(q)) },
    async vmImport(iso) {
      this.vmFind.busy = true;
      const r = await this.api('/api/vm/isos/import', 'POST', { path: iso.path });
      this.vmFind.busy = false;
      if (!(r.ok && r.data.ok)) { if (r.err !== '') this.toast(r.ok ? r.data.error : r.err, 'err'); return }
      this.vmImp = [...this.vmImp.filter(x => x.state === 'run'), { id: r.data.job.id, name: r.data.name, target: r.data.path, state: 'run', pct: 0, error: '' }];
      this.vmBack(); this.vmIsoWait(r.data.path); this.vmImpPoll();
    },
    async vmImpPoll() {
      clearTimeout(this._impt);
      for (const m of this.vmImp.filter(x => x.state === 'run')) {
        const r = await this.api(`/api/files/jobs/${m.id}`, 'GET', undefined, true);
        if (!r.ok) { if (r.status === 410) m.state = 'error'; continue }
        const j = r.data; m.pct = j.total_bytes ? Math.min(100, Math.floor(j.done_bytes / j.total_bytes * 100)) : null;
        if (!j.finished) continue;
        m.error = (j.errors || []).map(e => e.error).join('; ');
        m.state = j.state === 'done' && !m.error ? 'done' : j.state === 'cancelled' ? 'cancelled' : 'error';
        if (m.state === 'done') { this.toast(T('„{n}“ ist bereit', { n: m.name })); setTimeout(() => this.vmLoadIsos().then(() => this.vmIsoReady(m.target)), 300) }
        else { this.vmIsoWait(null); if (m.state === 'error') this.toast(T('Kopieren von „{n}“ fehlgeschlagen: {e}', { n: m.name, e: m.error }), 'err') }
      }
      if (this.vmImp.some(x => x.state === 'run')) this._impt = setTimeout(() => this.vmImpPoll(), 1000);
    },
    vmProgress() {
      const out = [], recent = t => Date.now() / 1000 - (t || 0) < 600;
      const u = this.vmUp;
      if (u) out.push({ key: 'up', name: u.name, target: u.target, running: true, pct: u.total ? Math.floor(u.loaded / u.total * 100) : null, label: T('wird hochgeladen · {a} von {b}', { a: this.bytes(u.loaded), b: this.bytes(u.total) }), cancel: () => this.vmIsoCancel() });
      for (const m of this.vmImp) out.push({ key: 'imp' + m.id, name: m.name, target: m.target, running: m.state === 'run', pct: m.pct, error: m.error,
        label: m.state === 'run' ? T('wird vom Server kopiert') : '', badge: { done: T('fertig'), error: T('Fehler'), cancelled: T('abgebrochen') }[m.state], cls: { done: 'plain', error: 'err', cancelled: 'plain' }[m.state],
        cancel: () => this.api(`/api/files/jobs/${m.id}/cancel`, 'POST', undefined, true) });
      for (const d of this.vmDl) if (d.state === 'running' || recent(d.finished)) out.push({ key: 'dl' + d.id, name: d.name, target: (this.vmHost?.iso_dir || '/var/lib/libvirt/iso') + '/' + d.name,
        running: d.state === 'running', pct: d.total ? Math.floor(d.done / d.total * 100) : null, error: d.error && d.state !== 'cancelled' ? d.error : '',
        label: d.state === 'running' ? T('wird heruntergeladen · {a}', { a: this.bytes(d.done) + (d.total ? ' / ' + this.bytes(d.total) : '') }) : '',
        badge: { done: T('fertig'), error: T('Fehler'), cancelled: T('abgebrochen') }[d.state], cls: { done: 'plain', error: 'err', cancelled: 'plain' }[d.state], cancel: () => this.vmDlCancel(d) });
      return out;
    },
    vmDlOpen() {
      if (this.dlg.kind === 'vmnew') this._vmNewF = this.f;
      this.f = { url: '', name: '', busy: false }; this.dlg = { kind: 'vmdl' }; this.focusDlg();
    },
    vmDlName() { try { return decodeURIComponent(new URL(this.f.url).pathname.split('/').pop() || '') } catch { return '' } },
    async vmDlStart() {
      const f = this.f; f.busy = true;
      const r = await this.api('/api/vm/isos/download', 'POST', { url: f.url.trim(), name: f.name.trim() });
      f.busy = false;
      if (r.ok && r.data.ok) { this.toast(r.data.message); this.vmBack(); this.vmIsoWait(r.data.path); this.vmLoadDl() } else if (r.err !== '') this.toast(r.err, 'err');
    },
    async vmDlCancel(d) { await this.api(`/api/vm/isos/downloads/${d.id}/cancel`, 'POST'); this.vmLoadDl() },
    vmIsoDelete(iso) {
      this.ask(T('„{n}“ löschen?', { n: iso.name }), T('Die ISO-Datei wird vom Server gelöscht.'), T('Löschen'), async () => {
        const r = await this.api('/api/vm/iso-delete', 'POST', { path: iso.path });
        if (r.ok && r.data.ok) this.toast(r.data.message); else if (r.err !== '') this.toast(r.ok ? r.data.error : r.err, 'err');
        this.vmLoadIsos();
      }, '', true);
    },
    tunnel: null, tunnelBusy: false, tunnelErr: '', tunnelWait: '', _tw: 0, _twF: 0,
    async loadTunnel() {
      const r = await this.get('/api/admin/tunnel', 'tunnel');
      if (r.ok && r.data.ok) { this.tunnel = r.data; this.tunnelErr = ''; this._twF = 0 }
      else if (r.err !== '' && (!this.tunnel || ++this._twF > 1)) this.tunnelErr = r.ok ? (r.data.error || r.data.detail || T('VS Code Tunnel-Status konnte nicht geladen werden')) : r.err;
    },
    tunnelBadge() {
      return { connected: { cls: 'plain', text: T('Verbunden') }, connecting: { cls: 'warn', text: T('Verbinde …'), spin: true }, login: { cls: 'warn', text: T('Anmeldung nötig') },
        disconnected: { cls: 'err', text: T('Getrennt') }, stopped: { cls: 'plain', text: T('Gestoppt') } }[this.tunnel?.state] || { cls: '', text: '–' };
    },
    tunnelAge: s => s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${(s / 3600).toFixed(1)} h` : T('{n} Tagen', { n: Math.round(s / 86400) }),
    askTunnel(action) {
      const label = T(action === 'stop' ? 'stoppen' : 'neu starten');
      this.ask(T('VS Code Tunnel {a}?', { a: label, A: label.charAt(0).toUpperCase() + label.slice(1) }), T('Verbindungen über VS Code werden unterbrochen.'), label, () => this.runTunnel(action));
    },
    async runTunnel(action) {
      if (this.tunnelBusy) return;
      this.tunnelBusy = action;
      const r = await this.api(`/api/admin/tunnel/${action}`, 'POST');
      this.tunnelBusy = false;
      if (r.ok && r.data.ok) { this.toast(r.data.message || `VS Code Tunnel ${action}`); this.tunnel = r.data; this.watchTunnel(action) }
      else { if (r.err !== '') this.toast(r.ok ? (r.data.error || T('VS Code Tunnel-Aktion fehlgeschlagen')) : r.err, 'err'); this.loadTunnel() }
    },
    async watchTunnel(action) {
      const id = ++this._tw, goal = d => action === 'stop' ? d.state === 'stopped' : ['connected', 'login'].includes(d.state);
      if (goal(this.tunnel)) return;
      this.tunnelWait = action === 'stop' ? 'stop' : 'start';
      let reached = false;
      for (let i = 0; i < 40 && id === this._tw && this.view === 'tunnel'; i++) {
        await new Promise(res => setTimeout(res, 1500));
        const r = await this.api('/api/admin/tunnel', 'GET', undefined, true);
        if (id !== this._tw) return;
        if (r.ok && r.data.ok) { this.tunnel = r.data; this.tunnelErr = '' }
        if (goal(this.tunnel)) { reached = true; break }
      }
      if (id !== this._tw) return;
      this.tunnelWait = '';
      if (reached) { if (action !== 'stop') this.toast(T(this.tunnel.state === 'login' ? 'Der Tunnel wartet auf die Anmeldung' : 'VS Code Tunnel ist verbunden')) }
      else if (this.view === 'tunnel') this.toast(T(action === 'stop' ? 'Der Tunnel läuft noch' : 'Keine Verbindung zustande gekommen, Details unter „Letzte Meldungen“'), 'err');
    },
    maintTab: 'updates', updates: null, updErr: '', updMap: {}, upQ: '', upLimit: 20,
    job: null, jobKnown: false, jobLines: [], jobCursor: 0, jobLog: false, jobHidden: 0, _jobId: 0, _jobBusy: false,
    pk: { q: '', scope: 'all', names: false, limit: 20, sort: 'rel', res: null, total: 0, busy: false, err: '', sel: '', info: null, infoBusy: false, infoErr: '', prev: '' },
    ago(ts) {
      const d = Math.max(0, Date.now() / 1000 - ts);
      if (d < 90) return T('gerade eben');
      if (d < 3600) return T('vor {n} Min.', { n: Math.round(d / 60) });
      if (d < 86400) return T('vor {n} Std.', { n: Math.round(d / 3600) });
      const n = Math.round(d / 86400); return n === 1 ? T('vor 1 Tag') : T('vor {n} Tagen', { n });
    },
    fmtDur(sec) { if (sec == null) return ''; return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')} min` },
    async loadUpdates() {
      const r = await this.get('/api/admin/maintenance/updates', 'updates');
      if (r.ok && r.data.ok && !Array.isArray(r.data.items)) this.updErr = STALE();
      else if (r.ok && r.data.ok) { this.updates = r.data; this.setN('upd', r.data.count); this.updErr = ''; this.updMap = Object.fromEntries(r.data.items.map(i => [i.name, i])) }
      else if (r.err !== '') this.updErr = r.ok ? (r.data.error || r.data.detail || T('Updates konnten nicht gelesen werden')) : r.err;
    },
    upAll() { const q = this.upQ.trim().toLowerCase(); return (this.updates?.items || []).filter(u => !q || u.name.includes(q)) },
    upRows() { const a = this.upAll(); return this.upLimit ? a.slice(0, this.upLimit) : a },
    upStale() { const t = this.updates?.lists_updated; return !t || Date.now() / 1000 - t > 7 * 86400 },
    upSub() {
      const u = this.updates; if (!u) return '';
      const p = [];
      if (u.count && u.security) p.push(u.security === 1 ? T('1 Sicherheitsupdate') : T('{n} Sicherheitsupdates', { n: u.security }));
      p.push(u.lists_updated ? T('Paketliste zuletzt aktualisiert {t}', { t: this.ago(u.lists_updated) }) : T('Paketliste wurde noch nie aktualisiert'));
      return p.join(' · ') + (this.upStale() ? T(' · bitte zuerst die Paketliste aktualisieren') : '');
    },
    askUpgrade() {
      const u = this.updates; if (!u?.count) return;
      this.ask(T('{n} Updates installieren?', { n: u.count }),
        (u.security ? T('Alle aufgelisteten Pakete werden auf die neue Version gebracht ({n} davon Sicherheitsupdates).', { n: u.security }) : T('Alle aufgelisteten Pakete werden auf die neue Version gebracht.'))
          + '\n' + T('Neue Abhängigkeiten können dazukommen, bestehende Pakete werden nicht entfernt. Dienste können dabei kurz neu starten.'),
        T('Installieren'), () => this.startJob('upgrade'));
    },
    jobBusy() { return this.job?.status === 'running' },
    jobVisible() { const j = this.job; return !!j && this.jobHidden !== j.id && (j.status === 'running' || j.age < 3600) },
    async startJob(action, pkg) {
      const r = await this.api('/api/admin/maintenance/job', 'POST', pkg ? { action, package: pkg } : { action });
      if (r.ok && r.data.ok) { this.job = r.data.job; this._jobId = r.data.job.id; this.jobLines = []; this.jobCursor = r.data.job.next; this.jobLog = false; this.jobHidden = 0; this.pollJob() }
      else if (r.err !== '') this.toast(r.err, 'err');
    },
    async pollJob() {
      if (this._jobBusy) return;
      this._jobBusy = true;
      try {
        const r = await this.api(`/api/admin/maintenance/job?since=${this.jobCursor}`, 'GET', undefined, true);
        if (r.stale) return;
        this.jobKnown = true;
        if (!(r.ok && r.data.ok)) return;
        const j = r.data.job;
        if (!j) { this.job = null; return }
        if (j.id !== this._jobId) {
          this._jobId = j.id; this.jobLines = []; this.jobHidden = 0;
          if (this.jobCursor > 0) { this.jobCursor = 0; this.job = { ...j, lines: undefined }; return this.pollJob() }
        }
        const was = this.job?.status;
        this.jobLines.push(...j.lines); if (this.jobLines.length > 600) this.jobLines.splice(0, this.jobLines.length - 600);
        this.jobCursor = j.next;
        this.job = { ...j, lines: undefined };
        if (this.jobLog) this.$nextTick(() => { const e = this.$refs.joblog; if (e) e.scrollTop = e.scrollHeight });
        if (was === 'running' && j.status !== 'running') this.jobDone(j);
      } finally { this._jobBusy = false }
    },
    jobDone(j) {
      this.toast(j.summary || T(j.status === 'ok' ? 'Fertig' : 'Fehlgeschlagen'), j.status === 'ok' ? 'ok' : 'err');
      if (j.status === 'error') this.jobLog = true;
      this.loadUpdates();
      if (this.pk.res !== null) this.searchPackages(true);
      if (this.pk.sel) this.openPackage(this.pk.sel, true);
    },
    jobTitle(j) {
      if (!j) return '';
      const n = j.package ? (i18n.state.lang === 'en' ? `“${j.package}”` : `„${j.package}“`) : '';
      const t = { update: ['Paketlisten werden aktualisiert …', 'Paketlisten aktualisiert', 'Paketlisten konnten nicht aktualisiert werden'],
        upgrade: ['Updates werden installiert …', 'Updates installiert', 'Updates konnten nicht installiert werden'],
        install: ['{n} wird installiert …', '{n} installiert', '{n} konnte nicht installiert werden'],
        remove: ['{n} wird entfernt …', '{n} entfernt', '{n} konnte nicht entfernt werden'] }[j.action];
      return t ? T(t[{ running: 0, ok: 1, error: 2 }[j.status]], { n }) : '';
    },
    phaseLabel: p => { const l = { prepare: 'Vorbereitung', refresh: 'Paketquellen werden abgefragt', download: 'Pakete werden heruntergeladen', unpack: 'Pakete werden entpackt', setup: 'Pakete werden konfiguriert', remove: 'Pakete werden entfernt', finish: 'Abschlussarbeiten' }[p]; return l ? T(l) : p },
    jobSub(j) {
      if (!j) return '';
      if (j.status !== 'running') return j.summary;
      const p = [this.phaseLabel(j.phase)];
      if (j.action === 'update') { if (j.done) p.push(T('{n} Quellen geprüft', { n: j.done })) }
      else if (j.total && ['download', 'unpack', 'setup', 'remove'].includes(j.phase)) p.push(T('{a} von {b}', { a: j.done, b: j.total }));
      if (j.current) p.push(j.current);
      return p.join(' · ');
    },
    stepState(j, k) {
      if (!j) return '';
      const ord = ['prepare', 'download', 'unpack', 'setup', 'finish'], cur = ord.indexOf(j.phase), me = ord.indexOf(k);
      if (j.status === 'ok') return 'done';
      if (me < cur) return 'done';
      return me === cur ? (j.status === 'error' ? 'fail' : 'active') : 'todo';
    },
    setScope(s) { this._pkN = (this._pkN || 0) + 1; this.pk.busy = false; this.pk.scope = s; this.pk.res = null; this.pk.err = ''; if (s === 'installed' || this.pk.q.trim()) this.searchPackages() },
    async searchPackages(keep = false) {
      const p = this.pk, q = p.q.trim();
      if (!q && p.scope !== 'installed') { p.err = T('Bitte einen Suchbegriff eingeben.'); return }
      const n = this._pkN = (this._pkN || 0) + 1; p.busy = true; p.err = '';
      const r = await this.api('/api/admin/maintenance/find', 'POST', { mode: p.scope === 'installed' ? 'installed' : (p.names ? 'names' : 'all'), query: q });
      if (n !== this._pkN) return;
      p.busy = false;
      if (r.ok && r.data.ok) {
        p.res = r.data.results; p.total = r.data.total;
        const exact = p.res.find(x => x.name === q.toLowerCase());
        if (exact && !keep) this.openPackage(exact.name);
      } else { p.res = null; p.err = r.ok ? (r.data.error || r.data.detail || T('Suche fehlgeschlagen')) : r.err }
    },
    pkAll() { const r = this.pk.res || []; return this.pk.sort === 'name' ? [...r].sort((a, b) => a.name.localeCompare(b.name)) : r },
    pkRows() { const a = this.pkAll(); return this.pk.limit ? a.slice(0, this.pk.limit) : a },
    pkCount() {
      const p = this.pk; if (!p.res) return '';
      const shown = this.pkRows().length;
      return T('{a} von {b} Treffern', { a: shown, b: p.total }) + (p.total > (p.res?.length || 0) ? T(' (nur die {n} relevantesten geladen, bitte Suche eingrenzen)', { n: p.res.length }) : '');
    },
    pkBadge(r) { return this.updMap[r.name] ? { cls: 'warn', text: T('Update verfügbar') } : r.installed ? { cls: 'plain', text: T('Installiert') } : { cls: 'plain', text: T('Nicht installiert') } },
    pkState(i) { return !i ? 'none' : this.updMap[i.name] ? 'update' : i.installed_version ? 'installed' : 'none' },
    async openPackage(name, silent = false) {
      const p = this.pk; p.sel = name; this.maintTab = 'packages';
      if (!silent) { p.infoErr = ''; p.infoBusy = true }
      const r = await this.api('/api/admin/maintenance/package', 'POST', { package: name });
      if (p.sel !== name) return;
      p.infoBusy = false;
      if (r.ok && r.data.ok) { p.info = r.data; p.infoErr = '' } else if (r.err !== '') { p.info = null; p.infoErr = r.ok ? (r.data.error || r.data.detail || T('Details nicht verfügbar')) : r.err }
      if (!silent) this.$nextTick(() => document.getElementById('pk-detail')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
    },
    previewText(d, action) {
      const L = [], n = a => a.length;
      if (action === 'remove' && n(d.remove) > 1) L.push(T('Achtung: Es werden auch {n} abhängige Pakete entfernt.', { n: n(d.remove) - 1 }));
      if (n(d.install)) L.push(T('Neu installiert ({n}): {l}', { n: n(d.install), l: d.install.map(x => x.name).join(', ') }));
      if (n(d.upgrade)) L.push(T('Aktualisiert ({n}): {l}', { n: n(d.upgrade), l: d.upgrade.map(x => x.name).join(', ') }));
      if (n(d.remove)) L.push(T('Entfernt ({n}): {l}', { n: n(d.remove), l: d.remove.join(', ') }));
      const m = []; if (d.download) m.push('Download: ' + d.download); if (d.disk) m.push(T('Speicherplatz: ') + d.disk);
      if (m.length) L.push(m.join(' · '));
      return L.length ? L.join('\n') : T('Laut Vorschau ändert sich nichts.');
    },
    async previewPackage(action) {
      const name = this.pk.sel;
      if (!name || this.pk.prev || this.jobBusy()) return;
      this.pk.prev = action;
      const r = await this.api(`/api/admin/maintenance/preview/${action}`, 'POST', { package: name });
      this.pk.prev = '';
      if (!r.ok || !r.data.ok) { if (r.err !== '') this.toast(r.ok ? (r.data.error || r.data.detail || T('Vorschau fehlgeschlagen')) : r.err, 'err'); return }
      const upd = action === 'install' && this.pkState(this.pk.info) === 'update';
      const verb = action === 'remove' ? 'entfernen' : upd ? 'aktualisieren' : 'installieren';
      const btn = T(action === 'remove' ? 'Entfernen' : upd ? 'Aktualisieren|Paket' : 'Installieren');
      this.ask(T(`Paket „{n}“ ${verb}?`, { n: name }), this.previewText(r.data, action), btn, () => this.startJob(action, name), name, action === 'remove');
    },
    pf: { q: '', user: '', sort: 'cpu', dir: -1, n: 10 },
    procMinH() { return 40 + Math.min(this.pf.n, (this.s?.procs || []).length) * 40 },
    procUsers() { return [...new Set((this.s?.procs || []).map(p => p.user))].filter(Boolean).sort() },
    sortBy(k) { this.pf.dir = this.pf.sort === k ? -this.pf.dir : (k === 'name' || k === 'user' ? 1 : -1); this.pf.sort = k },
    procRows() {
      const { q, user, sort, dir, n } = this.pf, t = q.trim().toLowerCase();
      return (this.s?.procs || [])
        .filter(p => (!user || p.user === user) && (!t || p.name.toLowerCase().includes(t) || p.user.toLowerCase().includes(t) || String(p.pid) === t))
        .sort((a, b) => (typeof a[sort] === 'string' ? a[sort].localeCompare(b[sort]) : a[sort] - b[sort]) * dir)
        .slice(0, n);
    },
    favs() { return (this.svcs || []).filter(s => s.fav) },
    async toggleFav(s) {
      const on = !s.fav, set = v => this.svcs = this.svcs.map(x => x.name === s.name ? { ...x, fav: v } : x);
      set(on);
      const r = await this.api(`/api/services/favorites/${s.name}`, on ? 'PUT' : 'DELETE');
      if (!r.ok) { set(!on); if (r.err) this.toast(r.err, 'err') }
    },
    short: s => s.name.replace(/\.service$/, ''),
    stateLabel: s => { const l = { active: 'aktiv', failed: 'fehlgeschlagen', inactive: 'inaktiv', activating: 'startet …', deactivating: 'stoppt …', 'not-found': 'nicht gefunden' }[s]; return l ? T(l) : s },
    stateCls: s => ({ failed: 'err', activating: 'warn', deactivating: 'warn' }[s] || 'plain'),
    svcAction(s, a) {
      if (a === 'stop') return this.ask(T('„{n}“ stoppen?', { n: this.short(s) }), T('Der Dienst {n} wird beendet.', { n: s.name }), T('Stoppen'), () => this.runSvc(s, a), '', true);
      this.runSvc(s, a);
    },
    async runSvc(s, a) {
      if (this.busy[s.name]) return;
      this.busy = { ...this.busy, [s.name]: a };
      const r = await this.api(`/api/services/${s.name}/${a}`, 'POST');
      const { [s.name]: _, ...rest } = this.busy; this.busy = rest;
      if (r.ok && r.data.ok) this.toast(T(PAST[a], { n: this.short(s) }));
      else if (r.err !== '') this.toast(`${this.short(s)}: ${r.ok ? (r.data.message || T('Fehler')) : r.err}`, 'err');
      if (r.ok && r.data.state) this.svcs = this.svcs.map(x => x.name === s.name ? { ...x, state: r.data.state } : x);
      this.loadServices();
    },
    openMyPw() { this.f = { current_password: '', new_password: '' }; this.dlg = { kind: 'mypw' }; this.focusDlg() },
    async saveMyPw() {
      const r = await this.api('/api/auth/password', 'POST', this.f);
      if (r.ok) { this.dlg = { kind: null }; this.toast(T('Passwort geändert')) } else if (r.err) this.toast(r.err, 'err');
    },

    fsNew: () => ({ path: '', data: null, err: '', sel: {}, q: '', hidden: false, sort: 'name', dir: 1, clip: null, drag: false, sheet: false, editSide: false, scope: 'here', found: null }),
    fs: { path: '', data: null, err: '', sel: {}, q: '', hidden: false, sort: 'name', dir: 1, clip: null, up: [], drag: false, sheet: false, editSide: false, scope: 'here', found: null },
    fReset() { this.txReset(); this.fs = this.fsNew(); this.shr = this.shrNew() },
    async fLoad(path, silent = false) {
      if (!this.fs) this.fs = this.fsNew();
      const f = this.fs, seq = ++fSeq; f.want = path || ''; f.busy = !silent;
      const r = await this.api(`/api/files/list?path=${encodeURIComponent(path || '')}${f.hidden ? '&hidden=true' : ''}`, 'GET', undefined, true);
      if (seq !== fSeq || f !== this.fs) return;
      f.busy = false;
      if (r.ok) {
        const from = f.path; if (f.data && from !== r.data.path) fScroll.set(from, scrollY);
        const had = f.path !== r.data.path; f.data = r.data; f.path = r.data.path; f.err = '';
        if (had) { const y = from.startsWith(f.path === '/' ? '/' : f.path + '/') ? fScroll.get(f.path) || 0 : 0; this.$nextTick(() => scrollTo(0, y)); f.sel = {}; f.q = ''; f.found = null } else if (this.fDeep()) this.fSearch(); if (!had) { const have = new Set(r.data.entries.map(e => e.path)); f.sel = Object.fromEntries(Object.entries(f.sel).filter(([k]) => have.has(k))) }
      } else if (r.err !== '') { f.err = r.err; if (!silent && r.status) f.data = null } // no answer at all: keep showing the last folder
    },
    fGo(path) { const h = '#/files/' + encodeURIComponent(path === '' ? '~' : path); if (location.hash === h) this.fLoad(path === '~' ? '' : path); else location.hash = h },
    crumbs() {
      const d = this.fs.data, out = []; if (!d) return out;
      if (d.multi) out.push({ label: T('Speicherorte'), path: '~' });
      if (!d.root) return out;
      const st = (d.storage || []).find(x => x.path === d.root), mounted = (this.drv.list || []).filter(x => x.managed);
      out.push({ label: d.root === '/media/usb' ? T('Externe Laufwerke') : st ? st.name : d.root.split('/').filter(Boolean).pop() || '/', path: d.root });
      let acc = d.root === '/' ? '' : d.root; d.path.slice(acc.length).split('/').filter(Boolean).forEach(x => {
        acc += '/' + x; const dr = mounted.find(m => m.mountpoint === acc); out.push({ label: dr ? this.driveName(dr) : x, path: acc });
      });
      return out;
    },
    crumbsShort() {
      const c = this.crumbs(); if (c.length <= 3) return c;
      return [c[0], { label: '…', path: c[c.length - 2].path, title: c.slice(1, -1).map(x => x.label).join(' / ') }, c[c.length - 1]];
    },
    fIcon: e => ({ dir: 'folder', video: 'film', audio: 'music', image: 'image', text: 'file-text' }[e.kind] || 'file'),
    fDate: ts => new Date(ts * 1000).toLocaleString(i18n.locale(), { dateStyle: 'short', timeStyle: 'short' }),
    fRows() {
      const d = this.fs.data; if (!d) return [];
      const q = this.fs.q.trim().toLowerCase(), { sort, dir } = this.fs, nm = (a, b) => a.name.localeCompare(b.name, 'de', { numeric: true, sensitivity: 'base' });
      const src = this.fDeep() ? (this.fs.found?.entries || []) : d.entries.filter(e => !q || e.name.toLowerCase().includes(q));
      return src
        .sort((a, b) => (b.dir - a.dir) || (sort === 'name' ? nm(a, b) * dir : ((a[sort] ?? -1) - (b[sort] ?? -1)) * dir || nm(a, b)));
    },
    fSort(k) { const f = this.fs; f.dir = f.sort === k ? -f.dir : 1; f.sort = k },
    fSel() { return (this.fs.data?.root && !this.fDeep() ? this.fs.data.entries : []).filter(e => this.fs.sel[e.path]) },
    fDeep() { return this.fs.scope === 'deep' && !!this.fs.q.trim() },
    fSearchSoon() { clearTimeout(this._fsT); if (!this.fDeep()) { this.fs.found = null; return } this.fs.found = { ...(this.fs.found || {}), busy: true }; this._fsT = setTimeout(() => this.fSearch(), 300) },
    async fSearch() {
      const f = this.fs, q = f.q.trim(); if (!this.fDeep()) { f.found = null; return }
      const seq = ++fSearchSeq;
      const r = await this.api(`/api/files/search?path=${encodeURIComponent(f.path)}&q=${encodeURIComponent(q)}${f.hidden ? '&hidden=true' : ''}`, 'GET', undefined, true);
      if (seq !== fSearchSeq || !this.fDeep()) return;
      if (r.ok) f.found = { ...r.data, q, busy: false };
      else { f.found = { entries: [], busy: false, q }; if (r.err) this.toast(r.err, 'err') }
    },
    fScope(s) { this.fs.scope = s; this.fs.sel = {}; this.fSearchSoon() },
    fRel(e) { if (!e.dir_path) return ''; const base = this.fs.found?.path || ''; const r = e.dir_path === base ? '' : e.dir_path.slice(base.length + (base === '/' ? 0 : 1)); return r || '.' },
    fFoundLine() {
      const x = this.fs.found; if (!x || x.busy) return T('Suche …');
      const n = x.entries?.length || 0, base = T('{n} Treffer in {f}', { n, f: this.crumbs().slice(-1)[0]?.label || '' });
      if (!x.truncated) return base;
      return base + ' · ' + T({ max: 'Suche nach 500 Treffern beendet, bitte genauer suchen', time: 'Suche nach 4 Sekunden beendet, bitte genauer suchen', dirs: 'Suche nach 100.000 Ordnern beendet, bitte genauer suchen' }[x.reason] || 'Suche abgebrochen');
    },
    fAll() { const r = this.fRows(); return r.length > 0 && r.every(e => this.fs.sel[e.path]) },
    fToggle(e) { const s = { ...this.fs.sel }; s[e.path] ? delete s[e.path] : s[e.path] = true; this.fs.sel = s },
    fToggleAll(on) { this.fs.sel = on ? Object.fromEntries(this.fRows().map(e => [e.path, true])) : {} },
    fUrl: (e, inline) => `/api/files/download?path=${encodeURIComponent(e.path)}${inline ? '&inline=true' : ''}`,
    fDownload(e) { e.dir ? this.fZip([e]) : this.txDownload(this.fUrl(e), e.name) },
    fZip(list) {
      if (!list.length) return;
      const name = (list.length === 1 ? list[0].name : (this.fs.path.split('/').filter(Boolean).pop() || T('Auswahl'))) + '.zip';
      this.txDownload('/api/files/zip?' + list.map(e => 'path=' + encodeURIComponent(e.path)).join('&'), name, { zip: true });
    },
    fOpen(e) { if (e.dir) return this.fGo(e.path); if (['video', 'audio', 'image', 'text'].includes(e.kind)) return this.fPreview(e); this.fDownload(e) },
    async fPreview(e) {
      this.dlg = { kind: 'preview', name: e.name, size: e.size, pk: e.kind, url: this.fUrl(e, true), dl: this.fUrl(e), text: '' };
      const cur = this.dlg;
      if (e.kind === 'text') {
        const r = await fetch(cur.url, { headers: { Range: 'bytes=0-262143' } }).catch(() => null);
        if (this.dlg !== cur) return;
        this.dlg.text = (r && r.ok ? await r.text() : T('Vorschau nicht verfügbar.')) + (r && r.ok && e.size > 262144 ? T('\n\n… (nur die ersten 256 KB)') : '');
        this.dlg.loaded = true;
      }
    },
    fNewFolder() { this.f = { name: '' }; this.dlg = { kind: 'name', title: T('Neuer Ordner'), label: T('Name des Ordners'), ok: T('Anlegen'), run: 'mkdir' }; this.focusDlg() },
    fRename(e) { this.f = { name: e.name, path: e.path }; this.dlg = { kind: 'name', title: T('„{n}“ umbenennen', { n: e.name }), label: T('Neuer Name'), ok: T('Umbenennen'), run: 'rename' }; this.focusDlg(); setTimeout(() => document.querySelector('.modal input:not([type=checkbox])')?.select(), 80) },
    async fNameSave() {
      const run = this.dlg.run, name = (this.f.name || '').trim(); if (!name) return;
      if (run === 'newfile') return this.fNewFileSave(name);
      if (run === 'zip') return this.fCompressRun(this.f.list, name);
      const r = run === 'mkdir' ? await this.api('/api/files/mkdir', 'POST', { path: this.fs.path, name }) : await this.api('/api/files/rename', 'POST', { path: this.f.path, name });
      if (r.ok) { this.dlg = { kind: null }; this.toast(run === 'mkdir' ? T('Ordner „{n}“ angelegt', { n: name }) : T('Umbenannt')); this.fLoad(this.fs.path, true) } else if (r.err !== '') this.toast(r.err, 'err');
    },
    fDelete(list) {
      if (!list.length) return;
      const one = list.length === 1 ? list[0] : null;
      this.ask(one ? T('„{n}“ löschen?', { n: one.name }) : T('{n} Elemente löschen?', { n: list.length }),
        T(one ? (one.dir ? 'Der Ordner wird samt Inhalt gelöscht.' : 'Die Datei wird gelöscht.') : 'Alle ausgewählten Dateien und Ordner werden samt Inhalt gelöscht.') + T('\nDas kann nicht rückgängig gemacht werden.'),
        T('Löschen'), async () => {
          const r = await this.api('/api/files/delete', 'POST', { paths: list.map(e => e.path) });
          if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
          if (r.data.done) this.toast(T('{n} gelöscht', { n: r.data.done }));
          (r.data.errors || []).slice(0, 3).forEach(x => this.toast(`${x.name}: ${x.error}`, 'err'));
          this.fs.sel = {}; this.fLoad(this.fs.path, true);
        }, '', true);
    },
    fClip(op, list = this.fSel()) { const paths = list.map(e => e.path); this.fs.clip = { op, paths }; this.fs.sel = {}; this.toast(T(op === 'move' ? '{n} ausgeschnitten. Öffne den Zielordner und wähle „Hier einfügen“.' : '{n} kopiert. Öffne den Zielordner und wähle „Hier einfügen“.', { n: paths.length })) },
    async fPaste(dest = this.fs.path) {
      const c = this.fs.clip; if (!c) return;
      if (await this.fTransfer(c.op, c.paths, dest)) this.fs.clip = null;
    },
    async fTransfer(op, paths, dest) {
      const r = await this.api('/api/files/paste', 'POST', { op, paths, dest });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return false }
      return this.fJobResult(r.data, op);
    },
    fJobResult(d, op) {
      if (d.done) this.toast(T(op === 'move' ? '{n} verschoben' : '{n} kopiert', { n: d.done }));
      (d.errors || []).slice(0, 3).forEach(x => this.toast(`${x.name}: ${x.error}`, 'err'));
      if (d.job) this.txAddCopy(d.job);
      this.fLoad(this.fs.path, true);
      return !(d.errors || []).length;
    },
    fArchive: e => !e.dir && /\.(zip|tar|tar\.gz|tgz|tar\.bz2|tbz2?|tar\.xz|txz)$/i.test(e.name),
    fEditable(e) {
      if (e.dir || e.size > 2097152) return false; if (e.kind === 'text') return true; if (e.kind !== 'other') return false;
      const m = e.name.match(/\.([^.]+)$/); return !m || e.name.startsWith('.') && e.name.indexOf('.', 1) < 0 || /^(rc|properties|gitignore|dockerignore|editorconfig|list|local|lock|php|rb|go|rs|c|h|cc|cpp|hpp|java|kt|ts|tsx|jsx|vue|svelte|lua|pl|bat|cmd|ps1|tf|hcl|sample|cnf|desktop|rules|timer|socket|mount|target|network|netdev|tmpl|j2|properties|gradle|cmake|mk|patch|diff|bashrc|profile|zshrc|vimrc)$/i.test(m[1]);
    },
    fCanTab: e => e.dir || ['video', 'audio', 'image', 'text'].includes(e.kind),
    fNewTab(e) { window.open(e.dir ? location.pathname + '#/files/' + encodeURIComponent(e.path) : this.fUrl(e, true), '_blank', 'noopener') },
    async fDuplicate(list) {
      const r = await this.api('/api/files/duplicate', 'POST', { paths: list.map(e => e.path) });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.fJobResult(r.data, 'copy');
    },
    fCompress(list) {
      const base = list.length === 1 ? list[0].name.replace(/\.[^.]+$/, '') || list[0].name : (this.fs.path.split('/').filter(Boolean).pop() || T('Auswahl'));
      this.f = { name: base + '.zip', list };
      this.dlg = { kind: 'name', title: T('Als ZIP komprimieren'), label: T('Name der ZIP-Datei'), ok: T('Komprimieren'), run: 'zip' }; this.focusDlg();
      setTimeout(() => { const i = document.querySelector('.modal input:not([type=checkbox])'); i?.setSelectionRange(0, Math.max(0, i.value.length - 4)) }, 80);
    },
    async fCompressRun(list, name) {
      const r = await this.api('/api/files/compress', 'POST', { paths: list.map(e => e.path), name });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.dlg = { kind: null }; this.fs.sel = {}; this.fJobResult(r.data, 'zip');
    },
    async fExtract(e) {
      const r = await this.api('/api/files/extract', 'POST', { path: e.path });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.fJobResult(r.data, 'extract');
    },
    fNewFile() { this.f = { name: T('Neue Datei') + '.txt' }; this.dlg = { kind: 'name', title: T('Neue Textdatei'), label: T('Dateiname'), ok: T('Anlegen'), run: 'newfile' }; this.focusDlg(); setTimeout(() => { const i = document.querySelector('.modal input:not([type=checkbox])'); i?.setSelectionRange(0, Math.max(0, i.value.lastIndexOf('.'))) }, 80) },
    async fNewFileSave(name) {
      const r = await this.api('/api/files/newfile', 'POST', { path: this.fs.path, name });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.dlg = { kind: null }; this.fLoad(this.fs.path, true);
      this.fEdit({ path: r.data.path, name });
    },
    ed: { path: '', name: '', text: '', orig: '', mtime: null, busy: false, conflict: false, askClose: false, ro: false },
    async fEdit(e) {
      const t = setTimeout(() => this.fs.opening = e.path, 150), r = await this.api('/api/files/text?path=' + encodeURIComponent(e.path));
      clearTimeout(t); this.fs.opening = '';
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.ed = { path: e.path, name: e.name, text: r.data.text, orig: r.data.text, mtime: r.data.mtime_ns, busy: false, conflict: false, askClose: false, ro: !r.data.writable };
      this.dlg = { kind: 'edit' };
      setTimeout(() => { const t = document.querySelector('.modal textarea.ed'); if (t) { t.focus(); t.setSelectionRange(0, 0); t.scrollTop = 0 } }, 80);
    },
    edDirty() { return this.dlg.kind === 'edit' && this.ed.text !== this.ed.orig },
    async fEditSave(force = false) {
      const ed = this.ed; if (ed.busy || ed.ro) return; ed.busy = true;
      const r = await this.api('/api/files/text', 'POST', { path: ed.path, text: ed.text, mtime_ns: ed.mtime, force });
      ed.busy = false;
      if (r.ok) { ed.orig = ed.text; ed.mtime = r.data.mtime_ns; ed.conflict = false; this.toast(T('Gespeichert')); this.fLoad(this.fs.path, true); return }
      if (r.status === 409) { ed.conflict = true; return }
      if (r.err !== '') this.toast(r.err, 'err');
    },
    edKey(ev) {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 's') { ev.preventDefault(); this.fEditSave(); return }
      if (ev.key === 'Tab' && !ev.shiftKey && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
        ev.preventDefault(); const t = ev.target, a = t.selectionStart, b = t.selectionEnd;
        t.setRangeText('\t', a, b, 'end'); this.ed.text = t.value;
      }
    },
    dlgClose() {
      if (this.edDirty()) { this.ed.askClose = true; return }
      if (this._vmNewF && (this.dlg.kind === 'vmfind' || this.dlg.kind === 'vmdl')) return this.vmBack();
      if (this.dlg.kind === 'smbuser') return this.smbBack();
      this.dlg = { kind: null };
    },
    fpk: { op: 'copy', paths: [], src: '', path: '', dirs: [], busy: false, err: '' },
    pickOpen(op, list) {
      this.fpk = { op, paths: list.map(e => e.path), src: this.fs.path, path: '', dirs: [], busy: false, err: '' };
      this.dlg = { kind: 'pick' }; this.pickGo(this.fs.path);
    },
    async pickGo(path) {
      const p = this.fpk, n = p.n = (p.n || 0) + 1; p.busy = true; p.err = '';
      const r = await this.api('/api/files/list?path=' + encodeURIComponent(path), 'GET', undefined, true);
      if (this.fpk !== p || p.n !== n) return;
      p.busy = false;
      if (!r.ok) { this.fpk.err = r.err; return }
      this.fpk.path = r.data.path; this.fpk.root = r.data.root; this.fpk.writable = r.data.writable; this.fpk.multi = r.data.multi;
      this.fpk.dirs = (r.data.entries || []).filter(e => e.dir).sort((a, b) => a.name.localeCompare(b.name, 'de', { numeric: true, sensitivity: 'base' }));
    },
    pickCanUp() { const p = this.fpk; return !!p.path && (p.path !== p.root || !!p.multi) },
    pickUp() { const p = this.fpk; if (!this.pickCanUp()) return; this.pickGo(p.path === p.root ? '' : p.path.replace(/\/[^/]+\/?$/, '') || '/') },
    pickCrumbs() {
      const { path, root } = this.fpk; if (!path || !root) return [];
      const out = [{ label: root === '/' ? '/' : root.split('/').filter(Boolean).pop(), path: root }];
      let acc = root.replace(/\/$/, ''); path.slice(root.length).split('/').filter(Boolean).forEach(x => out.push({ label: x, path: acc += '/' + x }));
      return out;
    },
    pickBlocked() { return !this.fpk.path || this.fpk.busy || this.fpk.writable === false || this.fpk.path === this.fpk.src || this.fpk.paths.some(p => this.fpk.path === p || this.fpk.path.startsWith(p + '/')) },
    async pickNewFolder() {
      const name = prompt(T('Name des Ordners')); if (!name || !name.trim()) return;
      const r = await this.api('/api/files/mkdir', 'POST', { path: this.fpk.path, name: name.trim() });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.pickGo(this.fpk.path.replace(/\/$/, '') + '/' + name.trim());
    },
    async pickRun() {
      if (this.pickBlocked()) return;
      const { op, paths, path } = this.fpk; this.dlg = { kind: null }; this.fs.sel = {};
      await this.fTransfer(op, paths, path);
    },
    pins() { return this.fs.data?.pins || [] },
    stor() { return this.fs.data?.storage || [] },
    driveKey: d => d.uuid || '',
    driveName(d) { return (this.fs.data?.drive_names || {})[this.driveKey(d)] || d.label || d.model || d.name },
    activeLoc() {
      const p = this.fs.path; if (!p) return null;
      const all = [...this.pins(), ...this.stor()].map(x => x.path).concat((this.drv.list || []).filter(d => d.managed).map(d => d.mountpoint));
      return all.filter(x => p === x || p.startsWith(x === '/' ? '/' : x + '/')).sort((a, b) => b.length - a.length)[0] || null;
    },
    locGo(path) { this.fs.sheet = false; this.fGo(path) },
    canPin() { const d = this.fs.data; return !!d?.root && d.path !== '/media/usb' && !this.stor().some(x => x.path === d.path) },
    pinIndex() { return this.pins().findIndex(x => x.path === this.fs.path) },
    async sideSave(patch) {
      const r = await this.api('/api/files/places', 'PUT', patch);
      if (r.ok) { if (this.fs.data) Object.assign(this.fs.data, r.data); return true }
      if (r.err !== '') this.toast(r.err, 'err');
      const g = await this.api('/api/files/places', 'GET', undefined, true); if (g.ok && this.fs.data) Object.assign(this.fs.data, g.data);
      return false;
    },
    placesSave(list) { this.fs.data.pins = list; return this.sideSave({ places: list.map(p => ({ name: p.name, path: p.path })) }) },
    storSave(list) { this.fs.data.storage = list; return this.sideSave({ storage_order: list.map(x => x.path), storage_names: Object.fromEntries(list.filter(x => x.name !== x.orig).map(x => [x.path, x.name])) }) },
    async pinToggle() {
      const i = this.pinIndex(), l = this.pins().map(p => ({ ...p }));
      if (i >= 0) { const [x] = l.splice(i, 1); if (await this.placesSave(l)) this.toast(T('„{n}“ gelöst', { n: x.name })); return }
      const name = (this.fs.path.split('/').filter(Boolean).pop() || '/').slice(0, 40);
      l.push({ name, path: this.fs.path }); if (await this.placesSave(l)) this.toast(T('„{n}“ angeheftet', { n: name }));
    },
    sideRename(kind, i) {
      const it = kind === 'pin' ? this.pins()[i] : kind === 'stor' ? this.stor()[i] : this.drv.list[i];
      const name = kind === 'drive' ? this.driveName(it) : it.name, orig = kind === 'stor' ? it.orig : kind === 'drive' ? (it.label || it.model || it.name) : '';
      this.f = { kind, idx: i, name, path: it.path || '', orig, key: kind === 'drive' ? this.driveKey(it) : '', busy: false };
      this.dlg = { kind: 'place', title: T(kind === 'pin' ? 'Angehefteten Ordner bearbeiten' : kind === 'stor' ? 'Speicherort umbenennen' : 'Laufwerk umbenennen') }; this.focusDlg();
    },
    async placeSubmit() {
      const f = this.f, name = f.name.trim(); if (!name && f.kind === 'pin') return;
      f.busy = true; let ok;
      if (f.kind === 'pin') { const l = this.pins().map(p => ({ ...p })); l[f.idx] = { name, path: f.path.trim() }; ok = await this.placesSave(l) }
      else if (f.kind === 'stor') { const l = this.stor().map(x => ({ ...x })); l[f.idx].name = name || l[f.idx].orig; ok = await this.storSave(l) }
      else ok = await this.driveRename(f.key, name === f.orig ? '' : name);
      f.busy = false;
      if (ok) { this.dlg = { kind: null }; this.toast(T('Gespeichert')) }
    },
    driveRename(key, name) {
      const m = { ...(this.fs.data.drive_names || {}) }; if (name) m[key] = name; else delete m[key];
      this.fs.data.drive_names = m; return this.sideSave({ drive_names: m });
    },
    storResetName(i) { const l = this.stor().map(x => ({ ...x })); l[i].name = l[i].orig; return this.storSave(l) },
    pinRemove(i) { return this.placesSave(this.pins().filter((_, k) => k !== i)) },
    sideMove(kind, i, d) {
      const l = (kind === 'pin' ? this.pins() : this.stor()).map(p => ({ ...p })), j = i + d; if (j < 0 || j >= l.length) return;
      [l[i], l[j]] = [l[j], l[i]]; return kind === 'pin' ? this.placesSave(l) : this.storSave(l);
    },
    sDrag: null, sOver: null,
    sideDragStart(ev, kind, i) { this.pop = null; this.sDrag = { kind, i }; ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/x-sm-side', kind + ':' + i) },
    sideOver(kind, i) { if (this.sDrag?.kind === kind) this.sOver = { kind, i } },
    isOver(kind, i) { return this.sOver?.kind === kind && this.sOver.i === i && this.sDrag?.kind === kind && this.sDrag.i !== i },
    sideDrop(kind, i) {
      const g = this.sDrag; this.sDrag = this.sOver = null;
      if (!g || g.kind !== kind || g.i === i) return;
      const l = (kind === 'pin' ? this.pins() : this.stor()).map(p => ({ ...p })), [x] = l.splice(g.i, 1); l.splice(i, 0, x);
      return kind === 'pin' ? this.placesSave(l) : this.storSave(l);
    },
    sideClick(kind, i, path) { if (this.fs.editSide) this.sideRename(kind, i); else this.locGo(path) },
    fIsFiles: ev => [...(ev.dataTransfer?.types || [])].includes('Files'),
    pop: null,
    popReturn() { const b = this._popBtn, a = document.activeElement; this._popBtn = null; if (b?.isConnected && b.offsetParent && (!a || a === document.body || a.closest('.pop'))) b.focus({ preventScroll: true }) },
    popShown(fn) { this.$nextTick(() => setTimeout(fn)) },  // x-show reveals elements in a timeout of its own
    popToggle(id) {
      if (this.pop !== id) this._popBtn = document.activeElement?.closest('button');
      this.pop = this.pop === id ? null : id; if (!this.pop) return;
      this.popShown(() => { const m = [...document.querySelectorAll('.pop')].find(e => e.offsetWidth); [...(m?.querySelectorAll('button:not(:disabled)') || [])].find(b => b.offsetWidth)?.focus({ preventScroll: this.sideMenu() }) });
    },
    sideMenu() { return /^(pin|stor|drv)\d/.test(this.pop || '') },
    sidePlace() {  // position: fixed, otherwise the scrolling Locations panel cuts the menu off
      const m = [...document.querySelectorAll('.fx-side .pop')].find(e => e.offsetWidth); if (!m) return;
      const r = m.parentElement.getBoundingClientRect(), h = m.offsetHeight;
      m.style.left = Math.max(8, r.right - m.offsetWidth) + 'px';
      m.style.top = (r.bottom + h + 10 > innerHeight ? Math.max(8, r.top - h - 2) : r.bottom + 2) + 'px';
    },
    ctx: { x: 0, y: 0, list: [], bg: false },
    ctxOpen(ev, e) {
      if (ev.target.closest('input, textarea, [contenteditable]')) return;
      ev.preventDefault();
      const d = this.fs.data; if (!d) return;
      let list = [];
      if (e) {
        // Teil einer Auswahl: Menü für die ganze Auswahl. Sonst nur dieser Eintrag, ohne die Auswahl zu ändern:
        // sonst erscheint die Auswahlleiste und schiebt die Liste unter dem Mauszeiger nach unten.
        list = d.root && !this.fDeep() && this.fs.sel[e.path] ? this.fSel() : [e];
      }
      let { clientX: x, clientY: y } = ev;
      if (!x && !y) { const r = ev.target.getBoundingClientRect(); x = r.left + 24; y = r.top + r.height / 2 }
      this.ctx = { x, y, list, bg: !e };
      this.pop = 'ctx';
      this.$nextTick(() => {
        const m = document.querySelector('body > .pop.ctx'); if (!m) return; // per x-teleport direkt in <body>: dort gilt position:fixed wirklich zum Fenster
        const w = m.offsetWidth, h = m.offsetHeight;
        this.ctx.x = Math.max(8, Math.min(x, innerWidth - w - 8)); this.ctx.y = Math.max(8, y + h > innerHeight - 8 ? y - h : y);
        m.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
      });
    },
    fMenu(ev, e) { const b = ev.currentTarget, r = b.getBoundingClientRect(); this.ctxOpen({ target: b, clientX: r.right - 224, clientY: r.bottom + 4, preventDefault() { } }, e) },
    ctxDo(fn) { this.pop = null; fn() },
    async fCopyPath(e) {
      let ok = false;
      try { await navigator.clipboard.writeText(e.path); ok = true } catch {
        const t = Object.assign(document.createElement('textarea'), { value: e.path }); t.style.cssText = 'position:fixed;opacity:0'; document.body.append(t); t.select();
        try { ok = document.execCommand('copy') } catch { } t.remove();
      }
      this.toast(ok ? T('Pfad kopiert') : e.path, ok ? 'ok' : 'err');
    },
    popKey(ev) {
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(ev.key)) return; ev.preventDefault();
      const b = [...ev.currentTarget.querySelectorAll('button:not(:disabled)')], i = b.indexOf(document.activeElement);
      const j = ev.key === 'Home' ? 0 : ev.key === 'End' ? b.length - 1 : (i + (ev.key === 'ArrowDown' ? 1 : -1) + b.length) % b.length; b[j]?.focus();
    },
    fPick(ev) { this.fUpload([...ev.target.files].map(f => ({ f, rel: '' }))); ev.target.value = '' },
    fPickDir(ev) {
      this.fUpload([...ev.target.files].map(f => ({ f, rel: (f.webkitRelativePath || '').split('/').slice(0, -1).join('/') }))); ev.target.value = '';
    },
    fDragLeave(ev) { if (!ev.currentTarget.contains(ev.relatedTarget)) this.fs.drag = false },
    async fWalk(entry, prefix, out) {
      if (entry.isFile) { out.push({ f: await new Promise((ok, no) => entry.file(ok, no)), rel: prefix }); return }
      if (!entry.isDirectory) return;
      const rd = entry.createReader(), pre = prefix ? prefix + '/' + entry.name : entry.name;
      for (;;) { const b = await new Promise((ok, no) => rd.readEntries(ok, no)); if (!b.length) break; for (const e of b) await this.fWalk(e, pre, out) }
    },
    async fDrop(ev) {
      this.fs.drag = false; const dt = ev.dataTransfer; if (!dt) return;
      const ents = [...(dt.items || [])].filter(i => i.kind === 'file').map(i => i.webkitGetAsEntry?.()).filter(Boolean), plain = [...(dt.files || [])], out = []; // synchron lesen, danach sind die Daten weg
      try { if (ents.length) for (const e of ents) await this.fWalk(e, '', out); else plain.forEach(f => out.push({ f, rel: '' })) } catch { this.toast(T('Ordner konnte nicht gelesen werden'), 'err') }
      this.fUpload(out);
    },
    fUpload(list) {
      if (!list.length) return;
      if (!this.fs.data?.root || !this.fs.data.writable) return this.toast(T('In diesen Ordner kann nicht hochgeladen werden.'), 'err');
      this.txAddUpload(list, this.fs.path);
    },
    hx: { range: '24h', shown: '24h', data: null, table: false, hover: null },
    async loadHistory() { const h = this.hx, want = h.range, r = await this.get('/api/system/history?range=' + want, 'history'); if (r.ok) { h.data = r.data; h.shown = want; h.hover = null } else if (r.err && h.data && h.shown !== want) { h.range = h.shown; this.toast(r.err, 'err') } },
    hxRange(r) { this.hx.range = r; this.hx.hover = null; this.loadHistory() },
    hxCharts() {
      const pct = v => v.toFixed(0) + ' %', deg = v => v.toFixed(0) + ' °C';
      return [
        { key: 'cpu', title: T('CPU & Arbeitsspeicher'), fmt: pct, max: 100, series: [{ i: 1, label: 'CPU' }, { i: 2, label: T('Arbeitsspeicher') }] },
        { key: 'temp', title: T('Temperatur'), fmt: deg, series: [{ i: 3, label: T('CPU-Temperatur') }] },
        { key: 'net', title: T('Netzwerk'), fmt: v => this.rate(v), bin: true, series: [{ i: 4, label: T('↓ Empfangen') }, { i: 5, label: T('↑ Gesendet') }] },
      ];
    },
    hxPts() { return this.hx.data?.points || [] },
    hxHas() { return this.hxPts().filter(p => p[1] != null).length >= 2 },
    hxMax(c) {
      if (c.max) return c.max;
      const m = Math.max(0, ...this.hxPts().flatMap(p => c.series.map(s => p[s.i] ?? 0)));
      if (!m) return 1;
      if (c.bin) { const u = 1024 ** Math.max(0, Math.floor(Math.log(m * 1.1) / Math.log(1024))), f = m * 1.1 / u; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 4 ? 4 : f <= 8 ? 8 : f <= 16 ? 16 : f <= 32 ? 32 : f <= 64 ? 64 : f <= 128 ? 128 : f <= 256 ? 256 : f <= 512 ? 512 : 1024) * u }
      const e = 10 ** Math.floor(Math.log10(m * 1.1)), f = m * 1.1 / e;
      return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * e;
    },
    hxPath(c, s) {
      const P = this.hxPts(), n = P.length, max = this.hxMax(c), W = 600, H = 160; if (n < 2) return '';
      const segs = []; let cur = [];
      P.forEach((p, k) => { const v = p[s.i]; if (v == null) { if (cur.length) segs.push(cur); cur = []; return } cur.push([k * W / (n - 1), H - Math.min(v / max, 1) * (H - 8)]) });
      if (cur.length) segs.push(cur);
      return segs.map(g => {
        const line = 'M' + g.map(([x, y]) => x.toFixed(1) + ',' + y.toFixed(1)).join(' L');
        return g.length === 1 ? line + ' l0.1,0' : line;
      }).join(' ');
    },
    hxTime(ts, long) {
      const d = new Date(ts * 1000), r = this.hx.shown;
      return d.toLocaleString(i18n.locale(), r === '7d' || long ? { weekday: 'short', hour: '2-digit', minute: '2-digit' } : { hour: '2-digit', minute: '2-digit' });
    },
    hxTicks() {
      const P = this.hxPts(), n = P.length; if (n < 2) return [];
      const t0 = P[0][0], t1 = P[n - 1][0], r = this.hx.shown, out = [];
      const d = new Date(t0 * 1000); d.setSeconds(0, 0);
      if (r === '7d') { d.setHours(0, 0); d.setDate(d.getDate() + 1) }
      else { const st = r === '1h' ? 15 : 360, mins = d.getHours() * 60 + d.getMinutes(); d.setHours(0, Math.ceil(mins / st) * st) }
      for (; d.getTime() / 1000 <= t1; r === '7d' ? d.setDate(d.getDate() + 1) : d.setMinutes(d.getMinutes() + (r === '1h' ? 15 : 360))) {
        const f = (d.getTime() / 1000 - t0) / (t1 - t0);
        out.push({ f, edge: f < 0.07 ? 'l' : f > 0.93 ? 'r' : '', label: r === '7d' ? d.toLocaleDateString(i18n.locale(), { weekday: 'short' }) : d.toLocaleTimeString(i18n.locale(), { hour: '2-digit', minute: '2-digit' }) });
      }
      return out;
    },
    hxMove(ev, c) {
      const P = this.hxPts(), n = P.length; if (n < 2) return;
      const b = ev.currentTarget.getBoundingClientRect(), f = Math.min(Math.max((ev.clientX - b.left) / b.width, 0), 1);
      this.hx.hover = { key: c.key, idx: Math.round(f * (n - 1)), f: Math.round(f * (n - 1)) / (n - 1) };
    },
    hxTip(c) {
      const h = this.hx.hover; if (!h || h.key !== c.key) return null; const p = this.hxPts()[h.idx]; if (!p) return null;
      return { time: this.hxTime(p[0], true), rows: c.series.map((s, k) => ({ k, label: s.label, val: p[s.i] == null ? T('keine Messung') : c.fmt(p[s.i]) })) };
    },
    hxSummary(c) {
      const v = this.hxPts().map(p => p[c.series[0].i]).filter(x => x != null); if (!v.length) return c.title;
      const avg = v.reduce((a, b) => a + b, 0) / v.length;
      return T('{t}, {r}: Durchschnitt {a}, Höchstwert {m}', { t: c.series[0].label, r: { '1h': T('letzte Stunde'), '24h': T('letzte 24 Stunden'), '7d': T('letzte 7 Tage') }[this.hx.shown], a: c.fmt(avg), m: c.fmt(Math.max(...v)) });
    },
    drv: { list: null, busy: {}, loading: false },
    async loadDrives() { if (!this.feat('drives')) { this.drv.list = []; return } const r = await this.get('/api/drives', 'drives'); if (r.ok) this.drv.list = r.data.drives },
    async driveRefresh() {
      if (this.drv.loading) return;
      this.drv.loading = true;
      await Promise.all([this.loadDrives(), new Promise(res => setTimeout(res, 400))]);
      this.drv.loading = false;
    },
    drivePct: d => d.total ? Math.round((d.total - d.free) / d.total * 100) : 0,
    driveInfo(d) {
      if (d.ejected) return T('Ausgeworfen');
      if (d.readonly) return T('Nur lesen');
      return d.managed && d.total ? T('{f} frei', { f: this.bytes(d.free) }) : this.bytes(d.size);
    },
    driveSub(d) {
      const m = d.model ? ' · ' + d.model : '';
      if (d.managed && d.total) return T('{f} frei von {t}', { f: this.bytes(d.free), t: this.bytes(d.total) }) + m;
      if (d.ejected) return T('Ausgeworfen, kann abgezogen werden. „Einbinden“ verbindet es wieder.') + m;
      if (d.mountpoint) return T('Vom System eingebunden: {p}', { p: d.mountpoint });
      if (!d.supported) return T('Dateisystem „{f}“ wird nicht unterstützt', { f: d.fstype });
      return T('{s} · nicht eingebunden', { s: this.bytes(d.size) }) + m;
    },
    async driveRun(d, action) {
      if (this.drv.busy[d.name]) return null;
      this.drv.busy = { ...this.drv.busy, [d.name]: action };
      const r = await this.api(`/api/drives/${encodeURIComponent(d.name)}/${action}`, 'POST');
      const { [d.name]: _, ...rest } = this.drv.busy; this.drv.busy = rest;
      await this.loadDrives();
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return null }
      return r.data;
    },
    async driveMount(d) {
      const res = await this.driveRun(d, 'mount'); if (!res) return;
      this.toast(res.message, res.readonly ? 'err' : 'ok');
      this.locGo(res.mountpoint);
    },
    async driveForget(d) { await this.driveRun(d, 'forget') },
    async driveEject(d) {
      const mp = d.mountpoint, res = await this.driveRun(d, 'eject'); if (!res) return;
      this.toast(res.message);
      if (mp && (this.fs.path === mp || this.fs.path.startsWith(mp + '/'))) this.fGo(mp.slice(0, mp.lastIndexOf('/')) || '~');
      else this.fLoad(this.fs.path, true);
    },
    shrNew: () => ({ list: null, status: null, addr: null, err: '', links: null, sel: null }),
    shr: { list: null, status: null, addr: null, err: '', links: null, sel: null },
    async loadShares() {
      this.loadLinks();
      const [a, b] = await Promise.all([this.get('/api/shares', 'shares'), this.get('/api/shares/status', 'shrst')]);
      if (a.stale || b.stale) return;
      if (a.ok) { this.shr.list = a.data.shares; this.shr.addr = a.data.addresses; }
      if (b.ok && (a.ok || this.shr.list)) this.shr.status = b.data;
      this.shr.err = a.err && !a.ok ? a.err : b.ok ? '' : b.err;
    },
    async openFirewall() { const r = await this.api('/api/shares/firewall', 'POST'); if (r.ok) { this.toast(r.data.message); this.loadShares() } else if (r.err !== '') this.toast(r.err, 'err') },
    async loadLinks() { const r = await this.get('/api/links', 'links'); if (r.ok) this.shr.links = r.data },
    linkUrl: l => `${location.origin}/s/${l.token}`,
    linkInfo(l) { return (l.expires ? T('Gültig bis {d}.', { d: this.fDate(l.expires) }) : T('Unbegrenzt gültig.')) + (l.protected ? T(' Mit Passwort geschützt.') : '') },
    linkShow(l) { this.f = { url: this.linkUrl(l), title: l.name, info: this.linkInfo(l) }; this.dlg = { kind: 'link' }; this.focusDlg() },
    qrLocal: () => /^(localhost|127\.|\[::1\])/.test(location.hostname),
    qrPath(url) {
      if (!this.qrReady && typeof qrcode === 'undefined') { this.lib('qrcode.js').then(() => this.qrReady = true).catch(() => { }); return null }
      if (!url) return null;
      if (this._qr?.url === url) return this._qr;
      const q = qrcode(0, 'M'); q.addData(url); q.make();
      const n = q.getModuleCount(), edge = 4; let d = '';
      for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (q.isDark(y, x)) d += `M${x + edge} ${y + edge}h1v1h-1z`;
      return this._qr = { url, d, box: `0 0 ${n + 2 * edge} ${n + 2 * edge}` };
    },
    openLink(e) { this.f = { path: e.path, dir: e.dir, hours: 24, password: '', url: '', info: '', busy: false }; this.dlg = { kind: 'link' }; this.focusDlg() },
    async saveLink() {
      const f = this.f; f.busy = true;
      const r = await this.api('/api/links', 'POST', { path: f.path, hours: f.hours || null, password: f.password || null });
      f.busy = false;
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      f.url = this.linkUrl(r.data);
      f.info = this.linkInfo(r.data) + T(' Alle Links stehen unter „Freigaben“.');
      if (this.view === 'files') this.fLoad(this.fs.path, true); this.loadLinks();
    },
    delLink(l) {
      this.ask(T('Link zu „{n}“ löschen?', { n: l.name }), T('Der Link funktioniert danach nicht mehr. Die Datei bleibt erhalten.'), T('Löschen'), async () => {
        const r = await this.api(`/api/links/${l.id}`, 'DELETE');
        if (r.ok) { this.toast(T('Link gelöscht')); this.loadLinks() } else if (r.err !== '') this.toast(r.err, 'err');
      }, '', true);
    },
    shrHost() { const h = location.hostname, a = this.shr.addr; return h && !/^(localhost|127\.|\[::1\])/.test(h) ? h : a?.ips[0] || a?.hostname || h },
    shrAddrs(n) { return [{ k: 'Windows', v: `\\\\${this.shrHost()}\\${n}` }, { k: T('Mac, Linux, TV, Handy'), v: `smb://${this.shrHost()}/${n}` }] },
    shrAddr(n) { return this.shrAddrs(n)[/Windows/.test(navigator.userAgent) ? 0 : 1].v },
    shrWho: s => s.access === 'guest' ? T('Jeder, nur lesen') : T(s.writable ? '{n}, lesen und schreiben' : '{n}, nur lesen', { n: s.users.join(', ') }),
    shrHealth() {
      const st = this.shr.status, l = this.shr.list || []; if (!st) return {};
      if (!st.installed) return { cls: 'errtxt', text: T('Samba fehlt'), note: T('Im Projektordner „sudo ./install.sh“ ausführen.') };
      if (!st.active) return l.length ? { cls: 'errtxt', text: T('Samba läuft nicht'), note: T('Mit „sudo systemctl status smbd“ prüfen oder „sudo ./install.sh“ erneut ausführen.') }
        : { text: T('Freigaben sind aus'), note: T('Startet mit der ersten Freigabe.') };
      if (!st.port445) return { cls: 'errtxt', text: T('Samba antwortet nicht auf Port 445'), note: T('Mit „sudo systemctl restart smbd“ neu starten.') };
      if (st.ufw?.active && !st.ufw.allows) return { cls: 'warntxt', text: T('Die Firewall blockiert Freigaben'), fix: true };
      if (st.map_to_guest.toLowerCase() !== 'bad user' && l.some(s => s.access === 'guest')) return { cls: 'warntxt', text: T('Freigaben ohne Passwort funktionieren nicht'), note: T('In der smb.conf fehlt „map to guest = Bad User“.') };
      return { text: T('Freigaben sind an'), note: T('Nur aus dem Heimnetz erreichbar') };
    },
    async copy(t) { try { await navigator.clipboard.writeText(t); this.toast(T('Kopiert')) } catch { this.toast(T('Kopieren nicht möglich, bitte von Hand markieren'), 'err') } },
    shareName: n => n.replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^[^A-Za-z0-9]+/, '').slice(0, 32) || 'Freigabe',
    shareForm(o) { return { existing: '', name: '', path: '', access: 'users', writable: false, users: [], comment: '', done: false, busy: false, named: false, pick: false, dirs: [], dirsOf: null, hint: '', open: false, act: -1, hours: 24, password: '', url: '', info: '', ...o } },
    shareDlg(o) {
      const us = this.shr.status?.users || [];
      this.f = this.shareForm({ access: us.length ? 'users' : 'guest', users: us.length === 1 ? [...us] : [], ...o });
      this.dlg = { kind: 'share' }; this.focusDlg();
    },
    async openShare(e) {
      await this.loadShares();
      const ex = (this.shr.list || []).find(s => s.name === e.share);
      if (ex) return this.editShare(ex);
      this.shareDlg({ name: this.shareName(e.name), path: e.path });
    },
    newShare() { this.shareDlg({ pick: true }); this._shrDir = null; this.shareDirs('') },
    editShare(s) { this.shareDlg({ existing: s.name, name: s.name, path: s.path, access: s.access, writable: s.writable, users: [...s.users], comment: s.comment || '' }) },
    shareAccess() { const f = this.f, us = this.shr.status?.users || []; f.writable = false; if (f.access === 'users' && !f.users.length && us.length === 1) f.users = [...us] },
    shareDir: v => v.slice(0, v.lastIndexOf('/') + 1),
    sharePath(v) {
      const f = this.f; f.path = v; f.open = true; f.act = -1;
      const base = v.replace(/\/+$/, '').split('/').pop();
      if (!f.named) f.name = base ? this.shareName(base) : '';
      if (!this.shareFile()) f.password = '';
      clearTimeout(this._shrT); this._shrT = setTimeout(() => this.shareDirs(this.shareDir(v)), 200);
    },
    shareFile() { const f = this.f; return f.pick && f.dirsOf && f.dirs.find(d => !d.dir && f.dirsOf + d.name === f.path) || null },
    shareOpts() {
      const f = this.f; if (!f.pick || f.dirsOf !== this.shareDir(f.path)) return [];
      const q = f.path.slice(f.dirsOf.length).toLowerCase(), at = d => d.name.toLowerCase().indexOf(q);
      return f.dirs.filter(d => at(d) >= 0).sort((a, b) => b.dir - a.dir || (at(a) > 0) - (at(b) > 0)).slice(0, 100);
    },
    sharePick(d, into) {
      if (!d.dir) { into = false; this.f.dirsOf = this._shrDir = this.shareDir(d.path) }
      this.sharePath(d.path.replace(/\/$/, '') + (into ? '/' : '')); this.f.open = !!into;
      this.$nextTick(() => { const i = document.querySelector('#shr-path'); i?.focus(); i?.setSelectionRange(i.value.length, i.value.length); if (i) i.scrollLeft = i.scrollWidth });
    },
    shareKey(ev) {
      const f = this.f, l = this.shareOpts(), shown = f.open && l.length, end = ev.target.selectionStart === f.path.length;
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        ev.preventDefault(); if (!l.length) return;
        f.act = !shown ? 0 : ev.key === 'ArrowDown' ? (f.act + 1) % l.length : (f.act <= 0 ? l.length : f.act) - 1; f.open = true;
        this.$nextTick(() => document.getElementById('shr-dir-' + f.act)?.scrollIntoView({ block: 'nearest' }));
      } else if (shown && ev.key === 'Escape') { ev.stopPropagation(); f.open = false }
      else if (shown && l[f.act] && (ev.key === 'Enter' || ev.key === 'ArrowRight' && end && l[f.act].dir)) { ev.preventDefault(); this.sharePick(l[f.act], ev.key === 'ArrowRight') }
    },
    shareDirs(dir) { if (this._shrDir !== dir) { this._shrDir = dir; this._shrP = this.shareList(dir) } return this._shrP },
    async shareList(dir) {
      const f = this.f, r = await this.api('/api/files/list?path=' + encodeURIComponent(dir), 'GET', undefined, true);
      if (this._shrDir !== dir) return;
      f.dirs = r.ok ? r.data.entries.filter(e => !e.share).map(e => ({ name: e.name, path: e.path, dir: e.dir, size: e.size, kind: e.kind })).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })) : [];
      f.dirsOf = dir; f.act = -1;
      if (!dir) f.hint = r.data?.path || f.dirs[0]?.path || '';
    },
    async saveShare() {
      const f = this.f, users = f.access === 'users'; if (f.busy) return;
      if (f.pick) {
        clearTimeout(this._shrT); f.busy = true; await this.shareDirs(this.shareDir(f.path)); f.busy = false;
        if (this.shareFile()) { await this.saveLink(); if (f.url && this.f === f) this.dlg = { kind: 'link' }; return }
      }
      if (users && !f.users.length) return this.toast(T('Bitte mindestens ein Konto wählen'), 'err');
      if (!f.existing && (this.shr.list || []).some(s => s.name.toLowerCase() === f.name.toLowerCase())) return this.toast(T('Eine Freigabe mit dem Namen „{n}“ gibt es schon', { n: f.name }), 'err');
      f.busy = true;
      const r = await this.api('/api/shares', 'POST', { name: f.name, path: f.path, access: f.access, writable: users && !!f.writable, users: users ? f.users : [], comment: f.comment });
      f.busy = false;
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      if (f.existing) { this.dlg = { kind: null }; this.toast(T('Gespeichert')) } else f.done = true;
      this.loadShares(); if (this.view === 'files') this.fLoad(this.fs.path, true);
    },
    removeShare(name) {
      this.ask(T('Freigabe „{n}“ beenden?', { n: name }), T('Der Ordner und seine Dateien bleiben erhalten, sind aber nicht mehr im Netzwerk erreichbar. Laufende Verbindungen können kurz weiterbestehen.'), T('Beenden'), async () => {
        const r = await this.api(`/api/shares/${encodeURIComponent(name)}`, 'DELETE');
        if (r.ok) { this.toast(T('Freigabe „{n}“ beendet', { n: name })); this.loadShares(); if (this.view === 'files') this.fLoad(this.fs.path, true) } else if (r.err !== '') this.toast(r.err, 'err');
      }, '', true);
    },
    smbFree() { const st = this.shr.status; return (st?.eligible || []).filter(u => !st.users.includes(u)) },
    smbUses(u) { const l = (this.shr.list || []).filter(s => s.access === 'users' && s.users.includes(u)).map(s => s.name); return l.length ? T('für {n}', { n: l.join(', ') }) : T('nicht verwendet') },
    openSmbUser(u, back) { this._shrF = back || null; this.f = { username: u || this.smbFree()[0] || '', password: '', fixed: !!u }; this.dlg = { kind: 'smbuser' }; this.focusDlg() },
    smbBack(added) {
      const f = this._shrF; this._shrF = null;
      if (!f) { this.dlg = { kind: null }; return }
      if (added) f.users = [...new Set([...f.users, added])];
      this.f = f; this.dlg = { kind: 'share' }; this.focusDlg();
    },
    async saveSmbUser() {
      const name = this.f.username, r = await this.api('/api/shares/users', 'POST', { username: name, password: this.f.password });
      if (!r.ok) { if (r.err !== '') this.toast(r.err, 'err'); return }
      this.toast(r.data.message || T('Gespeichert')); await this.loadShares(); this.smbBack(name);
    },
    delSmbUser(u) {
      this.ask(T('Konto „{n}“ entfernen?', { n: u }), T('Es kann sich dann nicht mehr an Freigaben anmelden. Das Konto auf dem Server bleibt.'), T('Entfernen'), async () => {
        const r = await this.api(`/api/shares/users/${encodeURIComponent(u)}`, 'DELETE');
        if (r.ok) { this.toast(T('{n} entfernt', { n: u })); this.loadShares() } else if (r.err !== '') this.toast(r.err, 'err');
      }, '', true);
    },
    async loadUsers() { const r = await this.get('/api/users', 'users'); if (r.ok) this.users = r.data; else if (r.err && this.users) this.toast(r.err, 'err') },
    openUser() { this.f = { username: '', password: '', role: 'viewer' }; this.dlg = { kind: 'user' }; this.focusDlg() },
    async saveUser() {
      const r = await this.api('/api/users', 'POST', this.f);
      if (r.ok) { this.dlg = { kind: null }; this.toast(T('Benutzer {n} angelegt', { n: this.f.username })); this.loadUsers() } else this.toast(r.err, 'err');
    },
    async setRole(u, role, el) {
      const r = await this.api(`/api/users/${u.id}/role`, 'PATCH', { role });
      if (r.ok) this.toast(T('{n} ist jetzt {r}', { n: u.username, r: role })); else { this.toast(r.err, 'err'); el.value = u.role }
      this.loadUsers();
    },
    openPw(u) { this.f = { id: u.id, username: u.username, password: '' }; this.dlg = { kind: 'pw' }; this.focusDlg() },
    async savePw() {
      const r = await this.api(`/api/users/${this.f.id}/password`, 'POST', { password: this.f.password });
      if (r.ok) { this.dlg = { kind: null }; this.toast(T('Passwort zurückgesetzt')) } else this.toast(r.err, 'err');
    },
    delUser(u) {
      this.ask(T('Benutzer „{n}“ löschen?', { n: u.username }), T('Das kann nicht rückgängig gemacht werden.'), T('Löschen'), async () => {
        const r = await this.api(`/api/users/${u.id}`, 'DELETE');
        this.toast(r.ok ? T('{n} gelöscht', { n: u.username }) : r.err, r.ok ? 'ok' : 'err'); this.loadUsers();
      }, '', true);
    },
    async loadAudit() { const r = await this.get('/api/audit?limit=200', 'audit'); if (r.ok) this.audit = r.data; else if (r.err && this.audit) this.toast(r.err, 'err') },
    actLabel: a => ACT[a] ? T(ACT[a]) : a,
    resLabel: r => { const l = { gestartet: 'gestartet', beendet: 'beendet', fehler: 'Fehler', fehlgeschlagen: 'fehlgeschlagen', abgelehnt: 'abgelehnt', blockiert: 'blockiert' }[r]; return l ? T(l) : r },
    resCls: r => ['fehlgeschlagen', 'fehler', 'abgelehnt', 'blockiert'].includes(r) ? 'err' : 'plain',
    termTheme() {
      return this.theme === 'dark' ? { background: '#09090b', foreground: '#fafafa', cursor: '#fafafa', cursorAccent: '#09090b', selectionBackground: '#3f3f46' }
        : { background: '#ffffff', foreground: '#09090b', cursor: '#18181b', cursorAccent: '#ffffff', selectionBackground: '#e4e4e7' };
    },
    termFull: false, termFont: +localStorage.getItem('termFont') || 14,
    setTermTheme() { if (term) term.options.theme = this.termTheme() },
    termRefit() { if (term && fit) { fit.fit(); term.focus() } },
    termSize(d) { this.termFont = Math.min(20, Math.max(11, this.termFont + d)); localStorage.setItem('termFont', this.termFont); if (term) { term.options.fontSize = this.termFont; this.termRefit() } },
    termUsers: [], termUser: '', termTyped: false, termErr: '',
    async openTerm() {
      this.termErr = '';
      const [r, lib] = await Promise.all([this.get('/api/shell/users', 'shell'),
        Promise.all([this.lib('xterm.js', 'addon-fit.js'), document.fonts.load(this.termFont + 'px "JetBrains Mono"').catch(() => { })]).then(() => true, () => false)]);
      if (this.view !== 'terminal' || !this.user || r.stale) return;
      if (!r.ok || !lib) { const e = r.ok ? T('Das Terminal konnte nicht geladen werden.') : r.err; if (this.termUsers.length) this.toast(e, 'err'); else this.termErr = e; return }
      this.termUsers = r.data.users;
      const known = n => this.termUsers.some(u => u.name === n);
      if (!known(this.termUser)) {
        const last = localStorage.getItem('termUser');
        this.termUser = known(last) ? last : this.termUsers.length === 1 ? this.termUsers[0].name : '';
      }
      if (this.termUser) this.$nextTick(() => this.termShow());
    },
    termShow() {
      const el = this.$refs.term;
      if (!term) {
        term = new Terminal({ fontFamily: '"JetBrains Mono", monospace', fontSize: this.termFont, cursorBlink: true, theme: this.termTheme() });
        fit = new FitAddon.FitAddon(); term.loadAddon(fit); term.open(el);
        const send = o => ws && ws.readyState === 1 && ws.send(JSON.stringify(o));
        term.onData(d => { this.termTyped = true; send({ t: 'i', d }) });
        term.onResize(({ cols, rows }) => send({ t: 'r', cols, rows }));
        new ResizeObserver(() => term && el.offsetWidth && fit.fit()).observe(el);
      }
      fit.fit();
      if (!ws || ws.readyState > 1) this.termConnect();
      term.focus();
    },
    termPick(name) {
      const go = () => {
        this.termUser = name; localStorage.setItem('termUser', name);
        this.$nextTick(() => { if (term) { this.termConnect(); term.focus() } else this.termShow() });
      };
      if (name === this.termUser) return;
      if (this.termState !== 'open' || !this.termTyped) return go();
      this.ask(T('Zu „{n}“ wechseln?', { n: name }), T('Die offene Sitzung von „{n}“ wird beendet, laufende Programme darin auch.', { n: this.termUser }), T('Wechseln'), go);
    },
    termConnect() {
      if (ws) { const old = ws; ws = null; old.close() }
      term.reset(); this.termState = 'connecting'; this.termTyped = false;
      const sock = ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/shell?user=${encodeURIComponent(this.termUser)}`); sock.binaryType = 'arraybuffer';
      sock.onopen = () => { if (ws !== sock) return; this.termState = 'open'; sock.send(JSON.stringify({ t: 'r', cols: term.cols, rows: term.rows })) };
      sock.onmessage = e => ws === sock && term && term.write(new Uint8Array(e.data));
      sock.onclose = e => { if (ws === sock) { this.termState = 'closed'; const why = T({ 4401: 'Sitzung abgelaufen, bitte neu anmelden', 4403: 'Keine Berechtigung' }[e.code] || 'Verbindung beendet'); term && term.write(`\r\n\x1b[90m[${why}]\x1b[0m\r\n`) } };
    },
    closeTerm() { if (ws) { const s = ws; ws = null; s.close() } term && term.dispose(); term = fit = null; this.termState = 'idle' },
  };
  for (const n of ['saveUser', 'savePw', 'saveMyPw', 'saveSmbUser', 'placeSubmit', 'fNameSave', 'fwAdd']) mix[n] = once(mix[n]);
  return mix;
};
