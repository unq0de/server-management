import asyncio, fcntl, json, os, pty, pwd, signal, struct, subprocess, termios, time
from urllib.parse import urlparse
from fastapi import APIRouter, HTTPException, WebSocket
from .core import COOKIE, RANK, audit, user_from_token

r = APIRouter()


def _winsize(fd, rows, cols):
    rows, cols = max(1, min(int(rows), 500)), max(1, min(int(cols), 500))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _tty_setup():
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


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
    await ws.accept()

    # PTY + Shell als aktueller User (dashboard), nie root, mit sauberer Umgebung (ohne Secrets)
    pw = pwd.getpwuid(os.getuid())
    env = {"TERM": "xterm-256color", "LANG": "C.UTF-8", "HOME": pw.pw_dir, "USER": pw.pw_name,
           "LOGNAME": pw.pw_name, "SHELL": pw.pw_shell,
           "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
    master, slave = pty.openpty()
    _winsize(master, 24, 80)
    proc = subprocess.Popen([pw.pw_shell, "-l"], stdin=slave, stdout=slave, stderr=slave, env=env,
                            cwd=pw.pw_dir if os.path.isdir(pw.pw_dir) else "/", close_fds=True,
                            start_new_session=True, preexec_fn=_tty_setup)
    os.close(slave)
    os.set_blocking(master, False)
    audit(user["username"], "shell", "gestartet", f"IP {ip}")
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
        try:
            os.killpg(proc.pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        try:
            await asyncio.to_thread(proc.wait, 2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await asyncio.to_thread(proc.wait)
        os.close(master)
        audit(user["username"], "shell", "beendet", f"Dauer {int(time.time() - started)} s, IP {ip}")
        try:
            await ws.close()
        except Exception:
            pass
