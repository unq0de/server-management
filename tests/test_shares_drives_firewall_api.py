import json, time
import pytest
from conftest import CONF, STORAGE, audit_rows
from app import files_routes


def test_shares_list(admin, storage):
    (CONF / "shares.json").write_text(json.dumps({"shares": [{"name": "Filme", "path": str(storage)}, {"broken": 1}, "x"]}))
    try:
        d = admin.get("/api/shares").json()
        assert d["shares"] == [{"name": "Filme", "path": str(storage)}]
        assert d["addresses"]["hostname"] and isinstance(d["addresses"]["ips"], list)
    finally:
        (CONF / "shares.json").unlink()
    (CONF / "shares.json").write_text("{not json")
    try:
        assert admin.get("/api/shares").json()["shares"] == []
    finally:
        (CONF / "shares.json").unlink()


def test_shares_status_and_firewall(admin, fake):
    fake.on("sm-share", ["status"], {"installed": True, "users": ["max"]})
    assert admin.get("/api/shares/status").json()["users"] == ["max"]
    fake.on("sm-share", ["firewall"], {"message": "Port 445 geöffnet für 192.168.1.0/24"})
    r = admin.post("/api/shares/firewall", headers={"X-Lang": "en"}).json()
    assert r["message"] == "Port 445 opened for 192.168.1.0/24"


def test_share_save_sends_resolved_path(admin, fake, storage):
    (storage / "real").mkdir()
    (storage / "alias").symlink_to(storage / "real")
    fake.on("sm-share", ["set"], {"message": "Freigabe „Musik“ gespeichert"})
    r = admin.post("/api/shares", json={"name": "Musik", "path": str(storage / "alias"), "access": "users", "writable": True, "users": ["max"]})
    assert r.status_code == 200
    sent = json.loads(fake.calls("sm-share")[-1]["stdin"])
    assert sent["path"] == str(storage / "real") and sent["by"] == "admin" and sent["users"] == ["max"]
    assert audit_rows("share_set")[0]["result"] == "ok"


@pytest.mark.parametrize("body", [
    {"name": "bad name", "path": "/x", "access": "guest"}, {"name": "x", "path": "/x", "access": "everyone"},
    {"name": "x" * 33, "path": "/x", "access": "guest"}, {"name": "x", "path": "", "access": "guest"},
    {"name": "x", "path": "/x", "access": "users", "users": ["bad user!"]}, {"name": "x", "path": "/x", "access": "guest", "comment": "c" * 81}])
def test_share_validation(admin, fake, body):
    assert admin.post("/api/shares", json=body).status_code == 422
    assert not fake.calls()


def test_share_relative_path(admin, fake):
    assert admin.post("/api/shares", json={"name": "x", "path": "relative", "access": "guest"}).status_code == 400


def test_share_helper_errors(admin, fake):
    fake.on("sm-share", ["set"], {"error": "Der Ordner existiert nicht"}, code=1)
    r = admin.post("/api/shares", json={"name": "x", "path": "/nope", "access": "guest"})
    assert r.status_code == 400 and r.json()["detail"] == "Der Ordner existiert nicht"
    assert audit_rows("share_set")[0]["result"] == "fehler"
    fake.on("sm-share", ["set"], "", code=1, stderr="sudo: a password is required")
    r = admin.post("/api/shares", json={"name": "x", "path": "/nope", "access": "guest"})
    assert r.status_code == 503 and "install.sh" in r.json()["detail"]


def test_share_delete_and_users(admin, fake):
    fake.on("sm-share", ["remove"], {"message": "Freigabe „Musik“ entfernt"})
    assert admin.delete("/api/shares/Musik").status_code == 200
    assert fake.calls("sm-share")[-1]["args"] == ["remove", "Musik"]
    assert admin.delete("/api/shares/bad%20name").status_code == 422
    fake.on("sm-share", ["user-set"], {"message": "ok"})
    assert admin.post("/api/shares/users", json={"username": "max", "password": "geheimes-pw1"}).status_code == 200
    call = fake.calls("sm-share")[-1]
    assert call["args"] == ["user-set", "max"] and call["stdin"] == "geheimes-pw1\n"
    assert "geheimes-pw1" not in json.dumps(audit_rows())
    assert admin.post("/api/shares/users", json={"username": "max", "password": "short"}).status_code == 422
    fake.on("sm-share", ["user-del"], {"error": "Der Benutzer wird noch von diesen Freigaben verwendet: Musik"}, code=1)
    r = admin.delete("/api/shares/users/max", headers={"X-Lang": "en"})
    assert r.status_code == 400 and r.json()["detail"] == "The user is still used by these shares: Musik"


def test_shares_admin_only(operator):
    assert operator.get("/api/shares").status_code == 403
    assert operator.post("/api/shares/users", json={"username": "max", "password": "geheimes-pw1"}).status_code == 403


DRIVES = {"drives": [{"name": "sdb1", "disk": "sdb", "mountpoint": None, "managed": False},
                     {"name": "sdc1", "disk": "sdc", "mountpoint": "/media/usb/Stick", "managed": True}], "base": "/media/usb"}


def test_drives_list_mount_forget(operator, fake):
    fake.on("sm-drive", ["list"], DRIVES)
    assert operator.get("/api/drives").json()["drives"][0]["name"] == "sdb1"
    fake.on("sm-drive", ["mount"], {"message": "Laufwerk eingebunden", "mountpoint": "/media/usb/X", "readonly": True})
    assert operator.post("/api/drives/sdb1/mount").json()["mountpoint"] == "/media/usb/X"
    assert "(nur lesen)" in audit_rows("drive_mount")[0]["detail"]
    fake.on("sm-drive", ["forget"], {"message": "Aus der Liste entfernt"})
    assert operator.post("/api/drives/sdb1/forget").status_code == 200


@pytest.mark.parametrize("name", ["sda", "nvme0n1", "sdb1;rm", "../sdb", "sdaaaa1", "sd1"])
def test_drive_names(operator, fake, name):
    fake.on("sm-drive", ["list"], DRIVES)
    for action in ("mount", "eject", "forget"):
        r = operator.post(f"/api/drives/{name}/{action}")
        assert r.status_code in (400, 404) or name == "sda", (name, action, r.status_code)
    assert not [c for c in fake.calls("sm-drive") if c["args"][0] != "list"] or name == "sda"


def test_drive_eject(operator, fake):
    fake.on("sm-drive", ["list"], DRIVES)
    fake.on("sm-drive", ["eject"], {"message": "Laufwerk kann jetzt abgezogen werden", "disconnected": True})
    assert operator.post("/api/drives/sdc1/eject").json()["disconnected"] is True
    assert operator.post("/api/drives/sdz1/eject").status_code == 404


def test_drive_eject_blocked_by_share_and_job(operator, fake):
    fake.on("sm-drive", ["list"], DRIVES)
    (CONF / "shares.json").write_text(json.dumps({"shares": [{"name": "USB", "path": "/media/usb/Stick/Filme"}]}))
    try:
        r = operator.post("/api/drives/sdc1/eject")
        assert r.status_code == 409 and "USB" in r.json()["detail"]
    finally:
        (CONF / "shares.json").unlink()
    files_routes.JOBS["fakejob"] = {"finished": None, "dest": "/media/usb/Stick/x", "_src": []}
    try:
        assert operator.post("/api/drives/sdc1/eject").status_code == 409
    finally:
        del files_routes.JOBS["fakejob"]
    assert not [c for c in fake.calls("sm-drive") if c["args"][0] == "eject"]


def test_drive_helper_not_installed(operator, fake):
    fake.on("sm-drive", ["list"], "", code=1, stderr="sudo: a password is required")
    r = operator.get("/api/drives")
    assert r.status_code == 503


def test_drive_mount_error(operator, fake):
    fake.on("sm-drive", ["mount"], {"error": "Dateisystem „hfsplus“ wird nicht unterstützt"}, code=1)
    r = operator.post("/api/drives/sdb1/mount")
    assert r.status_code == 400 and "hfsplus" in r.json()["detail"]
    assert audit_rows("drive_mount")[0]["result"] == "fehler"


def test_drives_need_operator_and_feature(viewer, operator, fake):
    from conftest import set_features
    assert viewer.get("/api/drives").status_code == 403
    set_features(drives=False)
    assert operator.get("/api/drives").status_code == 404


def test_firewall_reads(admin, fake):
    fake.on("sm-fw", ["status"], {"active": True, "rules": []})
    fake.on("sm-fw", ["ports"], {"ports": []})
    fake.on("sm-fw", ["services"], {"services": []})
    fake.on("sm-fw", ["log"], {"entries": []})
    assert admin.get("/api/firewall/status").json()["active"] is True
    assert admin.get("/api/firewall/ports").json() == {"ports": []}
    assert admin.get("/api/firewall/services").json() == {"services": []}
    admin.get("/api/firewall/log", params={"n": 99999})
    assert fake.calls("sm-fw")[-1]["args"] == ["log", "200"]
    admin.get("/api/firewall/log", params={"n": -3})
    assert fake.calls("sm-fw")[-1]["args"] == ["log", "1"]


def test_firewall_add_rule(admin, fake):
    fake.on("sm-fw", ["add"], {"message": "Regel angelegt", "count": 1, "risk": []})
    r = admin.post("/api/firewall/rules", json={"action": "allow", "port": " 8080 ", "proto": "tcp", "source": "lan", "comment": "Web"})
    assert r.status_code == 200
    sent = json.loads(fake.calls("sm-fw")[-1]["stdin"])
    assert sent == {"action": "allow", "port": "8080", "proto": "tcp", "from": "lan", "comment": "Web", "confirm": False}


def test_firewall_lockout_needs_confirm(admin, fake):
    fake.on("sm-fw", ["disable"], {"error": "Diese Änderung kann dich aussperren", "risk": ["SSH (Port 22) wäre danach nicht mehr erreichbar"]}, code=1)
    r = admin.post("/api/firewall/disable", json={}, headers={"X-Lang": "en"})
    assert r.status_code == 428
    d = r.json()
    assert d["confirm"] is True and d["detail"] == "This change can lock you out" and "SSH" in d["risk"][0]
    fake.on("sm-fw", ["disable"], {"message": "Firewall ausgeschaltet", "risk": ["SSH (Port 22) wäre danach nicht mehr erreichbar"]})
    r = admin.post("/api/firewall/disable", json={"confirm": True})
    assert r.status_code == 200
    assert json.loads(fake.calls("sm-fw")[-1]["stdin"]) == {"confirm": True}
    assert "trotz Warnung" in audit_rows("fw_disable")[0]["detail"]


@pytest.mark.parametrize("url,body", [
    ("/api/firewall/rules", {"action": "allow", "port": "80; rm", "source": "any"}),
    ("/api/firewall/rules", {"action": "nuke", "port": "80"}), ("/api/firewall/rules", {"action": "allow", "port": "80", "proto": "icmp"}),
    ("/api/firewall/rules", {"action": "allow", "port": "80", "comment": "c" * 61}),
    ("/api/firewall/default", {"direction": "sideways", "policy": "allow"}), ("/api/firewall/logging", {"level": "full"}),
    ("/api/firewall/access", {"ports": "80-90", "level": "lan"}), ("/api/firewall/access", {"ports": "80", "level": "world"}),
    ("/api/firewall/rules/delete", {"number": "one", "match": "x"})])
def test_firewall_validation(admin, fake, url, body):
    assert admin.post(url, json=body).status_code == 422
    assert not fake.calls()


def test_firewall_all_changes_reach_helper(admin, fake):
    for url, body, cmd in (("/api/firewall/rules/delete", {"number": 3, "match": "22/tcp ALLOW IN Anywhere"}, "delete"),
                           ("/api/firewall/enable", {}, "enable"), ("/api/firewall/default", {"direction": "incoming", "policy": "deny"}, "default"),
                           ("/api/firewall/logging", {"level": "low"}, "logging"),
                           ("/api/firewall/access", {"ports": "8096", "level": "lan", "name": "Jellyfin"}, "access")):
        fake.on("sm-fw", [cmd], {"message": "ok"})
        assert admin.post(url, json=body).status_code == 200, url
        assert fake.calls("sm-fw")[-1]["args"] == [cmd]


def test_firewall_helper_error(admin, fake):
    fake.on("sm-fw", ["enable"], {"error": "ufw meldet einen Fehler: x"}, code=1)
    r = admin.post("/api/firewall/enable", json={})
    assert r.status_code == 400 and audit_rows("fw_enable")[0]["result"] == "fehler"


def test_firewall_admin_only(operator):
    assert operator.get("/api/firewall/status").status_code == 403
