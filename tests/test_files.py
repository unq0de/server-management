import io, json, os, tarfile, time, zipfile
from pathlib import Path
import pytest
from conftest import ADMIN_ONLY, SECRET, STORAGE, audit_rows, new_client, _login
from app import files_routes


def wait(client, job, timeout=10):
    t = time.time()
    while job["finished"] is None and time.time() - t < timeout:
        time.sleep(0.05)
        job = client.get(f"/api/files/jobs/{job['id']}").json()
    assert job["finished"], job
    return job


def test_files_need_operator(viewer, anon):
    assert viewer.get("/api/files/list").status_code == 403
    assert anon.get("/api/files/list").status_code == 401


def test_operator_sees_only_storage(operator, admin, storage):
    r = operator.get("/api/files/list", params={"path": str(STORAGE)})
    assert r.status_code == 200
    assert operator.get("/api/files/list", params={"path": str(ADMIN_ONLY)}).status_code == 403
    assert admin.get("/api/files/list", params={"path": str(ADMIN_ONLY)}).status_code == 200


@pytest.mark.parametrize("path", ["/etc", "relative/path", "", "/proc/self", str(STORAGE) + "/../../etc", "\0"])
def test_list_rejects_outside_paths(operator, path):
    r = operator.get("/api/files/list", params={"path": path} if path else {})
    if path == "":
        assert r.status_code == 200
    else:
        assert r.status_code in (400, 403), (path, r.status_code)


def test_excluded_path_invisible_and_forbidden(operator):
    names = [e["name"] for e in operator.get("/api/files/list", params={"path": str(STORAGE)}).json()["entries"]]
    assert "secret" not in names
    assert operator.get("/api/files/list", params={"path": str(SECRET)}).status_code == 403
    assert operator.post("/api/files/mkdir", json={"path": str(SECRET), "name": "x"}).status_code == 403


def test_project_and_data_dir_always_excluded():
    c = files_routes.load_cfg()
    assert str(files_routes.PROJECT) in c["exclude"]
    assert os.path.realpath(files_routes.DATA_DIR) in c["exclude"]


def test_symlink_escape_hidden(operator, storage):
    (storage / "ok.txt").write_text("x")
    os.symlink("/etc", storage / "etc-link")
    os.symlink(storage / "ok.txt", storage / "inside-link")
    os.symlink(SECRET, storage / "secret-link")
    names = {e["name"] for e in operator.get("/api/files/list", params={"path": str(storage)}).json()["entries"]}
    assert names == {"ok.txt", "inside-link"}
    assert operator.get("/api/files/list", params={"path": str(storage / "etc-link")}).status_code == 403
    assert operator.get("/api/files/download", params={"path": str(storage / "secret-link")}).status_code == 403


def test_list_entries_and_hidden(operator, storage):
    (storage / "a.txt").write_text("hello")
    (storage / "sub").mkdir()
    (storage / ".hidden").write_text("h")
    os.mkfifo(storage / "fifo")
    d = operator.get("/api/files/list", params={"path": str(storage)}).json()
    by = {e["name"]: e for e in d["entries"]}
    assert set(by) == {"a.txt", "sub"}
    assert by["a.txt"]["size"] == 5 and by["a.txt"]["kind"] == "text" and not by["a.txt"]["dir"]
    assert by["sub"]["dir"] and by["sub"]["size"] is None
    assert d["writable"] and d["free"] > 0 and d["root"] == str(STORAGE)
    hidden = operator.get("/api/files/list", params={"path": str(storage), "hidden": True}).json()
    assert ".hidden" in {e["name"] for e in hidden["entries"]}
    assert operator.get("/api/files/list", params={"path": str(storage / "a.txt")}).status_code == 400


def test_admin_top_level_lists_roots(admin):
    d = admin.get("/api/files/list").json()
    assert d["path"] in (str(ADMIN_ONLY), str(STORAGE), "")


def test_search(operator, storage):
    (storage / "deep" / "deeper").mkdir(parents=True)
    (storage / "deep" / "deeper" / "Urlaub Foto 2023.jpg").write_bytes(b"x")
    (storage / "deep" / "Urlaub.txt").write_text("x")
    (storage / ".versteckt-urlaub").write_text("x")
    r = operator.get("/api/files/search", params={"path": str(storage), "q": "urlaub"}).json()
    assert {e["name"] for e in r["entries"]} == {"Urlaub Foto 2023.jpg", "Urlaub.txt"}
    r = operator.get("/api/files/search", params={"path": str(storage), "q": "urlaub foto"}).json()
    assert [e["name"] for e in r["entries"]] == ["Urlaub Foto 2023.jpg"]
    assert r["entries"][0]["dir_path"] == str(storage / "deep" / "deeper")
    r = operator.get("/api/files/search", params={"path": str(storage), "q": "urlaub", "hidden": True}).json()
    assert ".versteckt-urlaub" in {e["name"] for e in r["entries"]}
    assert operator.get("/api/files/search", params={"path": str(storage), "q": "  "}).status_code == 400
    assert operator.get("/api/files/search", params={"path": str(storage), "q": "x" * 201}).status_code == 400
    assert operator.get("/api/files/search", params={"path": "/etc", "q": "passwd"}).status_code == 403


def test_search_never_enters_excluded(operator):
    (SECRET / "geheim-treffer.txt").write_text("x")
    r = operator.get("/api/files/search", params={"path": str(STORAGE), "q": "geheim-treffer"}).json()
    assert r["entries"] == []


def test_download_attachment_and_inline(operator, storage):
    (storage / "f.txt").write_text("inhalt")
    (storage / "page.html").write_text("<script>alert(1)</script>")
    (storage / "bild.png").write_bytes(b"\x89PNG....")
    r = operator.get("/api/files/download", params={"path": str(storage / "f.txt")})
    assert r.status_code == 200 and r.content == b"inhalt"
    assert r.headers["content-type"] == "application/octet-stream"
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["content-security-policy"] == "sandbox" and r.headers["x-content-type-options"] == "nosniff"
    r = operator.get("/api/files/download", params={"path": str(storage / "bild.png"), "inline": True})
    assert r.headers["content-type"] == "image/png" and r.headers["content-disposition"].startswith("inline")
    r = operator.get("/api/files/download", params={"path": str(storage / "page.html"), "inline": True})
    assert r.headers["content-type"].startswith("text/plain")
    assert operator.get("/api/files/download", params={"path": str(storage)}).status_code == 404
    assert operator.get("/api/files/download", params={"path": str(storage / "nope")}).status_code == 404


def test_download_range(operator, storage):
    (storage / "v.mp4").write_bytes(bytes(range(100)))
    r = operator.get("/api/files/download", params={"path": str(storage / "v.mp4"), "inline": True}, headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == bytes(range(10, 20))


def test_upload_basic_and_overwrite(operator, storage):
    p = {"path": str(storage), "name": "neu.bin"}
    r = operator.put("/api/files/upload", params=p, content=b"A" * 3_000_000)
    assert r.status_code == 200 and r.json()["size"] == 3_000_000
    assert (storage / "neu.bin").stat().st_size == 3_000_000
    assert operator.put("/api/files/upload", params=p, content=b"B").status_code == 409
    assert operator.put("/api/files/upload", params={**p, "overwrite": True}, content=b"B").status_code == 200
    assert (storage / "neu.bin").read_bytes() == b"B"
    assert not [x for x in os.listdir(storage) if x.endswith(".part")]


def test_upload_mtime_and_folder(operator, storage):
    r = operator.put("/api/files/upload", params={"path": str(storage), "name": "x.txt", "rel": "a/b/c", "mtime": 1_600_000_000}, content=b"x")
    assert r.status_code == 200
    f = storage / "a" / "b" / "c" / "x.txt"
    assert f.read_bytes() == b"x" and int(f.stat().st_mtime) == 1_600_000_000


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", " lead", "trail ", "ctl\x01", "x" * 256])
def test_upload_bad_names(operator, storage, name):
    r = operator.put("/api/files/upload", params={"path": str(storage), "name": name}, content=b"x")
    assert r.status_code in (400, 422)


@pytest.mark.parametrize("rel", ["../escape", "a/../../x", "/abs"])
def test_upload_rel_cannot_escape(operator, storage, rel):
    r = operator.put("/api/files/upload", params={"path": str(storage), "name": "x", "rel": rel}, content=b"x")
    assert r.status_code in (400, 403) or not Path(STORAGE.parent, "x").exists()
    assert not (STORAGE.parent / "escape").exists()


def test_upload_rel_conflict_with_file(operator, storage):
    (storage / "a").write_text("file")
    r = operator.put("/api/files/upload", params={"path": str(storage), "name": "x", "rel": "a"}, content=b"x")
    assert r.status_code == 409


def test_upload_overwrite_dir_or_link_refused(operator, storage):
    (storage / "d").mkdir()
    os.symlink(storage / "d", storage / "l")
    for n in ("d", "l"):
        assert operator.put("/api/files/upload", params={"path": str(storage), "name": n, "overwrite": True}, content=b"x").status_code == 409


def test_upload_too_big_for_disk(operator, storage):
    r = operator.put("/api/files/upload", params={"path": str(storage), "name": "huge"}, content=b"x",
                     headers={"Content-Length": str(10 ** 18)})
    assert r.status_code in (507, 400)


def test_upload_into_missing_dir(operator, storage):
    assert operator.put("/api/files/upload", params={"path": str(storage / "nope"), "name": "x"}, content=b"x").status_code == 400


def test_mkdir(operator, storage):
    assert operator.post("/api/files/mkdir", json={"path": str(storage), "name": "Neu"}).status_code == 200
    assert (storage / "Neu").is_dir()
    assert operator.post("/api/files/mkdir", json={"path": str(storage), "name": "Neu"}).status_code == 409
    assert operator.post("/api/files/mkdir", json={"path": str(storage), "name": "../x"}).status_code == 400
    assert operator.post("/api/files/mkdir", json={"path": str(storage / "missing"), "name": "x"}).status_code == 410


def test_newfile(operator, storage):
    r = operator.post("/api/files/newfile", json={"path": str(storage), "name": "notiz.txt"})
    assert r.status_code == 200 and r.json()["path"] == str(storage / "notiz.txt")
    assert operator.post("/api/files/newfile", json={"path": str(storage), "name": "notiz.txt"}).status_code == 409
    assert operator.post("/api/files/newfile", json={"path": str(storage / "notiz.txt"), "name": "x"}).status_code == 400


def test_rename(operator, storage):
    (storage / "a.txt").write_text("a")
    (storage / "b.txt").write_text("b")
    assert operator.post("/api/files/rename", json={"path": str(storage / "a.txt"), "name": "a.txt"}).json() == {"ok": True}
    assert operator.post("/api/files/rename", json={"path": str(storage / "a.txt"), "name": "b.txt"}).status_code == 409
    assert operator.post("/api/files/rename", json={"path": str(storage / "a.txt"), "name": "c.txt"}).status_code == 200
    assert (storage / "c.txt").read_text() == "a"
    assert operator.post("/api/files/rename", json={"path": str(storage / "a.txt"), "name": "d"}).status_code == 410
    assert operator.post("/api/files/rename", json={"path": str(storage / "c.txt"), "name": "../../evil"}).status_code == 400


def test_storage_root_itself_protected(operator):
    assert operator.post("/api/files/rename", json={"path": str(STORAGE), "name": "weg"}).status_code == 403
    r = operator.post("/api/files/delete", json={"paths": [str(STORAGE)]})
    assert r.json()["ok"] is False and STORAGE.is_dir()


def test_folder_containing_excluded_path_protected(operator, admin):
    r = admin.post("/api/files/delete", json={"paths": [str(STORAGE)]})
    assert r.json()["done"] == 0 and SECRET.is_dir()


def test_delete(operator, storage):
    (storage / "f").write_text("x")
    (storage / "d" / "sub").mkdir(parents=True)
    (storage / "d" / "sub" / "x").write_text("x")
    os.symlink("/etc", storage / "link")
    r = operator.post("/api/files/delete", json={"paths": [str(storage / "f"), str(storage / "d"), str(storage / "link"), str(storage / "gone")]})
    d = r.json()
    assert d["done"] == 3 and not d["ok"] and d["errors"][0]["name"] == "gone"
    assert os.path.isdir("/etc") and os.listdir(storage) == []
    assert operator.post("/api/files/delete", json={"paths": []}).status_code == 400
    assert operator.post("/api/files/delete", json={"paths": ["/x"] * 501}).status_code == 400


def test_shared_folder_cannot_be_moved_or_deleted(operator, storage):
    from conftest import CONF
    (storage / "geteilt").mkdir()
    (CONF / "shares.json").write_text(json.dumps({"shares": [{"name": "Media", "path": str(storage / "geteilt")}]}))
    try:
        assert operator.post("/api/files/rename", json={"path": str(storage / "geteilt"), "name": "x"}).status_code == 409
        r = operator.post("/api/files/delete", json={"paths": [str(storage)]})
        assert r.json()["done"] == 0
        listing = operator.get("/api/files/list", params={"path": str(storage)}).json()
        assert listing["entries"][0]["share"] == "Media"
    finally:
        (CONF / "shares.json").unlink()


def test_text_load_save_conflict(operator, storage):
    f = storage / "t.txt"
    f.write_text("alt\n")
    d = operator.get("/api/files/text", params={"path": str(f)}).json()
    assert d["text"] == "alt\n" and d["writable"]
    r = operator.post("/api/files/text", json={"path": str(f), "text": "neu ü\n", "mtime_ns": d["mtime_ns"]})
    assert r.status_code == 200 and f.read_text() == "neu ü\n"
    assert operator.post("/api/files/text", json={"path": str(f), "text": "x", "mtime_ns": d["mtime_ns"]}).status_code == 409
    assert operator.post("/api/files/text", json={"path": str(f), "text": "x", "mtime_ns": d["mtime_ns"], "force": True}).status_code == 200
    assert f.read_text() == "x"


def test_text_rejects_binary_big_and_dirs(operator, storage):
    (storage / "bin").write_bytes(b"\x00\x01")
    (storage / "latin1").write_bytes("äöü".encode("latin-1"))
    (storage / "big").write_bytes(b"a" * (2 * 1024 * 1024 + 1))
    assert operator.get("/api/files/text", params={"path": str(storage / "bin")}).status_code == 415
    assert operator.get("/api/files/text", params={"path": str(storage / "latin1")}).status_code == 415
    assert operator.get("/api/files/text", params={"path": str(storage / "big")}).status_code == 413
    assert operator.get("/api/files/text", params={"path": str(storage)}).status_code == 404
    assert operator.post("/api/files/text", json={"path": str(storage / "neu"), "text": "x"}).status_code == 404
    assert operator.post("/api/files/text", json={"path": str(storage / "bin"), "text": "x" * (2 * 1024 * 1024 + 1)}).status_code == 422


def test_paste_move_same_disk_is_immediate(operator, storage):
    (storage / "src").mkdir(); (storage / "dst").mkdir()
    (storage / "src" / "a").write_text("a")
    r = operator.post("/api/files/paste", json={"op": "move", "paths": [str(storage / "src" / "a")], "dest": str(storage / "dst")})
    assert r.json() == {"ok": True, "done": 1, "errors": []}
    assert (storage / "dst" / "a").read_text() == "a" and not (storage / "src" / "a").exists()


def test_paste_copy_job(operator, storage):
    (storage / "src" / "inner").mkdir(parents=True); (storage / "dst").mkdir()
    (storage / "src" / "inner" / "big").write_bytes(os.urandom(3 * 1024 * 1024))
    (storage / "src" / "f").write_text("f")
    os.symlink("f", storage / "src" / "lnk")
    r = operator.post("/api/files/paste", json={"op": "copy", "paths": [str(storage / "src")], "dest": str(storage / "dst")}).json()
    job = wait(operator, r["job"])
    assert job["state"] == "done" and job["errors"] == [] and job["done_items"] == 1
    assert (storage / "dst" / "src" / "inner" / "big").read_bytes() == (storage / "src" / "inner" / "big").read_bytes()
    assert os.readlink(storage / "dst" / "src" / "lnk") == "f"
    assert any(j["id"] == job["id"] for j in operator.get("/api/files/jobs").json())


def test_paste_conflicts_and_self(operator, storage):
    (storage / "a").mkdir(); (storage / "b").mkdir(); (storage / "b" / "a").mkdir()
    r = operator.post("/api/files/paste", json={"op": "copy", "paths": [str(storage / "a")], "dest": str(storage / "b")})
    assert r.status_code == 409
    r = operator.post("/api/files/paste", json={"op": "move", "paths": [str(storage / "a")], "dest": str(storage / "a")})
    assert r.status_code == 400
    (storage / "a" / "kid").mkdir()
    r = operator.post("/api/files/paste", json={"op": "copy", "paths": [str(storage / "a")], "dest": str(storage / "a" / "kid")})
    assert r.status_code == 400
    assert operator.post("/api/files/paste", json={"op": "copy", "paths": [], "dest": str(storage)}).status_code == 400
    assert operator.post("/api/files/paste", json={"op": "zap", "paths": [str(storage / "a")], "dest": str(storage)}).status_code == 422
    assert operator.post("/api/files/paste", json={"op": "copy", "paths": [str(storage / "a")], "dest": "/tmp"}).status_code == 403


def test_job_cancel_and_ownership(operator, admin, storage):
    (storage / "src").mkdir(); (storage / "dst").mkdir()
    for i in range(40):
        (storage / "src" / f"f{i}").write_bytes(os.urandom(512 * 1024))
    r = operator.post("/api/files/paste", json={"op": "copy", "paths": [str(storage / "src")], "dest": str(storage / "dst")}).json()
    jid = r["job"]["id"]
    assert operator.post(f"/api/files/jobs/{jid}/cancel").status_code == 200
    job = wait(operator, r["job"])
    assert job["state"] in ("cancelled", "done")
    if job["state"] == "cancelled":
        assert not (storage / "dst" / "src").exists()
    assert admin.get(f"/api/files/jobs/{jid}").status_code == 200
    other = _login(new_client(), "oper1", "Passwort-oper1")
    assert other.get(f"/api/files/jobs/{jid}").status_code == 200
    assert operator.get("/api/files/jobs/doesnotexist").status_code == 410
    assert operator.post("/api/files/jobs/doesnotexist/cancel").status_code == 410


def test_job_of_other_operator_hidden(admin, operator, storage):
    admin.post("/api/users", json={"username": "oper2", "password": "Passwort-oper2", "role": "operator"})
    o2 = _login(new_client(), "oper2", "Passwort-oper2")
    (storage / "f").write_text("x")
    r = operator.post("/api/files/duplicate", json={"paths": [str(storage / "f")]}).json()
    assert o2.get(f"/api/files/jobs/{r['job']['id']}").status_code == 410


def test_max_three_jobs(operator, storage, monkeypatch):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(files_routes, "_run_job", lambda job, items: (gate.wait(5), job.update(finished=time.time(), state="done")))
    (storage / "f").write_text("x")
    try:
        ids = []
        for _ in range(3):
            ids.append(operator.post("/api/files/duplicate", json={"paths": [str(storage / "f")]}).status_code)
        assert ids == [200, 200, 200]
        assert operator.post("/api/files/duplicate", json={"paths": [str(storage / "f")]}).status_code == 429
    finally:
        gate.set()
        time.sleep(0.2)


def test_duplicate_names(operator, storage):
    (storage / "bericht.tar.gz").write_bytes(b"x")
    (storage / "ordner").mkdir()
    (storage / ".env").write_text("x")
    for _ in range(2):
        r = operator.post("/api/files/duplicate", json={"paths": [str(storage / "bericht.tar.gz"), str(storage / "ordner"), str(storage / ".env")]}).json()
        wait(operator, r["job"])
    names = set(os.listdir(storage))
    assert {"bericht (Kopie).tar.gz", "bericht (Kopie 2).tar.gz", "ordner (Kopie)", "ordner (Kopie 2)", ".env (Kopie)", ".env (Kopie 2)"} <= names


def test_zip_download(operator, storage):
    (storage / "d" / "sub").mkdir(parents=True)
    (storage / "d" / "sub" / "x.txt").write_text("x")
    (storage / "d" / "film.mp4").write_bytes(b"m" * 1000)
    os.symlink("/etc/passwd", storage / "d" / "pw-link")
    (storage / "e.txt").write_text("e")
    r = operator.get("/api/files/zip", params=[("path", str(storage / "d")), ("path", str(storage / "e.txt"))])
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"d/sub/x.txt", "d/film.mp4", "e.txt"} <= names
    assert not any("pw-link" in n for n in names)
    assert z.getinfo("d/film.mp4").compress_type == zipfile.ZIP_STORED
    assert z.read("d/sub/x.txt") == b"x"
    assert operator.get("/api/files/zip", params=[("path", str(storage / "d")), ("path", str(STORAGE))]).status_code == 400
    assert operator.get("/api/files/zip", params=[("path", str(storage / "nope"))]).status_code == 410
    assert operator.get("/api/files/zip").status_code == 422


def test_compress_and_extract_roundtrip(operator, storage):
    (storage / "a" / "b").mkdir(parents=True)
    (storage / "a" / "b" / "c.txt").write_text("c")
    r = operator.post("/api/files/compress", json={"paths": [str(storage / "a")], "name": "archiv"}).json()
    job = wait(operator, r["job"])
    assert job["state"] == "done" and (storage / "archiv.zip").exists()
    assert operator.post("/api/files/compress", json={"paths": [str(storage / "a")], "name": "archiv.zip"}).status_code == 409
    r = operator.post("/api/files/extract", json={"path": str(storage / "archiv.zip")}).json()
    job = wait(operator, r["job"])
    assert job["state"] == "done" and job["errors"] == []
    assert (storage / "archiv" / "a" / "b" / "c.txt").read_text() == "c"
    r = operator.post("/api/files/extract", json={"path": str(storage / "archiv.zip")}).json()
    wait(operator, r["job"])
    assert (storage / "archiv (2)").is_dir()


def test_extract_zip_slip_and_symlinks_skipped(operator, storage):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ok.txt", "ok")
        z.writestr("../../evil.txt", "evil")
        z.writestr("/abs.txt", "abs")
        z.writestr("C:/win.txt", "win")
        info = zipfile.ZipInfo("link")
        info.external_attr = (0o120777 << 16)
        z.writestr(info, "/etc/passwd")
    (storage / "bad.zip").write_bytes(buf.getvalue())
    r = operator.post("/api/files/extract", json={"path": str(storage / "bad.zip")}).json()
    job = wait(operator, r["job"])
    assert job["state"] == "done" and job["errors"]
    assert os.listdir(storage / "bad") == ["ok.txt"]
    assert not (STORAGE / "evil.txt").exists() and not (STORAGE.parent / "evil.txt").exists()


def test_extract_tar_filters(operator, storage):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in (("ok/x.txt", b"x"), ("../evil.txt", b"e")):
            ti = tarfile.TarInfo(name); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
        ti = tarfile.TarInfo("dev"); ti.type = tarfile.CHRTYPE; t.addfile(ti)
    (storage / "pack.tar.gz").write_bytes(buf.getvalue())
    r = operator.post("/api/files/extract", json={"path": str(storage / "pack.tar.gz")}).json()
    job = wait(operator, r["job"])
    assert job["state"] == "done"
    assert (storage / "pack" / "ok" / "x.txt").read_bytes() == b"x"
    assert not (storage / "evil.txt").exists()


def test_extract_broken_and_unsupported(operator, storage):
    (storage / "kaputt.zip").write_bytes(b"not a zip")
    job = wait(operator, operator.post("/api/files/extract", json={"path": str(storage / "kaputt.zip")}).json()["job"])
    assert job["state"] == "error" and not (storage / "kaputt").exists()
    (storage / "x.rar").write_bytes(b"x")
    assert operator.post("/api/files/extract", json={"path": str(storage / "x.rar")}).status_code == 400


def test_places_pins_order_names(operator, storage):
    (storage / "pin").mkdir()
    r = operator.put("/api/files/places", json={"places": [{"name": "Mein Pin", "path": str(storage / "pin")}]})
    assert r.status_code == 200 and r.json()["pins"] == [{"name": "Mein Pin", "path": str(storage / "pin")}]
    assert operator.put("/api/files/places", json={"places": [{"name": "x", "path": "/etc"}]}).status_code == 403
    assert operator.put("/api/files/places", json={"places": [{"name": "x", "path": str(storage / "nope")}]}).status_code == 400
    assert operator.put("/api/files/places", json={"places": [{"name": "bad\x01", "path": str(storage / "pin")}]}).status_code == 400
    assert operator.put("/api/files/places", json={"places": [{"name": "p", "path": str(storage / "pin")}] * 31}).status_code == 400
    r = operator.put("/api/files/places", json={"storage_names": {str(STORAGE): "Daten", "/etc": "nope"}, "drive_names": {"uuid-1": "Stick"}})
    d = r.json()
    assert d["storage"][0]["name"] == "Daten" and d["storage"][0]["orig"] == os.path.basename(STORAGE)
    assert d["drive_names"] == {"uuid-1": "Stick"}
    assert operator.get("/api/files/places").json()["pins"][0]["name"] == "Mein Pin"
    (storage / "pin").rmdir()
    assert operator.get("/api/files/places").json()["pins"] == []


def test_places_broken_db_entry(operator):
    from app import core
    uid = operator.get("/api/auth/me").json()["id"]
    with core.db() as c:
        c.execute("INSERT OR REPLACE INTO places(user_id,data) VALUES(?,?)", (uid, "not json"))
    assert operator.get("/api/files/places").status_code == 200
    with core.db() as c:
        c.execute("INSERT OR REPLACE INTO places(user_id,data) VALUES(?,?)", (uid, json.dumps([{"name": "old", "path": str(STORAGE)}])))
    assert operator.get("/api/files/places").json()["pins"] == []


def test_file_actions_are_audited(operator, storage):
    operator.post("/api/files/mkdir", json={"path": str(storage), "name": "auditme"})
    assert any(r["detail"].endswith("auditme") for r in audit_rows("file_mkdir"))
