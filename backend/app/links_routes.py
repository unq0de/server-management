"""Download-Links für einzelne Dateien oder Ordner (Ordner als ZIP), ohne Dashboard-Login.
Verwaltung (anlegen/löschen/auflisten): nur Admins unter /api/links. Öffentlich erreichbar ist ausschließlich /s/<Token>.
Der Token ist zufällig (192 Bit). Bei jedem Zugriff werden Ablauf, Pfad und Speicherort-Regeln neu geprüft."""
import hashlib, html, os, re, secrets, time
from typing import Annotated
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field, StringConstraints
from urllib.parse import parse_qs
from . import i18n
from .i18n import t
from .core import audit, check_rate, db, rate_hit, require, verify, ph
from .files_routes import PERM, eff, in_base, kind_of, load_cfg, resolve, valid_name, zip_response

r = APIRouter(prefix="/api/links")
pub = APIRouter(prefix="/s")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
SECURITY = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store"}


class LinkIn(BaseModel):
    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    hours: Annotated[int, Field(ge=1, le=24 * 365)] | None = None
    password: Annotated[str, StringConstraints(min_length=6, max_length=128)] | None = None


def link_target(raw):
    """Einzelne Dateien dürfen überall liegen, wo Admins im Dateibrowser hinkommen, Ordner nur in den Speicherorten.
    Gesperrte Ordner (Projekt, Daten, /proc …) lehnt resolve() immer ab."""
    c = eff({"role": "admin"})
    p, _ = resolve(raw, c)
    if os.path.isdir(p) and not in_base(p, c):
        raise HTTPException(403, "Download-Links für Ordner gehen nur in den Speicherorten. Diesen Ordner stattdessen als Netzwerkfreigabe teilen.")
    return p, in_base(p, c)


def _row(x):
    now = int(time.time())
    return {"id": x["id"], "token": x["token"], "name": x["name"], "path": x["path"], "is_dir": bool(x["is_dir"]),
            "protected": bool(x["pw_hash"]), "expires": x["expires"], "expired": bool(x["expires"] and x["expires"] <= now),
            "created": x["created"], "created_by": x["created_by"], "downloads": x["downloads"]}


@r.get("")
def list_links(admin=Depends(require("admin"))):
    with db() as c:
        c.execute("DELETE FROM links WHERE expires IS NOT NULL AND expires < ?", (int(time.time()) - 7 * 86400,))
        return [_row(x) for x in c.execute("SELECT * FROM links ORDER BY id DESC")]


@r.post("")
def create_link(body: LinkIn, admin=Depends(require("admin"))):
    p, _ = link_target(body.path)
    if not os.path.exists(p):
        raise HTTPException(410, "Eintrag existiert nicht mehr")
    if not (os.path.isdir(p) or os.path.isfile(p)):
        raise HTTPException(400, "Das ist keine Datei")
    if not os.access(p, os.R_OK):
        raise HTTPException(403, PERM)
    token, name = secrets.token_urlsafe(24), valid_name(os.path.basename(body.path.rstrip("/")) or os.path.basename(p))
    exp = int(time.time()) + body.hours * 3600 if body.hours else None
    with db() as c:
        cur = c.execute("INSERT INTO links(token,path,is_dir,name,pw_hash,expires,created,created_by) VALUES(?,?,?,?,?,?,datetime('now','localtime'),?)",
                        (token, p, int(os.path.isdir(p)), name, ph.hash(body.password) if body.password else None, exp, admin["username"]))
        row = c.execute("SELECT * FROM links WHERE id=?", (cur.lastrowid,)).fetchone()
    audit(admin["username"], "link_create", "ok", f"{p} ({'bis ' + time.strftime('%Y-%m-%d %H:%M', time.localtime(exp)) if exp else 'unbegrenzt'}{', Passwort' if body.password else ''})"[:300])
    return _row(row)


@r.delete("/{lid}")
def delete_link(lid: int, admin=Depends(require("admin"))):
    with db() as c:
        row = c.execute("SELECT * FROM links WHERE id=?", (lid,)).fetchone()
        if not row:
            raise HTTPException(410, "Link existiert nicht mehr")
        c.execute("DELETE FROM links WHERE id=?", (lid,))
    audit(admin["username"], "link_delete", "ok", row["path"][:300])
    return {"ok": True}


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" or n >= 100 else f"{n:.1f} {u}"
        n /= 1024


def page(body, status=200):
    doc = f"""<!doctype html><html lang="{i18n.LANG.get()}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>{t("Geteilte Datei")}</title><style>
:root{{color-scheme:light dark;--bg:#fafafa;--card:#fff;--text:#09090b;--muted:#64646c;--accent:#18181b;--on-accent:#fafafa;--border:#e4e4e7;--err:#c81e1e}}
@media(prefers-color-scheme:dark){{:root{{--bg:#09090b;--card:#101012;--text:#fafafa;--muted:#a1a1aa;--accent:#fafafa;--on-accent:#18181b;--border:#27272a;--err:#f87171}}}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:16px;background:var(--bg);color:var(--text);font:14px/1.5 Inter,system-ui,sans-serif}}
.c{{width:100%;max-width:560px;background:var(--card);border:1px solid var(--border);border-radius:10px;padding:24px}}
h1{{font-size:16px;font-weight:600;margin:0 0 4px;overflow-wrap:anywhere}}p{{margin:6px 0;color:var(--muted)}}
.b{{display:inline-block;margin-top:16px;padding:8px 16px;border-radius:6px;background:var(--accent);color:var(--on-accent);text-decoration:none;border:0;font:inherit;font-weight:500;cursor:pointer}}
input{{width:100%;margin-top:12px;padding:8px 12px;border-radius:6px;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;font-size:16px}}
video,img,audio{{display:block;width:100%;max-height:60vh;margin-top:16px;border-radius:6px;background:#000;object-fit:contain}}audio{{background:none}}
ul{{list-style:none;padding:0;margin:14px 0 0;max-height:40vh;overflow:auto;border-top:1px solid var(--border)}}li{{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px solid var(--border);overflow-wrap:anywhere}}li span{{color:var(--muted);white-space:nowrap}}
.e{{color:var(--err)}}:focus-visible{{outline:2px solid var(--muted);outline-offset:2px}}</style></head><body><div class="c">{body}</div></body></html>"""
    return HTMLResponse(doc, status_code=status, headers=SECURITY)


def not_found():
    return page(f"<h1>{t('Link nicht verfügbar')}</h1><p>{t('Dieser Link ist ungültig oder abgelaufen.')}</p>", 404)


def find(token):
    """Gültigen Link samt aktuellem Pfad liefern, sonst None (immer dieselbe Antwort: nichts verraten)."""
    if not TOKEN.match(token):
        return None, None
    with db() as c:
        row = c.execute("SELECT * FROM links WHERE token=?", (token,)).fetchone()
    if not row or (row["expires"] and row["expires"] <= time.time()):
        return None, None
    try:
        p, stored = link_target(row["path"])
    except HTTPException:
        return None, None
    if p != row["path"] and not stored:  # nachträglich durch einen Symlink ersetzt: darf nicht aus den Speicherorten herausführen
        return None, None
    if not os.path.exists(p) or bool(row["is_dir"]) != os.path.isdir(p) or not os.access(p, os.R_OK):
        return None, None
    return row, p


def tk(token):
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def unlocked(request, row):
    if not row["pw_hash"]:
        return True
    try:
        d = jwt.decode(request.cookies.get(f"sm_l{row['id']}") or "", os.environ["JWT_SECRET"], algorithms=["HS256"])
    except jwt.PyJWTError:
        return False
    return d.get("typ") == "link" and d.get("lid") == row["id"] and d.get("tk") == tk(row["token"])


def count(row, request, what):
    with db() as c:
        c.execute("UPDATE links SET downloads=downloads+1 WHERE id=?", (row["id"],))
    audit("(Link)", "link_download", "ok", f"{what} {row['path']} von {request.client.host if request.client else '?'}"[:300])


def password_form(token, error=""):
    return page(f'<h1>{t("Passwort erforderlich")}</h1><p>{t("Dieser Link ist geschützt.")}</p><form method="post" action="/s/{token}">'
                f'<input type="password" name="password" placeholder="{t("Passwort")}" autocomplete="current-password" autofocus required>'
                f'{"<p class=e>" + html.escape(t(error)) + "</p>" if error else ""}<button class="b">{t("Öffnen")}</button></form>', 401 if error else 200)


@pub.get("/{token}")
def landing(token: str, request: Request):
    row, p = find(token)
    if not row:
        return not_found()
    if not unlocked(request, row):
        return password_form(token)
    name = html.escape(row["name"])
    if row["is_dir"]:
        try:
            entries = sorted(os.scandir(p), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            entries = []
        shown = [e for e in entries if not e.name.startswith(".")][:100]
        lis = "".join(f"<li>{html.escape(e.name)}{'/' if e.is_dir() else ''}<span>{'' if e.is_dir() else human(e.stat().st_size)}</span></li>" for e in shown)
        return page(f'<h1>{name}</h1><p>{t("Ordner mit {n} Einträgen. Der Download enthält alle Dateien und Unterordner als ZIP.", n=len(entries))}</p>'
                    f'<a class="b" href="/s/{token}/zip">{t("Als ZIP herunterladen")}</a><ul>{lis}</ul>')
    kind = kind_of(row["name"])[0]
    media = {"video": f'<video controls preload="metadata" src="/s/{token}/file?inline=1"></video>',
             "audio": f'<audio controls src="/s/{token}/file?inline=1"></audio>',
             "image": f'<img src="/s/{token}/file?inline=1" alt="">'}.get(kind, "")
    return page(f'<h1>{name}</h1><p>{human(os.path.getsize(p))}</p>{media}<a class="b" href="/s/{token}/file">{t("Herunterladen")}</a>')


@pub.post("/{token}")
async def unlock(token: str, request: Request):
    row, _ = find(token)
    if not row or not row["pw_hash"]:
        return not_found()
    key = f"lnk:{request.client.host if request.client else '?'}:{token[:8]}"
    check_rate(key)
    form = parse_qs((await request.body())[:2048].decode("utf-8", "ignore"))
    if not verify(row["pw_hash"], (form.get("password") or [""])[0]):
        rate_hit(key)
        return password_form(token, "Das Passwort ist falsch.")
    resp = RedirectResponse(f"/s/{token}", status_code=303, headers=SECURITY)
    resp.set_cookie(f"sm_l{row['id']}", jwt.encode({"typ": "link", "lid": row["id"], "tk": tk(token), "exp": int(time.time()) + 3600},
                                                   os.environ["JWT_SECRET"], algorithm="HS256"),
                    max_age=3600, httponly=True, secure=True, samesite="strict", path=f"/s/{token}")
    return resp


@pub.get("/{token}/file")
def file(token: str, request: Request, inline: bool = False):
    row, p = find(token)
    if not row or row["is_dir"] or not os.path.isfile(p):
        return not_found()
    if not unlocked(request, row):
        return password_form(token)
    kind, mime = kind_of(row["name"])
    show = inline and kind in ("video", "audio", "image")
    if not request.headers.get("range"):  # Teilanfragen (Streaming, Spulen) zählen nicht als eigener Download
        count(row, request, "Datei")
    return FileResponse(p, media_type=mime if show else "application/octet-stream", filename=row["name"],
                        content_disposition_type="inline" if show else "attachment",
                        headers={**SECURITY, "Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-transform"})


@pub.get("/{token}/zip")
def zip_(token: str, request: Request):
    row, p = find(token)
    if not row or not row["is_dir"]:
        return not_found()
    if not unlocked(request, row):
        return password_form(token)
    count(row, request, "ZIP")
    return zip_response([(p, row["name"])], row["name"], load_cfg())
