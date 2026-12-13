import asyncio, fcntl, json, os, pty, pwd, re, signal, struct, subprocess, termios, threading, time
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, WebSocket
from .core import COOKIE, RANK, audit, require, user_from_token

r = APIRouter()
SU = os.environ.get("SM_SU_BIN", "/usr/bin/su")
# Wie eligible_users() in sm-share: normale Konten mit Login-Shell
MIN_UID, MAX_UID = 1000, 59999
NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
NO_LOGIN = {"nologin", "false", "sync", "halt", "shutdown", ""}


def service_account():
    return pwd.getpwuid(os.getuid())


def shell_users():
    """Konten für das Terminal. Nur ein eigener Dienstbenutzer (Systemkonto) öffnet die Shell ohne Passwort. Läuft der
    Dienst unter einem normalen Konto, fragt auch dieses: sonst käme jeder Dashboard-Admin ohne Passwort hinein."""
    out = sorted(u.pw_name for u in pwd.getpwall()
                 if MIN_UID <= u.pw_uid <= MAX_UID and NAME.match(u.pw_name) and os.path.basename(u.pw_shell) not in NO_LOGIN)
    users = [{"name": n, "password": True} for n in dict.fromkeys(out)]
    svc = service_account()
    if svc.pw_uid < MIN_UID:
        users.append({"name": svc.pw_name, "password": False})
    return users


@r.get("/api/shell/users")
def get_shell_users(user=Depends(require("admin"))):
    return {"users": shell_users()}


def _winsize(fd, rows, cols):
    rows, cols = max(1, min(int(rows), 500)), max(1, min(int(cols), 500))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _tty_setup():
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def end_session(proc, username, target, ip, started):
    """Beendet die Shell, nachdem ihr Terminal geschlossen wurde. Nach "su" gehören die Prozesse einem anderen Benutzer,
    Signale sind dann verboten; es bleibt das SIGHUP des Kernels, wie bei einer getrennten SSH-Verbindung."""
    for sig in (signal.SIGHUP, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(2)
            break
        except subprocess.TimeoutExpired:
            continue
    audit(username, "shell", "beendet", f"Linux-Benutzer {target}, Dauer {int(time.time() - started)} s, IP {ip}")
    proc.wait()  # falls ein Programm SIGHUP ignoriert: später aufräumen


@r.websocket("/ws/shell")
async def shell(ws: WebSocket):
    ip = ws.client.host if ws.client else "?"
    # Auth + Rolle VOR dem Start der Shell (Rolle frisch aus der DB)
    try:
        user = user_from_token(ws.cookies.get(COOKIE))
    except HTTPException:
        await ws.close(code=4401)
        return
    if RANK[user["role"]] < RANK["admin"]:
        audit(user["username"], "shell", "abgelehnt", f"Rolle {user['role']}, IP {ip}")
        await ws.close(code=4403)
        return
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host"):
        audit(user["username"], "shell", "abgelehnt", f"Origin {origin}, IP {ip}")
        await ws.close(code=4403)
        return
    target = ws.query_params.get("user") or ""
    account = next((u for u in shell_users() if u["name"] == target), None)
    if not account:
        audit(user["username"], "shell", "abgelehnt", f"Linux-Benutzer {target[:40]!r}, IP {ip}")
        await ws.close(code=4403)
        return
    await ws.accept()

    # PTY mit sauberer Umgebung (ohne Secrets): die Shell des Dienstbenutzers oder "su", das selbst nach dem Passwort fragt
    pw = service_account()
    cmd = [SU, "-l", target] if account["password"] else [pw.pw_shell, "-l"]
    env = {"TERM": "xterm-256color", "LANG": "C.UTF-8", "HOME": pw.pw_dir, "USER": pw.pw_name,
           "LOGNAME": pw.pw_name, "SHELL": pw.pw_shell,
           "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
    master, slave = pty.openpty()
    _winsize(master, 24, 80)
    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, env=env,
                            cwd=pw.pw_dir if os.path.isdir(pw.pw_dir) else "/", close_fds=True,
                            start_new_session=True, preexec_fn=_tty_setup)
    os.close(slave)
    os.set_blocking(master, False)
    audit(user["username"], "shell", "gestartet", f"Linux-Benutzer {target}, IP {ip}")
    started = time.time()

    loop, q = asyncio.get_running_loop(), asyncio.Queue()

    def on_readable():
        try:
            data = os.read(master, 65536)
        except OSError:
            data = b""
        if data:
            q.put_nowait(data)
        else:
            loop.remove_reader(master)
            q.put_nowait(None)

    loop.add_reader(master, on_readable)

    async def sender():
        while (data := await q.get()) is not None:
            await ws.send_bytes(data)

    async def receiver():
        while True:
            try:
                msg = json.loads(await ws.receive_text())
                if msg.get("t") == "i":
                    os.write(master, str(msg["d"])[:65536].encode())
                elif msg.get("t") == "r":
                    _winsize(master, msg["rows"], msg["cols"])
            except (ValueError, KeyError, TypeError, AttributeError, BlockingIOError):
                continue

    token = ws.cookies.get(COOKIE)

    async def watchdog():
        while True:
            await asyncio.sleep(30)
            try:
                u = await asyncio.to_thread(user_from_token, token)
            except HTTPException:
                await ws.close(code=4401)
                return
            if RANK[u["role"]] < RANK["admin"]:
                await ws.close(code=4403)
                return

    tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver()), asyncio.create_task(watchdog())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        loop.remove_reader(master)
        os.close(master)
        # Eigener Thread: muss auch fertig werden, wenn diese Verbindung hier abgebrochen wird
        threading.Thread(target=end_session, args=(proc, user["username"], target, ip, started), daemon=True).start()
        try:
            await ws.close()
        except Exception:
            pass
