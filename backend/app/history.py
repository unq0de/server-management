"""Verlauf der Systemwerte: ein Hintergrund-Thread misst jede Minute (auch ohne offenes Dashboard)
und speichert in der Tabelle metrics; alte Werte (älter als 7 Tage) werden stündlich gelöscht."""
import logging, threading, time
import psutil
from .core import db

INTERVAL = 60
KEEP = 7 * 86400
RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400}
BUCKETS = 360
COLS = ("cpu", "ram", "temp", "rx", "tx", "rd", "wr")
log = logging.getLogger("history")
_stop = threading.Event()


def _temp():
    try:
        t = psutil.sensors_temperatures()
    except Exception:
        return None
    for name in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
        vals = [e.current for e in t.get(name, []) if e.current]
        if vals:
            return round(max(vals), 1)
    vals = [e.current for es in t.values() for e in es if e.current]
    return round(max(vals), 1) if vals else None


def _counters():
    ct, io, dio = psutil.cpu_times(), psutil.net_io_counters(), psutil.disk_io_counters()
    busy = sum(ct) - ct.idle - getattr(ct, "iowait", 0)
    return {"t": time.monotonic(), "busy": busy, "all": sum(ct), "rx": io.bytes_recv, "tx": io.bytes_sent,
            "rd": dio.read_bytes if dio else 0, "wr": dio.write_bytes if dio else 0}


def sample(prev):
    cur = _counters()
    dt = cur["t"] - prev["t"]
    d_all = cur["all"] - prev["all"]
    rate = lambda k: max(cur[k] - prev[k], 0) / dt if dt > 0 else 0.0
    row = {"ts": int(time.time()), "cpu": round(100 * (cur["busy"] - prev["busy"]) / d_all, 1) if d_all > 0 else 0.0,
           "ram": psutil.virtual_memory().percent, "temp": _temp(),
           "rx": rate("rx"), "tx": rate("tx"), "rd": rate("rd"), "wr": rate("wr")}
    return row, cur


def _run():
    prev, last_purge = _counters(), 0.0
    while not _stop.wait(INTERVAL - time.time() % INTERVAL):
        try:
            row, prev = sample(prev)
            with db() as cx:
                cx.execute("INSERT OR REPLACE INTO metrics(ts, cpu, ram, temp, rx, tx, rd, wr) VALUES(:ts, :cpu, :ram, :temp, :rx, :tx, :rd, :wr)", row)
                if time.time() - last_purge > 3600:
                    cx.execute("DELETE FROM metrics WHERE ts < ?", (int(time.time()) - KEEP,))
                    last_purge = time.time()
        except Exception:
            log.exception("Messwert konnte nicht gespeichert werden")


def start():
    _stop.clear()
    threading.Thread(target=_run, name="metrics-history", daemon=True).start()


def stop():
    _stop.set()


def query(rng):
    span = RANGES[rng]
    step = max(INTERVAL, span // BUCKETS)
    end = int(time.time()) // step * step + step
    start = end - span
    with db() as cx:
        rows = cx.execute(f"SELECT (ts - ?) / ? AS b, {', '.join(f'AVG({c})' for c in COLS)}, MAX(cpu) FROM metrics "
                          "WHERE ts >= ? AND ts < ? GROUP BY b", (start, step, start, end)).fetchall()
    by = {r[0]: r for r in rows}
    n = span // step
    pts = []
    for i in range(n):
        r = by.get(i)
        pts.append([start + i * step] + ([round(v, 2) if v is not None else None for v in r[1:1 + len(COLS)]] if r else [None] * len(COLS)))
    return {"range": rng, "step": step, "cols": ["ts", *COLS], "points": pts}
