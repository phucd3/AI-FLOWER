import io

import pytest
from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers, MutableHeaders, UploadFile

from app.api.routes import seller_products, upload_product_image
from app.main import cors_allowed_origins
from app.models import User


def _cors():
    async def app(scope, receive, send):
        raise AssertionError("Preflight middleware must short-circuit")

    return CORSMiddleware(
        app,
        allow_origins=cors_allowed_origins("demo"),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def test_demo_origin_is_explicitly_allowed_with_credentials():
    middleware = _cors()
    assert middleware.allow_origins == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
    ]
    headers = MutableHeaders(raw=[])
    middleware.allow_explicit_origin(headers, "http://127.0.0.1:5174")
    assert headers["access-control-allow-origin"] == "http://127.0.0.1:5174"
    assert middleware.simple_headers["Access-Control-Allow-Credentials"] == "true"


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/v1/seller/products", "GET"),
        ("/api/v1/seller/product-image", "POST"),
    ],
)
def test_seller_route_preflight_succeeds(path, method):
    response = _cors().preflight_response(
        Headers(
            {
                "origin": "http://127.0.0.1:5174",
                "access-control-request-method": method,
                "access-control-request-headers": "authorization,content-type",
            }
        )
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5174"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_unapproved_origin_is_not_granted_cors_access():
    response = _cors().preflight_response(
        Headers(
            {
                "origin": "http://unapproved.example",
                "access-control-request-method": "GET",
            }
        )
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_customer_still_cannot_access_seller_product_or_image_routes():
    customer = User(
        id=1,
        full_name="Synthetic test user",
        email="test@example.invalid",
        password_hash="not-used",
        role="CUSTOMER",
    )
    with pytest.raises(HTTPException) as product_error:
        seller_products(user=customer, db=object())
    assert product_error.value.status_code == 403

    with pytest.raises(HTTPException) as image_error:
        upload_product_image(
            file=UploadFile(
                io.BytesIO(b"synthetic image payload"),
                filename="flower.png",
                headers={"content-type": "image/png"},
            ),
            user=customer,
        ).send(None)
    assert image_error.value.status_code == 403

@pytest.mark.parametrize("use_db", [True, False])
def test_readiness_returns_only_operational_status(monkeypatch, use_db):
    from contextlib import contextmanager
    import json
    from types import SimpleNamespace
    from sqlalchemy.exc import SQLAlchemyError
    from app import main

    @contextmanager
    def connect():
        if not use_db:
            raise SQLAlchemyError("connection details must stay private")
        yield SimpleNamespace(execute=lambda statement: SimpleNamespace(scalar_one=lambda: 1))

    monkeypatch.setattr(main, "engine", SimpleNamespace(connect=connect))
    reply = main.ready()
    assert reply.status_code == (200 if use_db else 503)
    assert json.loads(reply.body) == {"status": "ready" if use_db else "unavailable"}
    assert reply.headers["cache-control"] == "no-store"


def test_production_origins_are_explicit():
    assert cors_allowed_origins("production") == []
    assert cors_allowed_origins("prod", ["https://shop.example"]) == ["https://shop.example"]
    assert "http://localhost:5173" not in cors_allowed_origins("production", [])

@pytest.mark.parametrize("overrides", [
    {"database_url": "sqlite:///test.db"},
    {"road_distance_provider": "simulated_demo"},
    {"demo_otp_sink_enabled": True},
    {"cors_frontend_origins": "http://shop.example"},
    {"cors_frontend_origins": "https://shop.example/path"},
    {"cors_frontend_origins": "https://localhost"},
    {"cors_frontend_origins": "https://*.example"},
])
def test_production_settings_reject_development_configuration(overrides):
    from pydantic import ValidationError
    from app.config import Settings

    options = {"app_env": "production", "database_url": "postgresql+psycopg://runtime@db.example/flower"}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **(options | overrides))


def test_old_booking_environment_cannot_enable_an_outbound_provider(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("DELIVERY_PROVIDER", "grab")
    monkeypatch.setenv("GRAB_CLIENT_SECRET", "stale-test-fixture")
    options = Settings(_env_file=None, app_env="production", database_url="postgresql+psycopg://runtime@db.example/flower")
    assert not hasattr(options, "delivery_provider")
    assert not hasattr(options, "grab_client_secret")
