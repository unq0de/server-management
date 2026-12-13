import json
import os
import socket
import subprocess
from typing import Annotated, Literal
import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from .core import audit, require, require_feature
from .files_routes import shares

r = APIRouter(prefix="/api/shares", dependencies=[Depends(require_feature("shares"))])
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
HELPER = os.environ.get("SM_SHARE_HELPER", "/usr/local/sbin/sm-share")
ShareName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")]
UserName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,31}$")]


class ShareIn(BaseModel):
    name: ShareName
    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    access: Literal["guest", "users"]
    writable: bool = False
    users: Annotated[list[UserName], Field(max_length=50)] = []
    comment: Annotated[str, StringConstraints(max_length=80)] = ""


class SmbUserIn(BaseModel):
    username: UserName
    password: Annotated[str, StringConstraints(min_length=10, max_length=128)]


def _call(*args, stdin=None, timeout=60):
    try:
        p = subprocess.run([SUDO, "-n", HELPER, *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise HTTPException(504, "Die Systemaktion hat zu lange gedauert") from e
    except OSError as e:
        raise HTTPException(503, f"Systemhelfer nicht verfügbar: {e}") from e
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        if "password is required" in (p.stderr or "") or "not allowed" in (p.stderr or ""):
            raise HTTPException(503, "Der Freigabe-Helfer ist nicht eingerichtet. Im Projektordner „sudo ./install.sh“ ausführen.") from e
        raise HTTPException(500, (p.stderr or p.stdout or f"Systemhelfer beendet mit Exit-Code {p.returncode}").strip()[:400]) from e
    if p.returncode or "error" in data:
        raise HTTPException(400, str(data.get("error") or "Aktion fehlgeschlagen")[:500])
    return data


def lan_addresses():
    ips = [a.address for n, addrs in psutil.net_if_addrs().items() if not n.startswith(("lo", "docker", "br-", "veth", "virbr", "vnet"))
           for a in addrs if a.family == socket.AF_INET and not a.address.startswith("169.254.")]
    return {"hostname": socket.gethostname(), "ips": ips}


@r.get("")
def list_shares(admin=Depends(require("admin"))):
    return {"shares": shares(), "addresses": lan_addresses()}


@r.get("/status")
def status(admin=Depends(require("admin"))):
    return _call("status")


@r.post("/firewall")
def open_firewall(admin=Depends(require("admin"))):
    data = _call("firewall")
    audit(admin["username"], "share_firewall", "ok", data.get("message", "")[:300])
    return data


@r.post("")
def save_share(body: ShareIn, admin=Depends(require("admin"))):
    if not body.path.startswith("/"):
        raise HTTPException(400, "Ungültiger Ordnerpfad")
    path = os.path.realpath(body.path)
    payload = {**body.model_dump(), "path": path, "by": admin["username"]}
    try:
        data = _call("set", stdin=json.dumps(payload))
    except HTTPException as e:
        audit(admin["username"], "share_set", "fehler", f"{body.name}: {e.detail}"[:300])
        raise
    audit(admin["username"], "share_set", "ok", f"{body.name} -> {path} ({body.access}{', schreiben' if body.writable else ''})"[:300])
    return data


@r.delete("/users/{username}")
def delete_user(username: UserName, admin=Depends(require("admin"))):
    try:
        data = _call("user-del", username)
    except HTTPException as e:
        audit(admin["username"], "share_user_del", "fehler", f"{username}: {e.detail}"[:300])
        raise
    audit(admin["username"], "share_user_del", "ok", username)
    return data


@r.delete("/{name}")
def delete_share(name: ShareName, admin=Depends(require("admin"))):
    try:
        data = _call("remove", name)
    except HTTPException as e:
        audit(admin["username"], "share_remove", "fehler", f"{name}: {e.detail}"[:300])
        raise
    audit(admin["username"], "share_remove", "ok", name)
    return data


@r.post("/users")
def set_user(body: SmbUserIn, admin=Depends(require("admin"))):
    try:
        data = _call("user-set", body.username, stdin=body.password + "\n")
    except HTTPException as e:
        audit(admin["username"], "share_user_set", "fehler", f"{body.username}: {e.detail}"[:300])
        raise
    audit(admin["username"], "share_user_set", "ok", body.username)  # nie das Passwort protokollieren
    return data
