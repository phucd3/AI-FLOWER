import asyncio

from app.services.realtime_service import DeliveryStreamManager


class FakeWebSocket:
    def __init__(self):
        self.accepted = False
        self.messages = []

    async def accept(self, **kwargs):
        self.accepted = True
        self.subprotocol = kwargs.get("subprotocol")

    async def send_json(self, payload):
        self.messages.append(payload)

    async def close(self, code):
        self.close_code = code


def test_delivery_stream_manager_connects_sends_and_disconnects():
    async def scenario():
        manager = DeliveryStreamManager()
        socket = FakeWebSocket()
        await manager.connect(42, socket, {7})
        assert socket.accepted and socket.subprotocol == "flowerai"
        denied_payload = {"type": "delivery.location.updated", "order_id": 42, "delivery_id": 8}
        allowed_payload = {"type": "delivery.location.updated", "order_id": 42, "delivery_id": 7}
        await manager._broadcast(42, denied_payload)
        await manager._broadcast(42, allowed_payload)
        assert socket.messages == [allowed_payload]
        await manager.disconnect(42, socket)
        assert 42 not in manager._connections

    asyncio.run(scenario())


def test_delivery_stream_rechecks_scope_and_rejects_revoked_session_before_send():
    async def scenario():
        manager = DeliveryStreamManager()
        socket = FakeWebSocket()
        current = {7}
        def scope():
            if current is None:
                from fastapi import HTTPException
                raise HTTPException(401)
            return current
        await manager.connect(42, socket, {7}, scope)
        first = {"delivery_id": 7}
        await manager._broadcast(42, first)
        current = {8}
        await manager._broadcast(42, first)
        current = None
        await manager._broadcast(42, {"delivery_id": 8})
        assert socket.messages == [first]
        assert socket.close_code == 4401 and 42 not in manager._connections
    asyncio.run(scenario())
