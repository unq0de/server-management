import io, json, os, pwd, subprocess, sys
from types import SimpleNamespace
import pytest
from helperlib import load, runner  # noqa: F401

S = load("sm-share")
ME = pwd.getpwuid(os.getuid())


@pytest.fixture
def sh(runner, monkeypatch, tmp_path):
    root = tmp_path / "data"
    (root / "Filme").mkdir(parents=True)
    (root / "Musik").mkdir()
    (root / "projekt").mkdir()
    cfg = tmp_path / "files.json"
    cfg.write_text(json.dumps({"roots": [str(root)], "exclude": [str(root / "projekt")], "owner": ME.pw_name, "hosts_allow": ["192.168.1.0/24", "127.0.0.1"]}))
    smb = tmp_path / "smb.conf"
    smb.write_text("[global]\n   workgroup = WORKGROUP\n")
    bins = tmp_path / "bin"
    bins.mkdir()
    for b in ("testparm", "smbpasswd", "pdbedit", "smbd", "ufw"):
        (bins / b).touch()
    monkeypatch.setattr(S, "CONFIG", cfg)
    monkeypatch.setattr(S, "STATE", tmp_path / "shares.json")
    monkeypatch.setattr(S, "SMB_CONF", smb)
    monkeypatch.setattr(S, "INCLUDE_FILE", tmp_path / "server-management.conf")
    monkeypatch.setattr(S, "INCLUDE_LINE", f"include = {tmp_path / 'server-management.conf'}")
    monkeypatch.setattr(S, "LOCK", str(tmp_path / "lock"))
    monkeypatch.setattr(S, "BIN", {**S.BIN, **{b: str(bins / b) for b in ("testparm", "smbpasswd", "pdbedit", "smbd", "ufw")}})
    monkeypatch.setattr(S, "subprocess", SimpleNamespace(run=lambda args, **kw: runner(args, **kw), TimeoutExpired=subprocess.TimeoutExpired))
    monkeypatch.setattr(S.os, "chown", lambda *a: None)
    monkeypatch.setattr(S, "eligible_users", lambda: ["max", "eva"])
    runner.on([S.BIN["pdbedit"], "-L"], "max:1000:Max\neva:1001:Eva\n")
    runner.on([S.BIN["systemctl"], "is-active"], (0, "", ""))
    runner.root, runner.tmp = root, tmp_path
    return runner


def share(root, **kw):
    return {"name": "Filme", "path": str(root / "Filme"), "access": "users", "writable": True, "users": ["max"], "comment": "", **kw}


def cfg():
    return S.load_config()


def test_clean_share_ok(sh):
    s = S.clean_share(share(sh.root, users=["max", "max", "eva"]), cfg(), ["max", "eva"])
    assert s["users"] == ["eva", "max"] and s["writable"] is True and s["path"] == str(sh.root / "Filme") and s["created"]


@pytest.mark.parametrize("change,msg", [
    ({"name": "global"}, "Freigabename"), ({"name": "IPC$"}, "Freigabename"), ({"name": "a b"}, "Freigabename"), ({"name": 5}, "Freigabename"),
    ({"access": "world"}, "Zugriffsart"), ({"comment": "x\ny"}, "Kommentar"), ({"comment": "100%"}, "Kommentar"), ({"comment": "c" * 81}, "Kommentar"),
    ({"users": []}, "mindestens einen"), ({"users": ["bad user"]}, "Ungültiger Benutzername"), ({"users": ["fremd"]}, "kein Freigabe-Benutzer"),
    ({"access": "guest", "writable": True}, "nur lesbar"), ({"path": "relative"}, "Ungültiger Ordnerpfad"), ({"path": "/x%y"}, "Ungültiger Ordnerpfad"),
    ({"path": "/proc"}, "Systemverzeichnisse"), ({"path": "/run/user"}, "Systemverzeichnisse"), ({"path": "/nonexistent/dir"}, "existiert nicht"),
    ({"path": "/etc", "access": "users", "writable": True}, "nur lesen"), ({"path": "/", "access": "guest", "writable": False}, "nur lesen")])
def test_clean_share_refusals(sh, change, msg):
    with pytest.raises(S.ShareError, match=msg):
        S.clean_share(share(sh.root, **change), cfg(), ["max", "eva"])


def test_dashboard_folder_never_shared(sh):
    with pytest.raises(S.ShareError, match="Dashboard selbst"):
        S.clean_share(share(sh.root, path=str(sh.root / "projekt")), cfg(), ["max"])
    os.symlink(sh.root / "projekt", sh.root / "Filme" / "trick")
    with pytest.raises(S.ShareError, match="Dashboard selbst"):
        S.clean_share(share(sh.root, path=str(sh.root / "Filme" / "trick")), cfg(), ["max"])


def test_guest_share_drops_users_and_system_dir_read_only(sh):
    s = S.clean_share(share(sh.root, access="guest", writable=False, users=["x"]), cfg(), [])
    assert s["users"] == []
    s = S.clean_share(share(sh.root, path="/etc", writable=False), cfg(), ["max"])
    assert s["path"] == "/etc"


def test_non_strict_keeps_missing_folder(sh):
    s = S.clean_share(share(sh.root, path=str(sh.root / "USB-Platte"), users=["gone"]), cfg(), [], strict=False)
    assert s["path"].endswith("USB-Platte")


def test_load_config_errors(sh):
    for bad in ("{}", json.dumps({"roots": ["rel"], "owner": ME.pw_name, "hosts_allow": ["1.2.3.0/24"]}),
                json.dumps({"roots": ["/"], "owner": "bad user", "hosts_allow": ["1.2.3.0/24"]}),
                json.dumps({"roots": ["/"], "owner": ME.pw_name, "hosts_allow": ["x; rm"]}),
                json.dumps({"roots": ["/"], "owner": "nosuchuser123", "hosts_allow": ["1.2.3.0/24"]})):
        S.CONFIG.write_text(bad)
        with pytest.raises(S.ShareError):
            S.load_config()


def test_render(sh):
    shares = [S.clean_share(share(sh.root, comment="Alle Filme"), cfg(), ["max"]),
              S.clean_share(share(sh.root, name="Musik", path=str(sh.root / "Musik"), access="guest", writable=False), cfg(), [])]
    text = S.render(shares, cfg())
    filme = text[text.index("[Filme]"):text.index("[Musik]")]
    assert "read only = no" in filme and "guest ok = no" in filme and "valid users = max" in filme and "comment = Alle Filme" in filme
    assert f"force user = {ME.pw_name}" in filme and "wide links = no" in filme and "hosts allow = 192.168.1.0/24 127.0.0.1" in filme
    musik = text[text.index("[Musik]"):]
    assert "read only = yes" in musik and "guest ok = yes" in musik and "valid users" not in musik
    assert "/.ssh/" in filme and "/.gnupg/" in filme


def test_vetoes_hide_dashboard_below_share(sh):
    v = S.vetoes(str(sh.root), cfg())
    assert "projekt" in v and ".ssh" in v
    assert "projekt" not in S.vetoes(str(sh.root / "Filme"), cfg())


def test_is_sensitive(sh):
    c = cfg()
    assert S.is_sensitive("/usr/share", c) and S.is_sensitive("/", c) and S.is_sensitive(os.path.dirname(ME.pw_dir), c)
    assert not S.is_sensitive(str(sh.root / "Filme"), c) or str(sh.root).startswith(ME.pw_dir) is False


def stdin(monkeypatch, text):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def test_cmd_set_and_remove(sh, monkeypatch):
    stdin(monkeypatch, json.dumps(share(sh.root)))
    r = S.cmd_set()
    assert r["message"] == "Freigabe „Filme“ gespeichert"
    state = json.loads(S.STATE.read_text())["shares"]
    assert [x["name"] for x in state] == ["Filme"]
    assert "[Filme]" in S.INCLUDE_FILE.read_text()
    assert S.INCLUDE_LINE in S.SMB_CONF.read_text() and S.SMB_CONF.with_name("smb.conf.server-management.bak").exists()
    assert sh.find(S.BIN["testparm"], "-s") and sh.find(S.BIN["smbcontrol"], "all", "reload-config")
    created = state[0]["created"]
    stdin(monkeypatch, json.dumps(share(sh.root, writable=False, created="2000-01-01", by="hacker")))
    S.cmd_set()
    st = json.loads(S.STATE.read_text())["shares"][0]
    assert st["created"] == created and st["writable"] is False
    S.SMB_CONF.write_text(S.SMB_CONF.read_text())
    assert S.SMB_CONF.read_text().count(S.INCLUDE_LINE) == 1
    assert S.cmd_remove("Filme")["message"] == "Freigabe „Filme“ entfernt"
    assert json.loads(S.STATE.read_text())["shares"] == []
    with pytest.raises(S.ShareError, match="nicht gefunden"):
        S.cmd_remove("Filme")
    with pytest.raises(S.ShareError, match="Ungültiger Freigabename"):
        S.cmd_remove("../x")


def test_cmd_set_overlap_and_duplicates(sh, monkeypatch):
    stdin(monkeypatch, json.dumps(share(sh.root)))
    S.cmd_set()
    stdin(monkeypatch, json.dumps(share(sh.root, name="Zwei")))
    with pytest.raises(S.ShareError, match="bereits als „Filme“"):
        S.cmd_set()
    (sh.root / "Filme" / "Serien").mkdir()
    stdin(monkeypatch, json.dumps(share(sh.root, name="Serien", path=str(sh.root / "Filme" / "Serien"))))
    with pytest.raises(S.ShareError, match="überschneidet"):
        S.cmd_set()
    stdin(monkeypatch, json.dumps(share(sh.root, name="Alles", path=str(sh.root), writable=False)))
    with pytest.raises(S.ShareError, match="überschneidet"):
        S.cmd_set()
    stdin(monkeypatch, "not json")
    with pytest.raises(S.ShareError, match="Ungültige Eingabe"):
        S.cmd_set()


def test_cmd_set_rejected_by_testparm_changes_nothing(sh, monkeypatch):
    sh.on([S.BIN["testparm"]], (1, "", "Unknown parameter"))
    before = S.SMB_CONF.read_text()
    stdin(monkeypatch, json.dumps(share(sh.root)))
    with pytest.raises(S.ShareError, match="Samba lehnt"):
        S.cmd_set()
    assert S.SMB_CONF.read_text() == before and not S.STATE.exists() and not S.INCLUDE_FILE.exists()


def test_samba_starts_when_inactive(sh, monkeypatch):
    sh.on([S.BIN["systemctl"], "is-active"], (3, "", ""))
    stdin(monkeypatch, json.dumps(share(sh.root)))
    S.cmd_set()
    assert sh.find(S.BIN["systemctl"], "enable", "--now", "smbd")
    sh.on([S.BIN["systemctl"], "enable"], (1, "", "unit masked"))
    stdin(monkeypatch, json.dumps(share(sh.root, name="Musik", path=str(sh.root / "Musik"))))
    with pytest.raises(S.ShareError, match="masked"):
        S.cmd_set()


def test_samba_missing(sh, monkeypatch):
    os.unlink(S.BIN["smbd"])
    stdin(monkeypatch, json.dumps(share(sh.root)))
    with pytest.raises(S.ShareError, match="nicht installiert"):
        S.cmd_set()
    assert S.cmd_status()["installed"] is False


def test_users(sh, monkeypatch):
    monkeypatch.setattr(S.pwd, "getpwnam", lambda n: SimpleNamespace(pw_uid=1000 if n == "max" else 0, pw_shell="/bin/bash") if n in ("max", "root") else (_ for _ in ()).throw(KeyError(n)))
    stdin(monkeypatch, "einlangespasswort\n")
    assert S.cmd_user_set("max")["message"] == "Freigabe-Passwort für max gesetzt"
    add = sh.find(S.BIN["smbpasswd"], "-a")[-1]
    assert add == [S.BIN["smbpasswd"], "-a", "-s", "max"] and sh.find(S.BIN["smbpasswd"], "-e", "max")
    for name, pw, msg in (("max", "kurz\n", "10 bis 128"), ("root", "einlangespasswort\n", "keine Freigabe"), ("ghost", "einlangespasswort\n", "existiert"),
                          ("bad user", "einlangespasswort\n", "Ungültiger")):
        stdin(monkeypatch, pw)
        with pytest.raises(S.ShareError, match=msg):
            S.cmd_user_set(name)
    sh.on([S.BIN["smbpasswd"], "-a"], (1, "", "Failed to add entry"))
    stdin(monkeypatch, "einlangespasswort\n")
    with pytest.raises(S.ShareError, match="Failed to add"):
        S.cmd_user_set("max")


def test_user_delete(sh, monkeypatch):
    stdin(monkeypatch, json.dumps(share(sh.root)))
    S.cmd_set()
    with pytest.raises(S.ShareError, match="noch von diesen Freigaben"):
        S.cmd_user_del("max")
    assert S.cmd_user_del("eva")["message"] == "Freigabe-Benutzer eva entfernt"
    with pytest.raises(S.ShareError, match="nicht gefunden"):
        S.cmd_user_del("ghost")


def test_firewall_and_ufw_state(sh):
    sh.on([S.BIN["ufw"], "status"], "Status: inactive\n")
    assert "nichts zu öffnen" in S.cmd_firewall()["message"]
    sh.on([S.BIN["ufw"], "status"], "Status: active\n22/tcp ALLOW Anywhere\n")
    assert S.ufw_state() == {"installed": True, "active": True, "allows": False}
    assert S.cmd_firewall()["message"] == "Port 445 geöffnet für 192.168.1.0/24"
    sh.on([S.BIN["ufw"], "status"], "Status: active\n445/tcp ALLOW 192.168.1.0/24\n")
    assert S.ufw_state()["allows"] is True
    sh.on([S.BIN["ufw"], "allow"], (1, "", "ERROR"))
    with pytest.raises(S.ShareError, match="ufw konnte"):
        S.cmd_firewall()


def test_status(sh):
    sh.on([S.BIN["smbd"], "-V"], "Version 4.19.5\n")
    sh.on([S.BIN["testparm"], "-s", "--parameter-name=map to guest"], "Bad User\n")
    sh.on([S.BIN["ss"]], "LISTEN 0 50 0.0.0.0:445\n")
    d = S.cmd_status()
    assert d["installed"] and d["active"] and d["version"] == "4.19.5" and d["map_to_guest"] == "Bad User"
    assert d["users"] == ["eva", "max"] and d["port445"] is True and d["include"] is False


def test_setup_skips_unsafe_existing_shares(sh, capsys):
    S.STATE.write_text(json.dumps({"shares": [share(sh.root), share(sh.root, name="Proc", path="/proc"), "garbage"]}))
    r = S.cmd_setup()
    assert r["message"] == "Samba eingerichtet, 1 Freigabe(n) aktiv"
    assert "Proc" in capsys.readouterr().err
    assert [s["name"] for s in json.loads(S.STATE.read_text())["shares"]] == ["Filme"]


def test_main(sh, monkeypatch, capsys):
    monkeypatch.setattr(S.os, "geteuid", lambda: 1000)
    assert S.main(["status"]) == 1 and "root" in capsys.readouterr().out
    monkeypatch.setattr(S.os, "geteuid", lambda: 0)
    assert S.main(["bogus"]) == 2
    assert S.main(["remove", "nope"]) == 1 and "nicht gefunden" in capsys.readouterr().out


def test_atomic_write_cleans_up(tmp_path, monkeypatch):
    target = tmp_path / "f"
    monkeypatch.setattr(S.os, "chown", lambda *a: (_ for _ in ()).throw(PermissionError("no")))
    with pytest.raises(PermissionError):
        S.atomic_write(target, "x", 0o644)
    assert os.listdir(tmp_path) == []
