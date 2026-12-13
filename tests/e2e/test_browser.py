"""Browser smoke test: the real frontend in headless Chrome against the real backend (sandbox + fake helpers).
Signs in through the login form, opens every page in German and English, opens the main dialogs, and fails on
any JavaScript exception, Alpine expression error, console error or failed API call.

Chrome: $SM_TEST_CHROME, a Playwright headless shell in ~/.cache/ms-playwright, or chromium/google-chrome on PATH.
Skipped when none is found."""
import asyncio, base64, glob, json, os, shutil, socket, subprocess, tempfile, threading, time, urllib.request
from pathlib import Path
import pytest
from conftest import ADMIN_PW, FAKE, ISO_DIR, ROOT, STORAGE

websockets = pytest.importorskip("websockets")


def find_chrome():
    cands = [os.environ.get("SM_TEST_CHROME")]
    cands += sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")))
    cands += [shutil.which(x) for x in ("chromium", "chromium-browser", "google-chrome", "chrome")]
    return next((c for c in cands if c and os.path.exists(c)), None)


CHROME = find_chrome()
pytestmark = pytest.mark.skipif(not CHROME, reason="no Chrome/Chromium found (set SM_TEST_CHROME)")

VM_XML_INFO = {"name": "web", "state": "running", "cpus": 2, "memory_mb": 2048, "uefi": True, "tpm": True, "autostart": True,
               "disks": [{"device": "disk", "target": "vda", "bus": "virtio", "path": "/var/lib/libvirt/images/web.qcow2", "format": "qcow2",
                          "size": 21474836480, "alloc": 5368709120},
                         {"device": "cdrom", "target": "sda", "bus": "sata", "path": "/var/lib/libvirt/iso/debian.iso", "format": "raw"}],
               "nets": [{"type": "network", "source": "default", "mac": "52:54:00:aa:bb:cc", "model": "virtio"}],
               "ips": ["192.168.122.50"], "snapshots": [{"name": "vor-update", "created": "2024-05-01 10:00:00 +0200", "state": "running", "current": True}]}
RULES = [{"number": 1, "to": "22/tcp", "action": "allow", "direction": "in", "from": "Anywhere", "comment": "", "v6": False, "line": "22/tcp ALLOW IN Anywhere", "twin": 2},
         {"number": 2, "to": "22/tcp (v6)", "action": "allow", "direction": "in", "from": "Anywhere (v6)", "comment": "", "v6": True, "line": "22/tcp (v6) ALLOW IN Anywhere (v6)", "twin_of": 1},
         {"number": 3, "to": "8096", "action": "allow", "direction": "in", "from": "192.168.1.0/24", "comment": "Jellyfin", "v6": False, "line": "8096 ALLOW IN 192.168.1.0/24 # Jellyfin"},
         {"number": 4, "to": "Anywhere", "action": "deny", "direction": "in", "from": "203.0.113.7", "comment": "", "v6": False, "line": "Anywhere DENY IN 203.0.113.7"}]
PROTECTED = [{"port": 22, "proto": "tcp", "what": "SSH"}, {"port": 80, "proto": "tcp", "what": "Dashboard"}, {"port": 443, "proto": "tcp", "what": "Dashboard"}]


def script_helpers():
    FAKE.reset()
    FAKE.on("sm-admin", ["vms", "list"], {"domains": [{"name": "web", "state": "running", "autostart": True, "cpus": 2, "memory_mb": 2048},
                                                      {"name": "db", "state": "shut off", "autostart": False, "cpus": 1, "memory_mb": 1024}]})
    FAKE.on("sm-admin", ["vms", "host"], {"cpus": 12, "memory_mb": 15401, "disk_free": 200 * 1024 ** 3, "lan": {"dev": "eno1", "bridge": False},
                                          "nat": True, "iso_dir": "/var/lib/libvirt/iso", "can_create": True, "can_clone": True, "uefi": True, "tpm": True})
    FAKE.on("sm-admin", ["vms", "isos"], {"isos": [{"name": "debian.iso", "path": "/var/lib/libvirt/iso/debian.iso", "size": 660 * 1024 ** 2,
                                                    "used_by": ["web"], "deletable": True},
                                                   {"name": "virtio-win.iso", "path": "/var/lib/libvirt/images/virtio-win.iso", "size": 700 * 1024 ** 2,
                                                    "used_by": [], "deletable": False}]})
    FAKE.on("sm-admin", ["vms", "info"], VM_XML_INFO)
    FAKE.on("sm-admin", ["tunnel", "status"], {"configured": True, "state": "connected", "connected": True, "name": "srv", "service_state": "active",
                                              "service_installed": True, "processes": 1, "connections": 2, "uptime_s": 3600, "login": None,
                                              "last_fail_reason": None, "log": []})
    FAKE.on("sm-admin", ["apt", "updates"], {"items": [{"name": "libssl3", "source": "noble-security", "new": "3.0.14", "old": "3.0.13", "arch": "amd64", "security": True}],
                                            "count": 1, "security": 1, "lists_updated": int(time.time()) - 3600, "message": "libssl3 3.0.13 -> 3.0.14"})
    FAKE.on("sm-fw", ["status"], {"active": True, "defaults": {"incoming": "deny", "outgoing": "allow", "routed": "deny"}, "logging": "low",
                                  "rules": RULES, "protected": PROTECTED, "hosts": ["192.168.1.0/24"]})
    FAKE.on("sm-fw", ["services"], {"active": True, "hosts": ["192.168.1.0/24"], "services": [
        {"key": "ssh", "name": "SSH (Fernzugriff)", "portlist": [22], "ports": "22", "proto": "tcp", "procs": ["sshd"], "listening": True, "comment": "",
         "protected": True, "level": "any", "editable": True, "rules": [1], "state": {"state": "allowed", "sources": []}},
        {"key": "8096", "name": "Jellyfin", "portlist": [8096], "ports": "8096", "proto": "tcp", "procs": ["jellyfin"], "listening": True, "comment": "Jellyfin",
         "protected": False, "level": "lan", "editable": True, "rules": [3], "state": {"state": "restricted", "sources": ["192.168.1.0/24"]}}]})
    FAKE.on("sm-fw", ["log"], {"entries": [{"time": "2024-05-01T10:00:00+0200", "in": "eno1", "src": "1.2.3.4", "dst": "192.168.1.2", "proto": "tcp", "spt": "5555", "dpt": "23"}], "logging": "low"})
    FAKE.on("sm-share", ["status"], {"installed": True, "owner": "max", "hosts_allow": ["192.168.1.0/24"], "eligible": ["max"], "users": ["max"], "active": True,
                                     "version": "4.19.5", "map_to_guest": "Bad User", "include": True, "port445": True,
                                     "ufw": {"installed": True, "active": True, "allows": True}})
    FAKE.on("sm-drive", ["list"], {"base": "/media/usb", "drives": [
        {"name": "sdb1", "disk": "sdb", "label": "STICK", "uuid": "AAAA-BBBB", "fstype": "exfat", "size": 16_000_000_000, "model": "SanDisk Ultra",
         "mountpoint": None, "readonly": False, "managed": False, "supported": True}]})
    FAKE.on("systemctl", ["list-unit-files"], "nginx.service enabled enabled\nssh.service enabled enabled\nbroken.service enabled enabled\n")
    FAKE.on("systemctl", ["list-units"], "nginx.service loaded active running Web server\nssh.service loaded active running OpenSSH\nbroken.service loaded failed failed Broken thing\n")
    FAKE.on("systemctl", ["show"], "ActiveState=active\nSubState=running\nLoadState=loaded")


@pytest.fixture(scope="module")
def server(admin):
    import uvicorn
    from starlette.staticfiles import StaticFiles
    from app.main import app
    static = StaticFiles(directory=str(ROOT / "frontend"), html=True)

    async def combined(scope, receive, send):
        if scope["type"] == "lifespan" or scope.get("path", "").startswith(("/api/", "/ws/", "/s/")):
            return await app(scope, receive, send)
        return await static(scope, receive, send)

    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(combined, host="127.0.0.1", port=port, log_level="warning", lifespan="off", ws="websockets-sansio"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    (STORAGE / "e2e").mkdir(exist_ok=True)
    (STORAGE / "e2e" / "notiz.txt").write_text("Hallo")
    (STORAGE / "e2e" / "isos").mkdir(exist_ok=True)
    (STORAGE / "e2e" / "isos" / "linux-test.iso").write_bytes(b"\0" * 300_000)
    for f in ISO_DIR.glob("linux-test.iso"):
        f.unlink()
    yield f"http://localhost:{port}"   # localhost: Chrome accepts the Secure session cookie without TLS
    srv.should_exit = True
    t.join(5)


class Browser:
    def __init__(self, ws):
        self.ws, self.n, self.problems, self.pending = ws, 0, [], {}

    async def pump(self):
        try:
            await self._pump()
        except websockets.ConnectionClosed:
            pass

    async def _pump(self):
        async for raw in self.ws:
            m = json.loads(raw)
            if "id" in m and m["id"] in self.pending:
                self.pending.pop(m["id"]).set_result(m)
                continue
            meth, p = m.get("method"), m.get("params", {})
            if meth == "Runtime.exceptionThrown":
                d = p["exceptionDetails"]
                self.problems.append("exception: " + (d.get("exception", {}).get("description") or d.get("text", ""))[:400])
            elif meth == "Runtime.consoleAPICalled" and p["type"] in ("error", "warning", "assert"):
                text = " ".join(str(a.get("value", a.get("description", ""))) for a in p["args"])
                self.problems.append(f"console.{p['type']}: {text[:400]}")
            elif meth == "Network.responseReceived":
                r = p["response"]
                if "/api/" in r["url"] and r["status"] >= 400 and not r["url"].endswith("/api/auth/me"):
                    self.problems.append(f"HTTP {r['status']} {r['url']}")
                if "/api/" in r["url"] and r["url"].endswith("/cancel"):
                    self.problems.append(f"unexpected cancel request {r['url']}")
            elif meth == "Log.entryAdded" and p["entry"]["level"] == "error":
                url = p["entry"].get("url", "")
                if "favicon" not in url and not url.endswith("/api/auth/me"):
                    self.problems.append(f"log: {p['entry']['text'][:300]} ({url})")

    async def cmd(self, method, **params):
        self.n += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        m = await asyncio.wait_for(fut, 20)
        if "error" in m:
            raise AssertionError(f"{method}: {m['error']}")
        return m.get("result", {})

    async def js(self, expr):
        r = await self.cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise AssertionError(f"JS failed: {expr[:120]} -> {r['exceptionDetails'].get('exception', {}).get('description', '')[:300]}")
        return r.get("result", {}).get("value")

    async def until(self, expr, timeout=8):
        t = time.time()
        while time.time() - t < timeout:
            if await self.js(expr):
                return
            await asyncio.sleep(0.1)
        raise AssertionError(f"timed out waiting for: {expr}")


APP = "Alpine.$data(document.querySelector('[x-data]'))"
PAGES = ["overview", "files", "shares", "services", "terminal", "maintenance", "power", "firewall", "tunnel", "vms", "users", "audit"]


async def scenario(base, out):
    prof = tempfile.mkdtemp(prefix="sm-chrome-")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); dport = s.getsockname()[1]; s.close()
    proc = subprocess.Popen([CHROME, f"--remote-debugging-port={dport}", "--no-sandbox", "--headless=new", "--lang=de-DE", f"--user-data-dir={prof}",
                             "--window-size=1400,1000", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{dport}/json"))
                break
            except OSError:
                await asyncio.sleep(0.1)
        url = next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page")
        async with websockets.connect(url, max_size=50_000_000) as ws:
            b = Browser(ws)
            pump = asyncio.create_task(b.pump())
            for d in ("Runtime", "Network", "Log", "Page"):
                await b.cmd(f"{d}.enable")
            await b.cmd("Page.navigate", url=base + "/")
            await b.until("!!window.Alpine && !!document.querySelector('#u')")
            await asyncio.sleep(0.3)
            first = await b.js("[document.documentElement.lang, i18n.state.lang, document.querySelector('label[for=u]').textContent]")
            assert first == ["en", "en", "Username"], first
            await b.js("localStorage.setItem('lang','de'); i18n.set('de')")
            for pw, expect_ok in (("falsch-falsch", False), (ADMIN_PW, True)):
                await b.js(f"""(() => {{ const u = document.querySelector('#u'), p = document.querySelector('#p');
                    u.value = 'admin'; u.dispatchEvent(new Event('input')); p.value = {json.dumps(pw)}; p.dispatchEvent(new Event('input'));
                    document.querySelector('form.login-card button[type=submit], form.login-card .btn').click() }})()""")
                if expect_ok:
                    await b.until(f"!!{APP}.user")
                else:
                    await b.until(f"!!{APP}.login.error")
                    assert "falsch" in await b.js(f"{APP}.login.error")
                    b.problems = [p for p in b.problems if "/api/auth/login" not in p]
            for lang in ("de", "en"):
                await b.js(f"i18n.set('{lang}')")
                for page in PAGES:
                    await b.js(f"location.hash = '#/{page}'")
                    await b.until(f"{APP}.view === '{page}'")
                    await asyncio.sleep(1.2)
                    title = await b.js("(document.querySelector('main h1, main h2, .topbar h1, header h1') || {}).textContent || ''")
                    if lang == "en":
                        assert not any(w in title for w in ("Übersicht", "Dateien", "Benutzer", "Energie")), (page, title)
                    r = await b.cmd("Page.captureScreenshot", format="png")
                    (out / f"{lang}-{page}.png").write_bytes(base64.b64decode(r["data"]))
            await b.js("i18n.set('en'); location.hash = '#/firewall'")
            await b.until(f"{APP}.view === 'firewall' && document.querySelectorAll('.fw .vmp-row').length === 2")
            await b.js("[...document.querySelectorAll('.fw .vmp-name')].find(x => x.textContent.includes('Jellyfin')).click()")
            await b.until("document.querySelectorAll('.fw .vmp-item.open .fw-rule').length === 1")
            texts = await b.js("[...document.querySelectorAll('.fw .fw-what')].map(x => x.textContent.trim())")
            assert texts == ["Allow from 192.168.1.0/24", "Block all ports from 203.0.113.7"], texts
            await b.js("document.querySelector('.fw .vmp-item.open .fw-seg button.on').click()")
            assert await b.js(f"{APP}.fw.sel") == "8096"
            (out / "fw-open.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
            await b.js("document.querySelector('.fw .fw-addrule').click()")
            await b.until(f"{APP}.dlg.kind === 'fwrule'")
            assert await b.js(f"[{APP}.fw.form.port, {APP}.fw.form.proto]") == ["8096", "tcp"]
            (out / "dlg-fwrule.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
            await b.js(f"{APP}.dlg = {{ kind: null }}")
            await b.js("i18n.set('de'); location.hash = '#/vms'")
            await b.until(f"{APP}.view === 'vms' && ({APP}.vms?.length || {APP}.vms?.domains?.length || 0) >= 0")
            await asyncio.sleep(1)
            await b.js(f"{APP}.vmNewOpen()")
            await asyncio.sleep(0.4)
            await b.js(f"{APP}.f.name = 'test-vm'")
            await b.js("[...document.querySelectorAll('.vmn-seg button')].find(x => x.textContent.trim() === 'Windows').click()")
            await asyncio.sleep(0.3)
            fw = await b.js(f"{APP}.f.firmware")
            assert fw == "uefi-tpm", fw
            (out / "dlg-vmnew.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
            await b.js("[...document.querySelectorAll('.vmn-src button')][1].click()")
            await b.until(f"{APP}.dlg.kind === 'vmfind' && ({APP}.vmFind.list || []).some(i => i.name === 'linux-test.iso')")
            (out / "dlg-vmfind.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
            await b.js("[...document.querySelectorAll('.vmf-item')].find(x => x.textContent.includes('linux-test.iso')).click()")
            await b.until(f"{APP}.dlg.kind === 'vmnew' && ({APP}.f.iso || '').endsWith('/linux-test.iso')", timeout=15)
            assert await b.js(f"{APP}.f.name") == "test-vm" and await b.js(f"{APP}.f.os") == "windows"
            assert (ISO_DIR / "linux-test.iso").stat().st_size == 300_000 and not list(ISO_DIR.glob(".import-*"))
            await b.js(f"{APP}.vmNewClose()")
            await b.js(f"{APP}.vmOpen({{ name: 'web', state: 'running' }})")
            await asyncio.sleep(1.2)
            (out / "vm-details.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
            await b.js(f"{APP}.popToggle('vm:db')")
            await asyncio.sleep(0.3)
            (out / "vm-menu.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
            await b.js(f"{APP}.pop = null")
            await b.js(f"{APP}.vmDlOpen && {APP}.vmDlOpen()")
            await asyncio.sleep(0.3)
            await b.js(f"{APP}.dlg = {{ kind: null }}")
            await b.js(f"location.hash = '#/files/' + encodeURIComponent({json.dumps(str(STORAGE / 'e2e'))})")
            await b.until(f"({APP}.fs.data?.entries || []).some(e => e.name === 'notiz.txt')")
            await b.js(f"{APP}.logout()")
            await b.until(f"!{APP}.user")
            await b.js("i18n.set('en')")
            await asyncio.sleep(0.3)
            label = await b.js("document.querySelector('label[for=u]').textContent")
            assert label == "Username", label
            await asyncio.sleep(0.5)
            pump.cancel()
            return b.problems
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(prof, ignore_errors=True)


def test_every_page_in_the_browser(server, tmp_path):
    script_helpers()
    out = Path(os.environ.get("SM_TEST_SHOTS") or tmp_path)
    out.mkdir(parents=True, exist_ok=True)
    problems = asyncio.run(scenario(server, out))
    ignore = ("/ws/vm/", "WebSocket connection to")
    problems = [p for p in problems if not any(i in p for i in ignore)]
    assert not problems, "Problems in the browser:\n" + "\n".join(dict.fromkeys(problems))
