import io, os, time, zipfile
import pytest
from conftest import ADMIN_ONLY, SECRET, audit_rows, new_client, plain_client
from app import core


def make(admin, path, **kw):
    r = admin.post("/api/links", json={"path": str(path), **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_links_admin_only(operator, viewer, anon):
    assert operator.get("/api/links").status_code == 403
    assert viewer.post("/api/links", json={"path": "/x"}).status_code == 403
    assert anon.get("/api/links").status_code == 401


def test_file_link_download_counts(admin, storage):
    (storage / "doc.pdf").write_bytes(b"%PDF-1")
    link = make(admin, storage / "doc.pdf")
    assert link["is_dir"] is False and link["protected"] is False and link["expires"] is None
    pub = new_client()
    page = pub.get(f"/s/{link['token']}")
    assert page.status_code == 200 and "doc.pdf" in page.text
    assert page.headers["x-robots-tag"] == "noindex, nofollow" and "default-src 'none'" in page.headers["content-security-policy"]
    r = pub.get(f"/s/{link['token']}/file")
    assert r.status_code == 200 and r.content == b"%PDF-1" and "attachment" in r.headers["content-disposition"]
    pub.get(f"/s/{link['token']}/file", headers={"Range": "bytes=0-1"})
    lst = {l["id"]: l for l in admin.get("/api/links").json()}
    assert lst[link["id"]]["downloads"] == 1
    assert pub.get(f"/s/{link['token']}/zip").status_code == 404


def test_media_link_inline(admin, storage):
    (storage / "song.mp3").write_bytes(b"ID3")
    link = make(admin, storage / "song.mp3")
    pub = new_client()
    assert "<audio" in pub.get(f"/s/{link['token']}").text
    r = pub.get(f"/s/{link['token']}/file", params={"inline": 1})
    assert r.headers["content-type"] == "audio/mpeg" and r.headers["content-disposition"].startswith("inline")


def test_folder_link_zip(admin, storage):
    (storage / "album" / "cd1").mkdir(parents=True)
    (storage / "album" / "cd1" / "t.txt").write_text("t")
    (storage / "album" / ".hidden").write_text("h")
    link = make(admin, storage / "album")
    pub = new_client()
    page = pub.get(f"/s/{link['token']}").text
    assert "cd1/" in page and ".hidden" not in page
    z = zipfile.ZipFile(io.BytesIO(pub.get(f"/s/{link['token']}/zip").content))
    assert "album/cd1/t.txt" in z.namelist()
    assert pub.get(f"/s/{link['token']}/file").status_code == 404


def test_html_name_is_escaped(admin, storage):
    (storage / "<b>x&.txt").write_text("x")
    link = make(admin, storage / "<b>x&.txt")
    assert "&lt;b&gt;" in new_client().get(f"/s/{link['token']}").text


def test_password_link(admin, storage):
    (storage / "geheim.txt").write_text("s")
    link = make(admin, storage / "geheim.txt", password="linkpasswort")
    assert link["protected"] is True
    pub = new_client()
    assert "password" in pub.get(f"/s/{link['token']}").text
    assert pub.get(f"/s/{link['token']}/file").status_code == 200 and b"password" in pub.get(f"/s/{link['token']}/file").content
    r = pub.post(f"/s/{link['token']}", data={"password": "falsch"})
    assert r.status_code == 401
    r = pub.post(f"/s/{link['token']}", data={"password": "linkpasswort"}, follow_redirects=False)
    assert r.status_code == 303
    assert pub.get(f"/s/{link['token']}/file").content == b"s"
    (storage / "other.txt").write_text("o")
    other = make(admin, storage / "other.txt", password="anderespw")
    assert b"password" in pub.get(f"/s/{other['token']}/file").content


def test_password_link_rate_limit(admin, storage):
    (storage / "rl.txt").write_text("s")
    link = make(admin, storage / "rl.txt", password="linkpasswort")
    pub = new_client()
    for _ in range(5):
        pub.post(f"/s/{link['token']}", data={"password": "falsch"})
    assert pub.post(f"/s/{link['token']}", data={"password": "linkpasswort"}).status_code == 429


def test_short_password_rejected(admin, storage):
    (storage / "f").write_text("x")
    assert admin.post("/api/links", json={"path": str(storage / "f"), "password": "12345"}).status_code == 422


def test_expiry(admin, storage):
    (storage / "f").write_text("x")
    link = make(admin, storage / "f", hours=1)
    assert link["expires"] > time.time()
    with core.db() as c:
        c.execute("UPDATE links SET expires=? WHERE id=?", (int(time.time()) - 5, link["id"]))
    assert new_client().get(f"/s/{link['token']}").status_code == 404
    assert next(l for l in admin.get("/api/links").json() if l["id"] == link["id"])["expired"] is True
    with core.db() as c:
        c.execute("UPDATE links SET expires=? WHERE id=?", (int(time.time()) - 8 * 86400, link["id"]))
    assert link["id"] not in {l["id"] for l in admin.get("/api/links").json()}
    for h in (0, 24 * 365 + 1):
        assert admin.post("/api/links", json={"path": str(storage / "f"), "hours": h}).status_code == 422


def test_link_dies_with_file_and_type_change(admin, storage):
    (storage / "f").write_text("x")
    link = make(admin, storage / "f")
    os.unlink(storage / "f")
    assert new_client().get(f"/s/{link['token']}").status_code == 404
    (storage / "f").mkdir()
    assert new_client().get(f"/s/{link['token']}").status_code == 404


def test_link_paths_validated(admin, storage):
    assert admin.post("/api/links", json={"path": str(SECRET)}).status_code == 403
    assert admin.post("/api/links", json={"path": str(SECRET / "x.txt")}).status_code == 403
    assert admin.post("/api/links", json={"path": str(core.DATA_DIR) + "/.env"}).status_code == 403
    assert admin.post("/api/links", json={"path": "/etc/passwd"}).status_code == 403  # outside of admin_roots
    assert admin.post("/api/links", json={"path": str(storage / "missing")}).status_code == 410


def test_file_outside_storage(admin, operator):
    f = ADMIN_ONLY / "adm.txt"
    f.write_text("hello")
    (ADMIN_ONLY / "dir").mkdir(exist_ok=True)
    e = {x["name"]: x["shareable"] for x in admin.get("/api/files/list", params={"path": str(ADMIN_ONLY)}).json()["entries"]}
    assert e["adm.txt"] is True and e["dir"] is False
    assert operator.post("/api/links", json={"path": str(f)}).status_code == 403
    link = make(admin, f)
    assert new_client().get(f"/s/{link['token']}/file").text == "hello"
    assert admin.post("/api/links", json={"path": str(ADMIN_ONLY / "dir")}).status_code == 403
    f.chmod(0)
    try:
        assert admin.post("/api/links", json={"path": str(f)}).status_code == 403
        assert new_client().get(f"/s/{link['token']}/file").status_code == 404
    finally:
        f.chmod(0o644)


def test_link_cannot_be_redirected_by_symlink(admin, storage):
    (ADMIN_ONLY / "adm.txt").write_text("private")
    (storage / "f").write_text("x")
    link = make(admin, storage / "f")
    (storage / "f").unlink()
    (storage / "f").symlink_to(ADMIN_ONLY / "adm.txt")
    for part in ("", "/file", "/file?inline=1"):
        assert new_client().get(f"/s/{link['token']}{part}").status_code == 404


@pytest.mark.parametrize("tok", ["short", "x" * 65, "bad$token$" * 3, "../../etc/passwd"])
def test_bad_tokens(tok):
    assert new_client().get(f"/s/{tok}").status_code == 404


def test_unknown_token_language(admin):
    for accept in ("en-US,en", "", "fr-FR,fr"):
        r = plain_client().get("/s/" + "A" * 32, headers={"Accept-Language": accept} if accept else {})
        assert r.status_code == 404 and "Link not available" in r.text and 'lang="en"' in r.text, accept
    r = plain_client().get("/s/" + "A" * 32, headers={"Accept-Language": "de-DE,de;q=0.9,en;q=0.8"})
    assert r.status_code == 404 and 'lang="de"' in r.text and "Link not available" not in r.text


def test_delete_link(admin, storage):
    (storage / "f").write_text("x")
    link = make(admin, storage / "f")
    assert admin.delete(f"/api/links/{link['id']}").status_code == 200
    assert admin.delete(f"/api/links/{link['id']}").status_code == 410
    assert new_client().get(f"/s/{link['token']}").status_code == 404
    assert audit_rows("link_delete")


def test_linked_flag_in_file_list(admin, storage):
    (storage / "f").write_text("x")
    make(admin, storage / "f")
    e = admin.get("/api/files/list", params={"path": str(storage)}).json()["entries"][0]
    assert e["link"] is True
