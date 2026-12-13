import asyncio, json, os, re, secrets, shutil, threading, time, urllib.request
from typing import Annotated, Literal
from urllib.parse import urlparse, unquote
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from .core import audit, require, require_feature
from .admin_routes import _call

r = APIRouter(prefix="/api/vm", dependencies=[Depends(require_feature("vms"))])
ISO_DIR = os.environ.get("SM_ISO_DIR", "/var/lib/libvirt/iso")
NAME = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,62}$")]
SNAP = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")]
TARGET = Annotated[str, StringConstraints(pattern=r"^((sd|vd|hd)[a-z]{1,2}|new)$")]
ISO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ +()-]{0,150}\.iso$", re.I)
CHUNK = 1 << 20
MIN_FREE = 512 << 20


def _done(user, action, data, detail=""):
    audit(user["username"], action, "ok" if data.get("ok") else "fehler",
          f"{detail} {data.get('message') or data.get('error') or ''}".strip()[:300])
    return data


class CreateIn(BaseModel):
    name: NAME
    os: Literal["linux", "windows", "other"]
    iso: Annotated[str, StringConstraints(max_length=4096)]
    cpus: int
    memory_mb: int
    disk_gb: int
    network: Literal["nat", "lan"] = "nat"
    firmware: Literal["bios", "uefi", "uefi-tpm"] = "bios"
    autostart: bool = False


class SettingsIn(BaseModel):
    cpus: int
    memory_mb: int


class ResizeIn(BaseModel):
    target: TARGET
    size_gb: int


class MediaIn(BaseModel):
    target: TARGET
    iso: Annotated[str, StringConstraints(max_length=4096)] | None = None


class DeleteIn(BaseModel):
    disks: bool = False


class CloneIn(BaseModel):
    name: NAME


class SnapshotIn(BaseModel):
    action: Literal["create", "revert", "delete"]
    name: SNAP


class IsoPathIn(BaseModel):
    path: Annotated[str, StringConstraints(max_length=4096)]


class DownloadIn(BaseModel):
    url: Annotated[str, StringConstraints(max_length=2048)]
    name: Annotated[str, StringConstraints(max_length=160)] = ""


@r.get("/host")
def host(admin=Depends(require("admin"))):
    return _call("vms", "host")


@r.get("/isos")
def isos(admin=Depends(require("admin"))):
    return _call("vms", "isos")


@r.get("/{name}/info")
def info(name: NAME, admin=Depends(require("admin"))):
    return _call("vms", "info", name)


@r.post("/create")
def create(body: CreateIn, admin=Depends(require("admin"))):
    data = _call("vms", "create", body.model_dump_json(), timeout=660)
    return _done(admin, "vm_create", data, f"{body.name} ({body.cpus} CPU, {body.memory_mb} MB, {body.disk_gb} GB, {body.network})")


@r.post("/{name}/settings")
def settings(name: NAME, body: SettingsIn, admin=Depends(require("admin"))):
    return _done(admin, "vm_settings", _call("vms", "set", name, str(body.cpus), str(body.memory_mb)), name)


@r.post("/{name}/resize")
def resize(name: NAME, body: ResizeIn, admin=Depends(require("admin"))):
    return _done(admin, "vm_resize", _call("vms", "resize", name, body.target, str(body.size_gb), timeout=150), name)


@r.post("/{name}/media")
def media(name: NAME, body: MediaIn, admin=Depends(require("admin"))):
    return _done(admin, "vm_media", _call("vms", "media", name, body.target, body.iso or "eject"), name)


@r.post("/{name}/delete")
def delete(name: NAME, body: DeleteIn, admin=Depends(require("admin"))):
    return _done(admin, "vm_delete", _call("vms", "delete", name, "disks" if body.disks else "keep", timeout=120), name)


@r.post("/{name}/clone")
def clone(name: NAME, body: CloneIn, admin=Depends(require("admin"))):
    return _done(admin, "vm_clone", _call("vms", "clone", name, body.name, timeout=7260), f"{name} -> {body.name}")


@r.post("/{name}/snapshot")
def snapshot(name: NAME, body: SnapshotIn, admin=Depends(require("admin"))):
    return _done(admin, f"vm_snapshot_{body.action}", _call("vms", "snapshot", name, body.action, body.name, timeout=960), f"{name}/{body.name}")


@r.post("/iso-delete")  # nicht /isos/delete: das würde die Route /{name}/delete abfangen (VM namens „isos“)
def iso_delete(body: IsoPathIn, admin=Depends(require("admin"))):
    return _done(admin, "iso_delete", _call("vms", "iso-delete", body.path), body.path)


def _iso_target(name):
    name = (name or "").strip()
    if not ISO_NAME.fullmatch(name):
        raise HTTPException(400, "Ungültiger Dateiname (muss auf .iso enden, keine Sonderzeichen)")
    if not os.path.isdir(ISO_DIR) or not os.access(ISO_DIR, os.W_OK):
        raise HTTPException(503, f"ISO-Ordner {ISO_DIR} fehlt oder ist nicht beschreibbar; bitte install.sh erneut ausführen")
    target = os.path.join(ISO_DIR, name)
    if os.path.lexists(target) or any(j["name"] == name and j["state"] == "running" for j in _jobs.values()):
        raise HTTPException(409, f"„{name}“ existiert bereits")
    return name, target


def _check_space(size):
    if size and size > shutil.disk_usage(ISO_DIR).free - MIN_FREE:
        raise HTTPException(507, "Nicht genug Speicherplatz auf dem Laufwerk")


@r.put("/isos/upload")
async def iso_upload(request: Request, name: str, admin=Depends(require("admin"))):
    name, target = _iso_target(name)
    try:
        _check_space(int(request.headers.get("content-length") or 0))
    except ValueError:
        pass
    tmp = os.path.join(ISO_DIR, f".upload-{secrets.token_hex(6)}.part")
    done, written = False, 0
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        buf = bytearray()
        with os.fdopen(fd, "wb") as f:
            async for part in request.stream():
                buf += part
                if len(buf) >= CHUNK:
                    await asyncio.to_thread(f.write, bytes(buf)); written += len(buf); buf.clear()
            if buf:
                await asyncio.to_thread(f.write, bytes(buf)); written += len(buf)
        os.replace(tmp, target)
        done = True
    except OSError as e:
        raise HTTPException(500, f"Speichern fehlgeschlagen: {e.strerror or e}") from e
    finally:
        if not done:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    audit(admin["username"], "iso_upload", "ok", f"{target} ({written} Bytes)")
    return {"ok": True, "message": f"„{name}“ hochgeladen", "name": name, "path": target}


_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def _download(job, url, target):
    tmp = os.path.join(ISO_DIR, f".download-{job['id']}.part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "server-management/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(tmp, "wb") as f:
            job["total"] = int(resp.headers.get("Content-Length") or 0)
            if job["total"] and job["total"] > shutil.disk_usage(ISO_DIR).free - MIN_FREE:
                raise OSError("Nicht genug Speicherplatz auf dem Laufwerk")
            while not job["cancel"]:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                job["done"] += len(chunk)
        if job["cancel"]:
            job["state"], job["error"] = "cancelled", "Abgebrochen"
        elif os.path.lexists(target):
            job["state"], job["error"] = "error", "Datei existiert inzwischen bereits"
        else:
            os.replace(tmp, target)
            job["state"] = "done"
    except Exception as e:
        job["state"], job["error"] = "error", str(getattr(e, "reason", None) or e)[:300]
    finally:
        if job["state"] != "done":
            try:
                os.unlink(tmp)
            except OSError:
                pass
        job["finished"] = time.time()
        audit(job["user"], "iso_download", "ok" if job["state"] == "done" else "fehler", f"{url} -> {target} {job.get('error') or ''}"[:300])


@r.post("/isos/download")
def iso_download(body: DownloadIn, admin=Depends(require("admin"))):
    u = urlparse(body.url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise HTTPException(400, "Bitte eine http(s)-Adresse angeben")
    name = body.name.strip() or os.path.basename(unquote(u.path))
    with _lock:
        name, target = _iso_target(name)
        for k in [k for k, j in _jobs.items() if j["state"] != "running" and time.time() - j.get("finished", 0) > 3600]:
            del _jobs[k]
        job = {"id": secrets.token_hex(6), "name": name, "url": body.url.strip(), "user": admin["username"], "state": "running",
               "done": 0, "total": 0, "error": "", "cancel": False, "started": time.time()}
        _jobs[job["id"]] = job
    threading.Thread(target=_download, args=(job, job["url"], target), daemon=True).start()
    audit(admin["username"], "iso_download", "gestartet", body.url[:300])
    return {"ok": True, "id": job["id"], "message": f"Download von „{name}“ gestartet", "name": name, "path": target}


@r.get("/isos/downloads")
def iso_downloads(admin=Depends(require("admin"))):
    return {"downloads": [{k: v for k, v in j.items() if k not in ("cancel", "user")} for j in _jobs.values()]}


@r.post("/isos/downloads/{job_id}/cancel")
def iso_download_cancel(job_id: str, admin=Depends(require("admin"))):
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Download nicht gefunden")
    job["cancel"] = True
    return {"ok": True, "message": "Download wird abgebrochen"}


FIND_SECONDS, FIND_DIRS, FIND_MAX = 4.0, 50_000, 200


def _find_isos(starts, c):
    from . import files_routes as fr
    skip = {os.path.realpath(ISO_DIR), "/var/lib/libvirt/images"} | fr.SEARCH_SKIP
    out, seen, dirs, t0, truncated = [], set(), 0, time.monotonic(), False
    for start in starts:
        stack = [start]
        while stack:
            d = stack.pop()
            dirs += 1
            if dirs > FIND_DIRS or time.monotonic() - t0 > FIND_SECONDS or len(out) >= FIND_MAX:
                truncated = True
                break
            try:
                with os.scandir(d) as it:
                    for e in it:
                        full = os.path.join(d, e.name)
                        if e.name.startswith(".") or full in skip or fr.blocked(full, c):
                            continue
                        try:
                            if e.is_symlink():
                                continue
                            if e.is_dir(follow_symlinks=False):
                                stack.append(full)
                            elif e.name.lower().endswith(".iso") and e.is_file(follow_symlinks=False) and full not in seen:
                                st = e.stat(follow_symlinks=False)
                                seen.add(full)
                                out.append({"path": full, "name": e.name, "size": st.st_size, "mtime": int(st.st_mtime), "dir": d})
                        except OSError:
                            continue
            except OSError:
                continue
    out.sort(key=lambda x: -x["mtime"])
    return out, truncated


@r.get("/isos/find")
def iso_find(admin=Depends(require("admin"))):
    from . import files_routes as fr
    c = fr.eff(admin)
    starts = list(dict.fromkeys(c["base"] + ([c["home"]] if c.get("home") else [])))
    starts = [s for s in starts if os.path.isdir(s) and not fr.blocked(s, c)]
    isos, truncated = _find_isos(starts, c)
    return {"ok": True, "isos": isos, "searched": starts, "truncated": truncated}


@r.post("/isos/import")
def iso_import(body: IsoPathIn, admin=Depends(require("admin"))):
    from . import files_routes as fr
    c = fr.eff(admin)
    src, _ = fr.resolve(body.path, c)
    if not os.path.isfile(src) or not src.lower().endswith(".iso"):
        raise HTTPException(400, "Bitte eine .iso-Datei wählen")
    if os.path.dirname(src) == os.path.realpath(ISO_DIR):
        raise HTTPException(409, f"„{os.path.basename(src)}“ liegt bereits im ISO-Ordner")
    name = re.sub(r"[^A-Za-z0-9._ +()-]", "-", os.path.basename(src)).lstrip("._ -+()") or "image.iso"
    name, target = _iso_target(name)
    _check_space(os.path.getsize(src))
    tmp = os.path.join(ISO_DIR, f".import-{secrets.token_hex(6)}.part")

    def runner(job, items):
        fr._run_job(job, items)
        if job["state"] == "done" and not job["errors"] and os.path.exists(tmp):
            try:
                os.replace(tmp, target)
            except OSError as e:
                job["errors"].append({"name": name, "error": fr.fs_error(e).detail})
        if os.path.exists(tmp):
            fr._discard(tmp)
        audit(admin["username"], "iso_import", "ok" if os.path.exists(target) else "fehler", f"{src} -> {target}"[:300])

    job = fr.start_job("copy", [(src, tmp)], admin, runner=runner, dest=ISO_DIR)
    job["name"] = name
    return {"ok": True, "message": f"„{name}“ wird in den ISO-Ordner kopiert", "job": fr.job_view(job), "name": name, "path": target}
