"""Shared test setup.

The app is pointed at a throw-away sandbox BEFORE it is imported: its own data folder, storage folders,
configuration files and fake root helpers (tests/fakes/fake_helper.py). No test calls sudo, systemctl,
virsh, ufw, samba or apt on the real machine.
"""
import json, os, pwd, shutil, stat, sys, tempfile
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FAKES = Path(__file__).resolve().parent / "fakes"
SANDBOX = Path(tempfile.mkdtemp(prefix="sm-tests-"))
DATA = SANDBOX / "data"
STORAGE = SANDBOX / "storage"
ADMIN_ONLY = SANDBOX / "adminonly"
SECRET = STORAGE / "secret"
BIN = SANDBOX / "bin"
FAKE_DIR = SANDBOX / "fake"
ISO_DIR = SANDBOX / "iso"
CONF = SANDBOX / "etc"
ADMIN_PW = "AdminPasswort123"
HELPERS = ("sm-admin", "sm-fw", "sm-share", "sm-drive", "sm-power", "sm-systemctl", "systemctl")

for d in (DATA, STORAGE, ADMIN_ONLY, SECRET, BIN, FAKE_DIR, ISO_DIR, CONF):
    d.mkdir(parents=True, exist_ok=True)

(BIN / "sudo").write_text('#!/bin/sh\n[ "$1" = -n ] && shift\nexec "$@"\n')
(BIN / "sudo").chmod(0o755)
# Like su: asks on the terminal, then runs a shell. SU_MODE=stubborn ignores the hang-up of the terminal.
(BIN / "su").write_text(f"""#!/bin/bash
echo "$*" >> {SANDBOX}/su-calls
printf 'Password: '
read -rs pw || exit 1
[ "$pw" = right ] || {{ echo; echo 'su: Authentication failure'; exit 1; }}
echo; echo "shell of $2"
[ ! -e {SANDBOX}/su-stubborn ] || {{ trap '' HUP; exec sleep 8; }}
exec /bin/bash --norc
""")
(BIN / "su").chmod(0o755)
helper = FAKES / "fake_helper.py"
helper.chmod(helper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
for h in HELPERS:
    (BIN / h).symlink_to(helper)

OWNER = pwd.getpwuid(os.getuid()).pw_name
(CONF / "files.json").write_text(json.dumps({
    "roots": [str(STORAGE)], "admin_roots": [str(ADMIN_ONLY)], "exclude": [str(SECRET)],
    "owner": OWNER, "hosts_allow": ["192.168.1.0/24"]}))
(CONF / "features.json").write_text(json.dumps({f: True for f in ("shares", "drives", "firewall", "vms", "tunnel")}))

os.environ.update({
    "SM_DATA_DIR": str(DATA), "ADMIN_PASSWORD": ADMIN_PW, "JWT_SECRET": "test-secret-" + "x" * 40,
    "SM_FILES_CONFIG": str(CONF / "files.json"), "SM_SHARES_STATE": str(CONF / "shares.json"),
    "SM_FEATURES_CONFIG": str(CONF / "features.json"), "SM_ISO_DIR": str(ISO_DIR),
    "SM_SU_BIN": str(BIN / "su"), "SM_SUDO_BIN": str(BIN / "sudo"), "SM_ADMIN_HELPER": str(BIN / "sm-admin"), "SM_HELPER": str(BIN / "sm-systemctl"),
    "SM_SYSTEMCTL_BIN": str(BIN / "systemctl"), "SM_POWER_HELPER": str(BIN / "sm-power"),
    "SM_SHARE_HELPER": str(BIN / "sm-share"), "SM_DRIVE_HELPER": str(BIN / "sm-drive"), "SM_FW_HELPER": str(BIN / "sm-fw"),
    "SM_SCHED_FILE": str(SANDBOX / "scheduled"), "SM_REBOOT_FILE": str(SANDBOX / "reboot-required"),
    "SM_UPDATES_FILE": str(SANDBOX / "updates-available"), "FAKE_DIR": str(FAKE_DIR),
})
sys.path.insert(0, str(BACKEND))

from app import core  # noqa: E402  (must come after the environment above)
from app.main import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# Features count as "installed" when these files exist (instead of /usr/sbin/smbd, ...)
NEEDS = SANDBOX / "needs"
NEEDS.mkdir()
for f in core.FEATURE_NEEDS:
    (NEEDS / f).touch()
core.FEATURE_NEEDS = {f: str(NEEDS / f) for f in core.FEATURE_NEEDS}


class Fake:
    def reset(self):
        (FAKE_DIR / "responses.json").write_text("[]")
        (FAKE_DIR / "calls.jsonl").write_text("")

    def on(self, prog, args, stdout=None, code=0, stderr="", sleep=0):
        rules = json.loads((FAKE_DIR / "responses.json").read_text())
        rules.append({"prog": prog, "args": list(args), "stdout": "{}" if stdout is None else stdout,
                      "code": code, "stderr": stderr, "sleep": sleep})
        (FAKE_DIR / "responses.json").write_text(json.dumps(rules))

    def calls(self, prog=None):
        out = [json.loads(l) for l in (FAKE_DIR / "calls.jsonl").read_text().splitlines() if l.strip()]
        return [c for c in out if prog is None or c["prog"] == prog]


FAKE = Fake()
FAKE.reset()


@pytest.fixture
def fake():
    FAKE.reset()
    yield FAKE
    FAKE.reset()


def _login(c, user, pw):
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return c


# English is the default language. Most tests check the German source messages, so the test
# clients ask for German like the dashboard does (X-Lang); English is checked explicitly.
DE = {"X-Lang": "de"}


@pytest.fixture(scope="session")
def app_client():
    with TestClient(app, base_url="https://testserver", headers=DE) as c:
        yield c


@pytest.fixture(scope="session")
def admin(app_client):
    return _login(app_client, "admin", ADMIN_PW)


@pytest.fixture(scope="session")
def _role_users(admin):
    for name, role in (("oper1", "operator"), ("view1", "viewer")):
        r = admin.post("/api/users", json={"username": name, "password": "Passwort-" + name, "role": role})
        assert r.status_code in (201, 409), r.text
    return True


def new_client():
    return TestClient(app, base_url="https://testserver", headers=DE)


def plain_client():
    return TestClient(app, base_url="https://testserver")


@pytest.fixture(scope="session")
def operator(_role_users):
    return _login(new_client(), "oper1", "Passwort-oper1")


@pytest.fixture(scope="session")
def viewer(_role_users):
    return _login(new_client(), "view1", "Passwort-view1")


@pytest.fixture
def anon():
    return new_client()


@pytest.fixture(autouse=True)
def _clean_state():
    core._attempts.clear()   # rate limiter is global: never let one test block another
    (CONF / "features.json").write_text(json.dumps({f: True for f in ("shares", "drives", "firewall", "vms", "tunnel")}))
    yield
    core._attempts.clear()


@pytest.fixture
def storage(tmp_path_factory):
    d = Path(tempfile.mkdtemp(dir=STORAGE, prefix="t-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def set_features(**on):
    data = {f: True for f in ("shares", "drives", "firewall", "vms", "tunnel")}
    data.update(on)
    (CONF / "features.json").write_text(json.dumps(data))


def audit_rows(action=None):
    with core.db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200")]
    return [r for r in rows if action is None or r["action"] == action]


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(SANDBOX, ignore_errors=True)
