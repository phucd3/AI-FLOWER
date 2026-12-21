"""Protect delivery WebSockets with the isolated TEST gateway session lifecycle."""
import asyncio
import contextlib
import http.client
from http.cookies import CookieError, SimpleCookie
import re

from starlette.responses import Response
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

HOST = "test.aiflower.id.vn"
ORIGIN = f"https://{HOST}"
GATE_COOKIE = "__Host-FlowerTestGate"
APP_COOKIE = "__Host-ai_flower_session"
PROTOCOL = "flowerai"
STREAM = re.compile(r"/api/v1/orders/[0-9]{1,19}/delivery/stream/?")
CAPACITY = asyncio.Semaphore(24)
VERIFY_INTERVAL = 1.0
IO_TIMEOUT = 2.0


class Upstream(connect):
    def process_redirect(self, error):
        return error


def extract_cookies(socket):
    try:
        cookies = SimpleCookie(socket.headers.get("cookie", ""))
        gate = cookies[GATE_COOKIE].coded_value
        app = cookies[APP_COOKIE].coded_value if APP_COOKIE in cookies else ""
        # Gateway and application cookies are independent credentials.
        return f"{GATE_COOKIE}={gate}", f"{APP_COOKIE}={app}" if app else ""
    except (KeyError, CookieError):
        return "", ""


def verify_gate(cookie):
    connection = http.client.HTTPConnection("auth", 8088, timeout=IO_TIMEOUT)
    try:
        connection.request("GET", "/internal/verify", headers={"Cookie": cookie})
        return connection.getresponse().status == 204
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


async def gate_valid(cookie):
    try:
        return await asyncio.wait_for(asyncio.to_thread(verify_gate, cookie), IO_TIMEOUT)
    except TimeoutError:
        return False


async def monitor_gate(cookie):
    while True:
        await asyncio.sleep(VERIFY_INTERVAL)
        if not await gate_valid(cookie):
            return 4401


async def relay_events(socket, upstream, gate):
    try:
        async for message in upstream:
            if not await gate_valid(gate):
                return 4401
            if not isinstance(message, str):
                return 1003
            await asyncio.wait_for(socket.send_text(message), IO_TIMEOUT)
    except ConnectionClosed as error:
        code = error.rcvd.code if error.rcvd else 1011
        return code if code in {4401, 4403, 4409} else 1011
    except (TimeoutError, WebSocketDisconnect):
        return 1011
    return 1000


async def await_client_disconnect(socket):
    while (await socket.receive())["type"] != "websocket.disconnect":
        # This stream is read-only. No application data is sent upstream.
        pass
    return None


async def bridge(socket, upstream, gate):
    await socket.accept(subprotocol=PROTOCOL)
    tasks = [
        asyncio.create_task(monitor_gate(gate)),
        asyncio.create_task(relay_events(socket, upstream, gate)),
        asyncio.create_task(await_client_disconnect(socket)),
    ]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if tasks[-1] not in done:
            # Logout/expiry wins over a concurrent upstream close.
            reason = next(task.result() for task in tasks if task in done)
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                await socket.close(code=reason)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def deny(socket, status):
    await socket.send_denial_response(Response(status_code=status, headers={"Cache-Control": "private, no-store"}))


async def app(scope, receive, send):
    if scope["type"] == "http":
        await Response(status_code=404)(scope, receive, send)
        return

    socket = WebSocket(scope, receive, send)
    path = scope["path"]
    if not STREAM.fullmatch(path) or scope["query_string"]:
        await deny(socket, 404)
        return
    gate, application = extract_cookies(socket)
    if not gate:
        await deny(socket, 401)
        return
    if socket.headers.getlist("origin") != [ORIGIN] or scope["subprotocols"] != [PROTOCOL]:
        await deny(socket, 403)
        return
    if CAPACITY.locked():
        await deny(socket, 503)
        return

    async with CAPACITY:
        if not await gate_valid(gate):
            await deny(socket, 401)
            return
        if not application:
            await deny(socket, 403)
            return
        try:
            # The URI controls Host while the fixed Docker service controls the TCP destination.
            async with Upstream(
                f"ws://{HOST}:8080{path}", host="web", port=8080, proxy=None,
                origin=ORIGIN, subprotocols=[PROTOCOL], additional_headers={"Cookie": application},
                open_timeout=IO_TIMEOUT, close_timeout=IO_TIMEOUT, max_size=16_384,
                max_queue=4, compression=None,
            ) as upstream:
                if upstream.subprotocol != PROTOCOL:
                    await deny(socket, 503)
                    return
                # The gateway may revoke the session during the upstream handshake.
                if not await gate_valid(gate):
                    await deny(socket, 401)
                    return
                await bridge(socket, upstream, gate)
        except InvalidStatus as error:
            await deny(socket, 403 if error.response.status_code == 403 else 503)
        except (OSError, InvalidHandshake):
            await deny(socket, 503)
