import json
import os
import re
import subprocess
from fastapi import APIRouter, Depends, HTTPException
from .core import audit, require, require_feature
from .files_routes import JOBS, USB_BASE, inside, shares

r = APIRouter(prefix="/api/drives", dependencies=[Depends(require_feature("drives"))])
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
HELPER = os.environ.get("SM_DRIVE_HELPER", "/usr/local/sbin/sm-drive")
NAME = r"^sd[a-z]{1,3}[0-9]{0,3}$"


def _call(*args, timeout=180):
    try:
        p = subprocess.run([SUDO, "-n", HELPER, *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise HTTPException(504, "Die Systemaktion hat zu lange gedauert") from e
    except OSError as e:
        raise HTTPException(503, f"Systemhelfer nicht verfügbar: {e}") from e
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        if "a password is required" in p.stderr or "not allowed" in p.stderr or not os.path.exists(HELPER):
            raise HTTPException(503, "Der Laufwerks-Helfer ist nicht eingerichtet. Im Projektordner „sudo ./install.sh“ ausführen.") from e
        raise HTTPException(500, (p.stderr or p.stdout or f"Systemhelfer beendet mit Exit-Code {p.returncode}").strip()[:400]) from e
    if p.returncode or "error" in data:
        raise HTTPException(400, str(data.get("error") or "Aktion fehlgeschlagen")[:500])
    return data


def _drive(name):
    d = next((x for x in _call("list", timeout=30)["drives"] if x["name"] == name), None)
    if not d:
        raise HTTPException(404, "Laufwerk nicht gefunden (abgezogen?)")
    return d


@r.get("")
def list_drives(user=Depends(require("operator"))):
    return _call("list", timeout=30)


@r.post("/{name}/mount")
def mount(name: str, user=Depends(require("operator"))):
    if not re.match(NAME, name):
        raise HTTPException(400, "Ungültiger Laufwerksname")
    try:
        res = _call("mount", name)
    except HTTPException as e:
        audit(user["username"], "drive_mount", "fehler", f"{name}: {e.detail}"[:300])
        raise
    audit(user["username"], "drive_mount", "ok", f"{name} -> {res.get('mountpoint')}{' (nur lesen)' if res.get('readonly') else ''}"[:300])
    return res


@r.post("/{name}/eject")
def eject(name: str, user=Depends(require("operator"))):
    if not re.match(NAME, name):
        raise HTTPException(400, "Ungültiger Laufwerksname")
    mp = _drive(name).get("mountpoint")
    if mp and inside(mp, USB_BASE):
        for j in JOBS.values():
            if not j["finished"] and (inside(j["dest"], mp) or any(inside(s, mp) for s in j.get("_src", []))):
                raise HTTPException(409, "Ein Kopier- oder Verschiebevorgang benutzt dieses Laufwerk noch. Bitte warten oder ihn abbrechen.")
        for s in shares():
            if inside(s["path"], mp):
                raise HTTPException(409, f"Auf dem Laufwerk ist die Netzwerkfreigabe „{s['name']}“ eingerichtet. Bitte zuerst die Freigabe beenden.")
    try:
        res = _call("eject", name)
    except HTTPException as e:
        audit(user["username"], "drive_eject", "fehler", f"{name}: {e.detail}"[:300])
        raise
    audit(user["username"], "drive_eject", "ok", f"{name}: {res.get('message')}"[:300])
    return res


@r.post("/{name}/forget")
def forget(name: str, user=Depends(require("operator"))):
    if not re.match(NAME, name):
        raise HTTPException(400, "Ungültiger Laufwerksname")
    return _call("forget", name)
