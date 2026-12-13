"""Dateibrowser: Ordner ansehen, hoch-/herunterladen, streamen, anlegen, umbenennen, verschieben, kopieren, löschen.

Sicherheitsregeln (gelten für jede Anfrage, die Prüfung passiert nur hier auf dem Server):
- Nur Pfade innerhalb der Speicherorte aus /etc/server-management/files.json (root-eigen, von install.sh geschrieben).
- Geschützte Pfade (Projektordner, Datenordner) sind unsichtbar und nicht veränderbar. Sonst könnte ein Operator
  den Code des Dashboards überschreiben und sich damit Admin-Rechte verschaffen.
- Symlinks werden aufgelöst und müssen wieder innerhalb der Speicherorte landen.
- Dateien werden nur mit festen, ungefährlichen Typen "inline" gezeigt (kein HTML/SVG/PDF), alles andere als Download.
"""
import asyncio, errno, json, mimetypes, os, pwd, re, secrets, shutil, stat, tarfile, threading, time, zipfile
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, StringConstraints
from . import i18n
from .core import DATA_DIR, audit, db, require

r = APIRouter(prefix="/api/files")
CONFIG = Path(os.environ.get("SM_FILES_CONFIG", "/etc/server-management/files.json"))
SHARES_STATE = Path(os.environ.get("SM_SHARES_STATE", "/etc/server-management/shares.json"))
PROJECT = Path(__file__).resolve().parents[2]
LIST_LIMIT = 5000
MIN_FREE = 256 * 1024 * 1024
CHUNK = 1024 * 1024
SERVICE_USER = pwd.getpwuid(os.getuid()).pw_name
PERM = (f"Keine Berechtigung: Der Dienst läuft als Benutzer „{SERVICE_USER}“ und darf hier nicht zugreifen. "
        f"Für die Speicherorte setzt „sudo ./install.sh“ die Rechte; für andere Ordner z. B. „sudo setfacl -R -m u:{SERVICE_USER}:rwX <Ordner>“.")

Path_ = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=255)]


_cfg = (None, None)


def load_cfg():
    global _cfg
    try:
        mt = CONFIG.stat().st_mtime
    except OSError:
        mt = 0
    if _cfg[0] == mt and _cfg[1]:
        return _cfg[1]
    try:
        if mt:
            d = json.loads(CONFIG.read_text())
            roots = [os.path.realpath(p) for p in d["roots"]]
            exclude = [os.path.realpath(p) for p in d.get("exclude", [])]
            admin_roots = [os.path.realpath(p) for p in d.get("admin_roots", [])]
            owner = d.get("owner")
        else:
            roots, exclude, admin_roots, owner = [os.path.realpath(PROJECT.parent)], [], [], None
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(500, f"Konfiguration {CONFIG} ist ungültig (sudo ./install.sh ausführen)")
    exclude = sorted(set(exclude) | {os.path.realpath(PROJECT), os.path.realpath(DATA_DIR), "/proc", "/sys", "/dev"})
    try:
        home = os.path.realpath(pwd.getpwnam(owner).pw_dir) if owner else None
    except (KeyError, TypeError):
        home = None
    _cfg = (mt, {"roots": roots, "admin_roots": admin_roots, "exclude": exclude, "home": home})
    return _cfg[1]


def eff(user):
    """Wirksame Konfiguration für diesen Benutzer. Operatoren sehen nur die Speicherorte (roots); Admins zusätzlich
    admin_roots (Standard: das ganze System "/"). Geschrieben wird immer als Dienstbenutzer: es gelten die normalen
    Dateirechte, ein Admin kann also nur ändern, was der Dienstbenutzer ändern darf."""
    c = load_cfg()
    if user.get("role") != "admin" or not c["admin_roots"]:
        return {**c, "all_roots": set(c["roots"]), "base": c["roots"], "slash": False}
    roots = list(dict.fromkeys(c["admin_roots"] + c["roots"]))
    return {**c, "roots": roots, "all_roots": set(roots), "base": c["roots"], "slash": "/" in roots}


def in_base(p, c):
    return any(inside(p, x) for x in c["base"]) and not blocked(p, c)


def inside(p, base):
    return p == base or p.startswith(base.rstrip(os.sep) + os.sep)


def root_of(p, c):
    return next((x for x in c["roots"] if inside(p, x)), None)


def blocked(p, c):
    return any(inside(p, x) for x in c["exclude"])


def contains_blocked(p, c):
    return any(inside(x, p) for x in c["exclude"])


def valid_name(n):
    if (not isinstance(n, str) or not n or n in (".", "..") or "/" in n or "\0" in n or n != n.strip()
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in n) or len(n.encode()) > 255):
        raise HTTPException(400, "Ungültiger Name (keine Schrägstriche, keine Steuerzeichen, kein Leerzeichen am Rand)")
    return n


def resolve(raw, c=None):
    c = c or load_cfg()
    if not isinstance(raw, str) or not raw.startswith("/") or "\0" in raw or len(raw) > 4096:
        raise HTTPException(400, "Ungültiger Pfad")
    p = os.path.realpath(raw)
    root = root_of(p, c)
    if not root or blocked(p, c):
        raise HTTPException(403, "Kein Zugriff auf diesen Pfad")
    return p, root


def resolve_entry(raw, c):
    raw = raw.rstrip("/") if isinstance(raw, str) else raw
    if not isinstance(raw, str) or not raw.startswith("/"):
        raise HTTPException(400, "Ungültiger Pfad")
    parent, _ = resolve(os.path.dirname(raw) or "/", c)
    p = os.path.join(parent, valid_name(os.path.basename(raw)))
    if not os.path.lexists(p):
        raise HTTPException(410, f"„{os.path.basename(p)}“ existiert nicht mehr")
    if p in c.get("all_roots", c["roots"]) or blocked(p, c) or contains_blocked(p, c):
        raise HTTPException(403, f"„{os.path.basename(p)}“ ist geschützt und kann nicht geändert werden")
    return p


def fs_error(e):
    if isinstance(e, HTTPException):
        return e
    if isinstance(e, PermissionError):
        return HTTPException(403, PERM)
    if isinstance(e, FileNotFoundError):
        return HTTPException(410, "Nicht mehr vorhanden")
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        return HTTPException(507, "Nicht genug Speicherplatz")
    if isinstance(e, OSError) and e.errno == errno.ENAMETOOLONG:
        return HTTPException(400, "Name zu lang")
    return HTTPException(500, f"Dateisystemfehler: {e.strerror or e}")


_sh = (None, [])


def shares():
    global _sh
    try:
        mt = SHARES_STATE.stat().st_mtime
    except OSError:
        return []
    if _sh[0] != mt:
        try:
            data = [s for s in json.loads(SHARES_STATE.read_text())["shares"] if isinstance(s, dict) and s.get("path")]
        except (OSError, ValueError, KeyError, TypeError):
            data = []
        _sh = (mt, data)
    return _sh[1]


def share_guard(p):
    for s in shares():
        if inside(s["path"], p):
            raise HTTPException(409, f"„{os.path.basename(p)}“ ist als Netzwerkfreigabe „{s['name']}“ eingerichtet "
                                     "(oder enthält eine). Bitte zuerst die Freigabe entfernen.")


mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/mp4", ".m4v")
mimetypes.add_type("audio/ogg", ".opus")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/mp4", ".m4a")
TEXT = {".txt", ".log", ".md", ".json", ".yml", ".yaml", ".ini", ".conf", ".cfg", ".csv", ".tsv", ".xml", ".html", ".htm",
        ".css", ".js", ".py", ".sh", ".service", ".toml", ".env", ".sql", ".srt", ".vtt", ".nfo"}


def kind_of(name):
    ext = os.path.splitext(name)[1].lower()
    mime = mimetypes.guess_type(name)[0] or ""
    if mime.startswith("video/"):
        return "video", mime
    if mime.startswith("audio/"):
        return "audio", mime
    if mime.startswith("image/") and mime != "image/svg+xml":
        return "image", mime
    if ext in TEXT:
        return "text", "text/plain; charset=utf-8"
    return "other", mime or "application/octet-stream"


def entry(name, full, st, share=None):
    d = stat.S_ISDIR(st.st_mode)
    k = "dir" if d else kind_of(name)[0]
    return {"name": name, "path": full, "dir": d, "size": None if d else st.st_size, "mtime": int(st.st_mtime),
            "kind": k, "share": share}


USB_BASE = "/media/usb"


def system_storage(c):
    out = [{"name": os.path.basename(x) or x, "path": x} for x in c["base"] if x != USB_BASE]
    if c["slash"]:
        if c["home"] and c["home"] not in c["base"]:
            out.append({"name": "Home", "path": c["home"]})
        out.append({"name": "/", "path": "/"})
        out += [{"name": x, "path": x} for x in ("/mnt", "/media") if os.path.isdir(x)]
    return out


def load_sidebar(user):
    with db() as cx:
        row = cx.execute("SELECT data FROM places WHERE user_id=?", (user["id"],)).fetchone()
    try:
        d = json.loads(row["data"]) if row else {}
    except ValueError:
        d = {}
    if isinstance(d, list):
        d = {"pins": d}
    if not isinstance(d, dict):
        d = {}
    def typed(k, t):
        return d.get(k) if isinstance(d.get(k), t) else t()
    return {"pins": typed("pins", list), "order": typed("order", list), "names": typed("names", dict), "drives": typed("drives", dict)}


def save_sidebar(user, data):
    with db() as cx:
        cx.execute("INSERT INTO places(user_id, data) VALUES(?, ?) ON CONFLICT(user_id) DO UPDATE SET data=excluded.data",
                   (user["id"], json.dumps(data, ensure_ascii=False)))


def storage_places(c, sb):
    order = {p: i for i, p in enumerate(sb["order"]) if isinstance(p, str)}
    out = [{**x, "orig": x["name"], "name": str(sb["names"].get(x["path"]) or x["name"])[:40]} for x in system_storage(c)]
    return sorted(out, key=lambda x: order.get(x["path"], len(order)))


def user_pins(c, sb):
    fixed = {x["path"] for x in system_storage(c)} | {USB_BASE}
    out = []
    for it in sb["pins"]:
        try:
            p, _ = resolve(it["path"], c)
        except (HTTPException, KeyError, TypeError):
            continue
        if p not in fixed and os.path.isdir(p):
            out.append({"name": str(it.get("name") or os.path.basename(p))[:40], "path": p})
    return out


def sidebar(user, c=None):
    c = c or eff(user)
    sb = load_sidebar(user)
    return {"storage": storage_places(c, sb), "pins": user_pins(c, sb), "drive_names": sb["drives"]}


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class PlaceIn(BaseModel):
    name: Name
    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]


class PlacesIn(BaseModel):
    places: list[PlaceIn] | None = None
    storage_order: list[Annotated[str, StringConstraints(max_length=4096)]] | None = None
    storage_names: dict[str, Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]] | None = None
    drive_names: dict[Annotated[str, StringConstraints(max_length=80)], Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]] | None = None


def bad_name(n):
    return any(ord(ch) < 32 for ch in n)


@r.get("/places")
def get_places(user=Depends(require("operator"))):
    return sidebar(user)


@r.put("/places")
def put_places(body: PlacesIn, user=Depends(require("operator"))):
    c = eff(user)
    sb = load_sidebar(user)
    if body.places is not None:
        if len(body.places) > 30:
            raise HTTPException(400, "Höchstens 30 Orte")
        clean = []
        for pl in body.places:
            if bad_name(pl.name):
                raise HTTPException(400, f"„{pl.name[:20]}“: Ungültiger Name")
            try:
                p, _ = resolve(pl.path, c)
            except HTTPException as e:
                raise HTTPException(e.status_code, f"„{pl.name}“: {e.detail}")
            if not os.path.isdir(p):
                raise HTTPException(400, f"„{pl.name}“: {pl.path} ist kein vorhandener Ordner")
            clean.append({"name": pl.name, "path": p})
        sb["pins"] = clean
    known = {x["path"] for x in system_storage(c)}
    if body.storage_order is not None:
        sb["order"] = [p for p in dict.fromkeys(body.storage_order) if p in known]
    if body.storage_names is not None:
        for n in body.storage_names.values():
            if bad_name(n):
                raise HTTPException(400, f"„{n[:20]}“: Ungültiger Name")
        sb["names"] = {p: n for p, n in body.storage_names.items() if p in known and n}
    if body.drive_names is not None:
        if len(body.drive_names) > 50:
            raise HTTPException(400, "Zu viele Laufwerksnamen")
        for n in body.drive_names.values():
            if bad_name(n):
                raise HTTPException(400, f"„{n[:20]}“: Ungültiger Name")
        sb["drives"] = {k: n for k, n in body.drive_names.items() if n and not bad_name(k)}
    save_sidebar(user, sb)
    return sidebar(user, c)


@r.get("/list")
def list_dir(path: str = "", hidden: bool = False, user=Depends(require("operator"))):
    c = eff(user)
    places = sidebar(user, c)
    if not path:
        if len(c["base"]) > 1 and not c["slash"]:
            return {"path": "", "root": None, "entries": [
                {"name": x, "path": x, "dir": True, "size": None, "mtime": 0, "kind": "dir", "share": None, "shareable": True} for x in c["roots"]],
                "truncated": False, "free": None, "total": None, "writable": False, "multi": True, **places}
        path = c["base"][0]
    p, root = resolve(path, c)
    if not os.path.isdir(p):
        raise HTTPException(400, "Das ist kein Ordner")
    shared = {s["path"]: s["name"] for s in shares()}
    with db() as cx:
        linked = {x[0] for x in cx.execute("SELECT path FROM links WHERE expires IS NULL OR expires > ?", (int(time.time()),))}
    out, truncated = [], False
    try:
        with os.scandir(p) as it:
            for e in it:
                if not hidden and e.name.startswith("."):
                    continue
                full = os.path.join(p, e.name)
                try:
                    if e.is_symlink():
                        target = os.path.realpath(full)
                        if not root_of(target, c) or blocked(target, c):
                            continue
                        st = os.stat(full)
                    else:
                        if blocked(full, c):
                            continue
                        st, target = e.stat(follow_symlinks=False), full
                except OSError:
                    continue
                if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    continue
                out.append({**entry(e.name, full, st, shared.get(target)), "link": target in linked, "shareable": stat.S_ISREG(st.st_mode) or in_base(target, c)})
                if len(out) >= LIST_LIMIT:
                    truncated = True
                    break
    except OSError as e:
        raise fs_error(e)
    du = shutil.disk_usage(p)
    return {"path": p, "root": root, "entries": out, "truncated": truncated, "free": du.free, "total": du.total,
            "writable": os.access(p, os.W_OK | os.X_OK), "multi": len(c["roots"]) > 1 and not c["slash"], **places,
            "in_base": in_base(p, c)}


SEARCH_MAX, SEARCH_SECONDS, SEARCH_DIRS = 500, 4.0, 100_000
SEARCH_SKIP = {"/proc", "/sys", "/dev", "/run", "/snap"}


@r.get("/search")
def search(path: str = "", q: str = "", hidden: bool = False, user=Depends(require("operator"))):
    words = q.lower().split()
    if not words or len(q) > 200:
        raise HTTPException(400, "Bitte einen Suchbegriff eingeben")
    c = eff(user)
    start, root = resolve(path or c["base"][0], c)
    if not os.path.isdir(start):
        raise HTTPException(400, "Das ist kein Ordner")
    shared = {s["path"]: s["name"] for s in shares()}
    with db() as cx:
        linked = {x[0] for x in cx.execute("SELECT path FROM links WHERE expires IS NULL OR expires > ?", (int(time.time()),))}
    out, stack, dirs, reason, t0 = [], [start], 0, None, time.monotonic()
    while stack:
        d = stack.pop()
        dirs += 1
        if dirs > SEARCH_DIRS:
            reason = "dirs"; break
        if time.monotonic() - t0 > SEARCH_SECONDS:
            reason = "time"; break
        try:
            with os.scandir(d) as it:
                found = []
                for e in it:
                    if not hidden and e.name.startswith("."):
                        continue
                    full = os.path.join(d, e.name)
                    if blocked(full, c):
                        continue
                    try:
                        if e.is_symlink():
                            continue
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    isdir = stat.S_ISDIR(st.st_mode)
                    if isdir and full not in SEARCH_SKIP:
                        found.append(full)
                    if (isdir or stat.S_ISREG(st.st_mode)) and all(w in e.name.lower() for w in words):
                        out.append({**entry(e.name, full, st, shared.get(full)), "link": full in linked, "shareable": not isdir or in_base(full, c),
                                    "dir_path": d})
                        if len(out) >= SEARCH_MAX:
                            reason = "max"; break
                stack.extend(sorted(found, reverse=True))
        except OSError:
            continue
        if reason:
            break
    return {"path": start, "root": root, "entries": out, "truncated": bool(reason), "reason": reason, "searched_dirs": dirs}


@r.get("/download")
def download(request: Request, path: str, inline: bool = False, user=Depends(require("operator"))):
    p, _ = resolve(path, eff(user))
    if not os.path.isfile(p):
        raise HTTPException(404, "Datei nicht gefunden")
    name = os.path.basename(p)
    kind, mime = kind_of(name)
    show = inline and kind != "other"
    if not show and not request.headers.get("range"):
        audit(user["username"], "file_download", "ok", p[:300])
    try:
        return FileResponse(p, media_type=mime if show else "application/octet-stream", filename=name,
                            content_disposition_type="inline" if show else "attachment",
                            headers={"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff",
                                     "Cache-Control": "private, no-transform"})
    except OSError as e:
        raise fs_error(e)


def ensure_dirs(base, rel, c=None):
    c = c or load_cfg()
    parts = [valid_name(x) for x in rel.split("/") if x]
    if len(parts) > 40:
        raise HTTPException(400, "Ordnerstruktur zu tief")
    cur = base
    try:
        for part in parts:
            cur = os.path.join(cur, part)
            if blocked(cur, c):
                raise HTTPException(403, "Kein Zugriff auf diesen Pfad")
            if not os.path.lexists(cur):
                os.mkdir(cur, 0o775)
            elif not os.path.isdir(cur):
                raise HTTPException(409, f"„{part}“ existiert bereits als Datei")
    except OSError as e:
        raise fs_error(e)
    return resolve(cur, c)[0]


@r.put("/upload")
async def upload(request: Request, path: str, name: str, overwrite: bool = False, mtime: int | None = None,
                 rel: str = "", user=Depends(require("operator"))):
    c = eff(user)
    d, _ = resolve(path, c)
    if not os.path.isdir(d):
        raise HTTPException(400, "Zielordner existiert nicht")
    if rel:
        d = ensure_dirs(d, rel, c)
    name = valid_name(name)
    target = os.path.join(d, name)
    if os.path.lexists(target):
        if not overwrite:
            raise HTTPException(409, f"„{name}“ existiert bereits")
        if os.path.isdir(target) or os.path.islink(target):
            raise HTTPException(409, f"„{name}“ ist ein Ordner oder Verweis und kann nicht überschrieben werden")
    try:
        size = int(request.headers.get("content-length") or 0)
    except ValueError:
        size = 0
    if size and size > shutil.disk_usage(d).free - MIN_FREE:
        raise HTTPException(507, "Nicht genug Speicherplatz auf dem Laufwerk")
    tmp = os.path.join(d, f".upload-{secrets.token_hex(6)}.part")
    done = False
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o664)
        written, buf = 0, bytearray()
        with os.fdopen(fd, "wb") as f:
            async for part in request.stream():
                buf += part
                if len(buf) >= CHUNK:
                    await asyncio.to_thread(f.write, bytes(buf)); written += len(buf); buf.clear()
            if buf:
                await asyncio.to_thread(f.write, bytes(buf)); written += len(buf)
        if mtime and 0 < mtime < time.time() + 86400:
            os.utime(tmp, (time.time(), mtime))
        os.replace(tmp, target)
        done = True
    except BaseException as e:
        if isinstance(e, (OSError, HTTPException)):
            raise fs_error(e)
        raise
    finally:
        if not done:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    audit(user["username"], "file_upload", "ok", f"{target} ({written} Bytes)"[:300])
    return {"ok": True, "name": name, "size": written}


STORED_EXT = {".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".jar", ".pdf", ".docx", ".xlsx", ".pptx", ".odt"}


class _Sink:
    def __init__(self):
        self.buf, self.pos = bytearray(), 0
    def write(self, b):
        self.buf += b; self.pos += len(b); return len(b)
    def flush(self):
        pass
    def tell(self):
        return self.pos
    def take(self):
        data = bytes(self.buf); self.buf.clear(); return data


def _walk_zip(items, c):
    for top, arc in items:
        if os.path.isdir(top):
            yield top, arc, True
            for dp, dns, fns in os.walk(top):
                dns[:] = sorted(x for x in dns if not blocked(os.path.join(dp, x), c) and not os.path.islink(os.path.join(dp, x)))
                rel = os.path.relpath(dp, top)
                base = arc if rel == "." else arc + "/" + rel.replace(os.sep, "/")
                for x in dns:
                    yield os.path.join(dp, x), base + "/" + x, True
                for x in sorted(fns):
                    yield os.path.join(dp, x), base + "/" + x, False
        else:
            yield top, arc, False


def zip_chunks(items, c, job=None):
    sink, skipped = _Sink(), []
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as zf:
        for p, arc, is_dir in _walk_zip(items, c):
            try:
                if is_dir:
                    zf.writestr(zipfile.ZipInfo.from_file(p, arc, strict_timestamps=False), b"")
                    continue
                if os.path.islink(p) or not os.path.isfile(p) or blocked(p, c):
                    continue
                zi = zipfile.ZipInfo.from_file(p, arc, strict_timestamps=False)
                if job:
                    job["current"] = os.path.basename(p)
                zi.compress_type = zipfile.ZIP_STORED if kind_of(p)[0] in ("video", "audio", "image") or os.path.splitext(p)[1].lower() in STORED_EXT else zipfile.ZIP_DEFLATED
                with open(p, "rb") as src, zf.open(zi, "w", force_zip64=zi.file_size > 0x7FFFFFFF) as dst:
                    while True:
                        chunk = src.read(CHUNK)
                        if not chunk:
                            break
                        dst.write(chunk)
                        if job:
                            job["done_bytes"] += len(chunk)
                            if job["cancel"]:
                                raise Cancelled()
                        if len(sink.buf) >= CHUNK // 2:
                            yield sink.take()
                if job:
                    job["done_files"] += 1
            except OSError:
                skipped.append(arc)
        if skipped:
            zf.writestr("NICHT-ENTHALTEN.txt", "Diese Dateien konnten nicht gelesen werden:\n" + "\n".join(skipped[:500]) + "\n")
    yield sink.take()


def zip_response(items, name, c):
    ascii_name = "".join(ch if ch.isascii() and ch not in '"\\/' and ord(ch) >= 32 else "_" for ch in name) or "download"
    return StreamingResponse(zip_chunks(items, c), media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}.zip\"; filename*=UTF-8''{quote(name)}.zip",
                                      "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                                      "Content-Security-Policy": "sandbox"})


@r.get("/zip")
def zip_download(path: list[str] = Query(...), user=Depends(require("operator"))):
    c = eff(user)
    if not path or len(path) > 200:
        raise HTTPException(400, "Keine Auswahl")
    parents = {os.path.dirname(x.rstrip("/")) for x in path}
    if len(parents) != 1:
        raise HTTPException(400, "Nur Einträge aus demselben Ordner")
    items = []
    for raw in path:
        p, _ = resolve(raw, c)
        if not os.path.exists(p):
            raise HTTPException(410, "Eintrag existiert nicht mehr")
        items.append((p, valid_name(os.path.basename(raw.rstrip("/")))))
    name = items[0][1] if len(items) == 1 else (os.path.basename(next(iter(parents))) or "Auswahl")
    audit(user["username"], "file_zip", "ok", (", ".join(x[0] for x in items))[:300])
    return zip_response(items, name, c)


JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()


class Cancelled(Exception):
    pass


def _scan(src):
    if os.path.isdir(src) and not os.path.islink(src):
        n = b = 0
        for dp, _, fns in os.walk(src):
            for x in fns:
                n += 1
                fp = os.path.join(dp, x)
                try:
                    b += 0 if os.path.islink(fp) else os.lstat(fp).st_size
                except OSError:
                    pass
        return n, b
    try:
        return 1, 0 if os.path.islink(src) else os.lstat(src).st_size
    except OSError:
        return 1, 0


def _copy_item(job, src, dst, top=False):
    if job["cancel"]:
        raise Cancelled()
    if os.path.islink(src):
        os.symlink(os.readlink(src), dst)
        job["_top_created"] |= top
        job["done_files"] += 1
    elif os.path.isdir(src):
        os.mkdir(dst, 0o775)
        job["_top_created"] |= top
        for x in sorted(os.listdir(src)):
            _copy_item(job, os.path.join(src, x), os.path.join(dst, x))
    elif os.path.isfile(src):
        job["current"] = os.path.basename(src)
        with open(src, "rb") as a, open(dst, "xb") as b:
            job["_top_created"] |= top
            while True:
                if job["cancel"]:
                    raise Cancelled()
                chunk = a.read(CHUNK)
                if not chunk:
                    break
                b.write(chunk)
                job["done_bytes"] += len(chunk)
        try:  # nur die Zeiten, nicht die Rechte (ein chmod würde die ACL-Maske der Datei verkleinern)
            st = os.stat(src)
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
        job["done_files"] += 1


def _discard(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
    except OSError:
        pass


def _run_job(job, items):
    op = job["op"]
    try:
        job["state"] = "scan"
        for src, _ in items:
            n, b = _scan(src)
            job["total_files"] += n; job["total_bytes"] += b
        dest = os.path.dirname(items[0][1])
        if job["total_bytes"] > shutil.disk_usage(dest).free - MIN_FREE:
            raise OSError(errno.ENOSPC, "Nicht genug Speicherplatz")
        job["state"] = "running"
        for src, target in items:
            job["name"] = os.path.basename(src); job["_top_created"] = False
            try:
                _copy_item(job, src, target, top=True)
                if op == "move":
                    _discard(src) if os.path.isdir(src) and not os.path.islink(src) else os.unlink(src)
                job["done_items"] += 1
            except Cancelled:
                if job["_top_created"]:
                    _discard(target)
                job["state"] = "cancelled"
                return
            except OSError as e:
                if job["_top_created"]:
                    _discard(target)
                job["errors"].append({"name": os.path.basename(src), "error": fs_error(e).detail})
        job["state"] = "done"
    except OSError as e:
        job["errors"].append({"name": "", "error": fs_error(e).detail}); job["state"] = "error"
    except Exception as e:
        job["errors"].append({"name": "", "error": f"Unerwarteter Fehler: {e}"[:200]}); job["state"] = "error"
    finally:
        job["finished"] = time.time()
        ok = job["state"] == "done" and not job["errors"]
        audit(job["_user"], "file_move" if op == "move" else "file_copy", "ok" if ok else "fehler",
              f"{job['done_items']} von {len(items)} Einträgen nach {os.path.dirname(items[0][1])} ({job['state']})"[:300])


def start_job(op, items, user, runner=None, dest=None):
    with JOBS_LOCK:
        for k in [k for k, j in JOBS.items() if j["finished"] and time.time() - j["finished"] > 3600]:
            del JOBS[k]
        if sum(1 for j in JOBS.values() if not j["finished"]) >= 3:
            raise HTTPException(429, "Es laufen schon mehrere Kopiervorgänge, bitte warten")
        job = {"id": secrets.token_urlsafe(9), "op": op, "state": "scan", "total_files": 0, "done_files": 0, "total_bytes": 0, "done_bytes": 0,
               "total_items": len(items), "done_items": 0, "name": "", "current": "", "errors": [], "started": time.time(), "finished": None,
               "cancel": False, "dest": dest or os.path.dirname(items[0][1]), "_src": [x[0] for x in items], "_user": user["username"], "_uid": user["id"], "_top_created": False}
        JOBS[job["id"]] = job
    threading.Thread(target=runner or _run_job, args=(job, items), daemon=True).start()
    return job


def wait_job(job, limit=0.7):
    deadline = time.time() + limit
    while not job["finished"] and time.time() < deadline:
        time.sleep(0.05)
    return job_view(job)


def job_view(j):
    v = {k: v for k, v in j.items() if not k.startswith("_")}
    v["errors"] = [{**e, "error": i18n.t(e["error"])} for e in j["errors"]]
    return v


def get_job(jid, user):
    j = JOBS.get(jid)
    if not j or (j["_uid"] != user["id"] and user["role"] != "admin"):
        raise HTTPException(410, "Vorgang nicht mehr vorhanden")
    return j


@r.get("/jobs")
def list_jobs(user=Depends(require("operator"))):
    return [job_view(j) for j in JOBS.values() if j["_uid"] == user["id"] and (not j["finished"] or time.time() - j["finished"] < 600)]


@r.get("/jobs/{jid}")
def job_state(jid: str, user=Depends(require("operator"))):
    return job_view(get_job(jid, user))


@r.post("/jobs/{jid}/cancel")
def job_cancel(jid: str, user=Depends(require("operator"))):
    get_job(jid, user)["cancel"] = True
    return {"ok": True}


class MkdirIn(BaseModel):
    path: Path_
    name: Name


class RenameIn(BaseModel):
    path: Path_
    name: Name


class PathsIn(BaseModel):
    paths: list[Path_] = []


class PasteIn(BaseModel):
    op: Literal["move", "copy"]
    paths: list[Path_]
    dest: Path_


def _log(user, action, detail):
    audit(user["username"], action, "ok", detail[:300])


@r.post("/mkdir")
def mkdir(body: MkdirIn, user=Depends(require("operator"))):
    d, _ = resolve(body.path, eff(user))
    target = os.path.join(d, valid_name(body.name))
    if os.path.lexists(target):
        raise HTTPException(409, f"„{body.name}“ existiert bereits")
    try:
        os.mkdir(target, 0o775)
    except OSError as e:
        raise fs_error(e)
    _log(user, "file_mkdir", target)
    return {"ok": True}


@r.post("/rename")
def rename(body: RenameIn, user=Depends(require("operator"))):
    c = eff(user)
    src = resolve_entry(body.path, c)
    dst = os.path.join(os.path.dirname(src), valid_name(body.name))
    if dst == src:
        return {"ok": True}
    if os.path.lexists(dst):
        raise HTTPException(409, f"„{body.name}“ existiert bereits")
    share_guard(src)
    try:
        os.rename(src, dst)
    except OSError as e:
        raise fs_error(e)
    _log(user, "file_rename", f"{src} -> {dst}")
    return {"ok": True}


@r.post("/delete")
def delete(body: PathsIn, user=Depends(require("operator"))):
    if not body.paths or len(body.paths) > 500:
        raise HTTPException(400, "Keine Auswahl")
    c = eff(user)
    done, errors = 0, []
    for raw in body.paths:
        try:
            p = resolve_entry(raw, c)
            share_guard(p)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
            done += 1
            _log(user, "file_delete", p)
        except (OSError, HTTPException) as e:
            errors.append({"name": os.path.basename(str(raw).rstrip("/")), "error": fs_error(e).detail})
    return {"ok": not errors, "done": done, "errors": errors}


@r.post("/paste")
def paste(body: PasteIn, user=Depends(require("operator"))):
    if not body.paths or len(body.paths) > 500:
        raise HTTPException(400, "Keine Auswahl")
    c = eff(user)
    dest, _ = resolve(body.dest, c)
    if not os.path.isdir(dest):
        raise HTTPException(400, "Zielordner existiert nicht")
    items, clash = [], []
    for raw in body.paths:
        src = resolve_entry(raw, c)
        is_dir = os.path.isdir(src) and not os.path.islink(src)
        if is_dir and inside(dest, os.path.realpath(src)):
            raise HTTPException(400, f"„{os.path.basename(src)}“ kann nicht in sich selbst eingefügt werden")
        if body.op == "move":
            share_guard(src)
        target = os.path.join(dest, os.path.basename(src))
        if os.path.lexists(target):
            clash.append(os.path.basename(src))
        items.append((src, target))
    if clash:
        raise HTTPException(409, "Existiert im Zielordner bereits: " + ", ".join(clash[:5]) + (" …" if len(clash) > 5 else ""))
    done, errors, todo = 0, [], []
    for src, target in items:
        if body.op == "move":
            try:
                os.rename(src, target)
                done += 1
                _log(user, "file_move", f"{src} -> {target}")
                continue
            except OSError as e:
                if e.errno != errno.EXDEV:
                    errors.append({"name": os.path.basename(src), "error": fs_error(e).detail})
                    continue
        todo.append((src, target))
    if not todo:
        return {"ok": not errors, "done": done, "errors": errors}
    job = start_job(body.op, todo, user)
    return {"ok": not errors, "done": done, "errors": errors, "job": wait_job(job)}


TEXT_MAX = 2 * 1024 * 1024


class NewFileIn(BaseModel):
    path: Path_
    name: Name


class TextIn(BaseModel):
    path: Path_
    text: Annotated[str, StringConstraints(max_length=TEXT_MAX)]
    mtime_ns: str | None = None   # als Text: Nanosekunden passen nicht in eine JavaScript-Zahl
    force: bool = False


@r.post("/newfile")
def new_file(body: NewFileIn, user=Depends(require("operator"))):
    d, _ = resolve(body.path, eff(user))
    if not os.path.isdir(d):
        raise HTTPException(400, "Zielordner existiert nicht")
    target = os.path.join(d, valid_name(body.name))
    try:
        os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o664))
    except FileExistsError:
        raise HTTPException(409, f"„{body.name}“ existiert bereits")
    except OSError as e:
        raise fs_error(e)
    _log(user, "file_create", target)
    return {"ok": True, "path": target}


def _text_file(raw, c):
    p, _ = resolve(raw, c)
    if not os.path.isfile(p):
        raise HTTPException(404, "Datei nicht gefunden")
    return p


@r.get("/text")
def text_load(path: str, user=Depends(require("operator"))):
    p = _text_file(path, eff(user))
    try:
        st = os.stat(p)
        if st.st_size > TEXT_MAX:
            raise HTTPException(413, "Die Datei ist zu groß für den Editor (höchstens 2 MB)")
        with open(p, "rb") as f:
            data = f.read(TEXT_MAX + 1)
    except OSError as e:
        raise fs_error(e)
    try:
        if b"\0" in data:
            raise ValueError
        text = data.decode("utf-8")
    except ValueError:
        raise HTTPException(415, "Keine Textdatei (oder nicht UTF-8): kann nicht bearbeitet werden")
    return {"text": text, "mtime_ns": str(st.st_mtime_ns), "size": st.st_size, "writable": os.access(p, os.W_OK)}


@r.post("/text")
def text_save(body: TextIn, user=Depends(require("operator"))):
    p = _text_file(body.path, eff(user))
    data = body.text.encode("utf-8")
    if len(data) > TEXT_MAX:
        raise HTTPException(413, "Die Datei ist zu groß für den Editor (höchstens 2 MB)")
    try:
        st = os.stat(p)
        if body.mtime_ns and not body.force and str(st.st_mtime_ns) != body.mtime_ns:
            raise HTTPException(409, "Die Datei wurde inzwischen geändert")
        if len(data) - st.st_size > shutil.disk_usage(os.path.dirname(p)).free - 1024 * 1024:
            raise HTTPException(507, "Nicht genug Speicherplatz")
        # an Ort und Stelle schreiben: Besitzer, Rechte und ACLs der Datei bleiben erhalten
        with open(p, "r+b") as f:
            f.write(data)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
        mt = os.stat(p).st_mtime_ns
    except OSError as e:
        raise fs_error(e)
    _log(user, "file_edit", f"{p} ({len(data)} Bytes)")
    return {"ok": True, "mtime_ns": str(mt), "size": len(data)}


ARCHIVE = re.compile(r"\.(zip|tar|tar\.gz|tgz|tar\.bz2|tbz2?|tar\.xz|txz)$", re.I)


def split_ext(name, is_dir):
    if is_dir:
        return name, ""
    m = ARCHIVE.search(name)
    if m and m.start() > 0:
        return name[:m.start()], name[m.start():]
    stem, ext = os.path.splitext(name)
    return (stem, ext) if stem else (name, "")


def free_name(d, stem, ext, label):
    for i in range(1, 1000):
        if label:
            n = f"{stem} ({label}){ext}" if i == 1 else f"{stem} ({label} {i}){ext}"
        else:
            n = f"{stem}{ext}" if i == 1 else f"{stem} ({i}){ext}"
        if len(n.encode()) > 255:
            raise HTTPException(400, "Name zu lang")
        if not os.path.lexists(os.path.join(d, n)):
            return os.path.join(d, n)
    raise HTTPException(409, "Kein freier Name gefunden")


class DupIn(BaseModel):
    paths: list[Path_]


@r.post("/duplicate")
def duplicate(body: DupIn, user=Depends(require("operator"))):
    if not body.paths or len(body.paths) > 500:
        raise HTTPException(400, "Keine Auswahl")
    c = eff(user)
    items, taken = [], set()
    for raw in body.paths:
        src = resolve_entry(raw, c)
        is_dir = os.path.isdir(src) and not os.path.islink(src)
        stem, ext = split_ext(os.path.basename(src), is_dir)
        target = free_name(os.path.dirname(src), stem, ext, "Kopie")
        while target in taken:
            stem += "_"
            target = free_name(os.path.dirname(src), stem, ext, "Kopie")
        taken.add(target)
        items.append((src, target))
    job = start_job("copy", items, user)
    return {"ok": True, "done": 0, "errors": [], "job": wait_job(job)}


class CompressIn(BaseModel):
    paths: list[Path_]
    name: Name


def _finish(job, what, detail):
    job["finished"] = time.time()
    ok = job["state"] == "done" and not job["errors"]
    audit(job["_user"], what, "ok" if ok else "fehler", f"{detail} ({job['state']})"[:300])


def _run_zip(job, items, target, c):
    d = os.path.dirname(target)
    tmp = os.path.join(d, f".{os.path.basename(target)}-{secrets.token_hex(4)}.part")
    try:
        job["state"] = "scan"
        for p, _ in items:
            n, b = _scan(p)
            job["total_files"] += n; job["total_bytes"] += b
        if job["total_bytes"] > shutil.disk_usage(d).free - MIN_FREE:
            raise OSError(errno.ENOSPC, "Nicht genug Speicherplatz")
        job["state"] = "running"
        with open(tmp, "xb") as f:
            for chunk in zip_chunks(items, c, job):
                f.write(chunk)
        if os.path.lexists(target):
            raise HTTPException(409, f"„{os.path.basename(target)}“ existiert bereits")
        os.replace(tmp, target)
        job["done_items"] = len(items); job["state"] = "done"
    except Cancelled:
        job["state"] = "cancelled"
    except (OSError, HTTPException) as e:
        job["errors"].append({"name": os.path.basename(target), "error": fs_error(e).detail}); job["state"] = "error"
    except Exception as e:
        job["errors"].append({"name": "", "error": f"Unerwarteter Fehler: {e}"[:200]}); job["state"] = "error"
    finally:
        if job["state"] != "done":
            try:
                os.unlink(tmp)
            except OSError:
                pass
        _finish(job, "file_compress", f"{len(items)} Einträge -> {target}")


@r.post("/compress")
def compress(body: CompressIn, user=Depends(require("operator"))):
    c = eff(user)
    if not body.paths or len(body.paths) > 500:
        raise HTTPException(400, "Keine Auswahl")
    parents = {os.path.dirname(x.rstrip("/")) for x in body.paths}
    if len(parents) != 1:
        raise HTTPException(400, "Nur Einträge aus demselben Ordner")
    d, _ = resolve(next(iter(parents)) or "/", c)
    name = valid_name(body.name.strip())
    if not name.lower().endswith(".zip"):
        name = valid_name(name + ".zip")
    target = os.path.join(d, name)
    if os.path.lexists(target):
        raise HTTPException(409, f"„{name}“ existiert bereits")
    items = []
    for raw in body.paths:
        p, _ = resolve(raw, c)
        if not os.path.exists(p):
            raise HTTPException(410, "Eintrag existiert nicht mehr")
        items.append((p, valid_name(os.path.basename(raw.rstrip("/")))))
    job = start_job("zip", items, user, runner=partial(_run_zip, target=target, c=c), dest=d)
    job["name"] = name
    return {"ok": True, "job": wait_job(job)}


def _safe_parts(name):
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [x for x in name.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." or "\0" in x or len(x.encode()) > 255 for x in parts):
        return None
    return parts


def _extract_zip(job, src, dst):
    skipped = 0
    with zipfile.ZipFile(src) as zf:
        members = []
        for zi in zf.infolist():
            parts = _safe_parts(zi.filename)
            if parts is None or stat.S_ISLNK(zi.external_attr >> 16):
                skipped += 1
                continue
            members.append((zi, parts))
            if not zi.is_dir():
                job["total_files"] += 1; job["total_bytes"] += zi.file_size
        if job["total_bytes"] > shutil.disk_usage(os.path.dirname(dst)).free - MIN_FREE:
            raise OSError(errno.ENOSPC, "Nicht genug Speicherplatz")
        os.mkdir(dst, 0o775); job["_top_created"] = True
        job["state"] = "running"
        real = os.path.realpath(dst)
        for zi, parts in members:
            if job["cancel"]:
                raise Cancelled()
            out = os.path.join(dst, *parts)
            if zi.is_dir():
                os.makedirs(out, 0o775, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), 0o775, exist_ok=True)
            if not inside(os.path.realpath(os.path.dirname(out)), real) or os.path.lexists(out):
                skipped += 1
                continue
            job["current"] = parts[-1]
            with zf.open(zi) as a, open(out, "xb") as b:  # ZipExtFile liest nie mehr als die angegebene Größe
                while True:
                    if job["cancel"]:
                        raise Cancelled()
                    chunk = a.read(CHUNK)
                    if not chunk:
                        break
                    b.write(chunk)
                    job["done_bytes"] += len(chunk)
            try:
                t = time.mktime(zi.date_time + (0, 0, -1))
                os.utime(out, (t, t))
            except (OverflowError, ValueError, OSError):
                pass
            job["done_files"] += 1
    return skipped


def _extract_tar(job, src, dst):
    skipped = 0
    with tarfile.open(src, "r:*") as tf:
        members = tf.getmembers()
        for m in members:
            if m.isfile():
                job["total_files"] += 1; job["total_bytes"] += m.size
        if job["total_bytes"] > shutil.disk_usage(os.path.dirname(dst)).free - MIN_FREE:
            raise OSError(errno.ENOSPC, "Nicht genug Speicherplatz")
        os.mkdir(dst, 0o775); job["_top_created"] = True
        job["state"] = "running"
        for m in members:
            if job["cancel"]:
                raise Cancelled()
            job["current"] = os.path.basename(m.name)
            try:
                # Filter „data“: keine absoluten Pfade, nichts außerhalb des Zielordners, keine Geräte, kein setuid
                tf.extract(m, dst, filter="data")
            except (tarfile.FilterError, FileExistsError):
                skipped += 1
                continue
            if m.isfile():
                job["done_files"] += 1; job["done_bytes"] += m.size
    return skipped


def _run_extract(job, items):
    src, dst = items[0]
    try:
        job["state"] = "scan"
        skipped = (_extract_zip if src.lower().endswith(".zip") else _extract_tar)(job, src, dst)
        if skipped:
            job["errors"].append({"name": os.path.basename(src),
                                  "error": "Einige Einträge wurden übersprungen (unsichere Pfade, Verweise oder doppelt)"})
        job["done_items"] = 1; job["state"] = "done"
    except Cancelled:
        job["state"] = "cancelled"
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, RuntimeError, NotImplementedError):
        job["errors"].append({"name": os.path.basename(src), "error": "Archiv ist beschädigt, verschlüsselt oder wird nicht unterstützt"}); job["state"] = "error"
    except (OSError, HTTPException) as e:
        job["errors"].append({"name": os.path.basename(src), "error": fs_error(e).detail}); job["state"] = "error"
    except Exception as e:
        job["errors"].append({"name": "", "error": f"Unerwarteter Fehler: {e}"[:200]}); job["state"] = "error"
    finally:
        if job["state"] != "done" and job["_top_created"]:
            _discard(dst)
        _finish(job, "file_extract", f"{src} -> {dst}")


class ExtractIn(BaseModel):
    path: Path_


@r.post("/extract")
def extract(body: ExtractIn, user=Depends(require("operator"))):
    c = eff(user)
    src, _ = resolve(body.path, c)
    raw = body.path.rstrip("/")
    if not os.path.isfile(src) or not ARCHIVE.search(raw):
        raise HTTPException(400, "Nur ZIP- und TAR-Archive können entpackt werden")
    d, _ = resolve(os.path.dirname(raw) or "/", c)
    stem, _ext = split_ext(os.path.basename(raw), False)
    dst = free_name(d, stem, "", "")
    job = start_job("extract", [(src, dst)], user, runner=_run_extract, dest=d)
    job["name"] = os.path.basename(dst)
    return {"ok": True, "job": wait_job(job)}
