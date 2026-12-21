import json, os, pwd, signal, socket, threading, time
from types import SimpleNamespace
import pytest
from starlette.websockets import WebSocketDisconnect
from app import shell_routes
from conftest import SANDBOX, audit_rows, new_client, set_features

ME = pwd.getpwuid(os.getuid()).pw_name
SHELL = f"/ws/shell?user={ME}"


def connect(client, url, headers=None, **kw):
    """The test client speaks ws:// and would drop the Secure session cookie, so send it explicitly."""
    h = dict(headers or {})
    tok = client.cookies.get("sm_token")
    if tok:
        h["cookie"] = f"sm_token={tok}"
    return client.websocket_connect(url, headers=h, **kw)


def closed_code(client, url, **kw):
    with pytest.raises(WebSocketDisconnect) as e:
        with connect(client, url, **kw) as ws:
            ws.receive_bytes()
    return e.value.code


@pytest.fixture
def accounts(monkeypatch):
    """A service with its own system account (name and shell of the tester), next to normal and unusable accounts."""
    def acc(name, uid, shell="/bin/bash", home="/tmp"):
        return SimpleNamespace(pw_name=name, pw_uid=uid, pw_shell=shell, pw_dir=home)
    monkeypatch.setattr(shell_routes, "service_account", lambda: acc(ME, 995))
    monkeypatch.setattr(shell_routes.pwd, "getpwall", lambda: [
        acc("root", 0), acc("daemon", 1), acc(ME, 995), acc("max", 1000), acc("eva", 1001, "/usr/bin/zsh"),
        acc("backup1", 1002, "/usr/sbin/nologin"), acc("nobody", 65534), acc("-c", 1003), acc("x; id", 1004)])
    (SANDBOX / "su-calls").write_text("")
    yield acc
    (SANDBOX / "su-stubborn").unlink(missing_ok=True)


def read_until(ws, *marks, timeout=15):
    out, t = b"", time.time()
    while not all(m in out for m in marks):
        out += ws.receive_bytes()
        assert time.time() - t < timeout, out[-500:]
    return out


def test_shell_users(anon, viewer, operator, admin, accounts, monkeypatch):
    assert anon.get("/api/shell/users").status_code == 401
    assert viewer.get("/api/shell/users").status_code == operator.get("/api/shell/users").status_code == 403
    users = [{"name": "eva", "password": True}, {"name": "max", "password": True}]
    assert admin.get("/api/shell/users").json()["users"] == users + [{"name": ME, "password": False}]
    # The dashboard runs as a normal account: that one asks for its password too
    monkeypatch.setattr(shell_routes, "service_account", lambda: accounts("max", 1000))
    assert admin.get("/api/shell/users").json()["users"] == users
    with connect(admin, "/ws/shell?user=max") as ws:
        read_until(ws, b"Password: ")
    assert (SANDBOX / "su-calls").read_text() == "-l max\n"


@pytest.mark.parametrize("name", ["", "root", "daemon", "backup1", "nobody", "nosuch", "-c", "x; id", "max --help", "MAX"])
def test_shell_refuses_other_accounts(admin, accounts, name):
    from urllib.parse import quote
    assert closed_code(admin, f"/ws/shell?user={quote(name)}") == 4403
    assert closed_code(admin, "/ws/shell") == 4403
    assert (SANDBOX / "su-calls").read_text() == "" and audit_rows("shell")[0]["result"] == "abgelehnt"


def test_shell_as_another_user(admin, accounts):
    with connect(admin, "/ws/shell?user=max") as ws:
        read_until(ws, b"Password: ")
        ws.send_text(json.dumps({"t": "i", "d": "right\n"}))
        read_until(ws, b"shell of max")
        ws.send_text(json.dumps({"t": "i", "d": "echo n-$((40+2))\n"}))
        read_until(ws, b"n-42")
    assert (SANDBOX / "su-calls").read_text() == "-l max\n"
    with connect(admin, "/ws/shell?user=eva") as ws:
        read_until(ws, b"Password: ")
        ws.send_text(json.dumps({"t": "i", "d": "wrong\n"}))
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_bytes()
    rows = audit_rows("shell")
    assert any("Linux-Benutzer max" in r["detail"] and r["result"] == "gestartet" for r in rows)
    assert "right" not in json.dumps(rows) and "wrong" not in json.dumps(rows)


@pytest.mark.parametrize("stubborn", [False, True])
def test_shell_ends_without_permission_to_signal(admin, accounts, monkeypatch, stubborn):
    """After su the processes belong to somebody else; only closing the terminal can end them."""
    procs, popen = [], shell_routes.subprocess.Popen
    monkeypatch.setattr(shell_routes.subprocess, "Popen", lambda *a, **k: procs.append(popen(*a, **k)) or procs[-1])

    def denied(pid, sig):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(shell_routes.os, "killpg", denied)
    if stubborn:
        (SANDBOX / "su-stubborn").touch()
    t = time.time()
    with connect(admin, "/ws/shell?user=max") as ws:
        read_until(ws, b"Password: ")
        ws.send_text(json.dumps({"t": "i", "d": "right\n"}))
        read_until(ws, b"shell of max")
    while audit_rows("shell")[0]["result"] != "beendet":
        assert time.time() - t < 12
        time.sleep(0.1)
    if stubborn:
        procs[0].send_signal(signal.SIGKILL)
    while procs[0].poll() is None:
        assert time.time() - t < 12
        time.sleep(0.1)


def test_shell_rejects(anon, viewer, operator, admin):
    assert closed_code(anon, "/ws/shell") == 4401
    assert closed_code(viewer, "/ws/shell") == 4403
    assert closed_code(operator, "/ws/shell") == 4403
    assert closed_code(admin, "/ws/shell", headers={"origin": "https://evil.example"}) == 4403
    assert any(r["result"] == "abgelehnt" for r in audit_rows("shell"))


def test_shell_runs_commands(admin, accounts):
    with connect(admin, SHELL, headers={"origin": "https://testserver"}) as ws:
        ws.send_text(json.dumps({"t": "r", "rows": 40, "cols": 120}))
        ws.send_text("not json")
        ws.send_text(json.dumps({"t": "r", "rows": "x"}))
        ws.send_text(json.dumps({"t": "i", "d": "echo marker-$((40+2)); stty size\n"}))
        out, t = b"", time.time()
        while b"marker-42" not in out or b"40 120" not in out:
            out += ws.receive_bytes()
            assert time.time() - t < 15, out[-500:]
        ws.send_text(json.dumps({"t": "i", "d": "exit\n"}))
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_bytes()
    for _ in range(50):
        rows = audit_rows("shell")
        if rows[0]["result"] == "beendet":
            break
        time.sleep(0.1)
    assert rows[0]["result"] == "beendet" and rows[1]["result"] == "gestartet"


def test_shell_environment_has_no_secrets(admin, accounts):
    with connect(admin, SHELL) as ws:
        ws.send_text(json.dumps({"t": "i", "d": "env | grep -c -E 'JWT_SECRET|ADMIN_PASSWORD' ; echo done-$((20+3))\n"}))
        out, t = b"", time.time()
        while b"done-23\r\n" not in out:
            out += ws.receive_bytes()
            assert time.time() - t < 15
        assert b"0\r\ndone-23" in out
        ws.send_text(json.dumps({"t": "i", "d": "exit\n"}))


@pytest.fixture
def echo_server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port = srv.getsockname()[1]
    assert port >= 5900

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            def pump(c=conn):
                c.sendall(b"RFB 003.008\n")
                while data := c.recv(4096):
                    c.sendall(data.upper())
                c.close()
            threading.Thread(target=pump, daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()
    yield port
    srv.close()


def test_vnc_relay(admin, fake, echo_server):
    fake.on("sm-admin", ["vms", "display", "web"], {"port": echo_server})
    with connect(admin, "/ws/vm/web/vnc", subprotocols=["binary"]) as ws:
        assert ws.accepted_subprotocol == "binary"
        assert ws.receive_bytes() == b"RFB 003.008\n"
        ws.send_bytes(b"hello")
        assert ws.receive_bytes() == b"HELLO"
    end = time.time() + 5  # the entry is written once the server has noticed the disconnect
    while audit_rows("vm_console")[0]["result"] != "beendet" and time.time() < end:
        time.sleep(0.05)
    assert [r["result"] for r in audit_rows("vm_console")[:2]] == ["beendet", "gestartet"]


@pytest.mark.parametrize("reply", [{"error": "Die VM läuft nicht"}, {"port": 22}, {"port": "5901"}, {}])
def test_vnc_refused(admin, fake, reply):
    fake.on("sm-admin", ["vms", "display"], reply, code=1 if "error" in reply else 0)
    assert closed_code(admin, "/ws/vm/web/vnc") == 4404


def test_vnc_nothing_listening(admin, fake):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    fake.on("sm-admin", ["vms", "display"], {"port": port})
    assert closed_code(admin, "/ws/vm/web/vnc") == 4404


def test_vnc_auth_feature_origin_name(anon, operator, admin, fake):
    assert closed_code(anon, "/ws/vm/web/vnc") == 4401
    assert closed_code(operator, "/ws/vm/web/vnc") == 4403
    assert closed_code(admin, "/ws/vm/web/vnc", headers={"origin": "https://evil.example"}) == 4403
    assert closed_code(admin, "/ws/vm/-bad/vnc") == 4404
    set_features(vms=False)
    assert closed_code(admin, "/ws/vm/web/vnc") == 4404
    assert not fake.calls()
