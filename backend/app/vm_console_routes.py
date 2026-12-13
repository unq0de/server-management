import asyncio, re, time
from urllib.parse import urlparse
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from .core import COOKIE, RANK, audit, features, user_from_token
from .admin_routes import _call

r = APIRouter()
DOMAIN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,126}$")


@r.websocket("/ws/vm/{name}/vnc")
async def vm_console(ws: WebSocket, name: str):
    ip = ws.client.host if ws.client else "?"
    # Auth + Rolle + Origin, bevor irgendetwas verbunden wird (wie bei der Web-Shell)
    try:
        user = user_from_token(ws.cookies.get(COOKIE))
    except HTTPException:
        await ws.close(code=4401)
        return
    if not features().get("vms"):
        await ws.close(code=4404)
        return
    if RANK[user["role"]] < RANK["admin"]:
        audit(user["username"], "vm_console", "abgelehnt", f"Rolle {user['role']}, IP {ip}")
        await ws.close(code=4403)
        return
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host"):
        audit(user["username"], "vm_console", "abgelehnt", f"Origin {origin}, IP {ip}")
        await ws.close(code=4403)
        return
    if not DOMAIN.fullmatch(name):
        await ws.close(code=4404, reason="Ungültiger VM-Name")
        return

    try:
        data = await asyncio.to_thread(_call, "vms", "display", name, timeout=30)
    except HTTPException as e:
        await ws.close(code=4404, reason=str(e.detail)[:120])
        return
    port = data.get("port")
    if not data.get("ok") or not isinstance(port, int) or not 5900 <= port <= 65535:
        await ws.close(code=4404, reason=str(data.get("error") or "Keine VNC-Konsole")[:120])
        return
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        await ws.close(code=4404, reason="VNC-Konsole nicht erreichbar")
        return

    # noVNC erwartet (wie websockify) das Subprotokoll "binary", falls angeboten
    offered = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    await ws.accept(subprotocol="binary" if "binary" in offered else None)
    audit(user["username"], "vm_console", "gestartet", f"VM {name}, IP {ip}")
    started = time.time()

    async def to_vnc():
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                chunk = msg.get("bytes") or (msg.get("text") or "").encode()
                if chunk:
                    writer.write(chunk)
                    await writer.drain()
        except (WebSocketDisconnect, RuntimeError, OSError):
            return

    async def to_browser():
        try:
            while chunk := await reader.read(65536):
                await ws.send_bytes(chunk)
        except (WebSocketDisconnect, RuntimeError, OSError):
            return

    token = ws.cookies.get(COOKIE)

    async def watchdog():
        while True:
            await asyncio.sleep(30)
            try:
                u = await asyncio.to_thread(user_from_token, token)
            except HTTPException:
                return
            if RANK[u["role"]] < RANK["admin"]:
                return

    tasks = [asyncio.create_task(to_vnc()), asyncio.create_task(to_browser()), asyncio.create_task(watchdog())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        audit(user["username"], "vm_console", "beendet", f"VM {name}, Dauer {int(time.time() - started)} s, IP {ip}")
        try:
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            pass
