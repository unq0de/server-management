import hashlib, json, os, secrets, sqlite3, time, logging
from collections import defaultdict, deque
from contextlib import contextmanager
from pathlib import Path
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
from fastapi import Depends, HTTPException, Request

log = logging.getLogger("sm")
DATA_DIR = Path(os.environ.get("SM_DATA_DIR", "/var/lib/server-management"))
COOKIE = "sm_token"
# Sitzung: läuft nach Inaktivität ab (TTL) und wird vom Browser nur verlängert, solange der Benutzer aktiv ist oder Übertragungen laufen.
# Obergrenze (MAX_SESSION) gilt ab der Anmeldung. Anpassbar in der .env: SESSION_IDLE_MINUTES, SESSION_MAX_HOURS.
TTL = max(5, int(float(os.environ.get("SESSION_IDLE_MINUTES", "30")) * 60))
MAX_SESSION = int(float(os.environ.get("SESSION_MAX_HOURS", "24")) * 3600)
ROLES = ("viewer", "operator", "admin")
RANK = {r: i for i, r in enumerate(ROLES)}
ph = PasswordHasher()
_DUMMY = ph.hash("dummy")


def load_env():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = DATA_DIR / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip())
    if not os.environ.get("JWT_SECRET"):
        s = secrets.token_urlsafe(48)
        with open(f, "a") as fh:
            fh.write(f"JWT_SECRET={s}\n")
        os.chmod(f, 0o600)
        os.environ["JWT_SECRET"] = s


@contextmanager
def db():
    c = sqlite3.connect(DATA_DIR / "app.db", timeout=10)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def init_db():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
            pw_hash TEXT NOT NULL, role TEXT NOT NULL, created TEXT NOT NULL)""")
        if "last_login" not in {x["name"] for x in c.execute("PRAGMA table_info(users)")}:
            c.execute("ALTER TABLE users ADD COLUMN last_login TEXT")
            c.execute("ALTER TABLE users ADD COLUMN last_ip TEXT")
            for u in c.execute("SELECT id,username FROM users").fetchall():
                a = c.execute("SELECT ts,detail FROM audit WHERE username=? COLLATE NOCASE AND action='login' AND result='ok' ORDER BY id DESC LIMIT 1", (u["username"],)).fetchone()
                if a:
                    c.execute("UPDATE users SET last_login=?, last_ip=? WHERE id=?", (a["ts"], (a["detail"] or "").removeprefix("IP "), u["id"]))
        c.execute("""CREATE TABLE IF NOT EXISTS links(
            id INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL, path TEXT NOT NULL, is_dir INTEGER NOT NULL, name TEXT NOT NULL,
            pw_hash TEXT, expires INTEGER, created TEXT NOT NULL, created_by TEXT, downloads INTEGER NOT NULL DEFAULT 0)""")
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS places(user_id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS metrics(ts INTEGER PRIMARY KEY, cpu REAL, ram REAL, temp REAL, rx REAL, tx REAL, rd REAL, wr REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS favorites(user_id INTEGER NOT NULL, service TEXT NOT NULL, PRIMARY KEY(user_id, service))")
        c.execute("""CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY, ts TEXT NOT NULL, username TEXT,
            action TEXT NOT NULL, result TEXT NOT NULL, detail TEXT)""")
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            pw = os.environ.get("ADMIN_PASSWORD")
            generated = not pw
            pw = pw or secrets.token_urlsafe(14)
            c.execute("INSERT INTO users(username,pw_hash,role,created) VALUES('admin',?,?,?)",
                      (ph.hash(pw), "admin", now()))
            if generated:
                log.warning("FIRST START - admin login: admin / %s  (shown only this once)", pw)
            else:
                log.warning("Admin user 'admin' created with ADMIN_PASSWORD")


def audit(user, action, result, detail=""):
    with db() as c:
        c.execute("INSERT INTO audit(ts,username,action,result,detail) VALUES(?,?,?,?,?)",
                  (now(), user, action, result, detail))


def verify(pw_hash, password):
    try:
        ok = ph.verify(pw_hash or _DUMMY, password)
    except (VerifyMismatchError, InvalidHashError):
        return False
    return ok and pw_hash is not None


def _pv(pw_hash):  # aendert sich mit dem Passwort -> alte Sitzungen werden ungueltig
    return hashlib.sha256(pw_hash.encode()).hexdigest()[:16]


def make_token(user_id, pw_hash, at=None):
    now_ = int(time.time())
    at = int(at or now_)
    return jwt.encode({"sub": str(user_id), "pv": _pv(pw_hash), "at": at, "exp": min(now_ + TTL, at + MAX_SESSION)},
                      os.environ["JWT_SECRET"], algorithm="HS256")


def token_info(tok):
    d = jwt.decode(tok, os.environ["JWT_SECRET"], algorithms=["HS256"])
    return int(d.get("at", d["exp"] - 3600)), int(d["exp"])


def user_from_token(tok):
    """Von HTTP- und (spaeter) WebSocket-Auth genutzt. Rolle kommt immer frisch aus der DB."""
    if not tok:
        raise HTTPException(401, "Nicht angemeldet")
    try:
        data = jwt.decode(tok, os.environ["JWT_SECRET"], algorithms=["HS256"])
        uid = int(data["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise HTTPException(401, "Sitzung ungueltig oder abgelaufen")
    with db() as c:
        row = c.execute("SELECT id,username,role,pw_hash FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        raise HTTPException(401, "Benutzer existiert nicht mehr")
    if data.get("pv") != _pv(row["pw_hash"]):
        raise HTTPException(401, "Sitzung ungültig (Passwort geändert)")
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def current_user(request: Request):
    return user_from_token(request.cookies.get(COOKIE))


# Optionale Funktionen: install.sh fragt sie ab und schreibt die Auswahl nach features.json (root-eigen).
# Fehlt die Datei (ältere Installation), gelten alle als ausgewählt. Aktiv ist eine Funktion nur, wenn sie auch installiert ist.
FEATURES_FILE = Path(os.environ.get("SM_FEATURES_CONFIG", "/etc/server-management/features.json"))
FEATURE_NEEDS = {"shares": "/usr/sbin/smbd", "drives": "/usr/bin/ntfs-3g", "firewall": "/usr/sbin/ufw",
                 "vms": "/usr/bin/virsh", "tunnel": "/etc/server-management/config.json"}


def features():
    try:
        chosen = json.loads(FEATURES_FILE.read_text())
    except (OSError, ValueError):
        chosen = {}
    return {f: bool(chosen.get(f, True)) and os.path.exists(need) for f, need in FEATURE_NEEDS.items()}


def require_feature(name):
    def dep():
        if not features().get(name):
            raise HTTPException(404, "Funktion nicht installiert")
    return dep


def require(role):
    def dep(user=Depends(current_user)):
        if RANK[user["role"]] < RANK[role]:
            raise HTTPException(403, "Keine Berechtigung")
        return user
    return dep


_attempts = defaultdict(deque)


def check_rate(key, limit=5, window=60):
    q, t = _attempts.get(key), time.time()
    if not q:
        return
    while q and t - q[0] > window:
        q.popleft()
    if not q:
        _attempts.pop(key, None)
    elif len(q) >= limit:
        raise HTTPException(429, "Zu viele Anmeldeversuche, bitte eine Minute warten")


def rate_hit(key):
    _attempts[key].append(time.time())
