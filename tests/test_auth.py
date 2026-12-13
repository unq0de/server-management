import time
import jwt
import pytest
from conftest import ADMIN_PW, audit_rows, new_client, plain_client, set_features, _login
from app import core


def test_login_ok_sets_secure_cookie(app_client):
    c = new_client()
    r = c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW})
    assert r.status_code == 200
    assert r.json() == {"username": "admin", "role": "admin"}
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "secure" in sc and "samesite=strict" in sc


def test_login_username_case_insensitive(app_client):
    r = new_client().post("/api/auth/login", json={"username": "ADMIN", "password": ADMIN_PW})
    assert r.status_code == 200 and r.json()["username"] == "admin"


@pytest.mark.parametrize("user,pw", [("admin", "wrong-password"), ("nobody", "whatever-pw"), ("admin", ADMIN_PW + " ")])
def test_login_wrong(app_client, user, pw):
    r = new_client().post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 401
    assert r.json()["detail"] == "Benutzername oder Passwort falsch"


@pytest.mark.parametrize("body", [{}, {"username": "", "password": "x"}, {"username": "a", "password": ""},
                                  {"username": "a" * 65, "password": "x"}, {"username": "a", "password": "x" * 129}, "nojson"])
def test_login_invalid_body(app_client, body):
    c = new_client()
    r = c.post("/api/auth/login", json=body) if body != "nojson" else c.post("/api/auth/login", content=b"{bad")
    assert r.status_code == 422


def test_login_rate_limit(app_client):
    c = new_client()
    for _ in range(5):
        assert c.post("/api/auth/login", json={"username": "admin", "password": "nope-nope"}).status_code == 401
    r = c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW})
    assert r.status_code == 429
    assert any(a["result"] == "blockiert" for a in audit_rows("login"))
    core._attempts.clear()
    assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200


def test_me_and_features(admin):
    r = admin.get("/api/auth/me")
    assert r.status_code == 200
    d = r.json()
    assert d["username"] == "admin" and d["role"] == "admin"
    assert 0 < d["expires_in"] <= d["idle_seconds"]
    assert d["features"] == {"shares": True, "drives": True, "firewall": True, "vms": True, "tunnel": True}


def test_me_without_login(anon):
    assert anon.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("token", ["garbage", jwt.encode({"sub": "1"}, "other-secret", algorithm="HS256")])
def test_me_bad_token(anon, token):
    anon.cookies.set("sm_token", token, domain="testserver")
    assert anon.get("/api/auth/me").status_code == 401


def test_expired_token(anon):
    with core.db() as c:
        row = c.execute("SELECT id,pw_hash FROM users WHERE username='admin'").fetchone()
    tok = jwt.encode({"sub": str(row["id"]), "pv": core._pv(row["pw_hash"]), "at": int(time.time()) - 100,
                      "exp": int(time.time()) - 10}, core.os.environ["JWT_SECRET"], algorithm="HS256")
    anon.cookies.set("sm_token", tok, domain="testserver")
    assert anon.get("/api/auth/me").status_code == 401


def test_refresh_extends_and_keeps_login_time(admin):
    tok1 = admin.cookies.get("sm_token")
    at1, _ = core.token_info(tok1)
    r = admin.post("/api/auth/refresh")
    assert r.status_code == 200 and r.json()["username"] == "admin" and "features" in r.json()
    at2, _ = core.token_info(admin.cookies.get("sm_token"))
    assert at1 == at2


def test_refresh_refused_after_max_session(anon):
    with core.db() as c:
        row = c.execute("SELECT id,pw_hash FROM users WHERE username='admin'").fetchone()
    old = int(time.time()) - core.MAX_SESSION - 5
    tok = jwt.encode({"sub": str(row["id"]), "pv": core._pv(row["pw_hash"]), "at": old, "exp": int(time.time()) + 60},
                     core.os.environ["JWT_SECRET"], algorithm="HS256")
    anon.cookies.set("sm_token", tok, domain="testserver")
    assert anon.post("/api/auth/refresh").status_code == 401


def test_logout_clears_cookie(app_client):
    c = _login(new_client(), "admin", ADMIN_PW)
    r = c.post("/api/auth/logout")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert c.get("/api/auth/me").status_code == 401


def test_own_password_change_flow(admin):
    assert admin.post("/api/users", json={"username": "pwuser", "password": "Startpasswort1", "role": "viewer"}).status_code == 201
    c = _login(new_client(), "pwuser", "Startpasswort1")
    other = _login(new_client(), "pwuser", "Startpasswort1")
    assert c.post("/api/auth/password", json={"current_password": "falsch-falsch", "new_password": "Neuespasswort1"}).status_code == 403
    assert c.post("/api/auth/password", json={"current_password": "Startpasswort1", "new_password": "Startpasswort1"}).status_code == 400
    assert c.post("/api/auth/password", json={"current_password": "Startpasswort1", "new_password": "kurz"}).status_code == 422
    r = c.post("/api/auth/password", json={"current_password": "Startpasswort1", "new_password": "Neuespasswort1"})
    assert r.status_code == 200
    assert c.get("/api/auth/me").status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    _login(new_client(), "pwuser", "Neuespasswort1")


def test_own_password_rate_limited(admin):
    admin.post("/api/users", json={"username": "pwrate", "password": "Startpasswort1", "role": "viewer"})
    c = _login(new_client(), "pwrate", "Startpasswort1")
    for _ in range(5):
        assert c.post("/api/auth/password", json={"current_password": "falsch-falsch", "new_password": "Neuespasswort1"}).status_code == 403
    assert c.post("/api/auth/password", json={"current_password": "Startpasswort1", "new_password": "Neuespasswort1"}).status_code == 429


def _uid(admin, name):
    return next(u["id"] for u in admin.get("/api/users").json() if u["username"] == name)


def test_users_list(admin):
    r = admin.get("/api/users")
    assert r.status_code == 200
    names = [u["username"] for u in r.json()]
    assert "admin" in names and names == sorted(names, key=str.lower)
    adm = next(u for u in r.json() if u["username"] == "admin")
    assert adm["last_login"] and adm["last_ip"] and isinstance(adm["last_login_ts"], int)
    assert "pw_hash" not in adm


@pytest.mark.parametrize("body", [
    {"username": "ab", "password": "Passwort12345", "role": "viewer"},
    {"username": "bad name", "password": "Passwort12345", "role": "viewer"},
    {"username": "x" * 33, "password": "Passwort12345", "role": "viewer"},
    {"username": "gooduser", "password": "short", "role": "viewer"},
    {"username": "gooduser", "password": "Passwort12345", "role": "root"},
])
def test_create_user_validation(admin, body):
    assert admin.post("/api/users", json=body).status_code == 422


def test_create_user_duplicate_case_insensitive(admin):
    assert admin.post("/api/users", json={"username": "dupuser", "password": "Passwort12345", "role": "viewer"}).status_code == 201
    assert admin.post("/api/users", json={"username": "DupUser", "password": "Passwort12345", "role": "viewer"}).status_code == 409


def test_role_change_reset_delete(admin):
    admin.post("/api/users", json={"username": "roleuser", "password": "Passwort12345", "role": "viewer"})
    uid = _uid(admin, "roleuser")
    c = _login(new_client(), "roleuser", "Passwort12345")
    assert c.get("/api/users").status_code == 403
    assert admin.patch(f"/api/users/{uid}/role", json={"role": "admin"}).status_code == 200
    assert c.get("/api/users").status_code == 200
    assert admin.patch(f"/api/users/{uid}/role", json={"role": "superuser"}).status_code == 422
    assert admin.post(f"/api/users/{uid}/password", json={"password": "Zurueckgesetzt1"}).status_code == 200
    assert c.get("/api/auth/me").status_code == 401
    _login(new_client(), "roleuser", "Zurueckgesetzt1")
    assert admin.delete(f"/api/users/{uid}").status_code == 200
    assert admin.delete(f"/api/users/{uid}").status_code == 404
    assert admin.patch(f"/api/users/{uid}/role", json={"role": "viewer"}).status_code == 404
    assert admin.post(f"/api/users/{uid}/password", json={"password": "Zurueckgesetzt1"}).status_code == 404


def test_cannot_delete_self_or_last_admin(admin):
    me = _uid(admin, "admin")
    assert admin.delete(f"/api/users/{me}").status_code == 400
    admins = [u for u in admin.get("/api/users").json() if u["role"] == "admin"]
    if len(admins) == 1:
        assert admin.patch(f"/api/users/{me}/role", json={"role": "viewer"}).status_code == 400


def test_admin_demotion_rules(admin):
    admin.post("/api/users", json={"username": "admin2x", "password": "Passwort12345", "role": "admin"})
    uid2 = _uid(admin, "admin2x")
    me = _uid(admin, "admin")
    assert admin.patch(f"/api/users/{uid2}/role", json={"role": "viewer"}).status_code == 200
    admins = [u for u in admin.get("/api/users").json() if u["role"] == "admin"]
    assert len(admins) == 1
    assert admin.patch(f"/api/users/{me}/role", json={"role": "operator"}).status_code == 400
    assert admin.patch(f"/api/users/{me}/role", json={"role": "admin"}).status_code == 200
    assert admin.delete(f"/api/users/{uid2}").status_code == 200


def test_delete_user_removes_favorites(admin, fake):
    admin.post("/api/users", json={"username": "favuser", "password": "Passwort12345", "role": "viewer"})
    c = _login(new_client(), "favuser", "Passwort12345")
    assert c.put("/api/services/favorites/nginx.service").status_code == 200
    uid = _uid(admin, "favuser")
    admin.delete(f"/api/users/{uid}")
    with core.db() as db:
        assert db.execute("SELECT COUNT(*) FROM favorites WHERE user_id=?", (uid,)).fetchone()[0] == 0


def test_user_admin_routes_need_admin(operator, viewer, anon):
    for c, code in ((operator, 403), (viewer, 403), (anon, 401)):
        assert c.get("/api/users").status_code == code
        assert c.post("/api/users", json={"username": "zzz", "password": "Passwort12345", "role": "viewer"}).status_code == code
        assert c.get("/api/audit").status_code == code


def test_audit_log_paging(admin):
    r = admin.get("/api/audit", params={"limit": 3})
    assert r.status_code == 200 and len(r.json()) == 3
    ids = [x["id"] for x in r.json()]
    assert ids == sorted(ids, reverse=True)
    nxt = admin.get("/api/audit", params={"limit": 3, "offset": 3}).json()
    assert not set(ids) & {x["id"] for x in nxt}
    assert len(admin.get("/api/audit", params={"limit": 99999}).json()) <= 1000
    assert admin.get("/api/audit", params={"limit": -5, "offset": -5}).status_code == 200
    assert admin.get("/api/audit", params={"limit": "abc"}).status_code == 422


def test_feature_hidden_in_me_and_api(admin):
    set_features(vms=False, shares=False)
    f = admin.get("/api/auth/me").json()["features"]
    assert f["vms"] is False and f["shares"] is False and f["drives"] is True
    assert admin.get("/api/admin/vms").status_code == 404
    assert admin.get("/api/vm/host").status_code == 404
    assert admin.get("/api/shares").status_code == 404
    assert admin.get("/api/admin/vms").json()["detail"] == "Funktion nicht installiert"


def test_feature_missing_binary_counts_as_off(admin):
    import os
    need = core.FEATURE_NEEDS["firewall"]
    os.rename(need, need + ".off")
    try:
        assert admin.get("/api/auth/me").json()["features"]["firewall"] is False
        assert admin.get("/api/firewall/status").status_code == 404
    finally:
        os.rename(need + ".off", need)


def test_features_file_missing_or_broken_means_all_on(admin, tmp_path):
    from conftest import CONF
    (CONF / "features.json").write_text("{broken")
    assert all(admin.get("/api/auth/me").json()["features"].values())
    (CONF / "features.json").unlink()
    assert all(admin.get("/api/auth/me").json()["features"].values())


def test_english_error_messages(app_client):
    c = new_client()
    r = c.post("/api/auth/login", json={"username": "admin", "password": "wrong-wrong"}, headers={"X-Lang": "en"})
    assert r.json()["detail"] == "Wrong username or password"
    r = c.get("/api/auth/me", headers={"X-Lang": "en"})
    assert r.json()["detail"] == "Not signed in"
    r = c.get("/api/auth/me", headers={"X-Lang": "fr"})
    assert r.json()["detail"] == "Not signed in"
    r = c.get("/api/auth/me", headers={"X-Lang": "de"})
    assert r.json()["detail"] == "Nicht angemeldet"


def test_default_language_is_english(app_client):
    c = plain_client()
    assert c.get("/api/auth/me").json()["detail"] == "Not signed in"
    r = c.post("/api/auth/login", json={"username": "admin", "password": "wrong-wrong"}, headers={"Accept-Language": "de-DE,de"})
    assert r.json()["detail"] == "Wrong username or password"


def test_no_docs_endpoints(anon):
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert anon.get(p).status_code == 404


def test_server_name(admin, operator, anon):
    import socket
    assert admin.get("/api/auth/me").json()["server_name"] == "" and admin.get("/api/auth/me").json()["hostname"] == socket.gethostname()
    r = admin.put("/api/server-name", json={"name": "  Büro <b>1</b> "})
    assert r.status_code == 200 and r.json()["server_name"] == "Büro <b>1</b>"
    assert operator.get("/api/auth/me").json()["server_name"] == "Büro <b>1</b>"
    assert operator.put("/api/server-name", json={"name": "x"}).status_code == 403
    assert anon.put("/api/server-name", json={"name": "x"}).status_code == 401
    for bad in ("x" * 41, "a\nb"):
        assert admin.put("/api/server-name", json={"name": bad}).status_code == 422
    assert admin.put("/api/server-name", json={"name": " "}).json()["server_name"] == ""
