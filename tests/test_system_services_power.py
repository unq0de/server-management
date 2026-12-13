import json, time
import pytest
from conftest import SANDBOX, audit_rows
from app import core, history, services_routes, system_routes


def test_snapshot_shape(viewer):
    d = viewer.get("/api/system").json()
    for k in ("cpu", "ram", "disks", "net", "uptime", "load", "procs", "io", "temps", "power", "info", "hostname"):
        assert k in d
    assert 0 <= d["cpu"]["percent"] <= 100 and d["cpu"]["cores"] >= 1
    assert d["ram"]["total"] > 0 and len(d["procs"]) <= 60
    assert d["power"] == {"scheduled": None, "reboot_required": False}


def test_snapshot_cached_one_second(viewer):
    a = viewer.get("/api/system").json()["ts"]
    b = viewer.get("/api/system").json()["ts"]
    assert a == b


def test_power_info_from_files(viewer, monkeypatch):
    (SANDBOX / "scheduled").write_text("USEC=1900000000000000\nMODE=reboot\n")
    (SANDBOX / "reboot-required").write_text("")
    system_routes._last = None
    try:
        p = viewer.get("/api/system").json()["power"]
        assert p == {"scheduled": {"mode": "reboot", "at": 1900000000.0}, "reboot_required": True}
        (SANDBOX / "scheduled").write_text("garbage")
        system_routes._last = None
        assert viewer.get("/api/system").json()["power"]["scheduled"] is None
    finally:
        (SANDBOX / "scheduled").unlink(); (SANDBOX / "reboot-required").unlink()
        system_routes._last = None


def test_system_needs_login(anon):
    assert anon.get("/api/system").status_code == 401
    assert anon.get("/api/system/history").status_code == 401
    assert anon.get("/api/system/stream").status_code == 401


@pytest.mark.parametrize("rng,n", [("1h", 60), ("24h", 360), ("7d", 360)])
def test_history_ranges(viewer, rng, n):
    now = int(time.time())
    with core.db() as c:
        c.execute("INSERT OR REPLACE INTO metrics VALUES(?,?,?,?,?,?,?,?)", (now - 30, 50.0, 40.0, None, 1, 2, 3, 4))
    d = viewer.get("/api/system/history", params={"range": rng}).json()
    assert d["range"] == rng and len(d["points"]) == n and d["cols"][0] == "ts"
    assert any(p[1] is not None for p in d["points"])
    assert viewer.get("/api/system/history", params={"range": "2y"}).status_code == 422


def test_history_sample_math():
    prev = history._counters()
    time.sleep(0.05)
    row, cur = history.sample(prev)
    assert 0 <= row["cpu"] <= 100 and row["rx"] >= 0 and cur["t"] > prev["t"]


def test_stream_sends_events(viewer, monkeypatch):
    import asyncio
    from app.main import app
    from starlette.requests import Request

    async def run():
        sent = []
        req = Request({"type": "http", "method": "GET", "path": "/api/system/stream", "headers": [], "query_string": b""})
        calls = {"n": 0}

        async def disconnected():
            calls["n"] += 1
            return calls["n"] > 2
        req.is_disconnected = disconnected
        resp = await system_routes.stream(req, user={"id": 1})
        async for chunk in resp.body_iterator:
            sent.append(chunk)
        return sent
    real_sleep = asyncio.sleep
    monkeypatch.setattr(system_routes.asyncio, "sleep", lambda s: real_sleep(0))
    sent = asyncio.run(run())
    assert len(sent) == 2 and sent[0].startswith("data: {") and json.loads(sent[0][6:])["cpu"]


UNITS = ("nginx.service enabled enabled\nssh.service enabled enabled\nsystemd-journald.service static -\n"
         "minecraft.service disabled enabled\nmasked.service masked enabled\ngetty@.service enabled enabled\n")
LOADED = ("nginx.service loaded active running A high performance web server\n"
          "ssh.service loaded active running OpenBSD Secure Shell server\n"
          "broken.service not-found inactive dead broken.service\n")


def svc(fake, state="active", load="loaded", enabled="enabled"):
    fake.on("systemctl", ["list-unit-files"], UNITS)
    fake.on("systemctl", ["list-units"], LOADED)
    fake.on("systemctl", ["show"], f"ActiveState={state}\nSubState=running\nLoadState={load}")
    fake.on("systemctl", ["is-enabled"], enabled)
    fake.on("sm-systemctl", [], "")


def test_services_list(viewer, fake):
    svc(fake)
    d = {s["name"]: s for s in viewer.get("/api/services").json()}
    assert set(d) == {"nginx.service", "ssh.service", "systemd-journald.service", "minecraft.service"}
    assert d["nginx.service"]["state"] == "active" and d["nginx.service"]["label"].startswith("A high")
    assert d["minecraft.service"]["state"] == "inactive" and d["minecraft.service"]["boot"] == "disabled"
    assert d["systemd-journald.service"]["protected"] and not d["nginx.service"]["protected"]
    assert d["ssh.service"]["can_stop"] is False


def test_favorites(viewer, fake):
    svc(fake)
    assert viewer.put("/api/services/favorites/nginx.service").status_code == 200
    assert viewer.put("/api/services/favorites/nginx.service").status_code == 200
    assert viewer.put("/api/services/favorites/bad name").status_code == 400
    assert next(s for s in viewer.get("/api/services").json() if s["name"] == "nginx.service")["fav"] is True
    assert viewer.delete("/api/services/favorites/nginx.service").status_code == 200
    assert next(s for s in viewer.get("/api/services").json() if s["name"] == "nginx.service")["fav"] is False


def test_service_action_ok(operator, fake):
    svc(fake, state="active")
    r = operator.post("/api/services/nginx.service/restart").json()
    assert r["ok"] is True and r["state"] == "active"
    assert fake.calls("sm-systemctl")[-1]["args"] == ["restart", "nginx.service"]
    assert audit_rows("service_restart")[0]["result"] == "ok"


def test_service_enable_disable(operator, fake):
    svc(fake, enabled="disabled")
    r = operator.post("/api/services/nginx.service/disable").json()
    assert r["ok"] is True and r["boot"] == "disabled"
    r = operator.post("/api/services/nginx.service/enable").json()
    assert r["ok"] is False and "Autostart-Status: disabled" in r["message"]


def test_service_action_failure_reports(operator, fake, monkeypatch):
    svc(fake, state="failed")
    fake.on("sm-systemctl", [], "", code=1, stderr="Job for nginx.service failed.")
    r = operator.post("/api/services/nginx.service/start").json()
    assert r["ok"] is False and r["message"] == "Job for nginx.service failed." and r["state"] == "failed"


def test_service_wait_timeout_message(operator, fake, monkeypatch):
    svc(fake, state="activating")
    clock = {"t": 0.0}

    class FakeTime:  # only the services module sees this clock (patching time.time globally would freeze the test client)
        @staticmethod
        def time():
            clock["t"] += 4
            return clock["t"]

        @staticmethod
        def sleep(s):
            pass
    monkeypatch.setattr(services_routes, "time", FakeTime)
    r = operator.post("/api/services/nginx.service/start").json()
    assert r["ok"] is False and r["message"] == "Zustand nach 10 s: activating"


@pytest.mark.parametrize("name,action,code", [
    ("server-management.service", "restart", 403), ("systemd-journald.service", "stop", 403),
    ("dbus.service", "restart", 403), ("getty@tty1.service", "stop", 403), ("ssh.service", "stop", 403),
    ("ssh.service", "disable", 403), ("bad..name", "start", 400), ("nginx.service", "kill", 422), ("nginx", "start", 400)])
def test_service_guards(operator, fake, name, action, code):
    svc(fake)
    assert operator.post(f"/api/services/{name}/{action}").status_code == code
    assert not fake.calls("sm-systemctl")


def test_service_not_found(operator, fake):
    svc(fake, load="not-found")
    assert operator.post("/api/services/ghost.service/start").status_code == 404


def test_ssh_restart_allowed(operator, fake):
    svc(fake)
    assert operator.post("/api/services/ssh.service/restart").json()["ok"] is True


def test_service_needs_operator(viewer, fake):
    svc(fake)
    assert viewer.post("/api/services/nginx.service/restart").status_code == 403


def test_service_lock_conflict(operator, fake):
    svc(fake)
    lock = services_routes._locks.setdefault("nginx.service", __import__("threading").Lock())
    lock.acquire()
    try:
        assert operator.post("/api/services/nginx.service/restart").status_code == 409
    finally:
        lock.release()


def test_power_info(operator):
    (SANDBOX / "updates-available").write_text("\n12 updates can be applied immediately.\n")
    (SANDBOX / "reboot-required.pkgs").write_text("linux-image\nlinux-image\nlibc6\n")
    try:
        assert operator.get("/api/power").json() == {"reboot_pkgs": ["libc6", "linux-image"], "updates": 12}
    finally:
        (SANDBOX / "updates-available").unlink(); (SANDBOX / "reboot-required.pkgs").unlink()
    assert operator.get("/api/power").json() == {"reboot_pkgs": [], "updates": None}


@pytest.mark.parametrize("when", ["now", "+5", "+1440", "23:59", "00:00"])
def test_power_schedule(operator, fake, when):
    fake.on("sm-power", [], "Shutdown scheduled")
    r = operator.post("/api/power/reboot", json={"when": when}).json()
    assert r == {"ok": True, "message": "Shutdown scheduled"}
    assert fake.calls("sm-power")[-1]["args"] == ["reboot", when, "oper1"]


@pytest.mark.parametrize("when", ["later", "+0", "+99999", "24:00", "7:5", "now; reboot", ""])
def test_power_bad_when(operator, fake, when):
    assert operator.post("/api/power/poweroff", json={"when": when}).status_code == 422
    assert not fake.calls()


def test_power_cancel_and_failure(operator, fake):
    fake.on("sm-power", ["cancel"], "", code=1, stderr="no shutdown scheduled")
    r = operator.post("/api/power/cancel").json()
    assert r == {"ok": False, "message": "no shutdown scheduled"}
    assert audit_rows("power_cancel")[0]["result"] == "fehler"


def test_power_needs_operator(viewer):
    assert viewer.post("/api/power/reboot", json={"when": "now"}).status_code == 403
    assert viewer.get("/api/power").status_code == 403
    assert viewer.post("/api/power/halt", json={"when": "now"}).status_code in (403, 422)
