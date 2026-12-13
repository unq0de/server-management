import http.server, json, threading, time
import pytest
from conftest import ISO_DIR, SECRET, audit_rows
from app import maintenance, vm_routes


def test_helper_garbage_output(admin, fake):
    fake.on("sm-admin", ["vms", "list"], "not json", code=1, stderr="Traceback: boom")
    r = admin.get("/api/admin/vms")
    assert r.status_code == 500 and "boom" in r.json()["detail"]


def test_helper_timeout(admin, fake, monkeypatch):
    import subprocess
    from app import admin_routes
    def slow(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 1)
    monkeypatch.setattr(admin_routes.subprocess, "run", slow)
    assert admin.get("/api/admin/vms").status_code == 504


def test_helper_missing(admin, monkeypatch):
    from app import admin_routes
    monkeypatch.setattr(admin_routes, "SUDO", "/nonexistent/sudo")
    r = admin.get("/api/admin/vms")
    assert r.status_code == 503


def test_helper_error_json_sets_ok_false(admin, fake):
    fake.on("sm-admin", ["vms", "list"], {"error": "virsh kaputt"}, code=1)
    d = admin.get("/api/admin/vms").json()
    assert d == {"error": "virsh kaputt", "ok": False}


def test_vm_list_and_actions(admin, fake):
    fake.on("sm-admin", ["vms", "list"], {"domains": [{"name": "web", "state": "running", "autostart": True, "cpus": 2, "memory_mb": 2048}]})
    d = admin.get("/api/admin/vms").json()
    assert d["ok"] and d["domains"][0]["name"] == "web"
    for action in ("start", "shutdown", "reboot", "destroy", "autostart-on", "autostart-off"):
        fake.on("sm-admin", ["vms", action], {"message": "done"})
        assert admin.post(f"/api/admin/vms/web/{action}").json()["ok"] is True
        assert fake.calls("sm-admin")[-1]["args"] == ["vms", action, "web"]
    assert admin.post("/api/admin/vms/web/explode").status_code == 422
    assert audit_rows("vm_destroy")


def test_vm_routes_need_admin(operator, viewer):
    for c in (operator, viewer):
        assert c.get("/api/admin/vms").status_code == 403
        assert c.post("/api/admin/vms/web/start").status_code == 403
        assert c.get("/api/vm/host").status_code == 403
        assert c.post("/api/vm/create", json={}).status_code in (403, 422)


def test_tunnel(admin, fake):
    fake.on("sm-admin", ["tunnel", "status"], {"state": "connected", "connected": True})
    assert admin.get("/api/admin/tunnel").json()["state"] == "connected"
    for a in ("start", "stop", "restart"):
        fake.on("sm-admin", ["tunnel", a], {"message": "ok"})
        assert admin.post(f"/api/admin/tunnel/{a}").json()["ok"] is True
    assert admin.post("/api/admin/tunnel/explode").status_code == 422
    assert audit_rows("code_tunnel_restart")


def test_package_endpoints(admin, fake):
    fake.on("sm-admin", ["apt", "updates"], {"items": [], "count": 0})
    assert admin.get("/api/admin/maintenance/updates").json()["count"] == 0
    fake.on("sm-admin", ["apt", "find"], {"results": [{"name": "htop"}], "total": 1})
    assert admin.post("/api/admin/maintenance/find", json={"mode": "names", "query": "htop"}).json()["total"] == 1
    assert fake.calls("sm-admin")[-1]["args"] == ["apt", "find", "names", "htop"]
    fake.on("sm-admin", ["apt", "info"], {"name": "htop"})
    assert admin.post("/api/admin/maintenance/package", json={"package": "htop"}).json()["name"] == "htop"
    fake.on("sm-admin", ["apt", "preview-install"], {"install": []})
    assert admin.post("/api/admin/maintenance/preview/install", json={"package": "htop"}).json()["ok"] is True
    assert admin.post("/api/admin/maintenance/preview/purge", json={"package": "htop"}).status_code == 422


@pytest.mark.parametrize("pkg", ["HTOP", "-rf", "a b", "x;y", "", "a" * 129])
def test_bad_package_names(admin, fake, pkg):
    assert admin.post("/api/admin/maintenance/package", json={"package": pkg}).status_code == 422
    assert not fake.calls()


@pytest.mark.parametrize("q", ["-o", "a;b", "$(x)", "x" * 81])
def test_bad_search(admin, fake, q):
    assert admin.post("/api/admin/maintenance/find", json={"mode": "all", "query": q}).status_code == 422


APT_LINES = "\n".join([
    "Reading package lists...", "1 upgraded, 1 newly installed, 0 to remove and 0 not upgraded.",
    "Get:1 http://archive.ubuntu.com/ubuntu noble/main amd64 libfoo amd64 1.0 [10 kB]",
    "Get:2 http://archive.ubuntu.com/ubuntu noble/main amd64 htop amd64 3.0 [10 kB]",
    "Preparing to unpack .../htop.deb ...", "Unpacking htop (3.0) ...", "Unpacking libfoo:amd64 (1.0) ...",
    "Setting up libfoo:amd64 (1.0) ...", "Setting up htop (3.0) ...", "Processing triggers for man-db (2.12) ..."])


def wait_job(admin):
    for _ in range(100):
        j = admin.get("/api/admin/maintenance/job").json()["job"]
        if j and j["status"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_apt_job_install(admin, fake):
    fake.on("sm-admin", ["apt-stream", "install", "htop"], APT_LINES)
    r = admin.post("/api/admin/maintenance/job", json={"action": "install", "package": "htop"})
    assert r.status_code == 202 and r.json()["job"]["status"] == "running"
    j = wait_job(admin)
    assert j["status"] == "ok" and j["pct"] == 100 and j["summary"] == "„htop“ installiert."
    assert j["total"] == 2 and j["phase"] == "finish"
    part = admin.get("/api/admin/maintenance/job", params={"since": j["next"] - 2}).json()["job"]
    assert len(part["lines"]) == 2


def test_apt_job_upgrade_and_update(admin, fake):
    fake.on("sm-admin", ["apt-stream", "upgrade"], "0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.")
    admin.post("/api/admin/maintenance/job", json={"action": "upgrade"})
    assert wait_job(admin)["summary"] == "Es gab nichts zu aktualisieren."
    fake.on("sm-admin", ["apt-stream", "update"], "Hit:1 http://a.example noble InRelease\nErr:2 http://b.example noble InRelease\n")
    admin.post("/api/admin/maintenance/job", json={"action": "update", "package": "ignored"})
    j = wait_job(admin)
    assert j["package"] is None and j["summary"] == "Paketlisten aktualisiert. 1 Quelle(n) nicht erreichbar."


def test_apt_job_errors(admin, fake):
    fake.on("sm-admin", ["apt-stream", "remove", "htop"], "E: Could not get lock /var/lib/dpkg/lock-frontend", code=100)
    admin.post("/api/admin/maintenance/job", json={"action": "remove", "package": "htop"})
    j = wait_job(admin)
    assert j["status"] == "error" and j["summary"].startswith("APT wird gerade")
    fake.on("sm-admin", ["apt-stream", "remove", "htop"], "something\nE: Unable to locate package htop", code=100)
    admin.post("/api/admin/maintenance/job", json={"action": "remove", "package": "htop"})
    assert wait_job(admin)["summary"] == "E: Unable to locate package htop"
    fake.on("sm-admin", ["apt-stream", "remove", "htop"], "", code=3)
    admin.post("/api/admin/maintenance/job", json={"action": "remove", "package": "htop"})
    assert wait_job(admin)["summary"] == "Abbruch mit Exit-Code 3"


def test_apt_job_validation_and_conflict(admin, fake):
    assert admin.post("/api/admin/maintenance/job", json={"action": "install"}).status_code == 422
    assert admin.post("/api/admin/maintenance/job", json={"action": "dist-upgrade"}).status_code == 422
    assert admin.post("/api/admin/maintenance/job", json={"action": "install", "package": "BAD"}).status_code == 422
    fake.on("sm-admin", ["apt-stream", "update"], "Hit:1 http://a noble InRelease", sleep=1.0)
    assert admin.post("/api/admin/maintenance/job", json={"action": "update"}).status_code == 202
    assert admin.post("/api/admin/maintenance/job", json={"action": "update"}).status_code == 409
    assert wait_job(admin)["status"] == "ok"


def test_apt_job_english_summary(admin, fake):
    fake.on("sm-admin", ["apt-stream", "update"], "Hit:1 http://a noble InRelease")
    admin.post("/api/admin/maintenance/job", json={"action": "update"})
    wait_job(admin)
    j = admin.get("/api/admin/maintenance/job", headers={"X-Lang": "en"}).json()["job"]
    assert j["summary"] == "Package lists refreshed."


def test_progress_percent_math():
    p = maintenance.Progress("install")
    for line in APT_LINES.splitlines()[:4]:
        p.feed(line)
    assert p.phase == "download" and p.counter() == (2, 2) and p.percent() == 25
    for line in APT_LINES.splitlines()[4:8]:
        p.feed(line)
    assert p.phase == "setup" and 25 < p.percent() < 100
    r = maintenance.Progress("remove")
    r.feed("0 upgraded, 0 newly installed, 2 to remove and 0 not upgraded.")
    r.feed("Removing htop (3.0) ...")
    assert r.percent() == 50 and r.counter() == (1, 2)


CREATE = {"name": "testvm", "os": "linux", "iso": "/var/lib/libvirt/iso/debian.iso", "cpus": 2, "memory_mb": 2048,
          "disk_gb": 20, "network": "nat", "firmware": "bios", "autostart": False}


def test_vm_queries(admin, fake):
    fake.on("sm-admin", ["vms", "host"], {"cpus": 8, "memory_mb": 16000})
    fake.on("sm-admin", ["vms", "isos"], {"isos": []})
    fake.on("sm-admin", ["vms", "info", "web"], {"name": "web", "disks": []})
    assert admin.get("/api/vm/host").json()["cpus"] == 8
    assert admin.get("/api/vm/isos").json()["isos"] == []
    assert admin.get("/api/vm/web/info").json()["name"] == "web"


@pytest.mark.parametrize("name", ["-rf", "a b", ".hidden", "x" * 64, "a;b"])
def test_vm_bad_names(admin, fake, name):
    assert admin.get(f"/api/vm/{name}/info").status_code in (404, 422)
    assert admin.post(f"/api/vm/{name}/delete", json={}).status_code in (404, 422)
    assert not fake.calls()


def test_vm_create_passes_json(admin, fake):
    fake.on("sm-admin", ["vms", "create"], {"message": "VM „testvm“ angelegt"})
    r = admin.post("/api/vm/create", json=CREATE).json()
    assert r["ok"] is True
    args = fake.calls("sm-admin")[-1]["args"]
    assert args[:2] == ["vms", "create"] and json.loads(args[2]) == CREATE
    assert audit_rows("vm_create")[0]["result"] == "ok"


@pytest.mark.parametrize("change", [{"os": "macos"}, {"network": "bridge"}, {"firmware": "coreboot"}, {"cpus": "two"},
                                    {"name": "bad name"}, {"iso": "x" * 5000}])
def test_vm_create_validation(admin, fake, change):
    assert admin.post("/api/vm/create", json={**CREATE, **change}).status_code == 422
    assert not fake.calls()


def test_vm_create_helper_error(admin, fake):
    fake.on("sm-admin", ["vms", "create"], {"error": "ISO-Datei nicht gefunden"}, code=1)
    r = admin.post("/api/vm/create", json=CREATE, headers={"X-Lang": "en"}).json()
    assert r["ok"] is False and r["error"] == "ISO file not found"
    assert audit_rows("vm_create")[0]["result"] == "fehler"


def test_vm_changes_map_to_helper_args(admin, fake):
    cases = [
        ("/api/vm/web/settings", {"cpus": 4, "memory_mb": 4096}, ["vms", "set", "web", "4", "4096"]),
        ("/api/vm/web/resize", {"target": "vda", "size_gb": 50}, ["vms", "resize", "web", "vda", "50"]),
        ("/api/vm/web/media", {"target": "sda", "iso": "/x.iso"}, ["vms", "media", "web", "sda", "/x.iso"]),
        ("/api/vm/web/media", {"target": "sda"}, ["vms", "media", "web", "sda", "eject"]),
        ("/api/vm/web/media", {"target": "new", "iso": "/x.iso"}, ["vms", "media", "web", "new", "/x.iso"]),
        ("/api/vm/web/delete", {}, ["vms", "delete", "web", "keep"]),
        ("/api/vm/web/delete", {"disks": True}, ["vms", "delete", "web", "disks"]),
        ("/api/vm/web/clone", {"name": "web2"}, ["vms", "clone", "web", "web2"]),
        ("/api/vm/web/snapshot", {"action": "create", "name": "vor-update"}, ["vms", "snapshot", "web", "create", "vor-update"]),
        ("/api/vm/web/snapshot", {"action": "revert", "name": "vor-update"}, ["vms", "snapshot", "web", "revert", "vor-update"]),
        ("/api/vm/web/snapshot", {"action": "delete", "name": "vor-update"}, ["vms", "snapshot", "web", "delete", "vor-update"]),
        ("/api/vm/iso-delete", {"path": "/var/lib/libvirt/iso/a.iso"}, ["vms", "iso-delete", "/var/lib/libvirt/iso/a.iso"]),
    ]
    for url, body, args in cases:
        fake.on("sm-admin", args[:2], {"message": "ok"})
        r = admin.post(url, json=body)
        assert r.status_code == 200 and r.json()["ok"], (url, r.text)
        assert fake.calls("sm-admin")[-1]["args"] == args


@pytest.mark.parametrize("url,body", [
    ("/api/vm/web/resize", {"target": "nvme0", "size_gb": 50}), ("/api/vm/web/resize", {"target": "vda"}),
    ("/api/vm/web/media", {"target": "../x"}), ("/api/vm/web/clone", {"name": "bad name"}),
    ("/api/vm/web/snapshot", {"action": "create", "name": "bad name"}), ("/api/vm/web/snapshot", {"action": "merge", "name": "x"}),
    ("/api/vm/web/settings", {"cpus": 2})])
def test_vm_change_validation(admin, fake, url, body):
    assert admin.post(url, json=body).status_code == 422
    assert not fake.calls()


def test_vm_feature_off(admin, fake):
    from conftest import set_features
    set_features(vms=False)
    for r in (admin.get("/api/vm/host"), admin.post("/api/vm/create", json=CREATE), admin.put("/api/vm/isos/upload", params={"name": "a.iso"}, content=b"x")):
        assert r.status_code == 404
    assert not fake.calls()


def test_iso_upload(admin):
    r = admin.put("/api/vm/isos/upload", params={"name": "Mein Linux (64).iso"}, content=b"ISO" * 1000)
    assert r.status_code == 200 and r.json()["name"] == "Mein Linux (64).iso"
    assert (ISO_DIR / "Mein Linux (64).iso").read_bytes() == b"ISO" * 1000
    assert admin.put("/api/vm/isos/upload", params={"name": "Mein Linux (64).iso"}, content=b"x").status_code == 409
    assert not [x for x in ISO_DIR.iterdir() if x.name.endswith(".part")]


@pytest.mark.parametrize("name", ["../evil.iso", "noext", "x.img", ".hidden.iso", "a/b.iso", "a$b.iso", " .iso", "x" * 160 + ".iso"])
def test_iso_upload_bad_names(admin, name):
    assert admin.put("/api/vm/isos/upload", params={"name": name}, content=b"x").status_code == 400


def test_iso_upload_disk_full(admin):
    r = admin.put("/api/vm/isos/upload", params={"name": "huge.iso"}, content=b"x", headers={"Content-Length": str(10 ** 18)})
    assert r.status_code in (507, 400)
    assert not (ISO_DIR / "huge.iso").exists()


def test_iso_dir_missing(admin, monkeypatch, tmp_path):
    monkeypatch.setattr(vm_routes, "ISO_DIR", str(tmp_path / "missing"))
    assert admin.put("/api/vm/isos/upload", params={"name": "a.iso"}, content=b"x").status_code == 503


def _wait_files_job(client, jid, timeout=10):
    t = time.time()
    while time.time() - t < timeout:
        j = client.get(f"/api/files/jobs/{jid}").json()
        if j["finished"]:
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_iso_find(admin, storage):
    (storage / "sub" / "deep").mkdir(parents=True)
    (storage / "sub" / "deep" / "Ubuntu.ISO").write_bytes(b"u" * 10)
    (storage / "notes.txt").write_text("x")
    (storage / ".hidden").mkdir()
    (storage / ".hidden" / "h.iso").write_bytes(b"h")
    (SECRET / "secret.iso").write_bytes(b"s")
    (storage / "link.iso").symlink_to(storage / "sub" / "deep" / "Ubuntu.ISO")
    (ISO_DIR / "already.iso").write_bytes(b"a")
    try:
        r = admin.get("/api/vm/isos/find").json()
        paths = [i["path"] for i in r["isos"]]
        assert r["ok"] and str(storage / "sub" / "deep" / "Ubuntu.ISO") in paths
        assert not [p for p in paths if "secret" in p or ".hidden" in p or p.endswith("link.iso") or p.startswith(str(ISO_DIR))]
        hit = next(i for i in r["isos"] if i["name"] == "Ubuntu.ISO")
        assert hit["size"] == 10 and hit["dir"] == str(storage / "sub" / "deep")
    finally:
        (SECRET / "secret.iso").unlink(); (ISO_DIR / "already.iso").unlink()


def test_iso_find_and_import_admin_only(operator, viewer, anon):
    for c in (operator, viewer):
        assert c.get("/api/vm/isos/find").status_code == 403
        assert c.post("/api/vm/isos/import", json={"path": "/x.iso"}).status_code == 403
    assert anon.get("/api/vm/isos/find").status_code == 401


def test_iso_import(admin, storage):
    src = storage / "Mein Ubuntu [24.04].iso"
    src.write_bytes(b"I" * 2_000_000)
    r = admin.post("/api/vm/isos/import", json={"path": str(src)})
    d = r.json()
    assert r.status_code == 200 and d["ok"] and d["name"] == "Mein Ubuntu -24.04-.iso"
    assert d["path"] == str(ISO_DIR / d["name"])
    j = _wait_files_job(admin, d["job"]["id"])
    assert j["state"] == "done" and not j["errors"]
    time.sleep(0.1)
    target = ISO_DIR / d["name"]
    assert target.read_bytes() == src.read_bytes() and src.exists()
    assert not list(ISO_DIR.glob(".import-*"))
    assert admin.post("/api/vm/isos/import", json={"path": str(src)}).status_code == 409
    assert audit_rows("iso_import")[0]["result"] == "ok"
    target.unlink()


def test_iso_import_rejects(admin, storage):
    (storage / "a.txt").write_text("x")
    (storage / "dir.iso").mkdir()
    (SECRET / "s.iso").write_bytes(b"s")
    try:
        assert admin.post("/api/vm/isos/import", json={"path": str(storage / "a.txt")}).status_code == 400
        assert admin.post("/api/vm/isos/import", json={"path": str(storage / "dir.iso")}).status_code == 400
        assert admin.post("/api/vm/isos/import", json={"path": str(SECRET / "s.iso")}).status_code == 403
        assert admin.post("/api/vm/isos/import", json={"path": "/etc/passwd"}).status_code in (400, 403)
        assert admin.post("/api/vm/isos/import", json={"path": "relative.iso"}).status_code == 400
        (ISO_DIR / "in-place.iso").write_bytes(b"x")
        r = admin.post("/api/vm/isos/import", json={"path": str(ISO_DIR / "in-place.iso")})
        assert r.status_code in (403, 409)
    finally:
        (SECRET / "s.iso").unlink(); (ISO_DIR / "in-place.iso").unlink(missing_ok=True)


def test_iso_import_disk_full(admin, storage, monkeypatch):
    (storage / "big.iso").write_bytes(b"b" * 1000)
    monkeypatch.setattr(vm_routes, "MIN_FREE", 10 ** 18)
    assert admin.post("/api/vm/isos/import", json={"path": str(storage / "big.iso")}).status_code == 507
    assert not list(ISO_DIR.glob(".import-*")) and not (ISO_DIR / "big.iso").exists()


def test_iso_import_cancel_leaves_nothing(admin, storage, monkeypatch):
    from app import files_routes
    src = storage / "slow.iso"
    src.write_bytes(b"s" * 3_000_000)
    real = files_routes._copy_item

    def slow_copy(job, s, d, top=False):
        job["cancel"] = True
        return real(job, s, d, top)
    monkeypatch.setattr(files_routes, "_copy_item", slow_copy)
    d = admin.post("/api/vm/isos/import", json={"path": str(src)}).json()
    j = _wait_files_job(admin, d["job"]["id"])
    time.sleep(0.1)
    assert j["state"] == "cancelled" and not (ISO_DIR / "slow.iso").exists() and not list(ISO_DIR.glob(".import-*"))


def test_upload_and_download_return_path(admin):
    r = admin.put("/api/vm/isos/upload", params={"name": "p.iso"}, content=b"x").json()
    assert r["path"] == str(ISO_DIR / "p.iso")
    (ISO_DIR / "p.iso").unlink()


@pytest.fixture
def web(tmp_path):
    (tmp_path / "small.iso").write_bytes(b"D" * 300_000)
    (tmp_path / "big.iso").write_bytes(b"B" * 8_000_000)

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(s, *a, **k):
            super().__init__(*a, directory=str(tmp_path), **k)

        def log_message(s, *a):
            pass

        def copyfile(s, src, dst):
            while chunk := src.read(256 * 1024):
                dst.write(chunk)
                time.sleep(0.05 if "big" in s.path else 0)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def wait_dl(admin, jid):
    for _ in range(300):
        d = next(x for x in admin.get("/api/vm/isos/downloads").json()["downloads"] if x["id"] == jid)
        if d["state"] != "running":
            return d
        time.sleep(0.05)
    raise AssertionError("download did not finish")


def test_iso_download_ok(admin, web):
    r = admin.post("/api/vm/isos/download", json={"url": f"{web}/small.iso"}).json()
    d = wait_dl(admin, r["id"])
    assert d["state"] == "done" and d["done"] == 300_000 and d["total"] == 300_000 and "user" not in d
    assert (ISO_DIR / "small.iso").stat().st_size == 300_000
    assert admin.post("/api/vm/isos/download", json={"url": f"{web}/small.iso"}).status_code == 409
    (ISO_DIR / "small.iso").unlink()


def test_iso_download_custom_name_and_404(admin, web):
    r = admin.post("/api/vm/isos/download", json={"url": f"{web}/missing.iso", "name": "anders.iso"}).json()
    d = wait_dl(admin, r["id"])
    assert d["state"] == "error" and d["error"] and not (ISO_DIR / "anders.iso").exists()
    assert not [x for x in ISO_DIR.iterdir() if x.name.endswith(".part")]


def test_iso_download_cancel(admin, web):
    r = admin.post("/api/vm/isos/download", json={"url": f"{web}/big.iso", "name": "cancel-me.iso"}).json()
    assert admin.post("/api/vm/isos/download", json={"url": f"{web}/small.iso", "name": "cancel-me.iso"}).status_code == 409
    assert admin.post(f"/api/vm/isos/downloads/{r['id']}/cancel").json()["ok"]
    d = wait_dl(admin, r["id"])
    assert d["state"] == "cancelled" and not (ISO_DIR / "cancel-me.iso").exists()
    assert admin.post("/api/vm/isos/downloads/nope/cancel").status_code == 404


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x/a.iso", "javascript:alert(1)", "http://", "", "/local.iso"])
def test_iso_download_bad_urls(admin, url):
    assert admin.post("/api/vm/isos/download", json={"url": url, "name": "x.iso"}).status_code == 400


def test_iso_download_name_from_url_must_be_iso(admin, web):
    assert admin.post("/api/vm/isos/download", json={"url": f"{web}/setup.exe"}).status_code == 400
    assert admin.post("/api/vm/isos/download", json={"url": f"{web}/path/My%20Disk.iso"}).json()["ok"]
