"""Limit Commercial upload request bodies before the multipart parser spools files."""

import re

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse

from app.config import settings

_MIB = 1 << 20
_ENVELOPE = 1 << 20

_MULTIPART_LIMITS = (
    (re.compile(r"/api/v1/seller/product-image"), 5 * _MIB + _ENVELOPE),
    (re.compile(r"/api/v1/seller/product-video"), 30 * _MIB + _ENVELOPE),
    (re.compile(r"/api/v1/ai/image-search"), 8 * _MIB + _ENVELOPE),
    (re.compile(r"/api/v1/drivers/jobs/\d+/(photos|cod-advance|cod-collection|cod-advance-return-confirm)"),
     10 * _MIB + _ENVELOPE),
    (re.compile(r"/api/v1/seller/orders/\d+/cod-(collection/report|advance-return)"), 10 * _MIB + _ENVELOPE),
)
_REFUND = re.compile(r"/api/v1/admin/finance/reconciliation/[^/]+/decision")


def upload_limit(path):
    if path in {"/api/v1/catalog/image-search", "/api/v1/orders/mixed/voucher-preview",
                "/api/v1/orders/mixed/voucher-reservations", "/api/v1/orders/mixed/shipping-voucher-preview",
                "/api/v1/orders/mixed/shipping-voucher-holds"}:
        return 40 * 1024, False
    if _REFUND.fullmatch(path):
        return 3 * _MIB, False  # JSON base64 evidence, schema limit 2,800,000 chars.
    for pattern, limit in _MULTIPART_LIMITS:
        if pattern.fullmatch(path):
            return limit, True
    return None


class CommercialUploadLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not settings.commercial_live or scope["type"] != "http" or scope["method"] not in {"POST", "PATCH", "PUT"}:
            return await self.app(scope, receive, send)
        rule = upload_limit(scope["path"].rstrip("/"))
        if rule is None:
            return await self.app(scope, receive, send)
        maximum, multipart_endpoint = rule

        response = JSONResponse({"detail": "Dung lượng yêu cầu vượt giới hạn."}, status_code=413,
                                headers={"Cache-Control": "no-store"})
        headers = Headers(scope=scope)
        length = headers.get("content-length")
        if length is not None and length.isascii() and length.isdecimal() and (
            len(length) > 9 or int(length) > maximum
        ):
            return await response(scope, receive, send)

        multipart = multipart_endpoint and headers.get("content-type", "").lower().startswith("multipart/form-data")
        received = 0
        exceeded = False

        async def limited_receive():
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > maximum:
                    exceeded = True
                    if multipart:
                        # MultiPartParser closes partially written temporary
                        # files on MultiPartException before returning the error.
                        raise MultiPartException("Request body exceeds limit")
                    raise HTTPException(status_code=413)
            return message

        async def limited_send(message):
            if not exceeded:
                await send(message)
            elif message["type"] == "http.response.start":
                await response(scope, receive, send)

        await self.app(scope, limited_receive, limited_send)
