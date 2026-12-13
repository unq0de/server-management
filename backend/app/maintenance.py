"""APT-Aktionen als Hintergrund-Job mit Live-Fortschritt.

Der root-eigene Helfer sm-admin gibt die APT-Ausgabe Zeile für Zeile aus. Hier wird sie mitgelesen, in einen
Fortschritt (Phase, Zähler, Prozent) übersetzt und per Polling an die Oberfläche gegeben. Es läuft höchstens ein
Job gleichzeitig; der Job läuft auf dem Server weiter, auch wenn der Browser geschlossen wird.
"""
import os, re, subprocess, threading, time
from collections import deque
from typing import Annotated, Literal, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from . import i18n
from .core import audit, require

r = APIRouter(prefix="/api/admin/maintenance")
SUDO = os.environ.get("SM_SUDO_BIN", "/usr/bin/sudo")
HELPER = os.environ.get("SM_ADMIN_HELPER", "/usr/local/sbin/sm-admin")
PACKAGE = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9+.-]{0,127}$")]
MAX_LINES, MAX_LINE_LEN = 2000, 400

RE_SUMMARY = re.compile(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove")
RE_GET_PKG = re.compile(r"^Get:\d+ \S+ \S+ \S+ (\S+) ")
RE_SOURCE = re.compile(r"^(Hit|Get|Ign|Err):(\d+) (\S+)")
RE_UNPACK = re.compile(r"^Unpacking (\S+?)(?::\S+)? \(")
RE_SETUP = re.compile(r"^Setting up (\S+?)(?::\S+)? \(")
RE_REMOVE = re.compile(r"^Removing (\S+?)(?::\S+)? \(")
RE_PREPARE = re.compile(r"^Preparing to unpack")
RE_TRIGGER = re.compile(r"^Processing triggers for (\S+)")


class Progress:
    def __init__(self, action):
        self.action, self.phase, self.current = action, "prepare", ""
        self.total = self.get = self.unpack = self.setup = self.removed = 0
        self._ids, self._failed = set(), set()

    def feed(self, line):
        a = self.action
        if a == "update":
            if m := RE_SOURCE.match(line):
                self.phase, self.current = "refresh", re.sub(r"^https?://", "", m[3]).split("/")[0]
                self._ids.add(m[2])
                if m[1] == "Err":
                    self._failed.add(m[2])
            return
        if m := RE_SUMMARY.match(line):
            self.total = int(m[1]) + int(m[2]) + int(m[3])
            self.phase = "remove" if a == "remove" else "download"
        elif m := RE_GET_PKG.match(line):
            self.get, self.phase, self.current = self.get + 1, "download", m[1]
        elif RE_PREPARE.match(line):
            self.phase = "unpack"
        elif m := RE_UNPACK.match(line):
            self.unpack, self.phase, self.current = self.unpack + 1, "unpack", m[1]
        elif m := RE_SETUP.match(line):
            self.setup, self.phase, self.current = self.setup + 1, "setup", m[1]
        elif m := RE_REMOVE.match(line):
            self.removed, self.phase, self.current = self.removed + 1, "remove", m[1]
        elif m := RE_TRIGGER.match(line):
            self.phase, self.current = "finish", m[1]

    @property
    def sources(self):
        return len(self._ids)

    @property
    def failed_sources(self):
        return len(self._failed)

    def percent(self):
        t, a = self.total, self.action
        if a == "update" or not t:
            return None
        if a == "remove":
            return min(99, round(100 * self.removed / t))
        dl = 1.0 if (self.unpack or self.setup) else min(self.get / t, 1)
        un = 1.0 if self.setup else min(self.unpack / t, 1)
        return min(99, round(25 * dl + 40 * un + 35 * min(self.setup / t, 1)))

    def counter(self):
        if self.action == "update":
            return self.sources, 0
        done = {"download": self.get, "unpack": self.unpack, "setup": self.setup, "remove": self.removed}.get(self.phase)
        return (done if done is not None else self.setup or self.removed), self.total


_lock = threading.Lock()
_job = None
_next_id = 1


class JobIn(BaseModel):
    action: Literal["update", "upgrade", "install", "remove"]
    package: Optional[PACKAGE] = None


def _summary(job, code, lines):
    p, a, pkg = job["_p"], job["action"], job["package"]
    if code == 0:
        if a == "update":
            return "Paketlisten aktualisiert." + (f" {p.failed_sources} Quelle(n) nicht erreichbar." if p.failed_sources else "")
        if a == "upgrade":
            return f"{p.setup} Paket(e) aktualisiert." if p.setup else "Es gab nichts zu aktualisieren."
        return f"„{pkg}“ installiert." if a == "install" else f"„{pkg}“ entfernt."
    text = "\n".join(lines[-40:])
    if "Could not get lock" in text or "Unable to acquire the dpkg" in text or "läuft bereits" in text:
        return "APT wird gerade von einem anderen Prozess verwendet (z. B. automatische Updates). Bitte später erneut versuchen."
    for l in reversed(lines):
        if l.startswith("E:") or l.startswith("Zeitüberschreitung"):
            return l[:300]
    return (lines[-1] if lines else f"Abbruch mit Exit-Code {code}")[:300]


def _run(job):
    args = [SUDO, "-n", HELPER, "apt-stream", job["action"], *([job["package"]] if job["package"] else [])]
    lines, code = [], 1
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", bufsize=1)
        for raw in proc.stdout:
            line = raw.rstrip("\n")[:MAX_LINE_LEN]
            with _lock:
                job["_lines"].append(line)
                job["_n"] += 1
                job["_p"].feed(line)
            lines.append(line)
            lines = lines[-60:]
        code = proc.wait()
    except OSError as e:
        lines.append(f"Systemhelfer nicht verfügbar: {e}")
    with _lock:
        job["status"] = "ok" if code == 0 else "error"
        job["finished"] = time.time()
        job["summary"] = _summary(job, code, lines)
        summary = job["summary"]
    audit(job["user"], f"apt_{job['action']}", "ok" if code == 0 else "fehler", f"{job['package'] or ''} {summary}".strip()[:300])


def _public(job, since=0):
    p = job["_p"]
    base = job["_n"] - len(job["_lines"])
    since = max(since, base)
    done, total = p.counter()
    end = job["finished"] or time.time()
    pct = 100 if job["status"] == "ok" else p.percent()
    return {"id": job["id"], "action": job["action"], "package": job["package"], "status": job["status"],
            "started": job["started"], "finished": job["finished"], "elapsed": int(end - job["started"]),
            "age": int(time.time() - job["finished"]) if job["finished"] else 0,
            "phase": p.phase, "current": p.current, "done": done, "total": total, "pct": pct,
            "summary": i18n.t(job["summary"]), "lines": list(job["_lines"])[since - base:], "next": job["_n"]}


@r.post("/job", status_code=202)
def start_job(body: JobIn, admin=Depends(require("admin"))):
    global _job, _next_id
    if body.action in ("install", "remove") and not body.package:
        raise HTTPException(422, "Paketname fehlt")
    with _lock:
        if _job and _job["status"] == "running":
            raise HTTPException(409, "Es läuft bereits eine Wartungsaktion")
        job = _job = {"id": _next_id, "action": body.action, "package": body.package if body.action in ("install", "remove") else None,
                      "status": "running", "started": time.time(), "finished": None, "summary": "", "user": admin["username"],
                      "_p": Progress(body.action), "_lines": deque(maxlen=MAX_LINES), "_n": 0}
        _next_id += 1
    audit(admin["username"], f"apt_{body.action}", "gestartet", job["package"] or "")
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    with _lock:
        return {"ok": True, "job": _public(job, job["_n"])}


@r.get("/job")
def get_job(since: int = 0, admin=Depends(require("admin"))):
    with _lock:
        return {"ok": True, "job": _public(_job, max(0, since)) if _job else None}
