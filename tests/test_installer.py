"""install.sh and its terminal interface. The interface is driven by Textual's test pilot with a fake engine. The real
script also runs completely in a sandbox copy: paths redirected into a temporary folder, system commands replaced."""
import asyncio, fcntl, grp, json, os, pty, pwd, re, select, shutil, sqlite3, stat, struct, subprocess, sys, termios, time
import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "installer"))
import checks  # noqa: E402
import ui  # noqa: E402

PW = "my-Secret pass#1"


def test_folder_checks(tmp_path):
    (tmp_path / "link").symlink_to("/etc")
    for bad in ("", "media", "/", "/etc", "/etc/ssh", "/usr/share", "/var", "/nowhere/x", "/a:b", str(tmp_path / "link")):
        assert checks.folder_problem(bad), bad
    assert checks.folder_problem(str(tmp_path)) is None


def test_ip_and_password_checks():
    for bad in ("", "abc", "1.2.3", "127.0.0.1", "0.0.0.0", "224.0.0.1", "fe80::1"):
        assert checks.ip_problem(bad), bad
    assert checks.ip_problem(" 192.168.1.10 ") is None
    assert checks.password_problem("short", "short") and checks.password_problem(PW, PW + "x") and checks.password_problem("a" * 11 + "\n", "a" * 11 + "\n")
    assert checks.password_problem(PW, PW) is None


def test_steps_match_the_script():
    assert re.findall(r"\bphase ([a-z]+)\b", (ROOT / "install.sh").read_text()) == [p[0] for p in ui.PHASES]


def probe(tmp, first=True, **kw):
    (tmp / "files").mkdir(exist_ok=True)
    feats = [("shares", True, ["samba"]), ("drives", True, []), ("firewall", True, []), ("vms", False, ["libvirt-clients"] * 1), ("tunnel", False, [])]
    return {"features": [{"id": i, "label": i, "on": on, "packages": p} for i, on, p in feats], "addresses": [{"ip": "192.168.1.10", "dev": "eno1"}],
            "base": ["docker.io"] if first else [], "roots": [str(tmp / "files")], "compose_missing": False, "code_missing": True, "kvm_missing": False,
            "ip": "192.168.1.10", "home": str(tmp / "home"), "project": str(tmp), "home_access": True, "first_install": first,
            "service_user": "dashboard", "service_default": "dashboard", "owner": "max", **kw}


def make(tmp, p, script="", **kw):
    run = tmp / "run"
    run.mkdir(exist_ok=True)
    (tmp / "engine.sh").write_text(f"R={run}\nev() {{ printf '%s\\t%s\\t%s\\n' \"$EPOCHSECONDS\" \"$1\" \"$2\" >> $R/events; }}\n"
                                   f"env | grep -E '^(SM_|FILES_)' > {tmp}/env; cat $R/password > {tmp}/pw 2>/dev/null; rm -f $R/password\n" + script)
    return ui.Installer(run, tmp / "log", tmp / "lock", tmp / "engine.sh", probe=p, **kw)


def drive(app, steps, size=(80, 24)):
    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await steps(pilot)
    asyncio.run(go())


async def finished(app, pilot, timeout=10):
    t = time.time()
    while app.outcome is None and time.time() - t < timeout:
        await pilot.pause(0.1)
    assert app.outcome, app.log_tail(20)


def error(app):
    return str(app.screen.query_one("#error").render())


def test_first_install(tmp_path, capsys):
    extra = tmp_path / "media"
    extra.mkdir()
    app = make(tmp_path, probe(tmp_path), "ev start packages; ev warn 'Careful'; ev start web; echo 'Login: admin / x' > $R/result; ev end")

    async def steps(p):
        assert isinstance(app.screen, ui.Features)
        await p.press("down", "down", "down", "space")
        await p.press("enter"); await p.pause()
        assert isinstance(app.screen, ui.Files)
        await p.press(*"/etc", "enter")
        assert "system folder" in error(app) and len(app.answers.roots) == 1
        await p.press(*["backspace"] * 4, *str(extra), "enter")
        assert app.answers.roots == [str(tmp_path / "files"), str(extra)] and not error(app)
        app.screen.query_one("#home").focus()
        await p.press("space", "enter"); await p.pause()
        assert isinstance(app.screen, ui.Access)
        app.screen.query_one("#other").focus()
        await p.press("space", *"300.1.1.1", "enter")
        assert "IPv4" in error(app)
        await p.press(*["backspace"] * 9, *"10.0.0.5")
        app.screen.query_one("#own").focus()
        await p.press("space", *"short", "enter", "enter")
        assert "10 to 128" in error(app)
        app.screen.query_one("#pw1").value = PW
        app.screen.query_one("#pw2").value = PW + "x"
        app.screen.query_one("#pw2").focus()
        await p.press("enter")
        assert "match" in error(app)
        await p.press("end", "backspace", "enter"); await p.pause()
        assert isinstance(app.screen, ui.Review)
        shown = " ".join(str(w.render()) for w in app.screen.query(".v"))
        assert "Virtual machines" in shown and "docker.io" in shown and "libvirt-clients" in shown and "10.0.0.5" in shown and PW not in shown
        await p.press("escape"); await p.pause()
        assert isinstance(app.screen, ui.Access) and app.screen.query_one("#pw1").value == PW
        app.screen.query_one("#pw2").focus()
        await p.press("enter"); await p.pause()
        await p.press("enter")
        await finished(app, p)

    drive(app, steps)
    env = dict(l.split("=", 1) for l in (tmp_path / "env").read_text().splitlines())
    assert env["SM_FEATURES"] == "shares,drives,firewall,vms" and env["FILES_HOME_ACCESS"] == "0" and env["SM_IP"] == "10.0.0.5"
    assert env["FILES_ROOTS"] == f"{tmp_path}/files:{extra}"
    assert (tmp_path / "pw").read_text() == PW and PW not in (tmp_path / "env").read_text() + (tmp_path / "log").read_text()
    assert not (tmp_path / "run/password").exists() and stat.S_IMODE((tmp_path / "log").stat().st_mode) == 0o600
    assert ui.report(app) == 0
    out = capsys.readouterr().out
    assert "Warning: Careful" in out and "Login: admin / x" in out


def test_update_is_one_key(tmp_path):
    app = make(tmp_path, probe(tmp_path, first=False), "ev start packages; ev end")

    async def steps(p):
        assert isinstance(app.screen, ui.Review) and "Password" not in " ".join(str(w.render()) for w in app.screen.query(".k"))
        await p.press("enter")
        await finished(app, p)
    drive(app, steps)
    assert app.outcome[0] == "end" and (tmp_path / "pw").read_text() == ""


def test_change_settings_and_cancel(tmp_path, capsys):
    app = make(tmp_path, probe(tmp_path, first=False))

    async def steps(p):
        await p.press("right", "enter"); await p.pause()
        assert isinstance(app.screen, ui.Features)
        await p.press("enter"); await p.pause()
        app.screen.query_one(ui.Folder).focus()
        await p.press("delete", "enter")
        assert "at least one" in error(app)
        await p.press("escape"); await p.pause()
        await p.press("escape")
    drive(app, steps)
    assert app.proc is None and ui.report(app) == 130 and "Cancelled" in capsys.readouterr().out


def test_account_that_runs_the_dashboard(tmp_path):
    app = make(tmp_path, probe(tmp_path), "ev start packages; ev end")

    async def steps(p):
        await p.press("enter"); await p.pause()
        picks = [c for c in app.screen.query(ui.Choice) if c.group == "user"]
        assert [(c.value, c.on) for c in picks] == [("dashboard", True), ("max", False)]
        picks[1].focus()
        await p.press("space"); await p.pause()
        assert app.screen.query_one("#home").display is False and "runs as max" in str(app.screen.query_one("#homenote").render())
        assert "root helpers" in str(app.screen.query_one("#usernote").render())
        await p.press("enter"); await p.pause()
        await p.press("enter"); await p.pause()
        assert isinstance(app.screen, ui.Review) and "max" in [str(w.render()) for w in app.screen.query(".v")]
        await p.press("enter")
        await finished(app, p)
    drive(app, steps)
    assert "SM_USER=max" in (tmp_path / "env").read_text()
    assert ui.Answers(probe(tmp_path, owner="")).accounts() == ["dashboard"]
    assert ui.Answers(probe(tmp_path, service_user="eva")).accounts() == ["dashboard", "max", "eva"]


def test_home_inside_a_storage_folder(tmp_path):
    (tmp_path / "home").mkdir()
    app = make(tmp_path, probe(tmp_path, roots=[str(tmp_path)]))

    async def steps(p):
        await p.press("enter"); await p.pause()
        assert app.screen.query_one("#home").display is False and "already part" in str(app.screen.query_one("#homenote").render())
    drive(app, steps)


def test_saved_folder_that_is_gone(tmp_path):
    app = make(tmp_path, probe(tmp_path, first=False, roots=["/gone/media"]))

    async def steps(p):
        assert "/gone/media" in error(app)
        await p.press("enter"); await p.pause()
        assert isinstance(app.screen, ui.Files) and app.proc is None
    drive(app, steps)


@pytest.mark.parametrize("script,text", [("ev start packages; ev start python; echo 'pip: no network'; ev fail 'Python environment'; exit 1", "Failed: Python environment"),
                                         ("ev start packages; echo 'pip: no network'; exit 1", "Failed: Packages")])
def test_failure(tmp_path, capsys, script, text):
    app = make(tmp_path, probe(tmp_path, first=False), script)

    async def steps(p):
        await p.press("enter")
        await finished(app, p)
    drive(app, steps)
    assert ui.report(app) == 1
    out = capsys.readouterr().out
    assert text in out and "pip: no network" in out and str(tmp_path / "log") in out


def test_stop_waits_for_the_step(tmp_path, capsys):
    app = make(tmp_path, probe(tmp_path, first=False), "ev start packages; while [ ! -e $R/stop ]; do sleep .1; done; sleep .3; echo finished-step; ev stopped; exit 130")

    async def steps(p):
        await p.press("enter"); await p.pause(0.5)
        await p.press("ctrl+c"); await p.pause(0.1)
        assert app.screen.stopping and app.outcome is None
        await finished(app, p)
    drive(app, steps)
    assert ui.report(app) == 130 and "finished-step" in (tmp_path / "log").read_text()


def test_attach_to_a_running_installation(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "events").write_text(f"{int(time.time()) - 5}\tstart\tpackages\n")
    app = ui.Installer(run, tmp_path / "log", tmp_path / "lock", "unused", attach=True)
    with open(tmp_path / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        async def steps(p):
            await p.pause(1)
            assert app.outcome is None and "Packages" in str(app.screen.query_one("#steps").render())
            with open(run / "events", "a") as f:
                f.write(f"{int(time.time())}\tend\t\n")
            await finished(app, p)
        drive(app, steps)
    assert app.outcome[0] == "end"


@pytest.mark.parametrize("size", [(80, 24), (120, 40), (50, 16)])
def test_pages_fit(tmp_path, size):
    app = make(tmp_path, probe(tmp_path, roots=[str(tmp_path / "files")] * 9))

    async def steps(p):
        for i in range(4):
            app.show_page(i); await p.pause()
            for w in ("#buttons", "#keys"):
                r = app.screen.query_one(w).region
                assert r.height == 1 and r.bottom <= size[1], (i, w, r)
    drive(app, steps, size)


STUBS = {
    "id": 'if [ "$*" = -u ]; then echo 0; else exec /usr/bin/id "$@"; fi',
    "sudo": '[ "$1" = -u ] && shift 2; exec "$@"',
    "install": 'a=(); while [ $# -gt 0 ]; do case "$1" in -o|-g) shift ;; *) a+=("$1") ;; esac; shift; done; exec /usr/bin/install "${a[@]}"',
    "setfacl": 'for x in "$@"; do case "$x" in "$SBX"*) ;; /*) exit 0 ;; esac; done; exec /usr/bin/setfacl "$@"',
    "getent": 'echo "me:x:1:1::$SBX/home:/bin/bash"',
    "docker": 'case "$*" in "compose cp"*) echo cert > "${@: -1}" ;; esac',
    "systemctl": 'case "$*" in *is-active*) exit 0 ;; esac',
    "journalctl": "echo 'FIRST START - admin login: admin / generated-pw  (shown only this once)'",
    "ufw": "echo 'Status: inactive'", "openssl": "echo 'sha256 Fingerprint=AA:BB'",
    **{c: "" for c in ("apt-get", "apt-cache", "useradd", "usermod", "chown", "visudo", "smbd", "mount.ntfs-3g", "mkfs.exfat", "sleep")},
}


@pytest.fixture
def box(tmp_path):
    if os.getuid() == 0 or not shutil.which("setfacl"):
        pytest.skip("needs a normal user and ACL tools")
    sbx = tmp_path / "sbx"
    proj = sbx / "home/files/sm"
    for d in ("bin", "etc/systemd/system", "run/lock", "var/lib", "var/log", "var/cache", "usr/local/sbin", "media", "home/.ssh", "home/docs", "home/files/data"):
        (sbx / d).mkdir(parents=True, exist_ok=True)
    (sbx / "home/.ssh/key").write_text("k"); (sbx / "home/docs/a").write_text("a"); (sbx / "home/files/data/b").write_text("b")
    (sbx / "home/docs/link").symlink_to(sbx / "home/files/data/b")
    (sbx / "home").chmod(0o750)
    if subprocess.run(["/usr/bin/setfacl", "-m", "u:nobody:r", str(sbx / "bin")], capture_output=True).returncode:
        pytest.skip("no ACL support here")
    shutil.copytree(ROOT / "installer", proj / "installer", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "backend/app", proj / "backend/app", ignore=shutil.ignore_patterns("__pycache__"))
    (proj / "frontend").mkdir()
    for f in ("backend/requirements.txt", "server-management.service", "server-management-code-tunnel.service", "docker-compose.yml", "Caddyfile.in"):
        shutil.copy(ROOT / f, proj / f)
    (proj / "frontend/index.html").write_text("x"); (proj / "backend/gen_sudoers.py").write_text("")
    venv = proj / "backend/venv/bin"
    venv.mkdir(parents=True)
    files = {venv / "python": f'#!/bin/bash\nexec {sys.executable} "$@"\n', venv / "pip": "#!/bin/bash\n"}
    files |= {proj / "backend" / f"sm-{h}": "#!/bin/bash\necho '{\"message\": \"ok\"}'\n" for h in ("systemctl", "power", "admin", "share", "drive", "fw")}
    files |= {sbx / "bin" / n: f'#!/bin/bash\necho "{n} $*" >> {sbx}/calls\n{body}\n' for n, body in STUBS.items()}
    text = (ROOT / "install.sh").read_text().replace("SVC_DEFAULT=dashboard", "SVC_DEFAULT=nobody").replace("os.chown(path, 0, 0)", "0")
    text = re.sub(r"(?<![\w@}/])/(etc/server-management|etc/systemd/system|var/(?:lib|log|cache)/|run/|usr/local/sbin|media/usb)", rf"{sbx}/\1", text)
    files[proj / "install.sh"] = text
    for p, t in files.items():
        p.write_text(t); p.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SM_", "FILES_", "ADMIN_", "JWT_"))}
    env |= {"PATH": f"{sbx}/bin:{os.environ['PATH']}", "SBX": str(sbx), "SM_IP": "192.168.1.10", "TERM": "xterm-256color"}

    class Box:
        root, project, run_dir = sbx, proj, sbx / "run/server-management-install"

        def sh(self, *args, **extra):
            return subprocess.run(["bash", str(proj / "install.sh"), *args], env=env | extra, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

        def engine(self, password="", **extra):
            shutil.rmtree(self.run_dir, ignore_errors=True)
            self.run_dir.mkdir()
            if password:
                (self.run_dir / "password").write_text(password)
            p = self.sh("--engine", **{"SM_FEATURES": "shares,drives,firewall"} | extra)
            return p, [l.split("\t")[1:] for l in (self.run_dir / "events").read_text().splitlines()]

        def acl(self, path):
            return subprocess.run(["getfacl", "-p", str(sbx / path)], capture_output=True, text=True).stdout
    Box.env = env
    return Box()


def test_probe(box):
    p = box.sh("--probe", SM_IP="")
    assert p.returncode == 0, p.stderr
    d = json.loads(p.stdout)
    assert [f["id"] for f in d["features"]] == ["shares", "drives", "firewall", "vms", "tunnel"]
    assert d["first_install"] is True and d["home_access"] is True and d["roots"] == [str(box.root / "home/files")] and d["home"] == str(box.root / "home")
    assert next(f for f in d["features"] if f["id"] == "shares") == {"id": "shares", "label": "Network shares (Samba)", "on": True, "packages": []}
    assert not (box.root / "etc/server-management").exists()


def test_engine_first_install_with_own_password(box):
    p, ev = box.engine(PW)
    assert p.returncode == 0, p.stdout + p.stderr
    assert [e[1] for e in ev if e[0] == "start"] == [i for i, _, f in ui.PHASES if f != "tunnel"] and ev[-1][0] == "end", ev
    result = (box.run_dir / "result").read_text()
    assert "https://192.168.1.10" in result and "the password you chose" in result and "generated-pw" not in result
    with sqlite3.connect(box.root / "var/lib/server-management/app.db") as db:
        (user, pw_hash), = db.execute("SELECT username,pw_hash FROM users").fetchall()
    from argon2 import PasswordHasher
    assert user == "admin" and PasswordHasher().verify(pw_hash, PW)
    assert PW not in p.stdout + p.stderr + result
    for f in box.root.rglob("*"):
        if f.is_file() and not f.is_symlink():
            assert PW.encode() not in f.read_bytes(), f
    assert "Root helpers" in p.stdout and (box.root / "usr/local/sbin/sm-fw").exists()
    p, ev = box.engine()
    assert p.returncode == 0 and (box.run_dir / "result").read_text() == "Server Management is up to date: https://192.168.1.10\n"


@pytest.mark.parametrize("rule, hint", [
    ("22/tcp                     ALLOW IN    Anywhere", True),
    ("443/udp                    ALLOW IN    Anywhere", True),
    ("443/tcp                    DENY IN     Anywhere", True),
    ("Anywhere                   ALLOW IN    203.0.113.7", True),
    ("80,443/tcp                 ALLOW IN    192.168.1.0/24", False),
    ("443                        LIMIT IN    Anywhere", False),
    ("400:500/tcp                ALLOW IN    Anywhere", False),
    ("Anywhere                   ALLOW IN    192.168.1.0/24", False),
    ("Default: allow (incoming), allow (outgoing)", False),
])
def test_firewall_hint_only_if_the_dashboard_is_blocked(box, rule, hint):
    src = (ROOT / "install.sh").read_text()
    body = src[src.index("web_port_open() {"):src.index('if [ "$MODE" = engine ]; then  # shown by')]
    (box.root / "bin/ufw").write_text(f"#!/bin/bash\necho 'Status: active'; echo 'Default: deny (incoming), allow (outgoing)'; echo '{rule}'\n")
    p = subprocess.run(["bash", "-c", "set -euo pipefail\nIP=192.168.1.10 LAN=192.168.1.0/24 FIRST_INSTALL=0 ADMIN_PW= SWITCH=0\n" + body + "summary"], env=box.env, capture_output=True, text=True)
    assert p.returncode == 0 and ("sudo ufw allow" in p.stdout) is hint, p.stdout + p.stderr


def test_engine_generated_password_not_in_the_log(box):
    p, _ = box.engine()
    assert p.returncode == 0 and "generated-pw" in (box.run_dir / "result").read_text() and "generated-pw" not in p.stdout + p.stderr


def test_home_access_is_taken_back_and_remembered(box):
    assert box.engine()[0].returncode == 0
    assert "user:nobody:rw" in box.acl("home/docs/a") and "nobody" not in box.acl("home/.ssh/key") and "user:nobody:rw" in box.acl("home/files/data/b")
    p, _ = box.engine(FILES_HOME_ACCESS="0")
    assert p.returncode == 0, p.stderr
    for f in ("home/docs", "home/docs/a", "home/.ssh/key"):
        assert "nobody" not in box.acl(f), f
    assert "user:nobody:rw" in box.acl("home/files/data/b") and "user:nobody:r-x" in box.acl("home/files/sm/install.sh")
    assert "user:nobody:--x" in box.acl("home") and "default:user:nobody" not in box.acl("home")
    assert json.loads((box.root / "etc/server-management/install.json").read_text())["home_access"] is False
    assert box.engine()[0].returncode == 0 and "nobody" not in box.acl("home/docs/a")
    assert box.engine(FILES_HOME_ACCESS="1")[0].returncode == 0 and "user:nobody:rw" in box.acl("home/docs/a")


ME = pwd.getpwuid(os.getuid()).pw_name


def installed(box):
    etc = box.root / "etc"
    unit = (etc / "systemd/system/server-management.service").read_text()
    return (re.search(r"^User=(.*)", unit, re.M)[1], re.search(r"^Group=(.*)", unit, re.M)[1],
            json.loads((etc / "server-management/install.json").read_text())["service_user"],
            json.loads((etc / "server-management/files.json").read_text())["exclude"])


def test_existing_account_instead_of_the_separate_user(box):
    (box.root / "calls").write_text("")
    p, _ = box.engine(SM_USER=ME)
    assert p.returncode == 0, p.stdout + p.stderr
    user, group, saved, exclude = installed(box)
    assert (user, group, saved) == (ME, grp.getgrgid(os.getgid()).gr_name, ME)
    for secret in (".ssh", ".gnupg", ".config/gh", ".bash_history"):
        assert str(box.root / "home" / secret) in exclude
    calls = (box.root / "calls").read_text()
    assert "useradd" not in calls and "usermod" not in calls and "nobody" not in box.acl("home/docs/a")
    assert json.loads(box.sh("--probe").stdout)["service_user"] == ME
    assert box.engine()[0].returncode == 0 and installed(box)[0] == ME


def test_switching_the_account_and_back(box):
    assert box.engine(PW)[0].returncode == 0
    assert installed(box)[:3] == ("nobody", grp.getgrgid(pwd.getpwnam("nobody").pw_gid).gr_name, "nobody") and not any(".ssh" in x for x in installed(box)[3])
    data = box.root / "var/lib/server-management"
    db = (data / "app.db").read_bytes()
    for to, old in ((ME, "nobody"), ("nobody", ME)):
        (box.root / "calls").write_text("")
        p, _ = box.engine(SM_USER=to)
        assert p.returncode == 0, p.stdout + p.stderr
        calls = (box.root / "calls").read_text().splitlines()
        stop, own, start = (next(i for i, c in enumerate(calls) if c.startswith(x)) for x in ("systemctl stop server-management", "chown -R -h " + to, "systemctl restart server-management"))
        assert stop < own < start and installed(box)[0] == to and (data / "app.db").read_bytes() == db
        result = (box.run_dir / "result").read_text()
        assert f"now runs as {to}" in result and ("userdel -r nobody" in result) is (old == "nobody") and not any(c.startswith("userdel") for c in calls)
        for f in ("home/docs/a", "home/files/data/b", "home/files/sm/install.sh", "home"):
            assert ("nobody" in box.acl(f)) is (to == "nobody"), (to, f, box.acl(f))
        assert "nobody" not in box.acl("home/.ssh/key")
    assert box.engine()[0].returncode == 0 and "now runs as" not in (box.run_dir / "result").read_text()


@pytest.mark.parametrize("name", ["root", "daemon", "nosuchuser", "-c", "a b", "x;id"])
def test_refused_accounts(box, name):
    for p in (box.sh("--yes", SM_USER=name), box.sh("--probe", SM_USER=name)):
        assert p.returncode == 1 and "SM_USER:" in p.stderr, p.stderr
    assert not (box.root / "etc/server-management").exists()


def test_saved_account_that_is_gone(box):
    (box.root / "etc/server-management").mkdir()
    (box.root / "etc/server-management/install.json").write_text('{"service_user": "nosuchuser"}')
    p = box.sh("--probe")
    assert p.returncode == 0 and json.loads(p.stdout)["service_user"] == "nobody" and "does not exist" in p.stderr


def test_engine_refuses_system_folders(box):
    p, ev = box.engine(FILES_ROOTS="/usr/share", SM_FEATURES="")
    assert p.returncode != 0 and "system folder" in p.stderr and ev[-1][0] == "fail"


def test_engine_stop_and_lock(box):
    shutil.rmtree(box.run_dir, ignore_errors=True)
    box.run_dir.mkdir(); (box.run_dir / "stop").touch()
    p = box.sh("--engine")
    assert p.returncode == 130 and (box.run_dir / "events").read_text().split("\t")[1] == "stopped"
    assert not (box.root / "etc/server-management/features.json").exists()
    with open(box.root / "run/server-management-install.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        p = box.sh("--yes")
        assert p.returncode == 1 and "already running" in p.stderr


def test_without_terminal_and_options(box):
    p = box.sh(SM_FEATURES="shares")
    assert p.returncode == 0 and "==> Done" in p.stdout and "https://192.168.1.10" in p.stdout, p.stderr
    assert json.loads((box.root / "etc/server-management/features.json").read_text()) == {"shares": True, "drives": False, "firewall": False, "vms": False, "tunnel": False}
    assert box.sh("--yes").returncode == 0 and box.sh("--help").returncode == 0 and box.sh("--nope").returncode == 1


def in_terminal(box, keys, *args, timeout=25):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(box.project / "install.sh"), *args], box.env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    out, keys, t, mark = "", list(keys), time.time(), 0
    while time.time() - t < timeout:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            out += data.decode(errors="replace")
        if keys and keys[0][0] in out[mark:]:
            mark = len(out); time.sleep(0.4); os.write(fd, keys.pop(0)[1].encode())
    else:
        os.killpg(pid, 9)
        os.waitpid(pid, 0)
        raise AssertionError(f"still waiting for {keys[:1]} after {timeout}s:\n{out[-2500:]!r}")
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out


@pytest.fixture
def box_ui(box):
    v = box.root / "var/cache/server-management/installer-venv"
    (v / "bin").mkdir(parents=True)
    (v / "bin/python").write_text(f'#!/bin/bash\nexec {sys.executable} "$@"\n'); (v / "bin/python").chmod(0o755)
    shutil.copy(ROOT / "installer/requirements.txt", v / "requirements.txt")
    return box


def test_whole_way_in_a_terminal(box_ui):
    rc, out = in_terminal(box_ui, [("1 of 4", "\r"), ("2 of 4", "\r"), ("3 of 4", "\r"), ("4 of 4", "\r")])
    after = out.rsplit("\x1b[?1049l", 1)[-1]
    assert rc == 0 and "https://192.168.1.10" in after and "generated-pw" in after, out[-3000:]
    log = box_ui.root / "var/log/server-management-install.log"
    assert "==> Done" in log.read_text() and "generated-pw" not in log.read_text()
    (box_ui.root / "var/lib/server-management/app.db").write_text("x")
    rc, out = in_terminal(box_ui, [("Update", "\r")])
    assert rc == 0 and "generated-pw" not in out
    rc, out = in_terminal(box_ui, [("Update", "\x1b")])
    assert rc == 130 and "Cancelled." in out


def test_falls_back_to_plain_questions(box):
    (box.root / "bin/python3").write_text('#!/bin/bash\n[ "$1 $2" = "-m venv" ] && exit 1\nexec /usr/bin/python3 "$@"\n')
    (box.root / "bin/python3").chmod(0o755)
    rc, out = in_terminal(box, [("Set up Network shares", "n\r")] + [("Set up", "\r")] * 4 + [("Use the separate user", "n\r")])
    assert rc == 0 and "Continuing with plain questions" in out and "==> Done" in out, out[-3000:]
    assert json.loads((box.root / "etc/server-management/features.json").read_text())["shares"] is False
    assert installed(box)[0] == ME
