import os, re, subprocess, threading, time
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from .core import audit, db, require

r = APIRouter(prefix="/api/services")
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
SYSTEMCTL = os.environ.get("SM_SYSTEMCTL_BIN", "/usr/bin/systemctl")
HELPER = os.environ.get("SM_HELPER", "/usr/local/sbin/sm-systemctl")
NAME = re.compile(r"^[A-Za-z0-9_@][A-Za-z0-9_.@-]*\.service$")
# Gleiche Regeln wie im Helfer sm-systemctl (der Helfer erzwingt sie, hier nur fuer die Anzeige/fruehe Fehler)
PROTECTED = re.compile(r"^(server-management|systemd-.*|dbus.*|user@.*|user-runtime-dir@.*|(serial-)?getty.*|polkit.*)\.service$")
# (NO_STOP: weder stoppen noch Autostart abschalten)
NO_STOP = re.compile(r"^(ssh|sshd)\.service$")
WAIT_FOR = {"start": "active", "restart": "active", "stop": "inactive"}
_locks: dict[str, threading.Lock] = {}


def query(unit):
    p = subprocess.run([SYSTEMCTL, "show", unit, "--no-pager", "-p", "ActiveState", "-p", "SubState",
                        "-p", "LoadState"], capture_output=True, text=True, timeout=10)
    d = dict(l.split("=", 1) for l in p.stdout.splitlines() if "=" in l)
    state = "not-found" if d.get("LoadState") == "not-found" else d.get("ActiveState", "unknown")
    return {"state": state, "sub": d.get("SubState", "")}


@r.get("")
def list_services(user=Depends(require("viewer"))):
    def run(*a):
        return subprocess.run([SYSTEMCTL, *a, "--no-legend", "--plain", "--no-pager"],
                              capture_output=True, text=True, timeout=15).stdout.splitlines()
    with db() as c:
        favs = {x[0] for x in c.execute("SELECT service FROM favorites WHERE user_id=?", (user["id"],))}
    units = {}
    for line in run("list-unit-files", "--type=service"):
        f = line.split()
        if len(f) >= 2 and NAME.match(f[0]) and "@." not in f[0] and f[1] not in ("masked", "masked-runtime", "alias"):
            units[f[0]] = {"name": f[0], "label": "", "state": "inactive", "sub": "dead", "boot": f[1]}
    for line in run("list-units", "--type=service", "--all"):
        f = line.split(None, 4)
        if len(f) < 4 or f[1] != "loaded" or not NAME.match(f[0]) or "@." in f[0]:
            continue
        u = units.setdefault(f[0], {"name": f[0], "boot": ""})
        u.update(label=f[4] if len(f) > 4 else "", state=f[2], sub=f[3])
    return sorted(({**u, "fav": u["name"] in favs, "protected": bool(PROTECTED.match(u["name"])), "can_stop": not NO_STOP.match(u["name"])}
                   for u in units.values()), key=lambda u: u["name"])


@r.put("/favorites/{name}")
def add_favorite(name: str, user=Depends(require("viewer"))):
    if not NAME.match(name):
        raise HTTPException(400, "Ungültiger Service-Name")
    with db() as c:
        c.execute("INSERT OR IGNORE INTO favorites(user_id, service) VALUES(?, ?)", (user["id"], name))
    return {"ok": True}


@r.delete("/favorites/{name}")
def remove_favorite(name: str, user=Depends(require("viewer"))):
    with db() as c:
        c.execute("DELETE FROM favorites WHERE user_id=? AND service=?", (user["id"], name))
    return {"ok": True}


@r.post("/{name}/{action}")
def control(name: str, action: Literal["start", "stop", "restart", "enable", "disable"], user=Depends(require("operator"))):
    if not NAME.match(name):
        raise HTTPException(400, "Ungültiger Service-Name")
    if PROTECTED.match(name):
        raise HTTPException(403, "Geschützter Systemdienst")
    if action in ("stop", "disable") and NO_STOP.match(name):
        raise HTTPException(403, "Dieser Dienst darf nicht gestoppt oder deaktiviert werden (Aussperr-Schutz)")
    if query(name)["state"] == "not-found":
        raise HTTPException(404, "Service nicht gefunden")
    lock = _locks.setdefault(name, threading.Lock())
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "Für diesen Service läuft bereits eine Aktion")
    try:
        p = subprocess.run([SUDO, "-n", HELPER, action, name], capture_output=True, text=True, timeout=30)
        if action in ("enable", "disable"):
            res = {"boot": subprocess.run([SYSTEMCTL, "is-enabled", name], capture_output=True, text=True, timeout=10).stdout.strip()}
            ok = p.returncode == 0 and res["boot"] == ("enabled" if action == "enable" else "disabled")
            fallback = f"Autostart-Status: {res['boot'] or 'unbekannt'} (dieser Dienst unterstützt evtl. keinen Autostart)"
        else:
            res = query(name)
            deadline = time.time() + 10
            while res["state"] not in (WAIT_FOR[action], "failed") and time.time() < deadline:
                time.sleep(0.5)
                res = query(name)
            ok = p.returncode == 0 and res["state"] == WAIT_FOR[action]
            fallback = f"Zustand nach 10 s: {res['state']}"
    finally:
        lock.release()
    msg = (p.stderr or p.stdout).strip() or ("" if ok else fallback)
    audit(user["username"], f"service_{action}", "ok" if ok else "fehler", f"{name}: {msg}"[:300])
    return {"ok": ok, "service": name, "action": action, "message": msg, **res}
