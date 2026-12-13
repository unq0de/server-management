import json, os, pwd, grp, subprocess, sys
from types import SimpleNamespace
from pathlib import Path
import pytest
from helperlib import BACKEND, load, runner  # noqa: F401

D = load("sm-drive")
P = load("sm-power")
C = load("sm-systemctl")
ME = pwd.getpwuid(os.getuid())


def lsblk(*parts, tran="usb", disk="sdb", size=16_000_000_000, vendor="SanDisk ", model="Ultra "):
    children = [{"name": n, "path": f"/dev/{n}", "type": "part", "size": s, "fstype": fs, "label": lb, "uuid": u} for n, fs, lb, u, s in parts]
    return json.dumps({"blockdevices": [
        {"name": "sda", "path": "/dev/sda", "type": "disk", "tran": "sata", "size": 500, "children": [{"name": "sda1", "type": "part", "fstype": "ext4", "size": 1}]},
        {"name": disk, "path": f"/dev/{disk}", "type": "disk", "tran": tran, "size": size, "vendor": vendor, "model": model, "children": children},
        {"name": "sdz", "path": "/dev/sdz", "type": "disk", "tran": "usb", "size": 0}]})


@pytest.fixture
def drv(runner, monkeypatch, tmp_path):
    base = tmp_path / "media-usb"
    mounts = {}
    monkeypatch.setattr(D, "BASE", str(base))
    monkeypatch.setattr(D, "STATE", tmp_path / "run" / "ejected.json")
    monkeypatch.setattr(D, "LOCK", str(tmp_path / "lock"))
    (tmp_path / "files.json").write_text(json.dumps({"owner": ME.pw_name}))
    monkeypatch.setattr(D, "CONFIG", tmp_path / "files.json")
    (tmp_path / "install.json").write_text(json.dumps({"service_user": ME.pw_name}))
    monkeypatch.setattr(D, "INSTALL", tmp_path / "install.json")
    monkeypatch.setattr(D, "run", runner)
    monkeypatch.setattr(D, "mounts", lambda: dict(mounts))
    sysfs = tmp_path / "sys"
    for disk, dev in (("sda", "ata1"), ("sdb", "usb4/4-4")):
        (sysfs / "devices" / dev / "block" / disk / f"{disk}1/holders").mkdir(parents=True)
        (sysfs / "block").mkdir(exist_ok=True)
        (sysfs / "block" / disk).symlink_to(sysfs / "devices" / dev / "block" / disk)
    (sysfs / "usb/4-4").mkdir(parents=True)
    (sysfs / "usb/4-4/authorized").write_text("1")
    (sysfs / "scsi_disk/2:0:0:0/device/block/sdb").mkdir(parents=True)
    for name, d in (("BLOCK", "block"), ("USB_SYS", "usb"), ("SCSI_DISK", "scsi_disk")):
        monkeypatch.setattr(D, name, sysfs / d)
    monkeypatch.setattr(D.time, "sleep", lambda s: None)
    runner.sysfs, runner.auth = sysfs, sysfs / "usb/4-4/authorized"
    present = lsblk(("sdb1", "exfat", "STICK", "AAAA-BBBB", 16_000_000_000))
    runner.on(["/usr/bin/lsblk"], lambda a: (0, present if runner.auth.read_text() == "1" else '{"blockdevices": []}', ""))

    def do_mount(args):
        mounts[args[-2]] = (args[-1], ",ro" in args[-3] or args[-3].endswith("ro"))
        return (0, "", "")
    runner.on(["/usr/bin/mount"], do_mount)
    runner.mounts, runner.base = mounts, base
    return runner


def test_drives_listing_filters(drv):
    d = D.drives()
    assert [x["name"] for x in d] == ["sdb1"]
    x = d[0]
    assert x["model"] == "SanDisk Ultra" and x["supported"] and x["mountpoint"] is None and not x["managed"]
    drv.on(["/usr/bin/lsblk"], lsblk())
    drv.on(["/usr/bin/lsblk"], json.dumps({"blockdevices": [{"name": "sdb", "path": "/dev/sdb", "type": "disk", "tran": "usb", "size": 5, "fstype": "vfat", "label": "", "uuid": "U"}]}))
    assert [x["name"] for x in D.drives()] == ["sdb"]
    drv.on(["/usr/bin/lsblk"], (1, "", "lsblk: failed"))
    with pytest.raises(D.DriveError, match="failed"):
        D.drives()


def test_mounts_parser(tmp_path, monkeypatch):
    real = load("sm-drive")
    fake = tmp_path / "mounts"
    fake.write_text("/dev/sdb1 /media/usb/My\\040Stick exfat rw,nosuid 0 0\n/dev/sdc1 /media/usb/ro vfat ro,nosuid 0 0\n")
    real_path = Path
    monkeypatch.setattr(real, "Path", lambda p: real_path(fake) if p == "/proc/self/mounts" else real_path(p))
    m = real.mounts()
    assert m["/dev/sdb1"] == ("/media/usb/My Stick", False) and m["/dev/sdc1"] == ("/media/usb/ro", True)


@pytest.mark.parametrize("fs,expect_type,opts", [
    ("vfat", "vfat", "umask=002,utf8,shortname=mixed"), ("exfat", "exfat", "umask=002"),
    ("ntfs", "ntfs-3g", "windows_names"), ("ext4", "ext4", None)])
def test_mount_options(drv, fs, expect_type, opts):
    drv.on(["/usr/bin/lsblk"], lsblk(("sdb1", fs, "Daten", "U1", 5)))
    r = D.do_mount("sdb1")
    call = drv.find("/usr/bin/mount")[-1]
    assert call[1:3] == ["-t", expect_type] and call[-2] == "/dev/sdb1" and call[-1] == str(drv.base / "Daten")
    assert call[4].startswith("nosuid,nodev,noexec")
    if opts:
        assert opts in call[4] and f"uid={ME.pw_uid}" in call[4]
    else:
        assert call[4] == "nosuid,nodev,noexec"
    assert r["mountpoint"] == str(drv.base / "Daten") and (drv.base / "Daten").is_dir()


def test_mount_ntfs_dirty_falls_back_to_read_only(drv):
    drv.on(["/usr/bin/lsblk"], lsblk(("sdb1", "ntfs", "Win", "U1", 5)))
    drv.on(["/usr/bin/mount"], lambda a: (0, "", "") if a[4].endswith(",ro") else (14, "", "The disk contains an unclean file system"))
    r = D.do_mount("sdb1")
    assert r["readonly"] is True and "Nur lesend" in r["message"]


def test_mount_failure_removes_folder(drv):
    drv.on(["/usr/bin/mount"], (32, "", "wrong fs type"))
    with pytest.raises(D.DriveError, match="wrong fs type"):
        D.do_mount("sdb1")
    assert list(drv.base.iterdir()) == []


def test_mount_refusals(drv):
    with pytest.raises(D.DriveError, match="Ungültiger"):
        D.do_mount("sda; reboot")
    with pytest.raises(D.DriveError, match="nicht gefunden"):
        D.do_mount("sdq1")
    drv.on(["/usr/bin/lsblk"], lsblk(("sdb1", "hfsplus", "Mac", "U", 5)))
    with pytest.raises(D.DriveError, match="hfsplus"):
        D.do_mount("sdb1")
    drv.on(["/usr/bin/lsblk"], lsblk(("sdb1", "ext4", "Sys", "U", 5)))
    drv.mounts["/dev/sdb1"] = ("/srv/system", False)
    with pytest.raises(D.DriveError, match="vom System"):
        D.do_mount("sdb1")
    drv.mounts["/dev/sdb1"] = (str(drv.base / "Sys"), False)
    assert D.do_mount("sdb1")["message"] == "Laufwerk ist bereits eingebunden"
    assert not drv.find("/usr/bin/mount")


def test_target_dir_names(drv):
    for label, uuid, expect in (("My Stick!", "", "My Stick"), ("../../etc", "", "etc"), ("", "1234-ABCD-EF", "1234-ABCD-EF"), ("", "", "sdb1")):
        p = D.target_dir({"label": label, "uuid": uuid, "name": "sdb1"})
        assert os.path.dirname(p) == str(drv.base) and os.path.basename(p) == expect, (label, p)
        os.rmdir(p)
    a = D.target_dir({"label": "X", "uuid": "", "name": "sdb1"})
    b = D.target_dir({"label": "X", "uuid": "", "name": "sdb1"})
    assert os.path.basename(b) == "X-2" and a != b


def eject(drv, name="sdb1"):
    D.do_mount(name)
    drv.on(["/usr/bin/umount"], lambda a: (drv.mounts.pop(f"/dev/{name}"), (0, "", ""))[1])
    return D.do_eject(name)


def test_eject_and_mount_again(drv):
    assert eject(drv) == {"message": "Laufwerk kann jetzt abgezogen werden", "disconnected": True}
    assert drv.find("/usr/bin/sync") and drv.auth.read_text() == "0"
    assert (drv.sysfs / "scsi_disk/2:0:0:0/manage_system_start_stop").read_text() == "1"
    assert not (drv.base / "STICK").exists()
    lst = D.listing()
    assert lst[0]["name"] == "sdb1" and lst[0]["ejected"] is True and lst[0]["mountpoint"] is None and "usbdev" not in lst[0]
    assert D.do_mount("sdb1")["mountpoint"] == str(drv.base / "STICK") and drv.auth.read_text() == "1"
    assert "ejected" not in D.listing()[0] and json.loads(D.STATE.read_text()) == []


def test_eject_forget(drv):
    eject(drv)
    D.do_forget("sdb1")
    assert D.listing() == [] and drv.auth.read_text() == "0"


def test_unplugged_drive_drops_from_ejected(drv):
    eject(drv)
    drv.auth.rename(drv.auth.with_name("gone"))
    drv.on(["/usr/bin/lsblk"], '{"blockdevices": []}')
    assert D.listing() == [] and json.loads(D.STATE.read_text()) == []


def test_drive_that_does_not_come_back(drv):
    eject(drv)
    drv.on(["/usr/bin/lsblk"], '{"blockdevices": []}')
    with pytest.raises(D.DriveError, match="meldet sich nicht"):
        D.do_mount("sdb1")


@pytest.mark.parametrize("why", ["card reader", "in use"])
def test_eject_leaves_shared_and_used_devices_connected(drv, why):
    if why == "card reader":
        (drv.sysfs / "devices/usb4/4-4/block/sdc").mkdir()
        (drv.sysfs / "block/sdc").symlink_to(drv.sysfs / "devices/usb4/4-4/block/sdc")
    else:
        (drv.sysfs / "block/sdb/sdb1/holders/dm-0").mkdir()
    assert eject(drv)["disconnected"] is False and drv.auth.read_text() == "1"
    assert "ejected" not in D.listing()[0]


def test_eject_busy_and_system(drv):
    D.do_mount("sdb1")
    drv.on(["/usr/bin/umount"], (32, "", "target is busy"))
    with pytest.raises(D.DriveError, match="noch benutzt"):
        D.do_eject("sdb1")
    drv.mounts["/dev/sdb1"] = ("/home", False)
    with pytest.raises(D.DriveError, match="vom System verwendet"):
        D.do_eject("sdb1")


def test_eject_other_partition_still_mounted(drv):
    drv.on(["/usr/bin/lsblk"], lsblk(("sdb1", "exfat", "A", "U1", 5), ("sdb2", "ext4", "B", "U2", 5)))
    D.do_mount("sdb1"); D.do_mount("sdb2")
    drv.on(["/usr/bin/umount"], lambda a: (drv.mounts.pop("/dev/sdb1"), (0, "", ""))[1])
    r = D.do_eject("sdb1")
    assert r["disconnected"] is False and drv.auth.read_text() == "1"


def test_replugged_drive_drops_from_ejected(drv):
    D.save_ejected([{"name": "sdb1", "disk": "sdb", "label": "STICK", "uuid": "AAAA-BBBB", "fstype": "exfat", "size": 1, "model": "",
                     "usbdev": "4-4"}])
    assert [x["name"] for x in D.listing()] == ["sdb1"] and "ejected" not in D.listing()[0]
    assert json.loads(D.STATE.read_text()) == []


def test_usb_device_names_are_checked(drv):
    for bad in ("", None, "../../etc", "4-4/../x"):
        assert D.authorize(bad, False) is False and D.disconnected(bad) is False


def test_cleanup_removes_empty_unmounted_dirs(drv, monkeypatch):
    (drv.base / "leer").mkdir(parents=True)
    (drv.base / "voll").mkdir()
    (drv.base / "voll" / "f").write_text("x")
    D.cleanup()
    assert sorted(os.listdir(drv.base)) == ["voll"]


def test_drive_main(drv, capsys):
    assert D.main(["list"]) == 0 and json.loads(capsys.readouterr().out)["drives"][0]["name"] == "sdb1"
    assert D.main(["format", "sdb1"]) == 2
    assert D.main(["mount", "bad"]) == 1 and "Ungültiger" in capsys.readouterr().out


def test_drive_group_is_the_one_of_the_service(drv, monkeypatch, tmp_path):
    assert D.service_gid() == ME.pw_gid
    groups = {"dashboard": 983, "max": 1000}
    monkeypatch.setattr(D.pwd, "getpwnam", lambda n: type("P", (), {"pw_gid": groups[n]}))
    for text, gid in (('{"service_user": "max"}', 1000), ('{"home_access": true}', 983), ("broken", 983), ("[]", 983)):
        (tmp_path / "install.json").write_text(text)
        assert D.service_gid() == gid, text
    (tmp_path / "install.json").write_text('{"service_user": "gone"}')
    with pytest.raises(D.DriveError):
        D.service_gid()


def test_drive_owner_config_errors(drv):
    D.CONFIG.write_text("{}")
    with pytest.raises(D.DriveError, match="ungültig"):
        D.owner()


@pytest.mark.parametrize("argv,expect", [
    (["cancel"], ["shutdown", "-c"]),
    (["reboot", "now", "max"], ["shutdown", "-r", "now", "Server Management: Neustart ausgelöst von max"]),
    (["poweroff", "+30", "admin"], ["shutdown", "-P", "+30", "Server Management: Herunterfahren ausgelöst von admin"]),
    (["reboot", "03:15", "a.b-c_d"], ["shutdown", "-r", "03:15", "Server Management: Neustart ausgelöst von a.b-c_d"])])
def test_power_build(argv, expect):
    assert P.build(argv) == (expect, None)


@pytest.mark.parametrize("argv", [[], ["halt", "now", "max"], ["reboot", "now"], ["reboot", "24:00", "max"], ["reboot", "+0", "max"],
                                  ["reboot", "now", "max; rm -rf /"], ["reboot", "now", "x" * 33], ["cancel", "x"], ["reboot", "-h", "max"]])
def test_power_build_refuses(argv):
    args, err = P.build(argv)
    assert args is None and err.startswith("Aufruf")


def test_power_main_invalid_exits(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["sm-power", "explode"])
    monkeypatch.setattr(P.os, "execv", lambda *a: pytest.fail("must not exec"))
    with pytest.raises(SystemExit):
        P.main()


@pytest.mark.parametrize("action,unit,err", [
    ("start", "nginx.service", None), ("restart", "ssh.service", None), ("enable", "minecraft@main.service", None),
    ("stop", "ssh.service", "Aussperr-Schutz"), ("disable", "sshd.service", "Aussperr-Schutz"),
    ("restart", "server-management.service", "Geschützter"), ("stop", "systemd-logind.service", "Geschützter"),
    ("stop", "dbus-broker.service", "Geschützter"), ("stop", "polkit.service", "Geschützter"), ("stop", "serial-getty@ttyS0.service", "Geschützter"),
    ("kill", "nginx.service", "Ungültige Aktion"), ("start", "nginx", "Ungültiger Service-Name"), ("start", "-nginx.service", "Ungültiger Service-Name"),
    ("start", "a" * 120 + ".service", "Ungültiger Service-Name"), ("start", "x;y.service", "Ungültiger Service-Name")])
def test_systemctl_validate(action, unit, err):
    res = C.validate(action, unit)
    assert (res is None) if err is None else (err in res)


def test_systemctl_main(monkeypatch):
    calls = []
    monkeypatch.setattr(C.os, "execv", lambda path, args: calls.append(args))
    monkeypatch.setattr(C.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="loaded\n"))
    monkeypatch.setattr(sys, "argv", ["sm-systemctl", "restart", "nginx.service"])
    C.main()
    assert calls == [["systemctl", "restart", "--no-ask-password", "--", "nginx.service"]]
    monkeypatch.setattr(C.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="not-found\n"))
    with pytest.raises(SystemExit, match="nicht gefunden"):
        C.main()
    monkeypatch.setattr(sys, "argv", ["sm-systemctl", "stop"])
    with pytest.raises(SystemExit, match="Aufruf"):
        C.main()


def test_protected_lists_match_backend():
    from app import services_routes
    assert C.DENY.pattern == services_routes.PROTECTED.pattern and C.NO_STOP.pattern == services_routes.NO_STOP.pattern


def test_gen_sudoers_print():
    p = subprocess.run([sys.executable, str(BACKEND / "gen_sudoers.py"), "--print", "--user", "dashboard"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    lines = [l for l in p.stdout.splitlines() if not l.startswith("#")]
    assert len(lines) == 6 and all(l.startswith("dashboard ALL=(root) NOPASSWD: /usr/local/sbin/sm-") for l in lines)
    assert all(" " not in l.split("NOPASSWD: ")[1] for l in lines)
