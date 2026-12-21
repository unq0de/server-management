"""Browser smoke test: the real frontend in headless Chrome against the real backend (sandbox + fake helpers).
Signs in through the login form, opens every page in German and English, opens the main dialogs, and fails on
any JavaScript exception, Alpine expression error, console error or failed API call.

Chrome: $SM_TEST_CHROME, a Playwright headless shell in ~/.cache/ms-playwright, or chromium/google-chrome on PATH.
Skipped when none is found."""
import asyncio, base64, contextlib, glob, json, os, pwd, shutil, socket, subprocess, tempfile, threading, time, urllib.request
from pathlib import Path
import pytest
from conftest import ADMIN_ONLY, ADMIN_PW, CONF, FAKE, ISO_DIR, ROOT, STORAGE
from app import shell_routes  # noqa: E402  (conftest sets up the environment first)

ME = pwd.getpwuid(os.getuid()).pw_name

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
                props = d.get("exception", {}).get("preview", {}).get("properties", [])
                if [x["name"] for x in props] == ["isFromCancelledTransition"]:  # Alpine: a dialog was closed while still fading in
                    continue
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


SHARE_STATUS = {"installed": True, "owner": "max", "hosts_allow": ["192.168.1.0/24"], "eligible": ["eva", "max"], "users": ["max"], "active": True,
                "version": "4.19.5", "map_to_guest": "Bad User", "include": True, "port445": True,
                "ufw": {"installed": True, "active": True, "allows": True}}


async def shares_page(b, out):
    async def shot(name, w=1400, h=1000):
        await b.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=w < 600)
        await asyncio.sleep(0.35)
        (out / f"shr-{name}.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
        await b.cmd("Emulation.clearDeviceMetricsOverride")

    async def click(sel, text):
        await b.until(f"""(() => {{ const e = [...document.querySelectorAll({json.dumps(sel)})].find(x => x.offsetParent && x.textContent.trim() === {json.dumps(text)});
            if (e) e.click(); return !!e }})()""")

    async def fill(sel, value):
        await b.js(f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.value = {json.dumps(value)}; e.dispatchEvent(new Event('input')); e.dispatchEvent(new Event('change')) }})()")

    health = "document.querySelector('.page-head .state[x-show*=shares]').innerText.replace(/\\s+/g, ' ').trim()"
    state = CONF / "shares.json"
    FAKE.on("sm-share", ["status"], SHARE_STATUS)
    try:
        await b.js("location.hash = '#/shares'")
        await b.until("document.querySelector('.shr .list .empty')?.offsetParent && document.querySelector('.shr .shr-sec')?.offsetParent")
        await shot("empty")
        long = str(STORAGE / "e2e" / "a-rather-long-folder-name-for-old-holiday-pictures" / "2019-summer-and-autumn")
        state.write_text(json.dumps({"shares": [
            {"name": "Movies", "path": str(STORAGE / "e2e" / "movies"), "access": "guest", "writable": False, "users": [], "comment": "Films for the TV"},
            {"name": "Documents", "path": str(STORAGE / "e2e" / "docs"), "access": "users", "writable": True, "users": ["max"], "comment": ""},
            {"name": "Holiday-Pictures", "path": long, "access": "users", "writable": False, "users": ["eva", "max"], "comment": ""}]}))
        await b.js(f"{APP}.api('/api/links', 'POST', {{ path: {json.dumps(str(STORAGE / 'e2e' / 'notiz.txt'))}, hours: 24, password: 'geheim123' }})")
        await b.js(f"{APP}.loadShares()")
        await b.until("document.querySelectorAll('.shr .item').length === 3 && document.querySelectorAll('.shr .shr-sec').length === 2")
        await click(".shr .row-main b", "Documents")
        await b.until("document.querySelectorAll('.shr .shr-detail .shr-v').length === 2")
        win, smb = await b.js("[...document.querySelectorAll('.shr-detail .shr-v')].map(x => x.textContent)")
        assert win.startswith("\\\\") and win.endswith("\\Documents") and smb.startswith("smb://") and smb.endswith("/Documents"), (win, smb)
        assert "localhost" not in win + smb
        assert await b.js(health) == "Sharing is on Only reachable from your home network"
        for theme in ("light", "dark"):
            await b.js(f"document.documentElement.dataset.theme = '{theme}'")
            await shot(f"list-{theme}")
            await shot(f"phone-{theme}", 390, 1300)

        FAKE.on("sm-share", ["set"], {"message": "ok"})
        await click(".page-head button", "New share")
        await b.until(f"{APP}.f.dirs.length > 0")
        assert not await b.js(f"{APP}.f.open")
        await fill("#shr-path", str(STORAGE / "e2e") + "/")
        shown = "[...document.querySelectorAll('#shr-dirs .cb-item')].filter(x => x.offsetParent).map(x => x.textContent.trim()).join()"
        for x in ("photos", "photos/2024", "music"):
            (STORAGE / "e2e" / x).mkdir(exist_ok=True)
        await b.js(f"{APP}._shrDir = null")
        await fill("#shr-path", str(STORAGE / "e2e") + "/")
        await b.until(f"{shown} === 'isos,music,photos,notiz.txt5 B'")

        async def key(k):
            await b.js(f"document.querySelector('#shr-path').dispatchEvent(new KeyboardEvent('keydown', {{ key: '{k}', bubbles: true, cancelable: true }}))")
            await asyncio.sleep(0.1)

        for theme in ("light", "dark"):
            await b.js(f"document.documentElement.dataset.theme = '{theme}'")
            await shot(f"folders-{theme}")
        await key("ArrowDown"); await key("ArrowDown"); await key("ArrowDown")
        await key("ArrowRight")
        await b.until(f"{shown} === '2024'")
        await key("Escape")
        assert await b.js(f"[{APP}.dlg.kind, {APP}.f.open, {APP}.f.name]") == ["share", False, "photos"]
        await fill("#shr-path", str(STORAGE / "e2e") + "/IS")
        await b.until(f"{shown} === 'isos'")
        await key("ArrowDown")
        await key("Enter")
        assert await b.js(f"[{APP}.f.path, {APP}.f.open, {APP}.f.done]") == [str(STORAGE / "e2e" / "isos"), False, False]
        assert await b.js("document.querySelector('#shr-name').value") == "isos"
        assert await b.js(f"[{APP}.f.access, {APP}.f.users.join()]") == ["users", "max"]
        await shot("dialog")
        await click(".modal .linkbtn", "Add account")
        await b.until("!!document.querySelector('#smb-name')")
        assert await b.js("[...document.querySelectorAll('#smb-name option')].map(o => o.value).join()") == "eva"
        await shot("account")
        await click(".modal button", "Cancel")
        await b.until(f"{APP}.dlg.kind === 'share' && {APP}.f.name === 'isos'")
        await click(".modal .linkbtn", "Add account")
        await b.until("!!document.querySelector('#smb-name')")
        await fill("#smb-pw", "geheimes-passwort")
        FAKE.on("sm-share", ["user-set"], {"message": "ok"})
        FAKE.on("sm-share", ["status"], {**SHARE_STATUS, "users": ["eva", "max"]})
        await click(".modal button", "Save")
        await b.until(f"{APP}.dlg.kind === 'share' && {APP}.f.users.length === 2")
        assert await b.js("document.querySelector('#shr-path').value") == str(STORAGE / "e2e" / "isos")
        assert await b.js("document.querySelectorAll('.modal .chk-row input:checked').length") == 2

        n = len([c for c in FAKE.calls("sm-share") if c["args"][0] == "set"])
        note = str(STORAGE / "e2e" / "notiz.txt")
        await fill("#shr-path", str(STORAGE / "e2e") + "/not")
        await b.until(f"{shown} === 'notiz.txt5 B'")
        await key("ArrowDown")
        await key("ArrowRight")
        assert await b.js(f"{APP}.f.path") == str(STORAGE / "e2e") + "/not"
        await key("Enter")
        await b.until("!!document.querySelector('#shr-hours') && !document.querySelector('#shr-name')")
        assert await b.js(f"{APP}.f.path") == note
        assert await b.js("document.querySelector('#shr-hours').value") == "24"
        await fill("#shr-pw", "geheim123")
        await shot("file")
        await shot("file-phone", 390, 800)
        await fill("#shr-path", str(STORAGE / "e2e" / "isos"))
        await b.until("!document.querySelector('#shr-hours') && !!document.querySelector('#shr-name')")
        assert await b.js(f"{APP}.f.password") == ""
        await fill("#shr-path", note)
        await click(".modal button", "Create link")
        await b.until(f"{APP}.dlg.kind === 'link' && !!{APP}.f.url")
        await shot("file-done")
        link = await b.js(f"{APP}.f.url")
        code = "document.querySelector('.modal .qr path')?.getAttribute('d') || ''"
        first = await b.js(code)
        assert first.count("M") > 200
        assert await b.js("(() => { const q = document.querySelector('.modal .qr').getBoundingClientRect(), p = document.querySelector('.modal .qr path').getBoundingClientRect(); return Math.abs(q.width - q.height) < 3 && p.width > q.width * 0.7 })()")
        for theme in ("light", "dark"):
            await b.js(f"document.documentElement.dataset.theme = '{theme}'")
            await shot(f"qr-{theme}")
        await shot("qr-phone", 390, 800)
        (out / "qr-url.txt").write_text(link)
        with urllib.request.urlopen(link) as page:
            assert "notiz.txt" in page.read().decode()
        await click(".modal button", "Done")

        await b.js(f"{APP}.openLink({{ path: {json.dumps(note)}, dir: false }})")
        await b.until("!!document.querySelector('#link-hours')")
        assert await b.js("document.querySelector('#link-hours').value") == "24"
        await click(".modal button", "Cancel")

        rows = "[...document.querySelectorAll('.shr .entry .btn')].filter(x => x.offsetParent && x.textContent.trim() === 'QR code')"
        await b.until(f"{rows}.length >= 2")
        await b.js(f"{rows}[1].click()")
        await b.until(f"({code}).length > 0 && {APP}.f.title === 'notiz.txt'")
        assert await b.js(code) != first and await b.js(f"{APP}.f.url") != link
        await shot("qr-list")
        await click(".modal button", "Done")

        (STORAGE / "e2e" / "photos" / "cat.txt").write_text("miau")
        await click(".page-head button", "New share")
        await b.until(f"{APP}.f.dirs.length > 0")
        await b.js(f'''(() => {{ const e = document.querySelector('#shr-path'); e.value = {json.dumps(str(STORAGE / "e2e" / "photos" / "cat.txt"))};
            e.dispatchEvent(new Event('input')); setTimeout(() => e.form.requestSubmit(), 30) }})()''')
        await b.until(f"{APP}.dlg.kind === 'link' && !!{APP}.f.url")
        await click(".modal button", "Done")
        assert len([c for c in FAKE.calls("sm-share") if c["args"][0] == "set"]) == n, "a file must not become a network share"

        (ADMIN_ONLY / "private.txt").write_text("x")
        await click(".page-head button", "New share")
        await b.until(f"{APP}.f.dirs.length > 0")
        await fill("#shr-path", str(ADMIN_ONLY) + "/")
        await b.until(f"{APP}.f.dirsOf === {json.dumps(str(ADMIN_ONLY) + '/')}")
        await b.until(f"{shown}.includes('private.txt')")  # the list is drawn a moment after the data arrives
        await fill("#shr-path", str(ADMIN_ONLY / "private.txt"))
        await b.until("!!document.querySelector('#shr-hours')")
        await fill("#shr-path", str(STORAGE / "e2e" / "isos"))
        await b.until("!!document.querySelector('#shr-name')")
        await b.js(f"{APP}.f.users = ['max', 'eva']")
        await fill("#shr-name", "movies")
        await click(".modal button", "Share")
        await asyncio.sleep(0.4)
        assert await b.js(f"{APP}.dlg.kind") == "share" and not await b.js(f"{APP}.f.done")
        assert len([c for c in FAKE.calls("sm-share") if c["args"][0] == "set"]) == n, "a share with the same name must not be overwritten"
        await fill("#shr-name", "Images")
        await click(".modal button", "Share")
        await b.until(f"{APP}.f.done === true")
        sent = json.loads([c for c in FAKE.calls("sm-share") if c["args"][0] == "set"][-1]["stdin"])
        assert (sent["name"], sent["path"], sent["access"], sent["users"]) == ("Images", str(STORAGE / "e2e" / "isos"), "users", ["max", "eva"]), sent
        await shot("done")
        await click(".modal button", "Done")

        for change, text in (({"installed": False}, "Samba is missing"), ({"active": False}, "Samba is not running"), ({"port445": False}, "Samba is not answering"),
                             ({"map_to_guest": "Never"}, "Shares without a password do not work"), ({"ufw": {"installed": True, "active": True, "allows": False}}, "The firewall blocks shares")):
            FAKE.on("sm-share", ["status"], {**SHARE_STATUS, **change})
            await b.js(f"{APP}.loadShares()")
            await b.until(f"{health}.startsWith({json.dumps(text)})")
        await b.until(f"{health}.endsWith('Open port')")
        await shot("firewall")
    finally:
        state.unlink(missing_ok=True)
        FAKE.on("sm-share", ["status"], SHARE_STATUS)


async def terminal_page(b):
    """Choose the Linux user, switch, and find the same user again after a reload."""
    async def opt(name):
        await b.js(f"[...document.querySelectorAll('.term-opt')].find(x => x.querySelector('b').textContent === '{name}').click()")

    async def switch(name):
        await b.js(f"(() => {{ const e = document.querySelector('.term-user'); e.value = '{name}'; e.dispatchEvent(new Event('change')) }})()")

    async def type_(text):
        await b.js("document.querySelector('.term textarea').focus()")
        await b.cmd("Input.insertText", text=text)
        for kind in ("keyDown", "keyUp"):
            await b.cmd("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r" if kind == "keyDown" else "")

    screen = "document.querySelector('.term .xterm-rows')?.textContent || ''"
    real = shell_routes.shell_users
    shell_routes.shell_users = lambda: [{"name": "eva", "password": True}, {"name": "max", "password": True}, {"name": ME, "password": False}]
    try:
        await b.js(f"location.hash = '#/overview'; localStorage.removeItem('termUser'); {APP}.closeTerm(); {APP}.termUser = ''")
        await b.until(f"{APP}.view === 'overview'")
        await b.js("location.hash = '#/terminal'")
        await b.until("document.querySelectorAll('.term-opt').length === 3 && document.querySelector('.term-pick').offsetParent")
        assert await b.js(f"{APP}.termState") == "idle"
        await opt("max")
        await b.until(f"({screen}).includes('Password:')")
        await switch("eva")  # nothing typed yet: no question
        await b.until(f"{APP}.termUser === 'eva' && {APP}.termState === 'open' && ({screen}).includes('Password:')")
        await type_("right")
        await b.until(f"({screen}).includes('shell of eva')")
        await switch("max")
        await b.until(f"{APP}.dlg.kind === 'confirm'")
        assert await b.js(f"[{APP}.termUser, document.querySelector('.term-user').value, {APP}.termState].join()") == "eva,eva,open"
        await b.js(f"{APP}.confirmOk()")
        await b.until(f"{APP}.termUser === 'max' && {APP}.termState === 'open' && ({screen}).includes('Password:')")
        assert await b.js("document.querySelector('.term-user').value") == "max"
        await b.cmd("Page.reload")
        await b.until(f"!!window.Alpine && {APP}.view === 'terminal' && {APP}.termUser === 'max' && ({screen}).includes('Password:')", 15)
    finally:
        shell_routes.shell_users = real


async def controls(b):
    """The drawn select list, the account menu and the keyboard handling of dialogs."""
    async def press(key, mods=0):
        code = {"Tab": 9, "Enter": 13, "Escape": 27, "ArrowDown": 40}[key]
        text = {"text": "\r"} if key == "Enter" else {}
        for kind in ("keyDown", "keyUp"):
            await b.cmd("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=code, modifiers=mods, **(text if kind == "keyDown" else {}))
        await asyncio.sleep(0.1)

    async def mouse(expr):
        x, y = await b.js(f"(() => {{ const r = ({expr}).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] }})()")
        for kind in ("mousePressed", "mouseReleased"):
            await b.cmd("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(0.1)

    await b.js("i18n.set('en'); location.hash = '#/power'")
    sel = "[...document.querySelectorAll('.act-ctl select')].find(x => x.offsetParent)"
    await b.until(f"!!{sel}")
    await mouse(sel)
    assert await b.js("document.querySelectorAll('.pop.sel [role=option]').length") == 7
    await mouse("document.querySelectorAll('.pop.sel [role=option]')[2]")
    assert await b.js(f"[{APP}.pw.reboot.when, !!document.querySelector('.pop.sel'), document.activeElement === {sel}]") == ["+5", False, True]
    await press("Enter"); await press("ArrowDown"); await press("Enter")
    assert await b.js(f"{APP}.pw.reboot.when") == "+15"
    await press("ArrowDown"); await press("Escape")
    assert await b.js(f"[{APP}.pw.reboot.when, !!document.querySelector('.pop.sel')]") == ["+15", False]
    ask = "[...document.querySelectorAll('.act-ctl .btn')].find(x => x.offsetParent)"
    assert await b.js(f"{ask}.textContent") == "Schedule"
    await b.js(f"{ask}.focus()")
    await press("Enter")
    await b.until(f"{APP}.dlg.kind === 'confirm' && document.activeElement.hasAttribute('data-cancel')")
    for _ in range(5):
        await press("Tab")
        assert await b.js("!!document.activeElement.closest('.modal')"), "Tab must stay inside the dialog"
    await press("Escape")
    await b.until(f"!{APP}.dlg.kind && document.activeElement === {ask}")
    # ejected drive: the name stays readable, "Remove from list" is in the menu and the menu is not cut off
    await b.js("location.hash = '#/files'")
    await b.until(f"{APP}.drv.list?.length && {APP}.fs.data && !{APP}.fs.loading")
    stick = {"name": "sdb1", "disk": "sdb", "label": "STICK", "uuid": "", "fstype": "exfat", "size": 16_000_000_000, "model": "", "mountpoint": None,
             "readonly": False, "managed": False, "supported": True}
    FAKE.on("sm-drive", ["list"], {"base": "/media/usb", "drives": [stick | {"ejected": True}]})
    await b.js(f"{APP}.loadDrives()")
    await b.until("document.querySelector('.drive .fx-sub')?.textContent === 'Ejected'")
    assert await b.js("(() => { const n = document.querySelector('.drive .fx-dn span'); return n.textContent === 'STICK' && n.scrollWidth <= n.clientWidth })()")
    await mouse("document.querySelector('.drive .fx-more')")
    item = "[...document.querySelectorAll('.drive .pop button')].find(x => x.offsetWidth)"
    await b.until(f"{item}?.textContent.trim() === 'Remove from list'")
    await asyncio.sleep(0.2)
    assert await b.js(f"(() => {{ const e = {item}, r = e.getBoundingClientRect(); return [[r.left + 4, r.top + 4], [r.right - 4, r.bottom - 4]].every(p => e.contains(document.elementFromPoint(...p))) }})()")
    for _ in range(5):  # reopening quickly must always place the menu on screen
        await press("Escape")
        assert await b.js(f"{APP}.pop") is None
        await mouse("document.querySelector('.drive .fx-more')")
        await asyncio.sleep(0.15)
        assert await b.js("(() => { const r = [...document.querySelectorAll('.fx-side .pop')].find(x => x.offsetWidth).getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight && document.activeElement.closest('.pop') !== null })()")
    await press("Escape")
    assert await b.js(f"{APP}.pop") is None
    FAKE.on("sm-drive", ["list"], {"base": "/media/usb", "drives": [stick]})
    for name, shown in (("Attic server", "Attic server"), ("", None)):
        await b.js("document.querySelector('.brand .btn').click()")
        await b.until("document.activeElement.id === 'srvname'")
        await b.js(f"document.activeElement.value = {json.dumps(name)}; document.activeElement.dispatchEvent(new Event('input', {{bubbles: true}}))")
        await press("Enter")
        await b.until(f"!{APP}.dlg.kind")
        assert await b.js("document.querySelector('.brand b').textContent") == (shown or await b.js(f"{APP}._host"))
        assert (await b.js("document.title")).endswith(shown or await b.js(f"{APP}._host"))
    theme = await b.js(f"{APP}.theme")
    await mouse("document.querySelector('.user-btn')")
    await b.until(f"{APP}.pop === 'user' && document.activeElement.closest('.pop')")
    await press("Enter")
    assert await b.js(f"{APP}.theme") != theme and await b.js("document.activeElement.className") == "user-btn"
    await b.js(f"{APP}.toggleTheme(); {APP}.pw.reboot.when = 'now'")


@contextlib.asynccontextmanager
async def session(base):
    """Headless Chrome with the sign-in page open."""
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
            yield b
            pump.cancel()
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(prof, ignore_errors=True)


async def scenario(base, out):
    async with session(base) as b:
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
        await b.until(f"{APP}.view === 'firewall' && document.querySelectorAll('.fw .row').length === 2")
        await b.js("[...document.querySelectorAll('.fw .row-main')].find(x => x.textContent.includes('Jellyfin')).click()")
        await b.until("document.querySelectorAll('.fw .item.open .fw-rule').length === 1")
        texts = await b.js("[...document.querySelectorAll('.fw .fw-what')].map(x => x.textContent.trim())")
        assert texts == ["Allow from 192.168.1.0/24", "Block all ports from 203.0.113.7"], texts
        await b.js("document.querySelector('.fw .item.open .fw-seg button.on').click()")
        assert await b.js(f"{APP}.fw.sel") == "8096"
        (out / "fw-open.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
        await b.js("document.querySelector('.fw .fw-addrule').click()")
        await b.until(f"{APP}.dlg.kind === 'fwrule'")
        assert await b.js(f"[{APP}.fw.form.port, {APP}.fw.form.proto]") == ["8096", "tcp"]
        (out / "dlg-fwrule.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
        await b.js(f"{APP}.dlg = {{ kind: null }}")
        await shares_page(b, out)
        await terminal_page(b)
        await controls(b)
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
        menu = "(() => {{ const r = [...document.querySelectorAll('table.ft tbody tr')].find(x => x.textContent.includes('{}')); r.dispatchEvent(new MouseEvent('contextmenu', {{ bubbles: true, cancelable: true, clientX: 500, clientY: 300 }})) }})()"
        item = "[...document.querySelectorAll('.pop.ctx button')].find(x => x.offsetParent && x.textContent.trim() === 'Datei teilen')"
        await b.js(menu.format("notiz.txt"))
        await b.until(f"!!{item}")
        await asyncio.sleep(0.3)
        (out / "ctx-file.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))
        await b.js(f"{item}.click()")
        await b.until(f"{APP}.dlg.kind === 'link' && {APP}.f.path.endsWith('/notiz.txt')")
        await asyncio.sleep(0.3)
        await b.js(f"{APP}.dlg = {{ kind: null }}")
        await b.js(f"location.hash = '#/files/' + encodeURIComponent({json.dumps(str(ADMIN_ONLY))})")
        await b.until(f"({APP}.fs.data?.entries || []).some(e => e.name === 'private.txt') && document.querySelector('table.ft').textContent.includes('private.txt')")
        await b.js(menu.format("private.txt"))
        await b.until(f"!!{item}")
        await b.js(f"{item}.click()")
        await b.until(f"{APP}.dlg.kind === 'link' && {APP}.f.path.endsWith('/private.txt')")
        await b.js(f"{APP}.saveLink()")
        await b.until(f"!!{APP}.f.url")
        await b.js(f"{APP}.dlg = {{ kind: null }}")
        await b.js(f"{APP}.logout()")
        await b.until(f"!{APP}.user")
        await b.js("i18n.set('en')")
        await asyncio.sleep(0.3)
        label = await b.js("document.querySelector('label[for=u]').textContent")
        assert label == "Username", label
        await asyncio.sleep(0.5)
        return b.problems


async def sign_in(b):
    await b.js("i18n.set('en')")
    await b.js(f"""(() => {{ const u = document.querySelector('#u'), p = document.querySelector('#p');
        u.value = 'admin'; u.dispatchEvent(new Event('input')); p.value = {json.dumps(ADMIN_PW)}; p.dispatchEvent(new Event('input'));
        document.querySelector('form.login-card .btn').click() }})()""")
    await b.until(f"!!{APP}.user && !!{APP}.s")


def seen(sel):
    return f"[...document.querySelectorAll({json.dumps(sel)})].filter(x => x.offsetParent)"


async def overview_files_transfers(base):
    async with session(base) as b:
        await sign_in(b)
        # Problems: one line each, nothing at all when the server is healthy
        await b.until(f"{seen('.probs .entry b')}.some(x => x.textContent === 'broken has failed')")
        await b.js(f"{APP}.disconnect()")  # no live data from here on
        await b.js(f"(() => {{ const a = {APP}; clearInterval(a._poll); a.svcs = a.svcs.filter(x => x.state !== 'failed'); a.s = {{...a.s, disks: [{{mount: '/', total: 100, used: 40, percent: 40}}], power: {{scheduled: null, reboot_required: false}}}} }})()")
        await b.until(f"{seen('.drive')}.length === 1 && !{seen('.probs')}.length")
        await b.js(f"(() => {{ const a = {APP}; a.s = {{...a.s, disks: [{{mount: '/', total: 100, used: 95, percent: 95}}], power: {{scheduled: null, reboot_required: true}}}} }})()")
        await b.until(f"{seen('.probs .entry b')}.map(x => x.textContent).join() === '/ is almost full,Restart required'")
        assert await b.js(f"{seen('.probs a')}.map(x => x.getAttribute('href')).join()") == "#/power"
        await b.js(f"{APP}.user = {{...{APP}.user, role: 'viewer'}}; 0")
        await b.until(f"{seen('.probs .entry')}.length === 2 && !{seen('.probs a')}.length")
        await b.js(f"{APP}.user = {{...{APP}.user, role: 'admin'}}; 0")
        # Live graphs: CPU, memory and network, each drawn from the collected values
        await b.js(f"{APP}.hist = {{ cpu: [10, 20, 30], ram: [40, 40, 41], rx: [1e6, 2e6, 1e6], tx: [1e5, 2e5, 1e5] }}; 0")
        await b.until(f"{seen('.now-g')}.map(x => [...x.querySelectorAll('path')].filter(p => p.getAttribute('d')).length).join() === '1,1,2'")
        # Drives: usable free space without the blocks reserved for root; /boot only once it fills up
        await b.js(f"{APP}.s = {{ ...{APP}.s, disks: [{{ mount: '/', total: 100 * 2**30, used: 50 * 2**30, percent: 62.5 }}, {{ mount: '/boot', total: 2**30, used: 2**28, percent: 25 }}] }}; 0")
        await b.until(f"{seen('.drive')}.map(x => x.querySelector('.drive-n b').textContent + ' ' + x.querySelector('.drive-f').textContent).join() === 'System 30.0 GB free'")
        await b.js(f"{APP}.s = {{ ...{APP}.s, disks: [{{ mount: '/boot', total: 2**30, used: 0.8 * 2**30, percent: 80 }}] }}; 0")
        await b.until(f"{seen('.drive .drive-f.warn')}.length === 1")
        # Temperature: one reading per device with a readable name
        await b.js(f"{APP}.s = {{ ...{APP}.s, temps: [{{ label: 'coretemp Package id 0', current: 44 }}, {{ label: 'coretemp Core 0', current: 41 }}, {{ label: 'nouveau', current: 47 }}] }}; 0")
        await b.until(f"{seen('.v-i > span')}.map(x => x.textContent.replace(/[^0-9]/g, '')).join() === '44,47'")
        # Favourites: above the graphs, and a stopped one starts from there
        await b.js(f'''(() => {{ const a = {APP}, api = a.api; window.__post = '';
            a.api = function (p, m, ...r) {{ if (m !== 'POST') return api.call(this, p, m, ...r); window.__post = p; a.api = api; return Promise.resolve({{ ok: true, data: {{ ok: true, state: 'active' }} }}) }};
            a.svcs = a.svcs.map(x => ({{ ...x, fav: true, state: 'inactive', protected: false }})) }})()''')
        await b.until(f"{seen('.fav button')}.length > 0 && document.querySelector('.favs').getBoundingClientRect().top < document.querySelector('.now').getBoundingClientRect().top")
        name = await b.js(f"{seen('.fav b')}[0].textContent")
        # States are words, never coloured dots
        assert await b.js(f"document.querySelectorAll('.dot').length === 0 && {seen('.fav-n > span')}.every(x => x.textContent.trim())")
        await b.js(f"{seen('.fav button')}[0].click()")
        await b.until(f"window.__post === '/api/services/{name}.service/start'")
        # Connection: silent while it works, visible when it is gone
        assert not await b.js(f"{seen('.ph-t .b')}.length")
        await b.js(f"{APP}.lost = true")
        await b.until(f"{seen('.ph-t .b')}.map(x => x.textContent).join() === 'Disconnected'")
        await b.js(f"{APP}.lost = false")
        # Files: the row has one button, its menu has download and sharing
        await b.js(f"location.hash = '#/files/' + encodeURIComponent({json.dumps(str(STORAGE / 'e2e'))})")
        row = "[...document.querySelectorAll('table.ft tbody tr')].find(x => x.textContent.includes('notiz.txt'))"
        await b.until(f"!!{row}")
        assert await b.js(f"{row}.querySelectorAll('.cell-acts button').length") == 1
        entry = "[...document.querySelectorAll('.pop.ctx button')].find(x => x.offsetParent && x.textContent.trim() === '{}')"
        await b.js(f"{row}.querySelector('.cell-acts button').click()")
        await b.until(f"!!{entry.format('Share file')} && !!document.activeElement.closest('.pop.ctx')")
        assert await b.js("document.querySelectorAll('.pop.ctx button:not([role=menuitemcheckbox]) svg').length") == 0
        await b.js(f"{entry.format('Share file')}.click()")
        await b.until(f"{APP}.dlg.kind === 'link'")
        await b.js(f"{APP}.dlg = {{ kind: null }}")
        await b.js(f"window.got = null; {APP}.fDownload = e => {{ window.got = e.name }}; {row}.querySelector('.cell-acts button').click()")
        await b.until(f"!!{entry.format('Download')}")
        await b.js(f"{entry.format('Download')}.click()")
        await b.until("window.got === 'notiz.txt'")
        # Transfers: the bar opens the list
        await b.js(f"{APP}.tx.items = [{{ id: 'x', type: 'up', name: 'film.mkv', state: 'run', size: 200, loaded: 84, count: 1, done: 0, skipped: 0, speed: 0, errors: [] }}]; 0")
        await b.until(f"{seen('.tx-bar')}.length === 1 && document.querySelector('.tx-bar').textContent.includes('1 active · 42 %')")
        await b.js("document.querySelector('.tx-bar').click()")
        await b.until(f"{seen('.tx-panel .tx-name')}.map(x => x.textContent).join() === 'film.mkv'")
        await b.js(f"{APP}.tx.items = []; 0")
        return b.problems


def test_overview_files_and_transfers(server):
    script_helpers()
    problems = asyncio.run(overview_files_transfers(server))
    assert not problems, "Problems in the browser:\n" + "\n".join(dict.fromkeys(problems))


DEMO = """(() => { const a = %s, GB = 1024 ** 3, t0 = Date.now() / 1000 - 86400, w = (k, n) => ((k * 7919) %% 97) / 97 * n;
  a.disconnect(); clearInterval(a._poll); clearInterval(a._hpoll);
  a.serverName = 'homeserver';
  a.s = { ...a.s, hostname: 'homeserver', uptime: 1988000, load: [0.94, 0.81, 0.77], power: { scheduled: null, reboot_required: false },
    cpu: { percent: 15, cores: 8, per_core: [18, 3, 14, 27, 9, 4, 21, 24], freq: 3400, model: 'Intel Core i5-10400' },
    ram: { total: 32 * GB, used: 11.6 * GB, percent: 36, available: 20.4 * GB, cached: 9.1 * GB, swap_total: 4 * GB, swap_used: 0.08 * GB, swap_percent: 2 },
    disks: [{ mount: '/', total: 234 * GB, used: 98 * GB, percent: 42 }, { mount: '/mnt/media', total: 3700 * GB, used: 2450 * GB, percent: 66 }],
    net: { rx_bps: 1.6e6, tx_bps: 5.2e5 }, io: { read_bps: 2.1e6, write_bps: 4.4e5 }, temps: [{ label: 'coretemp Package id 0', current: 44 }, { label: 'coretemp Core 0', current: 41 }, { label: 'nouveau', current: 47 }, { label: 'nvme Composite', current: 38 }],
    info: { os: 'Debian GNU/Linux 12 (bookworm)', kernel: '6.1.0-28-amd64', arch: 'x86_64', boot: Date.now() / 1000 - 1988000, ips: ['eno1: 192.168.1.10'], procs: 214, users: ['admin'] },
    procs: [['jellyfin', 'jellyfin', 6.2, 4.1], ['postgres', 'postgres', 2.4, 2.2], ['smbd', 'root', 1.1, 0.4], ['nginx', 'www-data', 0.6, 0.2], ['sshd', 'root', 0.1, 0.1]].map((p, i) => ({ pid: 900 + i * 37, name: p[0], user: p[1], cpu: p[2], mem: p[3] })) };
  a.hist = { cpu: [], ram: [], rx: [], tx: [] };
  for (let k = 0; k < 60; k++) { a.hist.cpu.push(12 + w(k, 9) + (k > 22 && k < 31 ? 34 : 0)); a.hist.ram.push(35 + w(k, 2)); a.hist.rx.push(1.1e6 + w(k, 9e5)); a.hist.tx.push(3e5 + w(k + 4, 3e5)) }
  a.svcs = a.svcs.filter(x => x.state !== 'failed').map(x => ({ ...x, fav: true }));
  a.svcs.push(...[['jellyfin', 'Media server', 'active'], ['minecraft', 'Game server', 'inactive']].map(x => ({ ...a.svcs[0], name: x[0] + '.service', label: x[1], state: x[2], fav: true, protected: false, can_stop: true })));
  a.hx.data = { points: Array.from({ length: 144 }, (_, k) => [t0 + k * 600, 13 + w(k, 7) + (k > 60 && k < 75 ? 38 : 0), 35 + w(k + 5, 4), 42 + w(k + 9, 5), k > 60 && k < 75 ? 9e6 : 8e4 + w(k, 4e4), 3e4 + w(k + 3, 3e4)]) };
})()""" % APP


async def gallery(base, out, theme):
    """Every page, light and dark, desktop and phone. Only for looking at: SM_TEST_SHOTS=<folder> tests/run.sh -k screenshots"""
    async def shot(name, w, h):
        await b.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=w < 600)
        await asyncio.sleep(0.25)
        (out / f"{name}.png").write_bytes(base64.b64decode((await b.cmd("Page.captureScreenshot", format="png"))["data"]))

    async with session(base) as b:
        await sign_in(b)
        for page in PAGES:
            await b.js(f"location.hash = '#/{page}'")
            await b.until(f"{APP}.view === '{page}'")
            await asyncio.sleep(0.8)
            await b.js(DEMO)
            await b.js(f"document.documentElement.dataset.theme = '{theme}'")
            await shot(f"{page}-{theme}", 1440, 1500 if page == "overview" else 900)
            await shot(f"{page}-{theme}-phone", 390, 2200 if page == "overview" else 1000)


@pytest.mark.skipif(not os.environ.get("SM_TEST_SHOTS"), reason="only with SM_TEST_SHOTS=<folder>")
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_screenshots(server, theme):
    script_helpers()
    out = Path(os.environ["SM_TEST_SHOTS"])
    out.mkdir(parents=True, exist_ok=True)
    asyncio.run(gallery(server, out, theme))


def test_every_page_in_the_browser(server, tmp_path):
    script_helpers()
    out = Path(os.environ.get("SM_TEST_SHOTS") or tmp_path)
    out.mkdir(parents=True, exist_ok=True)
    problems = asyncio.run(scenario(server, out))
    ignore = ("/ws/vm/", "WebSocket connection to")
    problems = [p for p in problems if not any(i in p for i in ignore)]
    assert not problems, "Problems in the browser:\n" + "\n".join(dict.fromkeys(problems))


# Loading: what the pages show while answers are late, missing or wrong
NET = r"""(() => { const f = window.fetch; window.__net = sessionStorage.net || ''; window.__posts = 0; window.__shift = [];
  window.fetch = async (u, o) => { const p = String(u), me = p.includes('/auth/me');
    if ((o || {}).method === 'POST') window.__posts++;
    if (!p.startsWith('/api/')) return f(u, o);
    if (window.__net === 'down') throw new TypeError('no connection');
    if (window.__net === 'slow' && me) while (!window.__go) await new Promise(r => setTimeout(r, 20));   // the test decides when the sign-in is known
    else if (window.__net === 'slow') await new Promise(r => setTimeout(r, 900 + p.split('?')[0].length * 13));
    if (window.__net === 'fail' && !me) return new Response('{"detail":"broken"}', { status: 502, headers: { 'Content-Type': 'application/json' } });
    return f(u, o) };
  new PerformanceObserver(l => l.getEntries().forEach(e => window.__shift.push({ v: e.value, t: Math.round(e.startTime), n: e.sources.slice(0, 3).map(s => ((s.node || {}).className || (s.node || {}).tagName) + ' y' + Math.round(s.previousRect.y) + '>' + Math.round(s.currentRect.y)) }))).observe({ type: 'layout-shift', buffered: true });
})()"""
VISIBLE = "(s => [...document.querySelectorAll(s)].filter(e => e.checkVisibility()).length)"
READY = f"typeof Alpine !== 'undefined' && !!{APP}.user && {VISIBLE}('.app .page-head h1') === 1"
FRAME = "JSON.stringify(['.nav a', '.nav a.active', '.page-head h1', '.page-head ~ * .card, .page-head ~ .card'].map(s => { const e = [...document.querySelectorAll(s)].find(x => x.checkVisibility()); return e && Math.round(e.getBoundingClientRect().y) }))"


@contextlib.asynccontextmanager
async def prepared(base, w):
    async with session(base) as b:
        await sign_in(b)
        await b.cmd("Emulation.setDeviceMetricsOverride", width=w, height=900, deviceScaleFactor=1, mobile=w < 600)
        for page in PAGES:                     # first visit: remembers the sizes
            await b.js(f"location.hash = '#/{page}'")
            await asyncio.sleep(1.2)
        await b.cmd("Page.addScriptToEvaluateOnNewDocument", source=NET)
        yield b


async def reopen(b, page, net):
    await b.js(f"sessionStorage.net = {json.dumps(net)}; location.hash = '#/{page}'")
    await b.cmd("Page.reload")
    await b.until("typeof window.__net === 'string' && document.readyState === 'complete'")


@pytest.mark.parametrize("w", [1440, 390])
def test_slow_answers_do_not_move_the_page(server, w):
    async def run():
        async with prepared(server, w) as b:
            for page in PAGES:
                await reopen(b, page, "slow")
                assert await b.js("!!document.querySelector('.boot .page-head')"), f"{page}: blank first paint"
                boot = json.loads(await b.js(FRAME))
                await b.js("window.__go = 1; 0")
                await b.until(READY)
                await asyncio.sleep(0.15)
                assert json.loads(await b.js(FRAME))[:3] == boot[:3], f"{page}: first paint and page differ"
                if page not in ("power", "terminal"):
                    assert await b.js(f"{VISIBLE}('.skels') > 0"), f"{page}: no placeholder while loading"
                assert await b.js(f"{VISIBLE}('.page .empty')") == 0, f"{page}: empty state while loading"
                await asyncio.sleep(2)
                assert await b.js(f"{VISIBLE}('.skels')") == 0, f"{page}: placeholder stays"
                moved = json.loads(await b.js("JSON.stringify(window.__shift)"))
                assert sum(m["v"] for m in moved) < 0.01, f"{page} at {w}px moved: {moved}"
    script_helpers()
    asyncio.run(run())


def test_failed_requests_can_be_repeated(server):
    async def run():
        async with prepared(server, 1440) as b:
            for page in [p for p in PAGES if p != "power"]:
                await reopen(b, page, "fail")
                await b.until(READY)
                again = "[...document.querySelectorAll('.page button')].filter(e => e.checkVisibility() && e.textContent === 'Try again')"
                await b.until(f"{again}.length > 0")
                assert await b.js(f"{VISIBLE}('.skels')") == 0, f"{page}: placeholder next to the error"
                await b.js(f"window.__net = ''; {again}.forEach(e => e.click()); 0")
                await b.until(f"{again}.length === 0")
    script_helpers()
    asyncio.run(run())


def test_unreachable_server_and_sign_out(server):
    async def run():
        async with prepared(server, 1440) as b:
            await reopen(b, "users", "down")
            await b.until("document.querySelector('.boot').innerText.includes('Server not reachable')")
            assert await b.js(f"{VISIBLE}('.login')") == 0      # not signed out, just no answer
            await b.js("window.__net = ''; 0")
            await b.until(READY, 12)
            await b.until(f"!!{APP}.users")
            assert await b.js("!document.querySelector('.boot')")
            # a second click while the first one is on its way sends nothing
            await b.js(f"(() => {{ const a = {APP}; a.openUser(); a.f.username = 'twice'; a.f.password = 'long-enough-1'; a.f.password2 = 'long-enough-1'; window.__net = 'slow'; window.__posts = 0; a.saveUser(); a.saveUser(); }})()")
            assert await b.js("window.__posts") == 1
            assert await b.js(f"{APP}.saving")
            # answers that arrive after signing out belong to nobody
            await b.js(f"(() => {{ const a = {APP}; a.loadServices(); a.logout(); }})()")
            await b.until(f"!{APP}.user")
            await asyncio.sleep(1.6)
            assert await b.js(f"!{APP}.svcs && !{APP}.users && !localStorage.shell")
    script_helpers()
    asyncio.run(run())
