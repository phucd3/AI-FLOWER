"""Commercial demo policy at the API boundary."""

from sqlalchemy.exc import DBAPIError
from starlette.responses import JSONResponse

from app.academic_limits import WEBHOOKS
from app.config import settings
from app.database import demo_read_transaction


SESSION_ACTIONS = {"/api/v1/auth/login", "/api/v1/auth/logout"}
READ_ONLY_POSTS = {"/api/v1/admin/payments/payos/lookup"}
NON_DEMO_READS = {
    "/api/v1/delivery-estimate",
    "/api/v1/delivery-quote",
}
MESSAGE = "Chế độ trình diễn chỉ cho phép xem dữ liệu. Thao tác chưa được thực hiện."


class DemoReadOnlyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not settings.demo_read_only or scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # Tracking falls back to the authorized HTTP projection.
            await send({"type": "websocket.close", "code": 1013})
            return
        path = scope["path"].rstrip("/")
        method = scope["method"]
        if path in WEBHOOKS:
            response = JSONResponse({"detail": MESSAGE}, status_code=503, headers={"Retry-After": "60"})
        elif method == "OPTIONS" or (method == "POST" and path in SESSION_ACTIONS):
            await self.app(scope, receive, send)
            return
        elif ((method not in {"GET", "HEAD"} and not (method == "POST" and path in READ_ONLY_POSTS)) or path in NON_DEMO_READS
              or (path.startswith("/api/v1/auth/social/") and path.endswith("/callback"))):
            response = JSONResponse({"detail": MESSAGE}, status_code=403)
        else:
            token = demo_read_transaction.set(True)
            try:
                await self.app(scope, receive, send)
                return
            except DBAPIError as error:
                if getattr(error.orig, "sqlstate", None) != "25006":
                    raise
                response = JSONResponse({"detail": MESSAGE}, status_code=403)
            finally:
                demo_read_transaction.reset(token)
        await response(scope, receive, send)
