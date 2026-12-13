import asyncio, json, os, platform, socket, threading, time
import psutil
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from typing import Literal
from . import history
from .core import COOKIE, current_user, user_from_token

r = APIRouter(prefix="/api/system")
_lock = threading.Lock()
_last, _ts, _prev, _prev_io, _procs = None, 0.0, None, None, {}
NCPU = psutil.cpu_count() or 1
psutil.cpu_percent(None)


def _first(path, prefix, sep):
    try:
        with open(path) as f:
            for line in f:
                if line.startswith(prefix):
                    return line.split(sep, 1)[1].strip().strip('"')
    except OSError:
        pass
    return ""


OS_NAME = _first("/etc/os-release", "PRETTY_NAME=", "=") or platform.system()
CPU_MODEL = _first("/proc/cpuinfo", "model name", ":") or platform.machine()


def _freq():
    try:
        f = psutil.cpu_freq()
        return round(f.current) if f and f.current else None
    except Exception:
        return None


def _temps():
    try:
        t = psutil.sensors_temperatures()
    except Exception:
        return []
    return [{"label": f"{n} {e.label}".strip(), "current": round(e.current, 1)}
            for n, es in t.items() for e in es[:3] if e.current][:6]


SCHED_FILE = os.environ.get("SM_SCHED_FILE", "/run/systemd/shutdown/scheduled")
REBOOT_FILE = os.environ.get("SM_REBOOT_FILE", "/run/reboot-required")


def _power():
    sched = None
    try:
        with open(SCHED_FILE) as f:
            d = dict(l.strip().split("=", 1) for l in f if "=" in l)
        sched = {"mode": d.get("MODE", ""), "at": int(d["USEC"]) / 1e6}
    except (OSError, KeyError, ValueError):
        pass
    return {"scheduled": sched, "reboot_required": os.path.exists(REBOOT_FILE)}


def _ips():
    return [f"{n}: {a.address}" for n, addrs in psutil.net_if_addrs().items()
            if not n.startswith(("lo", "docker", "br-", "veth")) for a in addrs if a.family == socket.AF_INET]


def snapshot():
    global _last, _ts, _prev, _prev_io
    with _lock:
        t = time.time()
        if _last and t - _ts < 1:
            return _last
        io = psutil.net_io_counters()
        dt = t - _ts
        rx = tx = 0.0
        if _prev and dt > 0:
            rx, tx = (io.bytes_recv - _prev.bytes_recv) / dt, (io.bytes_sent - _prev.bytes_sent) / dt
        dio = psutil.disk_io_counters()
        rd = wr = 0.0
        if dio and _prev_io and dt > 0:
            rd, wr = (dio.read_bytes - _prev_io.read_bytes) / dt, (dio.write_bytes - _prev_io.write_bytes) / dt
        _prev_io, _prev, _ts = dio, io, t
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        disks, seen = [], set()
        for p in psutil.disk_partitions():
            if p.mountpoint in seen or p.fstype in ("squashfs", "overlay", "tmpfs"):
                continue
            seen.add(p.mountpoint)
            try:
                u = psutil.disk_usage(p.mountpoint)
                disks.append({"mount": p.mountpoint, "total": u.total, "used": u.used, "percent": u.percent})
            except OSError:
                pass
        procs, alive = [], set()
        for p in psutil.process_iter(["pid", "name", "username", "memory_percent"]):
            try:
                alive.add(p.pid)
                pr = _procs.setdefault(p.pid, p)
                procs.append({"pid": p.pid, "name": p.info["name"], "user": p.info["username"] or "",
                              "cpu": round(pr.cpu_percent(None) / NCPU, 1),
                              "mem": round(p.info["memory_percent"] or 0, 1)})
            except psutil.Error:
                pass
        for pid in set(_procs) - alive:
            _procs.pop(pid, None)
        procs.sort(key=lambda x: (x["cpu"], x["mem"]), reverse=True)
        _last = {
            "ts": t, "hostname": socket.gethostname(),
            "cpu": {"percent": psutil.cpu_percent(None), "cores": NCPU,
                    "per_core": psutil.cpu_percent(None, percpu=True)},
            "ram": {"total": vm.total, "used": vm.used, "percent": vm.percent,
                    "swap_percent": sw.percent},
            "disks": disks,
            "net": {"rx_bps": rx, "tx_bps": tx, "rx_total": io.bytes_recv, "tx_total": io.bytes_sent},
            "uptime": int(t - psutil.boot_time()),
            "load": [round(x, 2) for x in os.getloadavg()],
            "procs": procs[:40] + sorted(procs[40:], key=lambda x: x["mem"], reverse=True)[:20],
        }
        _last["cpu"].update(freq=_freq(), model=CPU_MODEL)
        _last["ram"].update(available=vm.available, cached=getattr(vm, "cached", 0) + getattr(vm, "buffers", 0),
                            swap_total=sw.total, swap_used=sw.used)
        _last["io"] = {"read_bps": rd, "write_bps": wr}
        _last["temps"] = _temps()
        _last["power"] = _power()
        _last["info"] = {"os": OS_NAME, "kernel": platform.release(), "arch": platform.machine(),
                         "boot": psutil.boot_time(), "ips": _ips(), "procs": len(alive),
                         "users": sorted({u.name for u in psutil.users()})}
        return _last


@r.get("")
def get_snapshot(user=Depends(current_user)):
    return snapshot()


@r.get("/history")
def get_history(range: Literal["1h", "24h", "7d"] = "24h", user=Depends(current_user)):
    return history.query(range)


@r.get("/stream")
async def stream(request: Request, user=Depends(current_user)):
    token, checked = request.cookies.get(COOKIE), time.time()

    async def gen():
        nonlocal checked
        while not await request.is_disconnected():
            if time.time() - checked > 30:
                try:
                    await asyncio.to_thread(user_from_token, token)
                except HTTPException:
                    return
                checked = time.time()
            yield f"data: {json.dumps(await asyncio.to_thread(snapshot))}\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
