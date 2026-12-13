import io, json, os, subprocess, sys
from types import SimpleNamespace
import pytest
from helperlib import load, runner  # noqa: F401

F = load("sm-fw")

STATUS = """Status: active

     To                         Action      From
     --                         ------      ----
[ 1] 22/tcp                     ALLOW IN    Anywhere
[ 2] 80,443/tcp                 ALLOW IN    Anywhere                   # Dashboard
[ 3] 445/tcp                    ALLOW IN    192.168.1.0/24           # Server Management SMB
[ 4] 8096                       ALLOW IN    192.168.1.0/24           # Jellyfin
[ 5] Anywhere                   DENY IN     10.9.9.9
[ 6] 22/tcp (v6)                ALLOW IN    Anywhere (v6)
[ 7] 80,443/tcp (v6)            ALLOW IN    Anywhere (v6)              # Dashboard
"""


@pytest.fixture
def fw(runner, monkeypatch, tmp_path):
    (tmp_path / "ufw").write_text('DEFAULT_INPUT_POLICY="DROP"\nDEFAULT_OUTPUT_POLICY="ACCEPT"\nDEFAULT_FORWARD_POLICY="DROP"\n')
    (tmp_path / "ufw.conf").write_text("ENABLED=yes\nLOGLEVEL=low\n")
    (tmp_path / "files.json").write_text(json.dumps({"hosts_allow": ["192.168.1.0/24", "127.0.0.1", "garbage"]}))
    monkeypatch.setattr(F, "DEFAULTS", tmp_path / "ufw")
    monkeypatch.setattr(F, "UFW_CONF", tmp_path / "ufw.conf")
    monkeypatch.setattr(F, "CONFIG", tmp_path / "files.json")
    monkeypatch.setattr(F, "LOCK", str(tmp_path / "fw.lock"))
    monkeypatch.setattr(F, "subprocess", SimpleNamespace(run=lambda args, **kw: runner(args), TimeoutExpired=subprocess.TimeoutExpired))
    F._apps.clear()
    runner.on(["/usr/sbin/ufw", "status", "numbered"], STATUS)
    runner.on(["/usr/sbin/sshd", "-T"], "port 22\nx11forwarding no\n")
    runner.on(["/usr/bin/systemctl", "show", "ssh.socket"], "Listen=\nActiveState=inactive\n")
    runner.on(["/usr/sbin/ufw", "app", "info"], (1, "", "no profile"))
    runner.tmp = tmp_path
    return runner


def changes(r):
    return [c for c in r.calls if c[0] == "/usr/sbin/ufw" and c[1] not in ("status", "app")]


def test_parse_rules(fw):
    rules = F.parse_rules(STATUS)
    assert [r["number"] for r in rules] == [1, 2, 3, 4, 5, 6, 7]
    r1, r3, r5, r6 = rules[0], rules[2], rules[4], rules[5]
    assert r1["to"] == "22/tcp" and r1["action"] == "allow" and r1["from"] == "Anywhere" and r1["twin"] == 6 and r6["twin_of"] == 1
    assert r3["comment"] == "Server Management SMB" and "twin" not in r3
    assert r5["to"] == "Anywhere" and r5["action"] == "deny" and r5["from"] == "10.9.9.9"
    assert rules[1]["twin"] == 7 and rules[1]["line"].startswith("80,443/tcp")


@pytest.mark.parametrize("spec,out", [("22", {(22, None)}), ("80,443/tcp", {(80, "tcp"), (443, "tcp")}),
                                      ("6000:6010/udp", {((6000, 6010), "udp")}), ("x/tcp", set())])
def test_spec_ports(spec, out):
    assert F.spec_ports(spec) == out


def test_covers():
    assert F.covers("all", 1, "tcp") and not F.covers(None, 1, "tcp") and not F.covers(set(), 1, "tcp")
    t = {((6000, 6010), "udp"), (22, None)}
    assert F.covers(t, 6005, "udp") and not F.covers(t, 6005, "tcp") and F.covers(t, 22, "udp")


def test_rule_target_app_profile(fw):
    fw.on(["/usr/sbin/ufw", "app", "info", "Samba"], "Profile: Samba\nTitle: x\n\nPorts:\n  137,138/udp\n  139,445/tcp\n")
    assert F.rule_target({"to": "Samba"}) == {(137, "udp"), (138, "udp"), (139, "tcp"), (445, "tcp")}
    assert F.rule_target({"to": "Anywhere on eth0"}) is None
    assert F.rule_target({"to": "192.168.1.5"}) == "all"


def test_port_state(fw):
    rules = F.parse_rules(STATUS)
    assert F.port_state(rules, "deny", True, 22, "tcp")["state"] == "allowed"
    assert F.port_state(rules, "deny", True, 445, "tcp") == {"state": "restricted", "sources": ["192.168.1.0/24"]}
    assert F.port_state(rules, "deny", True, 9999, "tcp")["state"] == "blocked"
    assert F.port_state(rules, "allow", True, 9999, "tcp")["state"] == "allowed"
    assert F.port_state(rules, "deny", False, 9999, "tcp")["state"] == "open"
    deny_first = [{"number": 0, "to": "22/tcp", "action": "deny", "direction": "in", "from": "Anywhere", "v6": False}] + rules
    assert F.port_state(deny_first, "deny", True, 22, "tcp")["state"] == "blocked"
    limit = [{"number": 0, "to": "22/tcp", "action": "limit", "direction": "in", "from": "Anywhere", "v6": False}]
    assert F.port_state(limit, "deny", True, 22, "tcp")["state"] == "limited"


def test_ssh_ports_from_socket(fw):
    fw.on(["/usr/sbin/sshd", "-T"], "")
    fw.on(["/usr/bin/systemctl", "show", "ssh.socket"], "Listen=[::]:2222 (Stream)\nActiveState=active\n")
    assert F.ssh_ports() == [2222]
    fw.on(["/usr/bin/systemctl", "show", "ssh.socket"], "ActiveState=inactive\n")
    assert F.ssh_ports() == [22]


def test_home_networks(fw):
    assert F.home_networks() == ["192.168.1.0/24"]
    (fw.tmp / "files.json").write_text("{}")
    assert F.home_networks() == ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"]


def test_status(fw):
    s = F.cmd_status()
    assert s["active"] and s["defaults"] == {"incoming": "deny", "outgoing": "allow", "routed": "deny"} and s["logging"] == "low"
    assert {"port": 22, "proto": "tcp", "what": "SSH"} in s["protected"] and s["hosts"] == ["192.168.1.0/24"]
    fw.on(["/usr/sbin/ufw", "status", "numbered"], (1, "", "ERROR: problem running"))
    with pytest.raises(F.FwError, match="nicht verfügbar"):
        F.state()


def test_add_lan_rule_expands_to_home_networks(fw):
    r = F.cmd_add({"action": "allow", "port": "8080", "proto": "tcp", "from": "lan", "comment": "Web"})
    assert r["count"] == 1 and r["risk"] == []
    assert changes(fw) == [["/usr/sbin/ufw", "allow", "proto", "tcp", "from", "192.168.1.0/24", "to", "any", "port", "8080", "comment", "Web"]]


def test_add_deny_is_prepended_and_guarded(fw):
    with pytest.raises(F.FwError) as e:
        F.cmd_add({"action": "deny", "port": "22", "proto": "tcp", "from": "any"})
    assert e.value.risk == ["SSH (Port 22) wäre danach nicht mehr erreichbar"] and not changes(fw)
    r = F.cmd_add({"action": "deny", "port": "22", "proto": "tcp", "from": "any", "confirm": True})
    assert r["risk"] and changes(fw)[0][:3] == ["/usr/sbin/ufw", "prepend", "deny"]
    fw.calls.clear()
    F.cmd_add({"action": "deny", "port": "3306", "proto": "tcp", "from": "any"})
    assert changes(fw)


@pytest.mark.parametrize("data,msg", [
    ({"action": "nuke", "port": "80"}, "Ungültige Aktion"), ({"action": "allow", "port": "0"}, "zwischen 1 und 65535"),
    ({"action": "allow", "port": "70000"}, "zwischen 1 und 65535"), ({"action": "allow", "port": "90:80", "proto": "tcp"}, "aufsteigend"),
    ({"action": "allow", "port": "80,443"}, "TCP oder UDP"), ({"action": "allow", "port": "80;ls"}, "Ungültiger Port"),
    ({"action": "allow", "port": "80", "proto": "icmp"}, "Ungültiges Protokoll"), ({"action": "allow", "port": "80", "from": "999.1.1.1"}, "Ungültige Quelle"),
    ({"action": "allow", "port": "80", "comment": 'x"y'}, "Kommentar"), ({"action": "allow", "port": "80", "comment": "c" * 61}, "Kommentar")])
def test_add_validation(fw, data, msg):
    with pytest.raises(F.FwError, match=msg):
        F.cmd_add(data)
    assert not changes(fw)


def test_add_source_normalised(fw):
    F.cmd_add({"action": "allow", "port": "22", "proto": "tcp", "from": "192.168.1.77/24"})
    assert "192.168.1.0/24" in changes(fw)[0]


def test_add_ufw_failure(fw):
    fw.on(["/usr/sbin/ufw", "allow"], (1, "", "ERROR: Bad port"))
    with pytest.raises(F.FwError, match="Bad port"):
        F.cmd_add({"action": "allow", "port": "80", "from": "any"})


def test_delete_with_twin_reverse_order(fw):
    rules = F.parse_rules(STATUS)
    F.cmd_delete({"number": 3, "match": rules[2]["line"]})
    assert changes(fw) == [["/usr/sbin/ufw", "--force", "delete", "3"]]
    fw.calls.clear()
    with pytest.raises(F.FwError) as e:
        F.cmd_delete({"number": 1, "match": rules[0]["line"]})
    assert e.value.risk
    F.cmd_delete({"number": 1, "match": rules[0]["line"], "confirm": True})
    assert [c[-1] for c in changes(fw)] == ["6", "1"]


def test_delete_stale_list(fw):
    for data in ({"number": 3, "match": "something else"}, {"number": 99, "match": ""}, {"number": "x", "match": ""}):
        with pytest.raises(F.FwError):
            F.cmd_delete(data)
    assert not changes(fw)


def test_enable_guard(fw):
    fw.on(["/usr/sbin/ufw", "status", "numbered"], "Status: inactive\n")
    with pytest.raises(F.FwError) as e:
        F.cmd_enable({})
    assert len(e.value.risk) == 3
    F.cmd_enable({"confirm": True})
    assert changes(fw) == [["/usr/sbin/ufw", "--force", "enable"]]
    fw.on(["/usr/sbin/ufw", "status", "numbered"], STATUS.replace("Status: active", "Status: inactive"))
    fw.calls.clear()
    assert F.cmd_enable({})["risk"] == []


def test_disable_always_warns_when_active(fw):
    with pytest.raises(F.FwError) as e:
        F.cmd_disable({})
    assert "Ohne Firewall" in e.value.risk[0]
    F.cmd_disable({"confirm": True})
    assert changes(fw) == [["/usr/sbin/ufw", "disable"]]


def test_default_policies(fw):
    with pytest.raises(F.FwError, match="aussperren"):
        F.cmd_default({"direction": "outgoing", "policy": "deny"})
    with pytest.raises(F.FwError, match="aussperren"):
        F.cmd_default({"direction": "incoming", "policy": "allow"})
    F.cmd_default({"direction": "incoming", "policy": "deny"})
    assert changes(fw)[-1] == ["/usr/sbin/ufw", "default", "deny", "incoming"]
    with pytest.raises(F.FwError, match="Ungültige Standardregel"):
        F.cmd_default({"direction": "routed", "policy": "deny"})


def test_logging(fw):
    assert F.cmd_logging({"level": "medium"})["message"] == "Protokollierung geändert"
    with pytest.raises(F.FwError, match="Protokollstufe"):
        F.cmd_logging({"level": "full"})


SS = """tcp   LISTEN 0 4096 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))
tcp   LISTEN 0 4096 [::]:22 [::]:* users:(("sshd",pid=1,fd=4))
tcp   LISTEN 0 4096 127.0.0.1:631 0.0.0.0:* users:(("cupsd",pid=2,fd=7))
udp   UNCONN 0 0 0.0.0.0:5353 0.0.0.0:* users:(("avahi-daemon",pid=3,fd=12))
tcp   LISTEN 0 4096 192.168.122.1:53 0.0.0.0:* users:(("dnsmasq",pid=4,fd=6))
tcp   LISTEN 0 511 *:8096 *:* users:(("jellyfin",pid=5,fd=300))
tcp   LISTEN 0 50 [::1]:9000 [::]:*
"""


def test_parse_ss_and_ports(fw):
    fw.on(["/usr/bin/ss"], SS)
    ports = F.cmd_ports()["ports"]
    by = {(p["port"], p["proto"]): p for p in ports}
    assert set(by) == {(22, "tcp"), (5353, "udp"), (53, "tcp"), (8096, "tcp")}
    assert by[(22, "tcp")]["addresses"] == ["0.0.0.0", "::"] and by[(22, "tcp")]["processes"] == ["sshd"]
    assert by[(8096, "tcp")]["state"] == "restricted" and by[(5353, "udp")]["state"] == "blocked"


def test_log(fw):
    line = "2024-05-01T10:00:00+0200 srv kernel: [UFW BLOCK] IN=eno1 OUT= SRC=1.2.3.4 DST=192.168.1.2 PROTO=TCP SPT=5555 DPT=23"
    fw.on(["/usr/bin/journalctl"], "noise\n" + line + "\n" + line.replace("DPT=23", "DPT=24") + "\n")
    d = F.cmd_log("1")
    assert d["entries"] == [{"time": "2024-05-01T10:00:00+0200", "in": "eno1", "src": "1.2.3.4", "dst": "192.168.1.2",
                             "proto": "tcp", "spt": "5555", "dpt": "24"}] and d["logging"] == "low"
    fw.on(["/usr/bin/journalctl", "-k", "-g"], (2, "", "no pcre"))
    assert len(F.cmd_log(500)["entries"]) == 2


def test_services(fw):
    fw.on(["/usr/bin/ss"], SS)
    fw.on(["/usr/sbin/ip"], json.dumps([{"ifname": "virbr0", "addr_info": [{"local": "192.168.122.1"}]}, {"ifname": "eno1", "addr_info": [{"local": "192.168.1.2"}]}]))
    d = F.cmd_services()
    by = {s["key"]: s for s in d["services"]}
    assert "53" not in by
    assert by["ssh"]["level"] == "any" and by["ssh"]["protected"]
    assert by["web"]["portlist"] == [80, 443] and by["web"]["listening"] is False
    assert by["8096"]["name"] == "Jellyfin" and by["8096"]["level"] == "lan" and by["8096"]["editable"]
    assert by["5353"]["level"] == "blocked" and by["smb"]["level"] == "lan"
    assert [s["key"] for s in d["services"]][:3] == ["ssh", "web", "smb"]


def test_services_list_their_rules(fw):
    fw.on(["/usr/sbin/ufw", "app", "info", "Samba"], "Profile: Samba\nPorts:\n  137,138/udp\n  139,445/tcp\n")
    fw.on(["/usr/sbin/ufw", "status", "numbered"], STATUS
          + "[ 8] 8090:8100/tcp              DENY IN     10.0.0.5\n"
          + "[ 9] Samba                      ALLOW IN    10.0.0.6\n"
          + "[10] 8096/tcp                   ALLOW OUT   Anywhere\n"
          + "[11] 22/tcp on eth0             ALLOW IN    Anywhere\n")
    fw.on(["/usr/bin/ss"], SS)
    fw.on(["/usr/sbin/ip"], "[]")
    by = {s["key"]: s["rules"] for s in F.cmd_services()["services"]}
    assert by["ssh"] == [1]
    assert by["web"] == [2]
    assert by["smb"] == [3, 9]
    assert by["8096"] == [4, 8]
    assert by["5353"] == []


def test_access_levels(fw):
    rules = F.parse_rules(STATUS)
    r = F.cmd_access({"ports": "8096", "proto": "tcp", "level": "any", "name": "Jellyfin"})
    assert r["removed"] == 1 and r["added"] == 1
    assert changes(fw) == [["/usr/sbin/ufw", "--force", "delete", "4"],
                           ["/usr/sbin/ufw", "allow", "proto", "tcp", "from", "any", "to", "any", "port", "8096", "comment", "Jellyfin"]]
    fw.calls.clear()
    r = F.cmd_access({"ports": "8096", "proto": "any", "level": "blocked", "name": "x;rm -rf"})
    assert r["added"] == 0 and changes(fw) == [["/usr/sbin/ufw", "--force", "delete", "4"]]
    fw.calls.clear()
    with pytest.raises(F.FwError) as e:
        F.cmd_access({"ports": "22", "proto": "tcp", "level": "blocked"})
    assert "SSH" in e.value.risk[0] and not changes(fw)


def test_multi_port_rule_is_one_editable_service(fw):
    """Regression: a port list from "open port" (8000,8001/tcp) must stay listed as one service, even when nothing
    listens, so that it can be closed again from the simple view."""
    fw.on(["/usr/sbin/ufw", "status", "numbered"], STATUS + "[ 8] 8000,8001/tcp              ALLOW IN    Anywhere                   # Meine App\n")
    fw.on(["/usr/bin/ss"], "")
    fw.on(["/usr/sbin/ip"], "[]")
    by = {s["key"]: s for s in F.cmd_services()["services"]}
    g = by["8000,8001"]
    assert g["portlist"] == [8000, 8001] and g["proto"] == "tcp" and g["name"] == "Meine App"
    assert g["level"] == "any" and g["editable"] is True and g["listening"] is False
    assert "8000" not in by and "8001" not in by
    F.cmd_access({"ports": g["ports"], "proto": g["proto"], "level": "blocked", "name": g["name"]})
    assert changes(fw)[-1] == ["/usr/sbin/ufw", "--force", "delete", "8"]


def test_run_timeout_and_missing_program(monkeypatch):
    fresh = load("sm-fw")
    with pytest.raises(fresh.FwError, match="zu lange"):
        fresh.run(["/bin/sleep", "5"], timeout=0.2)
    with pytest.raises(fresh.FwError, match="nicht gefunden"):
        fresh.run(["/nonexistent/ufw"])
    with pytest.raises(fresh.FwError, match="ufw meldet einen Fehler: nope"):
        fresh.run(["/bin/sh", "-c", "echo nope >&2; exit 1"], check=True)


def test_access_blocked_with_default_allow_adds_deny(fw):
    (fw.tmp / "ufw").write_text('DEFAULT_INPUT_POLICY="ACCEPT"\n')
    F.cmd_access({"ports": "3306", "proto": "tcp", "level": "blocked", "name": "MySQL"})
    assert changes(fw)[-1][:3] == ["/usr/sbin/ufw", "prepend", "deny"]


@pytest.mark.parametrize("data", [{"ports": "80", "level": "world"}, {"ports": "1-2", "level": "lan"}, {"ports": "0", "level": "lan"},
                                  {"ports": "80", "proto": "sctp", "level": "lan"}, {"ports": "", "level": "lan"}])
def test_access_validation(fw, data):
    with pytest.raises(F.FwError):
        F.cmd_access(data)


def run_main(monkeypatch, argv, stdin="", root=True):
    monkeypatch.setattr(os, "geteuid", lambda: 0 if root else 1000)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = F.main(argv)
    return code, json.loads(out.getvalue())


def test_main(fw, monkeypatch):
    assert run_main(monkeypatch, ["status"], root=False) == (1, {"error": "Muss als root laufen (per sudo)"})
    assert run_main(monkeypatch, ["status"])[1]["active"] is True
    assert run_main(monkeypatch, ["frobnicate"]) == (2, {"error": "Ungültiger Aufruf"})
    assert run_main(monkeypatch, ["add"], "not json") == (1, {"error": "Ungültige Eingabe"})
    assert run_main(monkeypatch, ["add"], "[1]") == (1, {"error": "Ungültige Eingabe"})
    code, out = run_main(monkeypatch, ["disable"], "{}")
    assert code == 1 and out["risk"]
    fw.on(["/usr/bin/journalctl"], "")
    assert run_main(monkeypatch, ["log", "abc"])[0] == 0
