from unittest.mock import patch

from fastapi import UploadFile

from app.api import routes
from app.models import Product, ProductVariant
from test_full_demo_acceptance import demo_db


def test_keyword_catalog_only_materializes_matching_products(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db = demo_db["db"]
    db.add_all([
        Product(id=2, shop_id=1, name="Hoa mẫu khác", base_price=20000, status="ACTIVE"),
        Product(id=3, shop_id=1, name="Mẫu Đỗ Quyên", base_price=50000, status="ACTIVE"),
        Product(id=4, shop_id=1, name="Mẫu Đỗ Quyên đã ẩn", base_price=50000, status="HIDDEN"),
        ProductVariant(id=3, product_id=3, name="Tiêu chuẩn", price=55000, stock_quantity=8),
    ])
    db.commit()
    db.expunge_all()
    with patch.object(db, "scalars", wraps=db.scalars) as product_query:
        result = routes.products("do quyen", shop_id=1, db=db)
        hydrated = product_query.call_args.args[0].compile().params
        assert any(isinstance(value, list) and value == [3] for value in hydrated.values()), hydrated
    assert [product.id for product in result] == [3]
    assert result[0].variants[0].stock_quantity == 8
    assert [product.id for product in routes.products("Đỗ Quyên", db=db)] == [3]


def test_upload_budget_counts_streamed_chunks_before_handler(monkeypatch):
    import asyncio

    from fastapi import FastAPI, File
    from app import upload_limits

    monkeypatch.setattr(upload_limits.settings, "app_env", "commercial_live")
    monkeypatch.setattr(upload_limits, "upload_limit", lambda _: (512, True))
    app = FastAPI()
    app.add_middleware(upload_limits.CommercialUploadLimit)
    received = []

    @app.post("/upload")
    async def accepted(file: UploadFile = File(...)):
        received.append(await file.read())
        return {"accepted": True}

    async def send_upload(parts, length=None):
        headers = [(b"content-type", b"multipart/form-data; boundary=fixture-boundary")]
        if length is not None:
            headers.append((b"content-length", str(length).encode()))
        pending = iter(enumerate(parts))
        responses = []

        async def receive():
            entry = next(pending, None)
            if entry is None:
                return {"type": "http.disconnect"}
            index, body = entry
            return {"type": "http.request", "body": body, "more_body": index < len(parts) - 1}

        async def send(message):
            responses.append(message)

        await app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": "/upload", "query_string": b"",
            "root_path": "", "headers": headers, "client": ("127.0.0.1", 10000), "server": ("fixture", 80),
        }, receive, send)
        return responses[0]

    async def exercise():
        start = (b'--fixture-boundary\r\n'
                 b'Content-Disposition: form-data; name="file"; filename="fixture.bin"\r\n\r\n')
        end = b"\r\n--fixture-boundary--\r\n"
        small = start + b"test" + end
        good = await send_upload([small], len(small))
        declared = await send_upload([], 600)
        streamed = await send_upload([start, *([b"a" * 128] * 7), end])
        assert good["status"] == 200
        assert declared["status"] == streamed["status"] == 413
        assert (b"cache-control", b"no-store") in streamed["headers"]
        assert received == [b"test"]

    asyncio.run(exercise())


def test_commercial_validation_omits_rejected_input(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fastapi.exceptions import RequestValidationError
    from app.main import validation_error

    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    request = SimpleNamespace(url=SimpleNamespace(path="/api/v1/drivers/wallet/withdrawals"))
    error = RequestValidationError([{"type": "int_parsing", "loc": ("body", "amount"),
                                    "msg": "Invalid integer", "input": "fixture-private-input"}])
    response = asyncio.run(validation_error(request, error))
    assert response.status_code == 422
    assert b"fixture-private-input" not in response.body
