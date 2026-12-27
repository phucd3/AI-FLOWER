"""Disposable PostgreSQL TEST. Run as a script in an internal Docker network, never on a shared database."""

import json
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import uvicorn
from fastapi import FastAPI, HTTPException
from sqlalchemy import func, select, text

from app.api import routes
from app.auth import ACADEMIC_SESSION, create_token
from app.config import settings
from app.database import Base, SessionLocal, engine
from app.models import (
    FinancialCase, InventoryBatch, Order, OrderItem, Product, ProductVariant, Seller, SellerOrder,
    Shop, User, Voucher, VoucherRedemption,
)
from app.services.inventory_service import InventoryReservationError, business_date, reserve_variant_stock


def record(case, **results):
    print(json.dumps(dict(case=case, **results)), flush=True)


def bootstrap():
    nonce = os.environ["VOUCHER_TEST_ID"]
    url = engine.url
    if (not __debug__ or not re.fullmatch("[0-9a-f]{16}", nonce)
            or settings.app_env != "integration-test" or engine.dialect.name != "postgresql"
            or url.host != "fixture-pg" or url.port != 5432 or url.query
            or url.username != "fixture_" + nonce or url.database != "voucher_test_" + nonce):
        raise RuntimeError("Requires a dedicated disposable TEST pair")
    with engine.connect() as conn:
        actual = conn.exec_driver_sql("SELECT current_database(),current_user,current_schema(),"
                                      "host(inet_server_addr()),current_setting('server_version')").one()
        assert actual[:4] == (url.database, url.username, "public", socket.gethostbyname(url.host))
        assert not conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
        record("isolated_empty_database", version=actual[-1])
    core = [table for table in Base.metadata.sorted_tables if not table.name.startswith("crm_")]
    Base.metadata.create_all(engine, tables=core)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("CREATE ROLE flower_commercial_api NOLOGIN")
        for name in ("20261201_crm_core", "20261202_crm_policy_history", "20261204_commercial_loyalty_lots",
                     "20261205_commercial_loyalty_checkout", "20261203_commercial_voucher_terms",
                     "20261204_commercial_voucher_funding",
                     "20261205_commercial_voucher_approvals"):
            conn.exec_driver_sql((Path("migrations") / f"{name}.up.sql").read_text(encoding="utf-8"))
    with SessionLocal.begin() as db:
        for n, role in enumerate(("SELLER", "SELLER", "CUSTOMER", "CUSTOMER", "ADMIN", "DRIVER"), 1):
            db.add(User(id=n, role=role, status="ACTIVE", email=f"user{n}@example.test",
                        full_name=f"Fixture {n}", password_hash="unused"))
        db.flush()
        for n in (1, 2):
            db.add(Seller(id=n, user_id=n, business_name=f"Fixture {n}"))
            db.flush()
            db.add(Shop(id=n, seller_id=n, name=f"Fixture {n}", status="ACTIVE"))
            db.flush()
            db.add(Product(id=n, shop_id=n, name=f"Bouquet {n}", base_price=100000, status="ACTIVE"))
        db.flush()
        for sku, product in enumerate((1, 2, 1, 1, 1), 1):
            db.add(ProductVariant(id=sku, product_id=product, name=f"SKU {sku}", price=100000,
                                  stock_quantity={4: 1, 5: 0}.get(sku, 8), is_active=True))
        db.flush()
        for index, days in enumerate((5, 2, -1), 1):
            db.add(InventoryBatch(variant_id=5, batch_code=f"LOT-{index}", quantity=1,
                                  available_quantity=1, expires_at=business_date() + timedelta(days=days)))
        return {n: create_token(db.get(User, n)) for n in range(1, 7)}


def api(tokens, origin):
    def post(actor, code, expected, **values):
        body = dict(code=code, name="TEST voucher", scope="SHOP", shop_id=1, funded_by="SELLER",
                    budget_vnd=80000, discount_type="FIXED", discount_value=20000)
        body.update(values)
        if "input_code" in body:
            body["code"] = body.pop("input_code")
        lookup_code = body["code"].strip().upper()
        with SessionLocal() as db:
            count = db.scalar(select(func.count(Voucher.id)))
        headers = {"Content-Type": "application/json"}
        if actor:
            headers["Cookie"] = f"{ACADEMIC_SESSION}={tokens[actor]}"
        try:
            response = urlopen(Request(origin + "/api/v1/vouchers", json.dumps(body).encode(), headers), timeout=8)
        except HTTPError as exc:
            response = exc
        with response:
            actual = response.status
            record(code, expected=expected, http=actual)
            data = json.load(response) if response.headers.get_content_type() == "application/json" else None
        assert actual == expected, (code, actual)
        if actual != 201:
            with SessionLocal() as db:
                assert db.scalar(select(func.count(Voucher.id))) == count
                if "\x00" not in lookup_code:
                    assert db.scalar(select(Voucher.id).where(Voucher.code == lookup_code)) is None
        return data

    post(None, "GUEST", 401)
    post(3, "BUYER", 403)
    post(6, "DRIVER", 403)
    post(2, "OTHER-SELLER", 403)
    post(1, "OTHER-PRODUCT", 422, product_ids=[2])
    post(1, "OTHER-SKU", 422, variant_ids=[2])
    post(1, "ABSENT-SKU", 422, variant_ids=[999])
    post(1, "DUPLICATE", 422, product_ids=[1, 1])
    post(1, "SELLER-PLATFORM", 403, scope="PLATFORM", shop_id=None, funded_by="PLATFORM")
    post(1, "SELLER-COFUNDED", 403, funded_by="CO_FUNDED")
    for name, value in (("NEGATIVE", -1), ("ZERO", 0), ("TEXT", "bad"), ("NONFINITE", "NaN"),
                        ("OVERFLOW", "10000000000")):
        post(1, name, 422, discount_value=value)
    post(1, "OVER-PERCENT", 422, discount_type="PERCENTAGE", discount_value="100.01")
    post(1, "ZERO-WIDTH-NAME", 422, name="\u200b\u200b")
    post(1, "BAD-QUOTA", 422, usage_limit=1, per_customer_limit=2)
    post(1, "BAD-BUDGET", 422, budget_vnd="1.5")
    post(1, "TIME-RANGE", 422, starts_at="2026-12-10T00:00:00Z", ends_at="2026-12-09T00:00:00Z")
    now = datetime.now(timezone.utc)
    post(1, "EXPIRED", 201, ends_at=(now - timedelta(days=1)).isoformat())
    post(1, "FUTURE", 201, starts_at=(now + timedelta(days=1)).isoformat())
    post(1, "DISABLED", 201, is_active=False)
    pending = post(5, "GLOBAL", 201, scope="PLATFORM", shop_id=None, funded_by="PLATFORM")
    assert pending["is_active"] is False
    post(1, "LIMITED", 201, variant_ids=[1], usage_limit=1)
    post(1, "BUDGET", 201, budget_vnd=20000)
    post(1, "PERSONAL", 201, usage_limit=2)
    post(1, "ROLLBACK", 201, usage_limit=1, budget_vnd=20000)
    post(1, "REFUND", 201, variant_ids=[1], budget_vnd=20000)
    post(1, "RFM-UNAPPROVED", 409, target_segment="NEW")
    with SessionLocal.begin() as db:
        rfm = dict(new_order_count=1, returning_order_count_min=2, loyal_order_count_min=5,
                   loyal_window_days=180, vip_spend_min_vnd=5000000, vip_window_days=365,
                   at_risk_days=90, inactive_days=180)
        db.execute(text("""INSERT INTO crm_policy_versions
            (policy_type, version, status, policy_json, created_by, approved_by, approved_at)
            VALUES ('RFM',1,'APPROVED',CAST(:rfm AS jsonb),5,5,CURRENT_TIMESTAMP)"""), {"rfm": json.dumps(rfm)})
    post(1, "RFM-NEW", 201, target_segment="NEW")
    post(1, "RFM-POTENTIAL", 201, target_segment="POTENTIAL")
    post(1, "EXPIRING", 201, ends_at=(now + timedelta(minutes=5)).isoformat())
    post(1, "UNION", 201, product_ids=[1], variant_ids=[1])
    post(1, "LIMITS", 201, budget_vnd=999999999999, discount_value="9999999999", usage_limit=2147483647)
    post(1, "INVALID-CAP", 422, max_discount=0)
    post(1, "INVALID-MIN", 422, min_subtotal=-1)
    post(1, "BUDGET-OVERFLOW", 422, budget_vnd=1000000000000)
    post(1, "MONEY-BOOL", 422, discount_value=True)
    post(1, "PRODUCT", 201, product_ids=[1], discount_type="PERCENTAGE",
         discount_value="12.50", max_discount=20000, min_subtotal=100000)
    post(1, "FULL", 201, discount_type="PERCENTAGE", discount_value=100, budget_vnd=100000)
    post(1, "FIXED-FRACTIONAL-WRITE", 422, discount_value="1000.75", budget_vnd=1000)
    legacy = post(1, "LEGACY", 201, discount_value=1000, budget_vnd=1000)
    with SessionLocal.begin() as db:
        # Represent a historical row created before new integer VND validation.
        db.get(Voucher, legacy["id"]).discount_value = Decimal("1000.75")
    mismatches = []
    for name, value in (("usage_limit", True), ("per_customer_limit", True), ("shop_id", True),
                        ("usage_limit", "2"), ("is_active", 1), ("discount_value", "1e3"),
                        ("max_discount", "1e4"), ("min_subtotal", "1e5"),
                        ("variant_ids", [2147483648]), ("product_ids", [2147483648]), ("shop_id", 2147483648)):
        code = "STRICT-" + name.upper() + "-" + type(value).__name__.upper()
        try:
            post(1, code, 422, **{name: value})
        except AssertionError:
            mismatches.append(code)
    for case, values in (("NUL-CODE", {"input_code": "AAA\x00BBB"}), ("NUL-NAME", {"name": "A\x00B"}),
                         ("ZERO-WIDTH-CODE", {"input_code": "A\u200bBC"}), ("CONTROL-NAME", {"name": "A\nB"})):
        try:
            post(1, case, 422, **values)
        except AssertionError:
            mismatches.append(case)
    assert not mismatches, mismatches
    post(1, "EXCESS", 201, discount_value=200000, budget_vnd=200000)
    assert post(1, "VIETNAMESE", 201, input_code="  mùa-hoa  ", name="Ưu đãi 10 🌼")["code"] == "MÙA-HOA"


def quote(db, code, buyer=3, lines=((1, 100000),), lock=False):
    items = []
    totals = {}
    for index, (sku, gross) in enumerate(lines, 1):
        variant = db.get(ProductVariant, sku)
        product = db.get(Product, variant.product_id)
        line = SimpleNamespace(id=index, product=product, product_id=product.id, variant_id=sku)
        items.append((line, Decimal(gross)))
        totals[product.shop_id] = totals.get(product.shop_id, Decimal(0)) + gross
    return routes._checkout_voucher(db, buyer, code, totals, lines=items, lock=lock)


def deny(status, fn):
    try:
        fn()
    except HTTPException as exc:
        assert exc.status_code == status
    else:
        raise AssertionError("expected rejection")


def preview():
    with SessionLocal() as db:
        for code in ("EXPIRED", "FUTURE", "DISABLED", "MISSING"):
            deny(400, lambda: quote(db, code))
        deny(409, lambda: quote(db, "GLOBAL"))
        deny(400, lambda: quote(db, "RFM-NEW"))
        assert quote(db, "RFM-POTENTIAL")[1] == 20000
        assert quote(db, "EXPIRING")[1] == 20000
        later = routes._legacy_utc_now() + timedelta(minutes=10)
        with patch.object(routes, "_legacy_utc_now", return_value=later):
            deny(400, lambda: quote(db, "EXPIRING", lock=True))
        for sku in (2, 3):
            deny(400, lambda: quote(db, "LIMITED", lines=[(sku, 100000)]))
        deny(400, lambda: quote(db, "PRODUCT", lines=[(1, 99999), (2, 100000)]))
        mixed = [(1, 100000), (2, 100000), (3, 100000)]
        for lock in (False, False, True):
            assert quote(db, " limited ", lines=mixed, lock=lock)[1:] == (20000, 100000, {1})
            assert quote(db, "PRODUCT", lines=mixed, lock=lock)[1:] == (20000, 200000, {1, 3})
            assert quote(db, "PRODUCT", lock=lock)[1:] == (12500, 100000, {1})
        # Characterize the current product OR SKU rule, without inventing a new scope.
        assert quote(db, "UNION", lines=mixed)[3] == {1, 3}
        items = [SimpleNamespace(id=i, product=db.get(Product, product)) for i, product in enumerate((1, 2, 1), 1)]
        for code, expected in (("LIMITED", {1: 20000}), ("PRODUCT", {1: 10000, 3: 10000})):
            _, discount, _, eligible = quote(db, code, lines=mixed)
            line_discounts, points = routes._checkout_discounts(
                db, 3, 0, items, {item.id: Decimal(100000) for item in items}, eligible, discount)
            assert line_discounts == expected and points.discount == 0
        assert quote(db, "LEGACY")[1] == 1000
        for code in ("FULL", "EXCESS"):
            _, amount, subtotal, _ = quote(db, code)
            assert amount == subtotal == 100000
            assert routes._checkout_total(subtotal, 5000, amount) == 5000
            deny(409, lambda: routes._checkout_total(subtotal, 0, amount))
            with patch.object(settings, "commercial_operational_guard_enabled", True):
                deny(409, lambda: routes._checkout_discounts(db, 3, 0, items[:1], {1: subtotal}, {1}, amount))
        assert db.scalar(select(func.sum(Voucher.used_count))) == 0
        assert db.scalar(select(func.count(VoucherRedemption.id))) == 0
        record("eligibility_preview_lock_consistency", consumed=0)


def transact(db, code, buyer):
    voucher, amount, subtotal, _ = quote(db, code, buyer, lock=True)
    allocation = {"calendar_id": None}
    reserve_variant_stock(db, 1, 1, allocation=allocation)
    total = routes._checkout_total(subtotal, 5000, amount)
    assert (subtotal, amount, total) == (100000, 20000, 85000)
    order = Order(customer_id=buyer, total_amount=total, discount_amount=amount, subtotal=subtotal,
                  delivery_fee=5000, voucher_code=code, shipping_address="Fixture", recipient_name="Fixture",
                  recipient_phone="0900000000", requested_delivery_date=business_date())
    db.add(order)
    db.flush()
    item = OrderItem(order_id=order.id, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                     product_name="Fixture", quantity=1, unit_price=subtotal, line_total=subtotal - amount,
                     inventory_reservation=allocation)
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=subtotal - amount)
    db.add_all([item, parcel])
    policy = routes.commercial_vouchers.funding_policy(db, voucher)
    routes.commercial_vouchers.snapshot_funding(db, voucher, [(item, subtotal, amount, 5, 0)], policy)
    voucher.used_count += 1
    db.add(VoucherRedemption(voucher_id=voucher.id, customer_id=buyer, order_id=order.id,
                             code=code, discount_amount=amount))
    db.flush()


def verify(code, count, stock):
    with SessionLocal() as db:
        assert db.scalar(select(ProductVariant.stock_quantity).where(ProductVariant.id == 1)) == stock
        assert db.scalar(select(Voucher.used_count).where(Voucher.code == code)) == count
        assert db.scalar(select(func.count(Order.id)).where(Order.voucher_code == code)) == count
        rows = db.execute(select(VoucherRedemption.customer_id, Order.customer_id,
                                 VoucherRedemption.discount_amount, Order.total_amount).join(
            Order, Order.id == VoucherRedemption.order_id).where(VoucherRedemption.code == code)).all()
        assert len(rows) == count
        assert all(a == b and discount == 20000 and total == 85000 for a, b, discount, total in rows)


def races():
    with SessionLocal() as db:
        transact(db, "ROLLBACK", 3)
        db.rollback()
    verify("ROLLBACK", 0, 8)
    record("rollback_after_flush", orders=0, stock=8, redemption=0)
    for i, (code, buyers, refusal) in enumerate(
            (("LIMITED", (3, 4), 400), ("BUDGET", (3, 4), 409), ("PERSONAL", (3, 3), 400)), 1):
        barrier = Barrier(2, timeout=8)

        def redeem(buyer):
            try:
                with SessionLocal.begin() as db:
                    db.execute(text("SET LOCAL lock_timeout = '6s'"))
                    assert quote(db, code, buyer)[1] == 20000
                    barrier.wait()
                    transact(db, code, buyer)
                return "COMMIT"
            except HTTPException as exc:
                assert exc.status_code == refusal
                return f"REJECT-{refusal}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(redeem, buyers)) == ["COMMIT", f"REJECT-{refusal}"]
        verify(code, 1, 8-i)
        record("race_" + code, committed=1, rejected=refusal, stock=8-i, redemption=1)


def reversal():
    with SessionLocal() as db:
        order = db.scalar(select(Order).where(Order.voucher_code == "LIMITED"))
        owner = db.get(User, order.customer_id)
        other = db.get(User, 7 - owner.id)
        deny(403, lambda: routes.cancel_order(order.id, user=other, db=db))
        assert routes.cancel_order(order.id, user=owner, db=db).status == "CANCELLED"
        deny(409, lambda: routes.cancel_order(order.id, user=owner, db=db))
    with SessionLocal() as db:
        assert db.get(ProductVariant, 1).stock_quantity == 6
        assert db.scalar(select(func.count(VoucherRedemption.id)).where(VoucherRedemption.code == "LIMITED")) == 0
        assert quote(db, "LIMITED")[0].used_count == 0
        assert db.scalar(text("SELECT COUNT(*) FROM commercial_voucher_item_funding WHERE terms->>'code'='LIMITED'")) == 1
        record("cancel_once", other=403, owner="CANCELLED", repeat=409, stock=6, used_count=0)

    # A pre-approved policy is part of the fixture. No approval endpoint or provider is involved.
    with SessionLocal.begin() as db:
        db.execute(text("""
            WITH draft AS (INSERT INTO commercial_voucher_funding_drafts
                (voucher_id,funded_by,platform_bps,commission_basis,refund_budget,created_by)
                SELECT id,'SELLER',0,'CUSTOMER_GOODS','PRORATE_VERIFIED_LINES',5
                FROM vouchers WHERE code='REFUND' RETURNING id)
            INSERT INTO commercial_voucher_funding_approvals (draft_id,approved_by) SELECT id,5 FROM draft
        """))
        transact(db, "REFUND", 3)
    with SessionLocal.begin() as db:
        voucher = db.scalar(select(Voucher).where(Voucher.code == "REFUND"))
        order = db.scalar(select(Order).where(Order.voucher_code == "REFUND").with_for_update())
        parcel = order.seller_orders[0]
        funding = routes.commercial_vouchers
        terms = db.scalar(text("SELECT terms FROM commercial_voucher_item_funding WHERE voucher_id=:id"),
                          {"id": voucher.id})
        assert terms["variant_ids"] == [1] and terms["funded_by"] == "SELLER" and terms["budget_vnd"] == 20000
        deny(409, lambda: quote(db, "REFUND", 4))
        for key, cash, freed in (("PART", 20000, 5000), ("FINAL", 60000, 15000)):
            case = FinancialCase(id=key, kind="REFUND", status="APPLIED", request_key=key, submitted_by=5,
                                 parcel_id=parcel.id, reason_code="TEST", evidence_ref="fixture", details={"goods": cash})
            db.add(case)
            db.flush()
            assert funding.preview_refund(db, parcel, case.details) == (0, freed)
            for _ in range(2):
                assert funding.record_refund(db, parcel, case) == 0
            if key == "PART":
                deny(409, lambda: quote(db, "REFUND", 4))
        assert quote(db, "REFUND", 4)[1] == 20000
        deny(400, lambda: quote(db, "REFUND", 3))
        assert db.execute(text("SELECT COUNT(*),SUM(goods_vnd),SUM(seller_vnd),SUM(platform_vnd) "
                               "FROM commercial_voucher_funding_refunds")).one() == (2, 80000, 20000, 0)
        assert voucher.used_count == 1
    record("partial_full_repeat", records=2, goods=80000, seller=20000, platform=0, used_count=1)


def inventory():
    gate = Barrier(2, timeout=8)

    def reserve(_):
        try:
            with SessionLocal.begin() as db:
                db.execute(text("SET LOCAL lock_timeout = '6s'"))
                cached = db.get(ProductVariant, 4)
                assert cached.stock_quantity == 1
                gate.wait()
                reserve_variant_stock(db, 4, 1)
            return "COMMIT"
        except InventoryReservationError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, (3, 4))) == ["COMMIT", "OUT_OF_STOCK"]
    with SessionLocal() as db:
        assert db.get(ProductVariant, 4).stock_quantity == 0
        allocation = {}
        reserve_variant_stock(db, 5, 1, business_date(), allocation=allocation)
        first = db.scalar(select(InventoryBatch).where(InventoryBatch.batch_code == "LOT-2"))
        assert allocation["lots"] == [{"batch_id": first.id, "quantity": 1}]
        try:
            reserve_variant_stock(db, 5, 2, business_date())
        except InventoryReservationError as exc:
            assert exc.code == "OUT_OF_STOCK"
            db.rollback()
        else:
            raise AssertionError("expired lot counted")
        assert list(db.scalars(select(InventoryBatch.available_quantity))) == [1, 1, 1]
    record("last_unit_and_fefo_rollback", committed=1, out_of_stock=1, remaining=0, lots=[1, 1, 1])


def main():
    tokens = bootstrap()
    base = dict(code="POLICY", name="Fixture", discount_type="FIXED", discount_value="1000")
    from app.schemas import VoucherCreateIn
    from pydantic import ValidationError

    for profile in ("integration-test", "academic_demo", "commercial_live"):
        with patch.object(settings, "app_env", profile):
            assert VoucherCreateIn(**base).discount_value == Decimal("1000")
            assert VoucherCreateIn(**(base | {"discount_type": "PERCENTAGE", "discount_value": "12.75"})).discount_value == Decimal("12.75")
            for invalid in ({"per_customer_limit": True}, {"shop_id": True, "scope": "SHOP"},
                            {"discount_value": "1e3"}, {"discount_value": "1000.75"}, {"is_active": 1}):
                try:
                    VoucherCreateIn(**(base | invalid))
                except ValidationError:
                    continue
                raise AssertionError((profile, invalid))
    record("schema_profiles", profiles=3, invalid_per_profile=5, whole_vnd=True, fractional_percent=True)
    # The same local policy fixture as test_full_demo_acceptance, scoped to this process.
    with patch.object(settings, "app_env", "commercial_live"):
        app = FastAPI()
        app.include_router(routes.router, prefix="/api/v1")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
            thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if server.started:
                        break
                    time.sleep(.02)
                assert server.started
                api(tokens, f"http://127.0.0.1:{sock.getsockname()[1]}")
            finally:
                server.should_exit = True
                thread.join(timeout=5)
        preview()
        races()
        reversal()
        inventory()


if __name__ == "__main__":
    main()
