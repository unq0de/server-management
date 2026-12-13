import json
import os
import subprocess
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from .core import audit, require, require_feature

r = APIRouter(prefix="/api/admin")
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
HELPER = os.environ.get("SM_ADMIN_HELPER", "/usr/local/sbin/sm-admin")
PACKAGE = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9+.-]{0,127}$")]


class PackageIn(BaseModel):
    package: PACKAGE


class FindIn(BaseModel):
    mode: Literal["all", "names", "installed"] = "all"
    query: Annotated[str, StringConstraints(max_length=80, pattern=r"^([A-Za-z0-9][A-Za-z0-9.+ _:-]*)?$")] = ""


def _call(*args, timeout=60):
    try:
        p = subprocess.run([SUDO, "-n", HELPER, *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise HTTPException(504, "Die Systemaktion hat zu lange gedauert") from e
    except OSError as e:
        raise HTTPException(503, f"Systemhelfer nicht verfügbar: {e}") from e
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        detail = (p.stderr or p.stdout or f"Systemhelfer beendet mit Exit-Code {p.returncode}").strip()
        raise HTTPException(500, detail[:500]) from e
    if p.returncode or "error" in data:
        data["ok"] = False
    else:
        data["ok"] = True
    return data


def _log(user, action, data):
    audit(user["username"], action, "ok" if data.get("ok") else "fehler",
          str(data.get("message") or data.get("error") or "")[:300])


@r.get("/vms", dependencies=[Depends(require_feature("vms"))])
def list_vms(admin=Depends(require("admin"))):
    return _call("vms", "list")


@r.post("/vms/{name}/{action}", dependencies=[Depends(require_feature("vms"))])
def control_vm(name: str, action: Literal["start", "shutdown", "reboot", "destroy", "autostart-on", "autostart-off"],
               admin=Depends(require("admin"))):
    data = _call("vms", action, name)
    _log(admin, f"vm_{action}", data)
    return data


@r.get("/tunnel", dependencies=[Depends(require_feature("tunnel"))])
def tunnel_status(admin=Depends(require("admin"))):
    return _call("tunnel", "status")


@r.post("/tunnel/{action}", dependencies=[Depends(require_feature("tunnel"))])
def control_tunnel(action: Literal["start", "stop", "restart"], admin=Depends(require("admin"))):
    data = _call("tunnel", action, timeout=60)
    _log(admin, f"code_tunnel_{action}", data)
    return data


@r.get("/maintenance/updates")
def available_updates(admin=Depends(require("admin"))):
    return _call("apt", "updates")


@r.post("/maintenance/find")
def find_packages(body: FindIn, admin=Depends(require("admin"))):
    return _call("apt", "find", body.mode, body.query)


@r.post("/maintenance/package")
def package_details(body: PackageIn, admin=Depends(require("admin"))):
    return _call("apt", "info", body.package)


@r.post("/maintenance/preview/{action}")
def preview_package(action: Literal["install", "remove"], body: PackageIn, admin=Depends(require("admin"))):
    return _call("apt", f"preview-{action}", body.package, timeout=180)
