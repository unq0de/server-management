import socket
import sqlite3
import time
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints
from .core import (COOKIE, MAX_SESSION, TTL, audit, check_rate, current_user, db, make_token, token_info,
                   features, now, ph, rate_hit, require, verify)

r = APIRouter(prefix="/api")
Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{3,32}$")]
Pw = Annotated[str, StringConstraints(min_length=10, max_length=128)]
Role = Literal["viewer", "operator", "admin"]


class LoginIn(BaseModel):
    username: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]

class UserIn(BaseModel):
    username: Name
    password: Pw
    role: Role

class RoleIn(BaseModel):
    role: Role

class PwChangeIn(BaseModel):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    new_password: Pw

class PwIn(BaseModel):
    password: Pw

class ServerNameIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40, pattern=r"^[^\x00-\x1f\x7f]*$")]


@r.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    try:
        check_rate(ip)
    except HTTPException:
        audit(body.username, "login", "blockiert", f"Rate-Limit, IP {ip}")
        raise
    with db() as c:
        row = c.execute("SELECT * FROM users WHERE username=?", (body.username,)).fetchone()
    if not verify(row["pw_hash"] if row else None, body.password):
        rate_hit(ip)
        audit(body.username, "login", "fehlgeschlagen", f"IP {ip}")
        raise HTTPException(401, "Benutzername oder Passwort falsch")
    audit(row["username"], "login", "ok", f"IP {ip}")
    with db() as c:
        c.execute("UPDATE users SET last_login=?, last_ip=? WHERE id=?", (now(), ip, row["id"]))
    response.set_cookie(COOKIE, make_token(row["id"], row["pw_hash"]), max_age=TTL, httponly=True,
                        secure=True, samesite="strict", path="/")
    return {"username": row["username"], "role": row["role"]}


@r.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return {"ok": True}


def _session(tok):
    at, exp = token_info(tok)
    t = int(time.time())
    return {"expires_in": max(0, exp - t), "idle_seconds": TTL, "max_seconds": max(0, at + MAX_SESSION - t)}


def server_name():
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key='server_name'").fetchone()
    return {"server_name": row["value"] if row else "", "hostname": socket.gethostname()}


@r.put("/server-name")
def set_server_name(body: ServerNameIn, admin=Depends(require("admin"))):
    with db() as c:
        if body.name:
            c.execute("INSERT INTO settings(key,value) VALUES('server_name',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (body.name,))
        else:
            c.execute("DELETE FROM settings WHERE key='server_name'")
    audit(admin["username"], "server_name", "ok", body.name or socket.gethostname())
    return server_name()


@r.get("/auth/me")
def me(request: Request, user=Depends(current_user)):
    return {**user, **_session(request.cookies.get(COOKIE)), "features": features(), **server_name()}


@r.post("/auth/refresh")
def refresh(request: Request, response: Response, user=Depends(current_user)):
    at, _ = token_info(request.cookies.get(COOKIE))
    if time.time() - at >= MAX_SESSION:
        raise HTTPException(401, "Sitzung zu lange aktiv, bitte neu anmelden")
    with db() as c:
        row = c.execute("SELECT pw_hash FROM users WHERE id=?", (user["id"],)).fetchone()
    tok = make_token(user["id"], row["pw_hash"], at)
    response.set_cookie(COOKIE, tok, max_age=TTL, httponly=True, secure=True, samesite="strict", path="/")
    return {**user, **_session(tok), "features": features()}


@r.post("/auth/password")
def change_own_password(body: PwChangeIn, response: Response, user=Depends(current_user)):
    check_rate(f"pw:{user['id']}")
    with db() as c:
        row = c.execute("SELECT pw_hash FROM users WHERE id=?", (user["id"],)).fetchone()
        if not verify(row["pw_hash"], body.current_password):
            rate_hit(f"pw:{user['id']}")
            audit(user["username"], "user_password", "fehlgeschlagen", "eigenes Passwort, aktuelles Passwort falsch")
            raise HTTPException(403, "Aktuelles Passwort ist falsch")
        if body.new_password == body.current_password:
            raise HTTPException(400, "Das neue Passwort muss sich vom alten unterscheiden")
        new = ph.hash(body.new_password)
        c.execute("UPDATE users SET pw_hash=? WHERE id=?", (new, user["id"]))
    audit(user["username"], "user_password", "ok", "eigenes Passwort geändert")
    response.set_cookie(COOKIE, make_token(user["id"], new), max_age=TTL, httponly=True,
                        secure=True, samesite="strict", path="/")
    return {"ok": True}


def _admins(c):
    return c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]

def _get(c, uid):
    row = c.execute("SELECT id,username,role,created FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        raise HTTPException(404, "Benutzer nicht gefunden")
    return row


@r.get("/users")
def list_users(admin=Depends(require("admin"))):
    with db() as c:
        return [dict(x) for x in c.execute("SELECT id,username,role,created,last_login,last_ip,"
                                           "CAST(strftime('%s', last_login, 'utc') AS INTEGER) AS last_login_ts FROM users ORDER BY username")]


@r.post("/users", status_code=201)
def create_user(body: UserIn, admin=Depends(require("admin"))):
    try:
        with db() as c:
            c.execute("INSERT INTO users(username,pw_hash,role,created) VALUES(?,?,?,?)",
                      (body.username, ph.hash(body.password), body.role, now()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Benutzername existiert bereits")
    audit(admin["username"], "user_create", "ok", f"{body.username} ({body.role})")
    return {"ok": True}


@r.patch("/users/{uid}/role")
def set_role(uid: int, body: RoleIn, admin=Depends(require("admin"))):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")  # Zaehlen + Aendern atomar (zwei Fenster/Admins gleichzeitig)
        u = _get(c, uid)
        if u["role"] == "admin" and body.role != "admin" and _admins(c) <= 1:
            raise HTTPException(400, "Der letzte Admin kann nicht herabgestuft werden")
        c.execute("UPDATE users SET role=? WHERE id=?", (body.role, uid))
    audit(admin["username"], "user_role", "ok", f"{u['username']} -> {body.role}")
    return {"ok": True}


@r.post("/users/{uid}/password")
def reset_pw(uid: int, body: PwIn, admin=Depends(require("admin"))):
    with db() as c:
        u = _get(c, uid)
        c.execute("UPDATE users SET pw_hash=? WHERE id=?", (ph.hash(body.password), uid))
    audit(admin["username"], "user_password", "ok", u["username"])
    return {"ok": True}


@r.delete("/users/{uid}")
def delete_user(uid: int, admin=Depends(require("admin"))):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        u = _get(c, uid)
        if u["id"] == admin["id"]:
            raise HTTPException(400, "Du kannst dich nicht selbst loeschen")
        if u["role"] == "admin" and _admins(c) <= 1:
            raise HTTPException(400, "Der letzte Admin kann nicht geloescht werden")
        c.execute("DELETE FROM users WHERE id=?", (uid,))
        c.execute("DELETE FROM favorites WHERE user_id=?", (uid,))
    audit(admin["username"], "user_delete", "ok", u["username"])
    return {"ok": True}


@r.get("/audit")
def audit_log(limit: int = 200, offset: int = 0, admin=Depends(require("admin"))):
    limit, offset = max(1, min(limit, 1000)), max(0, offset)
    with db() as c:
        return [dict(x) for x in c.execute(
            "SELECT * FROM audit ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))]
