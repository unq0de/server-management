"""Firewall (ufw): Regeln, Standardregeln, lauschende Ports, blockierte Verbindungen (nur Admins).
Alles, was root braucht, macht der Helfer /usr/local/sbin/sm-fw und prüft dort alle Eingaben noch einmal.

Aussperr-Schutz („nur warnen“): Lehnt der Helfer eine Änderung mit einer Risiko-Liste ab, antwortet die API mit
428 {detail, risk}. Die Oberfläche fragt dann mit getippter Bestätigung nach und schickt confirm=true."""
import json
import os
import subprocess
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints
from . import i18n
from .core import audit, require, require_feature

r = APIRouter(prefix="/api/firewall", dependencies=[Depends(require_feature("firewall"))])
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
HELPER = os.environ.get("SM_FW_HELPER", "/usr/local/sbin/sm-fw")


class NeedsConfirm(Exception):
    def __init__(self, detail, risk):
        self.detail, self.risk = detail, risk


def _call(*args, body=None, timeout=60):
    try:
        p = subprocess.run([SUDO, "-n", HELPER, *args], input=json.dumps(body) if body is not None else None,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise HTTPException(504, "Die Systemaktion hat zu lange gedauert") from e
    except OSError as e:
        raise HTTPException(503, f"Systemhelfer nicht verfügbar: {e}") from e
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        if "password is required" in (p.stderr or "") or "not allowed" in (p.stderr or "") or not os.path.exists(HELPER):
            raise HTTPException(503, "Der Firewall-Helfer ist nicht eingerichtet. Im Projektordner „sudo ./install.sh“ ausführen.") from e
        raise HTTPException(500, (p.stderr or p.stdout or f"Systemhelfer beendet mit Exit-Code {p.returncode}").strip()[:400]) from e
    if data.get("risk") and "error" in data:
        raise NeedsConfirm(data["error"], data["risk"])
    if p.returncode or "error" in data:
        raise HTTPException(400, str(data.get("error") or "Aktion fehlgeschlagen")[:500])
    return data


def _change(user, action, detail, *args, body):
    try:
        res = _call(*args, body=body)
    except NeedsConfirm as e:
        return JSONResponse({"detail": i18n.t(e.detail), "risk": [i18n.t(x) for x in e.risk], "confirm": True}, status_code=428)
    except HTTPException as e:
        audit(user["username"], action, "fehler", f"{detail}: {e.detail}"[:300])
        raise
    risk = res.get("risk") or []
    audit(user["username"], action, "ok", (detail + (" (trotz Warnung: " + "; ".join(risk) + ")" if risk else ""))[:300])
    return res


@r.get("/status")
def status(user=Depends(require("admin"))):
    return _call("status")


@r.get("/ports")
def ports(user=Depends(require("admin"))):
    return _call("ports")


@r.get("/services")
def services(user=Depends(require("admin"))):
    return _call("services")


@r.get("/log")
def log(n: int = 100, user=Depends(require("admin"))):
    return _call("log", str(max(1, min(n, 200))))


Port = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[0-9,: ]+$")]
Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class RuleIn(BaseModel):
    action: Literal["allow", "deny", "reject", "limit"]
    port: Port
    proto: Literal["tcp", "udp", "any"] = "any"
    source: Source = "lan"
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    confirm: bool = False


class DeleteIn(BaseModel):
    number: int
    match: Annotated[str, StringConstraints(max_length=300)]
    confirm: bool = False


class ConfirmIn(BaseModel):
    confirm: bool = False


class DefaultIn(BaseModel):
    direction: Literal["incoming", "outgoing"]
    policy: Literal["allow", "deny", "reject"]
    confirm: bool = False


class AccessIn(BaseModel):
    ports: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[0-9,]+$")]
    proto: Literal["tcp", "udp", "any"] = "tcp"
    level: Literal["blocked", "lan", "any"]
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""
    confirm: bool = False


class LoggingIn(BaseModel):
    level: Literal["off", "low", "medium"]


@r.post("/rules")
def add_rule(body: RuleIn, user=Depends(require("admin"))):
    detail = f"{body.action} {body.port}/{body.proto} von {body.source}" + (f" ({body.comment})" if body.comment else "")
    return _change(user, "fw_rule_add", detail, "add", body={"action": body.action, "port": body.port, "proto": body.proto,
                                                              "from": body.source, "comment": body.comment, "confirm": body.confirm})


@r.post("/rules/delete")
def delete_rule(body: DeleteIn, user=Depends(require("admin"))):
    return _change(user, "fw_rule_delete", f"#{body.number}: {body.match}", "delete", body=body.model_dump())


@r.post("/enable")
def enable(body: ConfirmIn, user=Depends(require("admin"))):
    return _change(user, "fw_enable", "Firewall ein", "enable", body=body.model_dump())


@r.post("/disable")
def disable(body: ConfirmIn, user=Depends(require("admin"))):
    return _change(user, "fw_disable", "Firewall aus", "disable", body=body.model_dump())


@r.post("/default")
def default(body: DefaultIn, user=Depends(require("admin"))):
    return _change(user, "fw_default", f"{body.direction}: {body.policy}", "default", body=body.model_dump())


@r.post("/logging")
def logging(body: LoggingIn, user=Depends(require("admin"))):
    return _change(user, "fw_logging", body.level, "logging", body=body.model_dump())


@r.post("/access")
def access(body: AccessIn, user=Depends(require("admin"))):
    what = {"blocked": "gesperrt", "lan": "nur Heimnetz", "any": "überall"}[body.level]
    return _change(user, "fw_access", f"{body.name or 'Port'} ({body.ports}/{body.proto}): {what}", "access", body=body.model_dump())
