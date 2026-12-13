import json, socket, threading, time
import pytest
from starlette.websockets import WebSocketDisconnect
from conftest import audit_rows, new_client, set_features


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


def test_shell_rejects(anon, viewer, operator, admin):
    assert closed_code(anon, "/ws/shell") == 4401
    assert closed_code(viewer, "/ws/shell") == 4403
    assert closed_code(operator, "/ws/shell") == 4403
    assert closed_code(admin, "/ws/shell", headers={"origin": "https://evil.example"}) == 4403
    assert any(r["result"] == "abgelehnt" for r in audit_rows("shell"))


def test_shell_runs_commands(admin):
    with connect(admin, "/ws/shell", headers={"origin": "https://testserver"}) as ws:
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


def test_shell_environment_has_no_secrets(admin):
    with connect(admin, "/ws/shell") as ws:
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
    time.sleep(0.2)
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
