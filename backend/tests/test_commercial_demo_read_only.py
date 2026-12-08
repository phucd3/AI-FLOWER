from datetime import timedelta

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

from app import academic_limits, database, main
from app.auth import hash_password
from app.config import settings
from app.demo_read_only import DemoReadOnlyMiddleware
from app.models import DeliveryJob, FinancialCase, Shop, User
from app.services import dispatch_cutoff
from test_dispatch_cutoff import NOW, cutoff_clock, pg_template, seed_order, sessions  # noqa: F401


ORIGIN = "https://pilot.flower.test"
PASSWORD = "password-for-disposable-demo"
HEADERS = {"Origin": ORIGIN, "X-Commercial-Proxy-Key": "disposable-proxy-fixture",
           "X-Academic-Client-Ip": "192.0.2.10"}
PROTECTED = ("wallets", "wallet_transactions", "product_variants", "orders", "seller_orders",
             "delivery_jobs", "delivery_events", "financial_cases", "shops", "external_payment_receipts")


@pytest.fixture
def demo(sessions, monkeypatch):
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("demo SQL isolation runs on disposable PostgreSQL")
    for key, value in {
        "commercial_demo_read_only": True, "commercial_proxy_secret": SecretStr(HEADERS["X-Commercial-Proxy-Key"]),
        "cors_frontend_origins": ORIGIN, "seller_finance_enabled": True, "financial_reconciliation_enabled": True,
        "financial_admin_user_ids": {4}, "commercial_checkout_enabled": True, "commercial_public_checkout_enabled": True,
    }.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(academic_limits, "SessionLocal", sessions)
    password = hash_password(PASSWORD)
    with sessions.begin() as db:
        db.execute(text("""CREATE TABLE academic_rate_buckets (
          scope text NOT NULL, subject text NOT NULL, window_end bigint NOT NULL, hits integer NOT NULL,
          PRIMARY KEY (scope, subject, window_end))
        """))
        # Base.metadata intentionally excludes the deployed provenance table.
        # Commercial catalog reads now verify sales against it; an empty table
        # keeps every unproven fixture order outside the verified sales count.
        db.execute(text("""CREATE TABLE commercial_order_origin (
          order_id integer PRIMARY KEY REFERENCES orders(id), data_mode text NOT NULL,
          source text NOT NULL, money_version smallint,
          CHECK ((data_mode='TEST' AND source='TEST') OR
                 (data_mode='LIVE' AND source IN ('LIVE_OWNER_PILOT','LIVE_CUSTOMER'))))
        """))
        for actor in range(1, 5):
            db.get(User, actor).password_hash = password
        assert db.get(Shop, 1).code is None
    return sessions


def digest(factory):
    with factory() as db:
        return {table: db.scalar(text(
            f"SELECT md5(coalesce(string_agg(to_jsonb(t)::text, '' ORDER BY to_jsonb(t)::text), '')) FROM {table} t"
        )) for table in PROTECTED}


def test_demo_rejects_direct_mutations_and_retries_callbacks(demo):
    with demo() as db:
        _, (job_id,) = seed_order(db, "PAYOS", offers=True)
        job = db.get(DeliveryJob, job_id)
        job.assigned_at = NOW - timedelta(minutes=60)
        db.add(FinancialCase(id="demo-fixture-six", parcel_id=job.delivery.seller_order_id, kind="REFUND",
                             status="PENDING", request_key="test-six", submitted_by=4, reason_code="CANNOT_DELIVER",
                             evidence_ref="fixture-ref", details={"cancel_unfulfilled": True}))
        db.commit()
    before = digest(demo)
    client = TestClient(main.api_app, base_url=ORIGIN, headers=HEADERS)
    for method, path in (
        ("POST", "/orders/checkout"), ("POST", "/wallet/fundings"),
        ("POST", "/wallet/topup"), ("POST", "/seller/finance/withdrawals"),
        ("POST", "/drivers/wallet/withdrawals"), ("POST", "/admin/finance/drivers/withdrawals/a/payos"),
        ("POST", "/admin/finance/settlements/6"), ("POST", "/admin/finance/reconciliation/a/decision"),
        ("POST", "/admin/cod-collection/reports/6/review"), ("POST", "/drivers/jobs/6/cod-collection"),
        ("POST", "/admin/delivery-jobs/6/assign"), ("POST", "/drivers/jobs/6/accept"),
        ("POST", "/seller/variants/6/batches"), ("PATCH", "/seller/products/6"),
        ("DELETE", "/seller/products/6"), ("GET", "/auth/social/google/callback"),
        ("POST", "/auth/social/google/start"), ("GET", "/delivery-quote"), ("POST", "/auth/register"),
    ):
        response = client.request(method, "/api/v1" + path, json={} if method not in {"GET", "HEAD"} else None)
        assert response.status_code == 403 and "Chế độ trình diễn" in response.json()["detail"], path
    callback = client.post("/api/v1/payments/payos/webhook", json={})
    assert callback.status_code == 503 and callback.headers["Retry-After"] == "60"
    with pytest.raises(WebSocketDisconnect) as rejected:
        with client.websocket_connect("/api/v1/orders/6/delivery/stream"):
            pytest.fail("Unexpected tracking socket")
    assert rejected.value.code == 1013
    bare = TestClient(main.api_app, base_url=ORIGIN)
    assert bare.post("/api/v1/orders/checkout", json={}).status_code == 403
    main._expire_driver_offers()
    main._cleanup_location_history()
    assert dispatch_cutoff.active_from() is None
    assert digest(demo) == before


def test_demo_login_reads_and_logout_keep_rbac_and_data(demo, monkeypatch):
    before = digest(demo)
    for name, role, endpoint, denied in (
        ("buyer", "CUSTOMER", "/wallet/me", "/admin/summary"),
        ("seller", "SELLER", "/seller/shop", "/admin/summary"),
        ("driver", "DRIVER", "/drivers/jobs", "/seller/shop"),
        ("admin", "ADMIN", "/admin/summary", "/seller/shop"),
    ):
        client = TestClient(main.api_app, base_url=ORIGIN, headers=HEADERS)
        assert client.post("/api/v1/auth/login", json={"username": f"cutoff-{name}@example.org", "password": PASSWORD}).status_code == 204
        assert client.get("/api/v1/auth/me").json()["role"] == role
        assert client.get("/api/v1/storefront-mode").json() == {"demo_read_only": True}
        products = client.get("/api/v1/products")
        assert products.status_code == 200
        assert all(product['sold_quantity'] == 0 for product in products.json())
        assert all(variant['sold_quantity'] == 0 for product in products.json() for variant in product['variants'])
        status = client.get("/api/v1" + endpoint)
        assert status.status_code == 200, endpoint
        assert client.get("/api/v1" + denied).status_code == 403
        lookup = client.post("/api/v1/admin/payments/payos/lookup", json={"kind": "code", "value": "AFD000000"})
        assert lookup.status_code == (200 if role == "ADMIN" else 403)
        if role == "ADMIN":
            assert lookup.json() == {"rows": [], "truncated": False}
        assert client.post("/api/v1/auth/logout").status_code == 204
        assert client.get("/api/v1/auth/me").status_code == 401
    assert digest(demo) == before
    monkeypatch.setattr(settings, "commercial_demo_read_only", False)
    client = TestClient(main.api_app, base_url=ORIGIN, headers=HEADERS)
    assert client.post("/api/v1/auth/login", json={"username": "cutoff-buyer@example.org", "password": PASSWORD}).status_code == 204
    # The W03 Commercial read contract does not provision a wallet on GET.
    wallet = client.get("/api/v1/wallet/me").json()
    assert wallet["id"] is None and wallet["is_active"] is False
    assert client.get("/api/v1/storefront-mode").json() == {"demo_read_only": False}
    assert digest(demo) == before


def test_get_mutation_is_rolled_back_by_postgres(demo):
    app = FastAPI()
    app.add_middleware(DemoReadOnlyMiddleware)

    @app.get("/test-unlisted-read")
    def probe(db=Depends(database.get_db)):
        db.execute(text("UPDATE product_variants SET stock_quantity=0"))
        db.commit()

    before = digest(demo)
    response = TestClient(app).get("/test-unlisted-read")
    assert response.status_code == 403
    assert digest(demo) == before
