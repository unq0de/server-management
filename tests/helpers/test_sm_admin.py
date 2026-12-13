import io, json, os, subprocess, sys
from contextlib import redirect_stdout
from pathlib import Path
import pytest
from helperlib import Runner, load, runner  # noqa: F401  (runner is a fixture)

A = load("sm-admin")


@pytest.fixture
def adm(runner, tmp_path, monkeypatch):
    images, iso = tmp_path / "images", tmp_path / "iso"
    images.mkdir(); iso.mkdir()
    monkeypatch.setattr(A, "run", runner)
    monkeypatch.setattr(A, "IMAGES", images)
    monkeypatch.setattr(A, "ISO_DIR", iso)
    monkeypatch.setattr(A, "ISO_DIRS", (iso, images))
    monkeypatch.setattr(A, "host_info", lambda: {"cpus": 8, "memory_mb": 16000, "can_create": True, "can_clone": True,
                                                 "uefi": True, "tpm": True, "nat": True, "lan": None, "disk_free": 1, "iso_dir": str(iso)})
    monkeypatch.setattr(A, "lan_device", lambda: {"dev": "eno1", "bridge": False})
    runner.images, runner.iso = images, iso
    return runner


def xml(name="web", images="/x", iso="/x/d.iso", efi=True, tpm=True, mem="2097152", unit="KiB", vcpu="2", extra_disk=""):
    return f"""<domain type='kvm'><name>{name}</name><memory unit='{unit}'>{mem}</memory><vcpu placement='static'>{vcpu}</vcpu>
<os{" firmware='efi'" if efi else ""}><type>hvm</type></os><devices>
<disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='{images}/{name}.qcow2'/><target dev='vda' bus='virtio'/></disk>
{extra_disk}
<disk type='file' device='cdrom'><driver name='qemu' type='raw'/><source file='{iso}'/><target dev='sda' bus='sata'/><readonly/></disk>
<disk type='file' device='cdrom'><target dev='sdb' bus='sata'/><readonly/></disk>
<interface type='network'><mac address='52:54:00:aa:bb:cc'/><source network='default'/><model type='virtio'/></interface>
<interface type='direct'><mac address='52:54:00:11:22:33'/><source dev='eno1' mode='bridge'/><model type='e1000e'/></interface>
{"<tpm model='tpm-crb'/>" if tpm else ""}</devices></domain>"""


def domain(r, name="web", state="shut off", **kw):
    r.on(["/usr/bin/virsh", "domstate", "--domain", name], state + "\n")
    r.on(["/usr/bin/virsh", "dominfo", "--domain", name], "Name: web\nCPU(s):         2\nMax memory:     2097152 KiB\nAutostart:      enable\n")
    r.on(["/usr/bin/virsh", "dumpxml", "--domain", name], xml(name=name, images=r.images, iso=str(r.iso / "debian.iso"), **kw))
    r.on(["/usr/bin/virsh", "list", "--all", "--name"], "\n".join(sorted({name, *getattr(r, "names", [])})) + "\n")


def call_main(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = A.main(argv)
    return code, json.loads(buf.getvalue()) if buf.getvalue().strip().startswith("{") else buf.getvalue()


def test_run_real_process_and_timeout():
    p = A.run(["/bin/sh", "-c", "echo out; echo err >&2; exit 3"])
    assert (p.returncode, p.stdout.strip(), p.stderr.strip()) == (3, "out", "err")
    with pytest.raises(A.AdminError, match="Zeitüberschreitung"):
        A.run(["/bin/sleep", "5"], timeout=0.2)
    with pytest.raises(A.AdminError, match="Programm nicht gefunden"):
        A.run(["/nonexistent/prog"])


def test_output_and_require_ok():
    cp = subprocess.CompletedProcess([], 1, "", "boom")
    assert A.output(cp) == "boom"
    with pytest.raises(A.AdminError, match="boom"):
        A.require_ok(cp)
    assert A.require_ok(subprocess.CompletedProcess([], 0, " ok \n", "")) == "ok"
    assert len(A.output(subprocess.CompletedProcess([], 0, "x" * 50000, ""))) == A.OUTPUT_LIMIT


def test_main_invalid_calls(adm):
    for argv in ([], ["vms"], ["nope"], ["apt"], ["tunnel"], ["vms", "info"]):
        code, out = call_main(argv)
        assert code == 2 and out == {"error": "Ungültiger Aufruf"}, argv
    assert call_main(["vms", "set", "web"]) == (1, {"error": "Ungültige VM-Aktion"})
    assert call_main(["apt", "find", "x"]) == (1, {"error": "Ungültige APT-Aktion"})


def test_main_admin_error_is_json(adm):
    adm.on(["/usr/bin/virsh", "domstate"], (1, "", "error: failed to get domain 'ghost'"))
    code, out = call_main(["vms", "info", "ghost"])
    assert code == 1 and "ghost" in out["error"]


def test_domain_list(adm):
    adm.names = ["db"]
    domain(adm, "web", "running")
    adm.on(["/usr/bin/virsh", "domstate", "--domain", "db"], "shut off")
    adm.on(["/usr/bin/virsh", "dominfo", "--domain", "db"], "CPU(s): 1\nMax memory: 1048576 KiB\nAutostart: disable\n")
    code, out = call_main(["vms", "list"])
    assert code == 0 and out["domains"] == [
        {"name": "db", "state": "shut off", "autostart": False, "cpus": 1, "memory_mb": 1024},
        {"name": "web", "state": "running", "autostart": True, "cpus": 2, "memory_mb": 2048}]


def test_domain_list_unsafe_name(adm):
    adm.on(["/usr/bin/virsh", "list"], "ok\n-rf\n")
    with pytest.raises(A.AdminError, match="nicht sicher"):
        A.domain_list()


@pytest.mark.parametrize("action,args", [("start", ["start", "web"]), ("shutdown", ["shutdown", "--domain", "web"]),
                                         ("reboot", ["reboot", "--domain", "web"]), ("destroy", ["destroy", "--domain", "web"]),
                                         ("autostart-on", ["autostart", "--domain", "web"]),
                                         ("autostart-off", ["autostart", "--disable", "--domain", "web"])])
def test_vm_actions(adm, action, args):
    assert call_main(["vms", action, "web"])[0] == 0
    assert adm.calls[-1] == ["/usr/bin/virsh", *args]


def test_vm_action_invalid(adm):
    assert call_main(["vms", "explode", "web"]) == (1, {"error": "Ungültige VM-Aktion"})
    assert call_main(["vms", "start", "-rf"]) == (1, {"error": "Ungültiger VM-Name"})
    assert not adm.calls


def test_vm_display(adm):
    domain(adm, "web", "running")
    adm.on(["/usr/bin/virsh", "domdisplay"], "vnc://127.0.0.1:3\n")
    assert A.vm_display("web") == {"port": 5903}
    adm.on(["/usr/bin/virsh", "domdisplay"], "vnc://0.0.0.0:3\n")
    with pytest.raises(A.AdminError, match="keine lokale"):
        A.vm_display("web")
    domain(adm, "web", "shut off")
    with pytest.raises(A.AdminError, match="läuft nicht"):
        A.vm_display("web")


def test_vm_info(adm):
    domain(adm, "web", "running")
    (adm.images / "web.qcow2").write_bytes(b"q" * 4096)
    adm.on(["/usr/bin/qemu-img", "info"], json.dumps({"virtual-size": 20 * 1024 ** 3}))
    adm.on(["/usr/bin/virsh", "domifaddr", "--domain", "web", "--source", "agent"], (1, "", "agent not responding"))
    adm.on(["/usr/bin/virsh", "domifaddr", "--domain", "web", "--source", "lease"],
           " Name   MAC address          Protocol     Address\n----\n vnet0  52:54:00:aa:bb:cc    ipv4         192.168.122.50/24\n"
           " vnet0  52:54:00:aa:bb:cc    ipv6         fe80::1/64\n")
    adm.on(["/usr/bin/virsh", "snapshot-list"], " Name         Creation Time               State\n---------\n"
                                                " vor-update   2024-05-01 10:00:00 +0200   running\n neu  2024-06-01 10:00:00 +0200   shutoff\n")
    adm.on(["/usr/bin/virsh", "snapshot-current"], "neu\n")
    i = A.vm_info("web")
    assert i["state"] == "running" and i["cpus"] == 2 and i["memory_mb"] == 2048 and i["uefi"] and i["tpm"] and i["autostart"]
    disk = i["disks"][0]
    assert disk["target"] == "vda" and disk["size"] == 20 * 1024 ** 3 and disk["format"] == "qcow2" and disk["alloc"] > 0
    assert [d["target"] for d in i["disks"]] == ["vda", "sda", "sdb"] and i["disks"][2]["path"] == ""
    assert i["nets"] == [{"type": "network", "source": "default", "mac": "52:54:00:aa:bb:cc", "model": "virtio"},
                         {"type": "direct", "source": "eno1", "mac": "52:54:00:11:22:33", "model": "e1000e"}]
    assert i["ips"] == ["192.168.122.50"]
    assert i["snapshots"] == [{"name": "vor-update", "created": "2024-05-01 10:00:00 +0200", "state": "running", "current": False},
                              {"name": "neu", "created": "2024-06-01 10:00:00 +0200", "state": "shutoff", "current": True}]


@pytest.mark.parametrize("mem,unit,mb", [("2048", "MiB", 2048), ("4", "GiB", 4096), ("2147483648", "bytes", 2048)])
def test_vm_info_memory_units(adm, mem, unit, mb):
    domain(adm, "web", "shut off", mem=mem, unit=unit, efi=False, tpm=False)
    i = A.vm_info("web")
    assert i["memory_mb"] == mb and not i["uefi"] and not i["tpm"] and i["ips"] == []


def test_image_size_fallback(adm, tmp_path):
    f = tmp_path / "raw.img"
    f.write_bytes(b"x" * 1000)
    adm.on(["/usr/bin/qemu-img"], (1, "", "locked"))
    assert A.image_size(str(f))[0] == 1000
    assert A.image_size(str(tmp_path / "missing")) == (None, None)


SPEC = {"name": "neu", "os": "linux", "cpus": 2, "memory_mb": 2048, "disk_gb": 20, "network": "nat", "firmware": "bios", "autostart": False}


def create(adm, **change):
    (adm.iso / "debian.iso").write_bytes(b"iso")
    adm.on(["/usr/bin/virsh", "dominfo"], (1, "", "not found"))
    adm.on(["/usr/bin/virsh", "net-info", "default"], "Name: default\nActive:         yes\n")
    return A.vm_create(json.dumps({**SPEC, "iso": str(adm.iso / "debian.iso"), **change}))


def install_args(adm):
    return next(c for c in adm.calls if c[0] == "/usr/bin/virt-install")


def test_create_linux_bios_nat(adm):
    assert "angelegt" in create(adm)["message"]
    a = install_args(adm)
    assert a[a.index("--name") + 1] == "neu" and a[a.index("--memory") + 1] == "2048" and a[a.index("--vcpus") + 1] == "2"
    assert a[a.index("--disk") + 1] == f"path={adm.images}/neu.qcow2,size=20,format=qcow2,bus=virtio"
    assert a[a.index("--network") + 1] == "network=default,model=virtio"
    assert a[a.index("--graphics") + 1] == "vnc,listen=127.0.0.1" and "--boot" not in a and "--tpm" not in a
    assert a[a.index("--cdrom") + 1] == str(adm.iso / "debian.iso")
    assert not adm.find("/usr/bin/virsh", "autostart")


def test_create_windows_uefi_tpm_lan_autostart(adm):
    create(adm, os="windows", firmware="uefi-tpm", network="lan", autostart=True)
    a = install_args(adm)
    assert a[a.index("--disk") + 1].endswith("bus=sata")
    assert a[a.index("--network") + 1] == "type=direct,source=eno1,source_mode=bridge,model=e1000e"
    assert a[a.index("--boot") + 1] == "uefi" and "--tpm" in a
    assert adm.find("/usr/bin/virsh", "autostart", "--domain", "neu")


def test_create_lan_on_bridge(adm, monkeypatch):
    monkeypatch.setattr(A, "lan_device", lambda: {"dev": "br0", "bridge": True})
    create(adm, network="lan")
    a = install_args(adm)
    assert a[a.index("--network") + 1] == "bridge=br0,model=virtio"


def test_create_starts_inactive_nat(adm):
    (adm.iso / "debian.iso").write_bytes(b"iso")
    adm.on(["/usr/bin/virsh", "dominfo"], (1, "", "not found"))
    adm.on(["/usr/bin/virsh", "net-info", "default"], "Name: default\nActive:         no\n")
    A.vm_create(json.dumps({**SPEC, "iso": str(adm.iso / "debian.iso")}))
    assert adm.find("/usr/bin/virsh", "net-start", "default") and adm.find("/usr/bin/virsh", "net-autostart", "default")


@pytest.mark.parametrize("change,msg", [
    ({"cpus": 9}, "CPU-Kerne: erlaubt sind 1 bis 8"), ({"cpus": 0}, "CPU-Kerne"), ({"cpus": "x"}, "Ungültiger Wert für CPU-Kerne"),
    ({"memory_mb": 100}, "Arbeitsspeicher"), ({"memory_mb": 99999}, "Arbeitsspeicher"), ({"disk_gb": 0}, "Festplatte"),
    ({"disk_gb": 20000}, "Festplatte"), ({"os": "macos"}, "Ungültiger Systemtyp"), ({"firmware": "x"}, "Ungültige Firmware"),
    ({"name": "bad name"}, "Ungültiger VM-Name"), ({"name": None}, "Ungültiger VM-Name"), ({"network": "wifi"}, "Ungültiges Netzwerk"),
    ({"iso": "/etc/passwd"}, "ISO-Datei nicht gefunden"), ({"iso": None}, "ISO-Datei nicht gefunden")])
def test_create_validation(adm, change, msg):
    with pytest.raises(A.AdminError, match=msg):
        create(adm, **change)
    assert not [c for c in adm.calls if c[0] == "/usr/bin/virt-install"]


def test_create_refusals(adm, monkeypatch):
    with pytest.raises(A.AdminError, match="Ungültige Angaben"):
        A.vm_create("[1,2]")
    with pytest.raises(A.AdminError, match="Ungültige Angaben"):
        A.vm_create("{bad json")
    (adm.iso / "debian.iso").write_bytes(b"iso")
    adm.on(["/usr/bin/virsh", "dominfo"], "exists")
    with pytest.raises(A.AdminError, match="gibt es bereits"):
        A.vm_create(json.dumps({**SPEC, "iso": str(adm.iso / "debian.iso")}))
    adm.on(["/usr/bin/virsh", "dominfo"], (1, "", "nope"))
    (adm.images / "neu.qcow2").write_bytes(b"old disk")
    with pytest.raises(A.AdminError, match="existiert bereits"):
        create(adm)
    assert (adm.images / "neu.qcow2").read_bytes() == b"old disk"


def test_create_missing_tools(adm, monkeypatch):
    base = A.host_info()
    for change, msg in (({"can_create": False}, "virt-install fehlt"), ({"uefi": False}, "OVMF"), ({"tpm": False}, "swtpm")):
        monkeypatch.setattr(A, "host_info", lambda c=change: {**base, **c})
        with pytest.raises(A.AdminError, match=msg):
            create(adm, firmware="uefi-tpm")


def test_create_nat_missing_and_no_lan(adm, monkeypatch):
    (adm.iso / "debian.iso").write_bytes(b"iso")
    adm.on(["/usr/bin/virsh", "dominfo"], (1, "", "nope"))
    adm.on(["/usr/bin/virsh", "net-info"], (1, "", "network not found"))
    with pytest.raises(A.AdminError, match="NAT"):
        A.vm_create(json.dumps({**SPEC, "iso": str(adm.iso / "debian.iso")}))
    monkeypatch.setattr(A, "lan_device", lambda: None)
    with pytest.raises(A.AdminError, match="Standardroute"):
        A.vm_create(json.dumps({**SPEC, "iso": str(adm.iso / "debian.iso"), "network": "lan"}))


def test_create_virt_install_failure(adm):
    adm.on(["/usr/bin/virt-install"], (1, "", "ERROR    Requested operation is not valid"))
    with pytest.raises(A.AdminError, match="not valid"):
        create(adm)


def test_host_info_real(runner, monkeypatch):
    monkeypatch.setattr(A, "run", runner)
    runner.on(["/usr/bin/virsh", "net-info"], (1, "", ""))
    fresh = load("sm-admin")
    monkeypatch.setattr(fresh, "run", runner)
    d = fresh.host_info()
    assert d["cpus"] >= 1 and d["memory_mb"] > 0 and d["nat"] is False and d["iso_dir"] == "/var/lib/libvirt/iso"


def test_lan_device_parsing(runner, monkeypatch):
    fresh = load("sm-admin")
    monkeypatch.setattr(fresh, "run", runner)
    runner.on(["/usr/sbin/ip"], "default via 192.168.1.1 dev lo proto dhcp metric 100\n")
    assert fresh.lan_device() == {"dev": "lo", "bridge": False}
    runner.on(["/usr/sbin/ip"], "")
    assert fresh.lan_device() is None


def test_settings_requires_off(adm):
    domain(adm, "web", "running")
    with pytest.raises(A.AdminError, match="ausgeschaltet"):
        A.vm_settings("web", "4", "4096")


def test_settings_order_grow_and_shrink(adm):
    domain(adm, "web", "shut off")
    A.vm_settings("web", "4", "4096")
    seq = [c[1] for c in adm.calls if c[1] in ("setvcpus", "setmaxmem", "setmem")]
    max_first = [c for c in adm.calls if c[1] == "setvcpus"]
    assert "--maximum" in max_first[0] and seq.index("setmaxmem") < seq.index("setmem")
    adm.calls.clear()
    A.vm_settings("web", "1", "1024")
    vc = [c for c in adm.calls if c[1] == "setvcpus"]
    assert "--maximum" not in vc[0] and "--maximum" in vc[1]
    seq = [c[1] for c in adm.calls if c[1] in ("setmaxmem", "setmem")]
    assert seq == ["setmem", "setmaxmem"]
    assert any(c[-1] == "--config" and c[4] == str(1024 * 1024) for c in adm.calls if c[1] == "setmem")
    with pytest.raises(A.AdminError, match="CPU-Kerne"):
        A.vm_settings("web", "99", "1024")


def test_resize(adm):
    domain(adm, "web", "shut off")
    (adm.images / "web.qcow2").write_bytes(b"q")
    adm.on(["/usr/bin/qemu-img", "info"], json.dumps({"virtual-size": 20 * 1024 ** 3}))
    with pytest.raises(A.AdminError, match="nur vergrößert"):
        A.vm_resize("web", "vda", "20")
    A.vm_resize("web", "vda", "30")
    assert adm.find("/usr/bin/qemu-img", "resize")[-1] == ["/usr/bin/qemu-img", "resize", "-f", "qcow2", str(adm.images / "web.qcow2"), "30G"]
    domain(adm, "web", "running")
    A.vm_resize("web", "vda", "40")
    assert adm.find("/usr/bin/virsh", "blockresize")[-1][-2:] == ["--size", "40G"]
    for target, msg in (("sda", "Laufwerk nicht gefunden"), ("vdz", "Laufwerk nicht gefunden"), ("../x", "Ungültiges Laufwerk")):
        with pytest.raises(A.AdminError, match=msg):
            A.vm_resize("web", target, "50")
    (adm.images / "web.qcow2").unlink()
    with pytest.raises(A.AdminError, match="Festplattendatei"):
        A.vm_resize("web", "vda", "50")


def test_media(adm):
    domain(adm, "web", "running")
    (adm.iso / "debian.iso").write_bytes(b"i")
    (adm.iso / "other.iso").write_bytes(b"i")
    assert A.vm_media("web", "sda", "eject")["message"] == "CD ausgeworfen"
    assert adm.calls[-1][-3:] == ["--force", "--config", "--live"]
    assert A.vm_media("web", "sdb", str(adm.iso / "other.iso"))["message"] == "ISO-Datei eingelegt"
    with pytest.raises(A.AdminError, match="ISO-Datei nicht gefunden"):
        A.vm_media("web", "sda", "/etc/shadow")
    with pytest.raises(A.AdminError, match="Laufwerk nicht gefunden"):
        A.vm_media("web", "vda", "eject")
    with pytest.raises(A.AdminError, match="ausgeschalteter"):
        A.vm_media("web", "new", str(adm.iso / "other.iso"))
    domain(adm, "web", "shut off")
    with pytest.raises(A.AdminError, match="Keine ISO"):
        A.vm_media("web", "new", "eject")
    A.vm_media("web", "new", str(adm.iso / "other.iso"))
    att = adm.find("/usr/bin/virsh", "attach-disk")[-1]
    assert att[att.index("--target") + 1] == "sdc" and att[att.index("--source") + 1] == str(adm.iso / "other.iso")


def test_delete_requires_off_and_mode(adm):
    domain(adm, "web", "running")
    with pytest.raises(A.AdminError, match="ausgeschaltet"):
        A.vm_delete("web", "keep")
    with pytest.raises(A.AdminError, match="Ungültige Option"):
        A.vm_delete("web", "all")


def test_delete_keep_disks(adm):
    domain(adm, "web", "shut off")
    (adm.images / "web.qcow2").write_bytes(b"q")
    assert A.vm_delete("web", "keep")["message"] == "VM „web“ gelöscht"
    und = adm.find("/usr/bin/virsh", "undefine")[0]
    assert {"--nvram", "--snapshots-metadata", "--managed-save", "--checkpoints-metadata", "--tpm"} <= set(und)
    assert (adm.images / "web.qcow2").exists()


def test_delete_with_disks_only_own_unused_images(adm, tmp_path):
    outside = tmp_path / "outside.qcow2"
    outside.write_bytes(b"o")
    shared = adm.images / "shared.qcow2"
    shared.write_bytes(b"s")
    (adm.images / "web.qcow2").write_bytes(b"q")
    extra = (f"<disk type='file' device='disk'><source file='{outside}'/><target dev='vdb' bus='virtio'/></disk>"
             f"<disk type='file' device='disk'><source file='{shared}'/><target dev='vdc' bus='virtio'/></disk>")
    domain(adm, "web", "shut off", extra_disk=extra)
    adm.on(["/usr/bin/virsh", "list", "--all", "--name"], "db\n")
    adm.on(["/usr/bin/virsh", "dumpxml", "--domain", "db"],
           f"<domain><devices><disk device='disk'><source file='{shared}'/><target dev='vda'/></disk></devices></domain>")
    msg = A.vm_delete("web", "disks")["message"]
    assert not (adm.images / "web.qcow2").exists()
    assert outside.exists() and shared.exists()
    assert "1 Festplatte(n) entfernt" in msg and "behalten" in msg


def test_delete_old_libvirt_without_tpm_flag(adm):
    domain(adm, "web", "shut off")
    adm.on(["/usr/bin/virsh", "undefine"], lambda a: (1, "", "error: command 'undefine' doesn't support option --tpm") if "--tpm" in a else (0, "", ""))
    A.vm_delete("web", "keep")
    assert len(adm.find("/usr/bin/virsh", "undefine")) == 2
    adm.on(["/usr/bin/virsh", "undefine"], (1, "", "error: Requested operation is not valid"))
    with pytest.raises(A.AdminError, match="not valid"):
        A.vm_delete("web", "keep")


def test_delete_symlink_into_images_not_followed_outside(adm, tmp_path):
    target = tmp_path / "precious.qcow2"
    target.write_bytes(b"p")
    os.symlink(target, adm.images / "web.qcow2")
    domain(adm, "web", "shut off")
    adm.on(["/usr/bin/virsh", "list", "--all", "--name"], "")
    A.vm_delete("web", "disks")
    assert target.exists()


def test_clone(adm, monkeypatch):
    domain(adm, "web", "running")
    with pytest.raises(A.AdminError, match="ausgeschaltet"):
        A.vm_clone("web", "web2")
    domain(adm, "web", "shut off")
    adm.on(["/usr/bin/virsh", "dominfo", "--domain", "web2"], "exists")
    with pytest.raises(A.AdminError, match="gibt es bereits"):
        A.vm_clone("web", "web2")
    adm.on(["/usr/bin/virsh", "dominfo", "--domain", "web2"], (1, "", "no"))
    monkeypatch.setattr(A.os.path, "exists", lambda p: p != "/usr/bin/virt-clone")
    with pytest.raises(A.AdminError, match="virt-clone fehlt"):
        A.vm_clone("web", "web2")
    monkeypatch.setattr(A.os.path, "exists", lambda p: True)
    assert A.vm_clone("web", "web2")["message"] == "„web“ als „web2“ geklont"
    assert adm.find("/usr/bin/virt-clone")[-1] == ["/usr/bin/virt-clone", "--original", "web", "--name", "web2", "--auto-clone"]
    with pytest.raises(A.AdminError, match="Ungültiger VM-Name"):
        A.vm_clone("web", "bad name")


@pytest.mark.parametrize("action,cmd", [("create", "snapshot-create-as"), ("revert", "snapshot-revert"), ("delete", "snapshot-delete")])
def test_snapshots(adm, action, cmd):
    A.vm_snapshot("web", action, "vor-update")
    assert adm.calls[-1][1] == cmd and "vor-update" in adm.calls[-1]


def test_snapshot_validation(adm):
    for name in ("bad name", "", "-x", "x" * 65):
        with pytest.raises(A.AdminError, match="Snapshot-Name"):
            A.vm_snapshot("web", "create", name)
    with pytest.raises(A.AdminError, match="Snapshot-Aktion"):
        A.vm_snapshot("web", "merge", "ok")
    assert not adm.calls


def test_iso_list_and_delete(adm):
    (adm.iso / "b.iso").write_bytes(b"b")
    (adm.iso / "A.ISO").write_bytes(b"a")
    (adm.iso / ".upload-x.part").write_bytes(b"p")
    (adm.iso / ".hidden.iso").write_bytes(b"h")
    (adm.iso / "notes.txt").write_text("n")
    (adm.images / "virtio.iso").write_bytes(b"v")
    os.symlink("/etc/passwd", adm.iso / "evil.iso")
    domain(adm, "web")
    adm.on(["/usr/bin/virsh", "dumpxml", "--domain", "web"], xml(iso=str(adm.iso / "b.iso"), images=adm.images))
    lst = A.iso_list()
    assert [i["name"] for i in lst] == ["A.ISO", "b.iso", "virtio.iso"]
    by = {i["name"]: i for i in lst}
    assert by["b.iso"]["used_by"] == ["web"] and by["A.ISO"]["deletable"] and not by["virtio.iso"]["deletable"]
    with pytest.raises(A.AdminError, match="noch eingelegt"):
        A.iso_delete(str(adm.iso / "b.iso"))
    with pytest.raises(A.AdminError, match="Nur ISO-Dateien"):
        A.iso_delete(str(adm.images / "virtio.iso"))
    with pytest.raises(A.AdminError, match="nicht gefunden"):
        A.iso_delete(str(adm.iso / "evil.iso"))
    with pytest.raises(A.AdminError, match="nicht gefunden"):
        A.iso_delete(str(adm.iso / ".." / "images" / ".." / "iso" / "notes.txt"))
    assert A.iso_delete(str(adm.iso / "A.ISO"))["message"] == "„A.ISO“ gelöscht"
    assert not (adm.iso / "A.ISO").exists() and os.path.exists("/etc/passwd")


def test_iso_dirs_missing(adm, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "ISO_DIRS", (tmp_path / "nope1", tmp_path / "nope2"))
    adm.on(["/usr/bin/virsh", "list"], "")
    assert A.iso_list() == []


def test_vm_command_dispatch(adm):
    domain(adm, "web", "shut off")
    assert A.vm_command(["vms", "start", "web"]) is None
    assert A.vm_command(["vms", "info", "web", "extra"]) is None
    assert A.vm_command(["vms", "isos"]) == {"isos": []}


def test_tunnel_login_parsing():
    log = ["starting", "To grant access, log into https://github.com/login/device and use code ABCD-1234", "waiting"]
    assert A.tunnel_login(log) == {"url": "https://github.com/login/device", "code": "ABCD-1234"}
    assert A.tunnel_login(log + ["Open this link in your browser https://vscode.dev/tunnel/x"]) is None
    assert A.tunnel_login(["nothing"]) is None


def test_tunnel_config(tmp_path, monkeypatch):
    import pwd
    me = pwd.getpwuid(os.getuid())
    code = tmp_path / "code"
    code.write_text("#!/bin/sh\n"); code.chmod(0o755)
    cfg = tmp_path / "config.json"
    monkeypatch.setattr(A, "CONFIG", cfg)
    cfg.write_text(json.dumps({"owner": me.pw_name, "home": me.pw_dir, "code": str(code)}))
    if me.pw_uid != 0:
        assert A.tunnel_config() == (me.pw_name, me.pw_dir, str(code))
    for bad in ({"owner": me.pw_name, "home": "/wrong", "code": str(code)}, {"owner": me.pw_name, "home": me.pw_dir, "code": "rel/code"},
                {"owner": "root", "home": "/root", "code": str(code)}):
        cfg.write_text(json.dumps(bad))
        with pytest.raises(A.AdminError, match="Ungültige"):
            A.tunnel_config()
    cfg.write_text("{}")
    with pytest.raises(A.AdminError, match="nicht konfiguriert"):
        A.tunnel_config()


@pytest.fixture
def tunnel(monkeypatch, runner):
    monkeypatch.setattr(A, "run", runner)
    monkeypatch.setattr(A, "tunnel_config", lambda: ("max", "/home/max", "/home/max/.code/code"))
    state = {"procs": [(1234, 600)], "cli": (0, json.dumps({"tunnel": {"tunnel": "Connected", "name": "srv"}, "service_installed": True}), ""),
             "conns": 1}
    monkeypatch.setattr(A, "tunnel_procs", lambda: state["procs"])
    monkeypatch.setattr(A, "tunnel_connections", lambda pids: state["conns"])
    monkeypatch.setattr(A, "tunnel_cli", lambda args, timeout=45: subprocess.CompletedProcess(args, *state["cli"]))
    runner.on(["/usr/bin/systemctl", "is-active"], "active")
    runner.on(["/usr/bin/journalctl"], "line1\nlog into https://github.com/login/device and use code WXYZ-9876\n")
    return state


def test_tunnel_states(tunnel):
    assert A.tunnel_state()["state"] == "connected"
    tunnel["conns"] = 0
    s = A.tunnel_state()
    assert s["state"] == "login" and s["login"]["code"] == "WXYZ-9876"
    tunnel["procs"] = [(1, 10)]
    tunnel["cli"] = (1, "", "cli broken")
    assert A.tunnel_state()["state"] in ("connecting", "login")
    tunnel["procs"] = []
    s = A.tunnel_state()
    assert s["state"] == "stopped" and s["last_fail_reason"] == "cli broken"


def test_tunnel_actions(tunnel, monkeypatch):
    halted = []
    monkeypatch.setattr(A, "tunnel_halt", lambda: halted.append(1))
    assert A.tunnel_action("start")["message"] == "VS-Code-Tunnel ist bereits verbunden"
    assert A.tunnel_action("stop")["message"] == "VS-Code-Tunnel gestoppt" and halted
    assert A.tunnel_action("restart")["message"] == "VS-Code-Tunnel wird neu gestartet"
    with pytest.raises(A.AdminError, match="Ungültige Tunnel-Aktion"):
        A.tunnel_action("explode")
    tunnel["procs"] = []
    halted.clear()
    A.run.on(["/usr/bin/systemctl", "is-active"], (3, "inactive", ""))
    A.run.on(["/usr/bin/systemctl", "start"], (1, "", "Unit not found"))
    with pytest.raises(A.AdminError, match="Unit not found"):
        A.tunnel_action("start")
    assert not halted


def test_tunnel_connections_parsing(runner, monkeypatch):
    monkeypatch.setattr(A, "run", runner)
    # "ss -tnpH state established" has no State column: Recv-Q Send-Q Local Peer Process
    runner.on(["/usr/bin/ss"], '0 0 10.0.0.2:5000 20.1.1.1:443 users:(("code",pid=77,fd=9))\n'
                               '0 0 127.0.0.1:5001 127.0.0.1:443 users:(("code",pid=77,fd=10))\n'
                               '0 0 10.0.0.2:5002 20.1.1.1:443 users:(("other",pid=88,fd=9))\n')
    assert A.tunnel_connections({77}) == 1
    assert A.tunnel_connections(set()) == 0


def test_apt_updates(runner, monkeypatch):
    monkeypatch.setattr(A, "run", runner)
    runner.on(["/usr/bin/apt", "list"], "Listing...\n"
              "libssl3/noble-security 3.0.13-0ubuntu3.4 amd64 [upgradable from: 3.0.13-0ubuntu3.1]\n"
              "htop/noble-updates 3.3.0-4 amd64 [upgradable from: 3.3.0-3]\n")
    d = A.apt_updates()
    assert d["count"] == 2 and d["security"] == 1 and d["items"][0]["name"] == "libssl3" and d["items"][0]["security"]
    runner.on(["/usr/bin/apt", "list"], "Listing...\n")
    assert A.apt_updates()["message"] == "Keine Updates verfügbar"
    runner.on(["/usr/bin/apt", "list"], (100, "", "E: lists broken"))
    with pytest.raises(A.AdminError, match="lists broken"):
        A.apt_updates()


def test_apt_find(runner, monkeypatch):
    monkeypatch.setattr(A, "run", runner)
    runner.on(["/usr/bin/dpkg-query"], "htop\tii \t3.0\tinteractive viewer\nvim\trc \t9.0\tremoved\n")
    runner.on(["/usr/bin/apt-cache", "search"], "htop-extra - more htop\nhtop - interactive viewer\nbtop - also shows htop stuff\nBAD NAME - x\n")
    d = A.apt_find("all", "htop")
    assert [h["name"] for h in d["results"]] == ["htop", "htop-extra", "btop"]
    assert d["results"][0]["installed"] == "3.0" and d["results"][1]["installed"] is None
    assert [h["name"] for h in A.apt_find("installed", "")["results"]] == ["htop"]
    assert runner.find("/usr/bin/apt-cache", "search")[-1] == ["/usr/bin/apt-cache", "search", "--", "htop"]
    A.apt_find("names", "htop")
    assert "--names-only" in runner.calls[-1]
    for mode, q, msg in (("all", "", "Suchbegriff eingeben"), ("x", "a", "Suchmodus"), ("all", "-o evil", "Ungültiger Suchbegriff")):
        with pytest.raises(A.AdminError, match=msg):
            A.apt_find(mode, q)


def test_apt_info_and_parsers(runner, monkeypatch):
    monkeypatch.setattr(A, "run", runner)
    runner.on(["/usr/bin/dpkg-query"], "")
    runner.on(["/usr/bin/apt-cache", "show"], "Package: htop\nVersion: 3.0\nInstalled-Size: 300\nSize: abc\n"
              "Depends: libc6 (>= 2.34), libncursesw6 | libncurses6, libc6\nDescription: viewer\n long line\n .\n more\n\nPackage: other\n")
    d = A.apt_info("htop")
    assert d["name"] == "htop" and d["installed_size_kb"] == 300 and d["download_size"] is None
    assert d["depends"] == ["libc6", "libncursesw6"] and d["summary"] == "viewer" and d["description"] == "long line\n\nmore"
    runner.on(["/usr/bin/apt-cache", "show"], (100, "", "E: No packages found"))
    with pytest.raises(A.AdminError, match="Paket nicht gefunden"):
        A.apt_info("htop")
    with pytest.raises(A.AdminError, match="Ungültiger Paketname"):
        A.apt_info("-x")


def test_apt_preview(runner, monkeypatch):
    monkeypatch.setattr(A, "run", runner)
    runner.on(["/usr/bin/apt-get", "-s"], "Inst libfoo [1.0] (1.1 Ubuntu:24.04)\nInst htop (3.0 Ubuntu:24.04)\nRemv oldpkg [2.0]\n"
              "Need to get 1,234 kB of archives.\nAfter this operation, 3,072 kB of additional disk space will be used.\n")
    d = A.apt_preview("install", "htop")
    assert d["upgrade"] == [{"name": "libfoo", "old": "1.0", "new": "1.1"}] and d["install"] == [{"name": "htop", "version": "3.0"}]
    assert d["remove"] == ["oldpkg"] and d["download"] == "1,234 kB" and d["disk"] == "+3,072 kB"
    runner.on(["/usr/bin/apt-get", "-s"], (100, "", "E: Unable to locate package"))
    with pytest.raises(A.AdminError, match="Unable to locate"):
        A.apt_preview("install", "htop")
    with pytest.raises(A.AdminError, match="Ungültige APT-Aktion"):
        A.apt_run("purge", "htop")


def test_apt_stream(runner, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(A, "run", runner)
    monkeypatch.setattr(A, "APT_LOCK", str(tmp_path / "apt.lock"))
    real_popen = subprocess.Popen
    started = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **kw: (started.append(args), real_popen(["/bin/echo", "SIM", *args[-2:]], **kw))[1])
    assert A.apt_stream("install", "htop") == 0
    assert "SIM install htop" in capsys.readouterr().out and started[-1][-3:] == ["-y", "install", "htop"]
    assert A.apt_stream("explode") == 2 and A.apt_stream("install", "BAD") == 2 and A.apt_stream("remove") == 2
    runner.on(["/usr/bin/apt", "list"], "Listing...\n")
    assert A.apt_stream("upgrade") == 0 and "0 upgraded" in capsys.readouterr().out
    runner.on(["/usr/bin/apt", "list"], "htop/noble 3.1 amd64 [upgradable from: 3.0]\n")
    runner.on(["/usr/bin/apt-get"], "Inst htop [3.0] (3.1)\nRemv important\n")
    assert A.apt_stream("upgrade") == 3 and "important" in capsys.readouterr().out


def test_apt_lock_exclusive(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "APT_LOCK", str(tmp_path / "apt.lock"))
    first = A.apt_lock()
    try:
        with pytest.raises(A.AdminError, match="läuft bereits"):
            A.apt_lock()
    finally:
        first.close()
    A.apt_lock().close()
