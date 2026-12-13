import os, re, subprocess
from typing import Annotated, Literal
from fastapi import APIRouter, Depends
from pydantic import BaseModel, StringConstraints
from .core import audit, require
from .system_routes import REBOOT_FILE

r = APIRouter(prefix="/api/power")
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
HELPER = os.environ.get("SM_POWER_HELPER", "/usr/local/sbin/sm-power")
UPDATES_FILE = os.environ.get("SM_UPDATES_FILE", "/var/lib/update-notifier/updates-available")


class WhenIn(BaseModel):
    when: Annotated[str, StringConstraints(pattern=r"^(now|\+[1-9]\d{0,3}|([01]\d|2[0-3]):[0-5]\d)$")]


def _run(*args):
    return subprocess.run([SUDO, "-n", HELPER, *args], capture_output=True, text=True, timeout=20)


@r.get("")
def info(operator=Depends(require("operator"))):
    pkgs, updates = [], None
    try:
        with open(REBOOT_FILE + ".pkgs") as f:
            pkgs = sorted({l.strip() for l in f if l.strip()})[:8]
    except OSError:
        pass
    try:
        with open(UPDATES_FILE) as f:
            m = re.search(r"\d+", f.read())
            updates = int(m.group()) if m else None
    except OSError:
        pass
    return {"reboot_pkgs": pkgs, "updates": updates}


@r.post("/cancel")
def cancel(operator=Depends(require("operator"))):
    p = _run("cancel")
    ok = p.returncode == 0
    msg = (p.stderr or p.stdout).strip()
    audit(operator["username"], "power_cancel", "ok" if ok else "fehler", msg[:200])
    return {"ok": ok, "message": msg}

@r.post("/{action}")
def power(action: Literal["reboot", "poweroff"], body: WhenIn, operator=Depends(require("operator"))):
    p = _run(action, body.when, operator["username"])
    ok = p.returncode == 0
    msg = (p.stderr or p.stdout).strip()
    audit(operator["username"], f"power_{action}", "ok" if ok else "fehler", f"{body.when} {msg}"[:300])
    return {"ok": ok, "message": msg}
