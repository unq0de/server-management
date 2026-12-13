import os, re, shutil, subprocess
import pytest
from conftest import ROOT

STUBS = {
    "id": "echo 0",
    "sleep": "exec /usr/bin/sleep 0.01",
    "journalctl": "echo 'log line: port already in use'",
    "ss": 'cat "$BOX/ss" 2>/dev/null',
    "docker": 'case "$1" in inspect) [ -e "$BOX/nocaddy" ] && exit 1; cat "$BOX/caddy" ;; compose) [ -e "$BOX/dockerfail" ] && { echo "daemon broken"; exit 1; }; '
              'case "$2" in stop) echo exited > "$BOX/caddy" ;; *) echo running > "$BOX/caddy" ;; esac; echo "Container noise" ;; esac',
    "systemctl": r'''case "$*" in
  *ControlGroup*) ;;
  *ActiveState*) n=$(cat "$BOX/slow" 2>/dev/null || echo 0); if [ "$n" -gt 0 ]; then echo $((n-1)) > "$BOX/slow"; echo deactivating; else cat "$BOX/state"; fi ;;
  "restart server-management") [ -e "$BOX/broken" ] && { echo failed > "$BOX/state"; exit 1; }; echo active > "$BOX/state" ;;
  "stop --no-block server-management") echo inactive > "$BOX/state" ;;
  "is-active -q server-management") grep -qx active "$BOX/state" ;;
  "is-active -q server-management-code-tunnel"|"cat server-management-code-tunnel") exit 1 ;;
  kill*) echo 0 > "$BOX/slow" ;;
esac''',
}


@pytest.fixture
def box(tmp_path):
    proj = tmp_path / "sm"
    (proj / "installer").mkdir(parents=True); (tmp_path / "bin").mkdir()
    for f in ("restart.sh", "stop.sh", "installer/common.sh"):
        shutil.copy(ROOT / f, proj / f)
        (proj / f).write_text((proj / f).read_text().replace("/usr/local/sbin/sm-admin", str(tmp_path / "none")))
    (proj / "Caddyfile").write_text((ROOT / "Caddyfile.in").read_text().replace("@IP@", "192.168.1.10"))
    for n, body in STUBS.items():
        p = tmp_path / "bin" / n
        p.write_text(f'#!/bin/bash\necho "{n} $*" >> "$BOX/calls"\n{body}\n'); p.chmod(0o755)
    (tmp_path / "state").write_text("active\n"); (tmp_path / "caddy").write_text("running\n")

    def run(script, *args, busy="", writing="", stdin=None):
        if busy or writing:
            with open(proj / "installer/common.sh", "a") as f:
                if busy:
                    f.write(f'\nbusy_job() {{ echo "{busy}"; }}\n')
                if writing:
                    f.write(f'\nwriting() {{ echo "{writing}"; }}\n')
        (tmp_path / "calls").write_text("")
        p = subprocess.run(["bash", str(proj / script), *args], env=os.environ | {"PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "BOX": str(tmp_path)},
                           stdin=stdin or subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout, (tmp_path / "calls").read_text()
    run.dir = tmp_path
    return run


def test_restart(box):
    rc, out, _ = box("restart.sh")
    assert rc == 0 and out == "✓ Dashboard running\n✓ Web server running\n\nServer Management is running: https://192.168.1.10\n"


def test_restart_shows_details_only_on_failure(box):
    (box.dir / "broken").touch(); (box.dir / "dockerfail").touch()
    rc, out, _ = box("restart.sh")
    assert rc == 1 and "✗ Restarting the dashboard failed\n    log line: port already in use" in out and "    daemon broken" in out
    assert "Server Management is running" not in out and "install.sh" in out


def test_stop(box):
    rc, out, calls = box("stop.sh")
    assert rc == 0 and out == "✓ Dashboard stopped\n✓ Web server stopped\n\nServer Management is stopped.\nStart again: sudo ./restart.sh\n"
    assert "disable" not in calls and "SIGKILL" not in calls
    rc, out, calls = box("stop.sh", "--disable")
    assert rc == 0 and "systemctl disable server-management" in calls and "at boot again: sudo ./install.sh" in out


def test_stop_names_a_foreign_program_on_the_port(box):
    (box.dir / "ss").write_text('LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=4194304,fd=6))\n')
    rc, out, _ = box("stop.sh")
    assert rc == 1 and "Port 80 is still used by another program: nginx (PID 4194304)" in out


def test_stop_kills_a_hanging_service(box):
    (box.dir / "slow").write_text("500")
    rc, _, calls = box("stop.sh")
    assert rc == 0 and "systemctl kill --signal=SIGKILL server-management" in calls


def test_stop_never_kills_while_data_is_written(box):
    (box.dir / "slow").write_text("60")
    rc, out, calls = box("stop.sh", busy="Files are still being written")
    assert rc == 0 and "SIGKILL" not in calls and out.count("Files are still being written") == 1


@pytest.mark.parametrize("script", ["restart.sh", "stop.sh"])
def test_asks_before_cutting_off_a_transfer(box, script):
    for answer, goes_on in ((b"\n", False), (b"y\n", True)):
        master, slave = os.openpty()
        os.write(master, answer)
        rc, out, calls = box(script, writing="/srv/film.mp4", stdin=slave)
        os.close(slave); os.close(master)
        assert ("systemctl restart" in calls or "systemctl stop" in calls) is goes_on and ("Nothing was changed" in out) is not goes_on and rc == (0 if goes_on else 1)
    assert box(script, "--yes")[0] == 0


def test_finds_open_files_and_busy_drivers(tmp_path):
    for n in ("ntfs-3g", "python3-writer"):
        shutil.copy(shutil.which("bash"), tmp_path / n)
    target = tmp_path / "film.mp4"
    with open(target, "wb") as w, open(ROOT / "README.md", "rb") as r:
        driver = subprocess.Popen([tmp_path / "ntfs-3g", "-c", "read x"], stdin=subprocess.PIPE)
        writer = subprocess.Popen([tmp_path / "python3-writer", "-c", "read x"], stdin=subprocess.PIPE, pass_fds=(w.fileno(), r.fileno()), stdout=subprocess.DEVNULL)
    try:
        def call(fn, pid):  # the stand-ins are copies of bash that wait for input
            return subprocess.run(["bash", "-c", f'PROJECT=x; . "{ROOT}/installer/common.sh"; svc_pids() {{ echo {pid}; }}; {fn}'], capture_output=True, text=True).stdout.strip()
        assert call("writing", writer.pid) == str(target) and call("writing", driver.pid) == ""
        assert "don't unplug" in call("busy_job", driver.pid) and call("busy_job", writer.pid) == ""
    finally:
        driver.kill(); writer.kill(); driver.wait(); writer.wait()


def test_status(box):
    rc, out, calls = box("stop.sh", "--status")
    assert rc == 0 and re.search(r"Dashboard +running\nWeb server +running\nVS Code Tunnel +not set up\nStarts at boot +yes\nAddress +https://192.168.1.10\n$", out), out
    assert box("restart.sh", "--status")[1] == out and "stop --no-block" not in calls
    box("stop.sh")
    assert re.search(r"Dashboard +stopped\nWeb server +stopped\n", box("stop.sh", "--status")[1])
