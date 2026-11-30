import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from app.auth import SESSION_REPLACED

logger = logging.getLogger(__name__)


class DeliveryStreamManager:
    """In-process notification channel; REST polling remains the recovery path."""
    def __init__(self):
        self._connections = defaultdict(dict)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = asyncio.Lock()

    async def connect(self, order_id: int, websocket: WebSocket,
                      allowed_delivery_ids: set[int] | None = None,
                      current_scope: Callable | None = None) -> None:
        self._loop = asyncio.get_running_loop()
        await websocket.accept(subprotocol="flowerai")
        async with self._lock:
            self._connections[order_id][websocket] = (allowed_delivery_ids, current_scope)

    async def disconnect(self, order_id: int, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections[order_id].pop(websocket, None)
            if not self._connections[order_id]:
                self._connections.pop(order_id, None)

    async def _broadcast(self, order_id: int, payload: dict) -> None:
        async with self._lock:
            connections = tuple(self._connections.get(order_id, {}).items())
        stale = []
        delivery_id = payload.get("delivery_id")
        for socket, (allowed_ids, current_scope) in connections:
            try:
                if current_scope is not None:
                    allowed_ids = await asyncio.to_thread(current_scope)
                if allowed_ids is False:
                    await socket.close(code=4403)
                    stale.append(socket)
                    continue
                if allowed_ids is not None and delivery_id not in allowed_ids:
                    continue
                await socket.send_json(payload)
            except Exception as error:
                stale.append(socket)
                try:
                    replaced = isinstance(error, HTTPException) and error.detail == SESSION_REPLACED
                    await socket.close(code=4409 if replaced else 4401)
                except (OSError, RuntimeError, WebSocketDisconnect):
                    pass
        for socket in stale:
            await self.disconnect(order_id, socket)

    def publish(self, order_id: int, payload: dict) -> None:
        loop = self._loop
        if not loop or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(order_id, payload), loop)
        except RuntimeError:
            logger.debug("Delivery stream is shutting down")


delivery_streams = DeliveryStreamManager()
