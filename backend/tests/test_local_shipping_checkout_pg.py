"""Domestic COD quote, reservation, Order and cancellation through HTTP on PostgreSQL."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import csv
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import select, text

from app.api import routes
from app.config import ParcelPricing, settings
from app.models import (CartItem, DeliveryJob, DriverEarning, DriverProfile, Order, Payment, Product, ProductVariant,
                        SellerOrder, User, Voucher)
from app.services import local_goods_vouchers, local_shipping_funding, seller_finance_service
from app.services.road_distance_service import SimulatedDemoRoadDistanceProvider
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_claims import claims
from test_external_finance import carrier_finance, confirmed
from test_external_lifecycle import lifecycle
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_local_shipping_funding_pg import proceeds
from test_marketplace_postgres_migrations import script
from test_mixed_voucher_reservations_pg import (admin_decision_windows, internal_params, mixed_voucher_target,
                                               shipping_order_target, shipping_voucher_target)


@pytest.fixture
def local_target(shipping_order_target, admin_decision_windows, monkeypatch):
    client, sessions, actor, body, _ = shipping_order_target
    client.app.include_router(routes.router, prefix="/api/v1")
    monkeypatch.setattr(settings, "driver_earning_rate", Decimal(".8"))
    monkeypatch.setattr(settings, "parcel_pricing", ParcelPricing(
        version="local-cod-oracle", max_mass_g=2000, max_length_mm=1000, max_width_mm=1000, max_height_mm=1000,
        volumetric_mm3_per_gram=100000, included_grams=700, step_grams=100, standard_step_fee_vnd=3, express_step_fee_vnd=5,
    ))
    with sessions.begin() as db:
        db.execute(text("GRANT SELECT ON public.commercial_provenance TO flower_commercial_api"))
        db.execute(text("GRANT UPDATE(status) ON public.driver_earnings TO flower_commercial_api"))
        for migration in ("a_local_shipping_funding", "b_local_shipping_vouchers",
                          "c_local_goods_vouchers", "d_local_shipping_settlement"):
            script(db, f"20261219_{migration}_test.up.sql")
        db.get(ProductVariant, 2).price = 500_000
        platform = db.scalar(select(Voucher).where(Voucher.code == "TEST-M2-FUND"))
        platform.discount_type, platform.discount_value, platform.min_subtotal, platform.usage_limit = "PERCENTAGE", 20, 450_000, 10
        db.add(Voucher(code="LOCAL-TEST-SHOP", name="Shop TEST", discount_type="PERCENTAGE", discount_value=10,
                       min_subtotal=500_000, scope="SHOP", shop_id=1, usage_limit=10, per_customer_limit=10))
    try:
        yield client, sessions, actor, body
    finally:
        # The enclosing catalog fixture verifies an empty, local, fixture-owned cluster before creating any schema.
        with sessions.begin() as db:
            db.execute(text("""
                DROP TRIGGER local_shipping_cod_accounting_required ON public.seller_settlements;
                DROP TRIGGER local_shipping_cod_settlement_immutable ON public.seller_settlements;
                DROP TRIGGER local_shipping_cod_driver_income_immutable ON public.driver_earnings;
                DROP TRIGGER local_shipping_funding_match_wallet_entry ON public.wallet_transactions;
                DROP TRIGGER local_shop_voucher_applied_refund ON public.financial_cases;
                DROP TABLE public.local_shipping_cod_accounting, public.local_shipping_cod_transfers;
                DROP TABLE public.local_shop_voucher_adjustments, public.local_shop_voucher_releases,
                    public.local_shop_voucher_items, public.local_shop_vouchers;
                DROP TABLE public.local_shipping_funding_events;
            """))
            migration_root = Path(__file__).resolve().parents[1] / "migrations"
            # Restore the shared view and issuer predicate before removing the fixture-owned tables.
            down = (migration_root / "20261219_b_local_shipping_vouchers_test.down.sql").read_text(encoding="utf-8")
            db.connection().exec_driver_sql(down[down.index("CREATE OR REPLACE VIEW"):down.rindex("COMMIT;")])
            db.execute(text("""
                DROP FUNCTION public.require_local_shipping_cod_accounting(), public.protect_local_shipping_cod_accounting(),
                    public.protect_local_shipping_cod_sources(),
                    public.guard_local_shipping_cod_accounting(), public.local_shipping_verified_cod_event(integer,integer,integer,text,integer,numeric),
                    public.guard_local_shop_voucher_release(), public.guard_local_shop_voucher(), public.preserve_local_shop_voucher(),
                    public.record_local_shop_voucher_refund(),
                    public.post_local_shipping_funding_event(), public.reject_local_shipping_funding_write(), public.require_local_shipping_funding_event();
            """))


@pytest.mark.parametrize(("source", "discount", "net", "journey"), [
    ("PLATFORM_FUNDED", 2_000, 7_003, "cancel"),
    ("SELLER_FUNDED", 9_003, 0, "cancel"),
    ("PLATFORM_FUNDED", 1_000, 8_003, "deliver"),
    ("SELLER_FUNDED", 9_003, 0, "deliver"),
    ("SELLER_FUNDED", 9_003, 0, "failed"),
    ("PLATFORM_FUNDED", 1_000, None, "free-line"),
])
def test_real_local_cod_three_vouchers_checkout_and_release(
        local_target, funded_checkout, source, discount, net, journey, tmp_path, monkeypatch):
    client, sessions, actor, body = local_target
    actor[0] = 2
    if journey == "free-line":
        with sessions.begin() as db:
            variant = db.get(ProductVariant, 1)
            variant.price, variant.shipping_method = 50_000, "BOTH"
            free_line = db.scalar(select(CartItem).where(CartItem.variant_id == 1))
            body = body | {"cart_item_ids": [free_line.id, *body["cart_item_ids"]]}
            shop_voucher = db.scalar(select(Voucher).where(Voucher.code == "LOCAL-TEST-SHOP"))
            shop_voucher.discount_type, shop_voucher.discount_value, shop_voucher.min_subtotal = "FIXED", 50_000, 50_000
            db.execute(text("""
                INSERT INTO commercial_voucher_terms(voucher_id,budget_vnd,enabled,funded_by,product_ids,variant_ids,policy_enabled)
                VALUES (:voucher,50000,false,'SELLER','[]','[1]',true)
            """), {"voucher": shop_voucher.id})
    params = internal_params(body) | {"payment_method": "COD"}
    freight_quote = client.get("/delivery-quote", params=params)
    assert freight_quote.status_code == 200, freight_quote.text
    gross_fee = int(Decimal(freight_quote.json()["total_fee"]))
    if net is None:
        net = gross_fee - discount
    else:
        assert gross_fee == 9_003
    now = datetime.now(timezone.utc)
    policy = {
        "code": "LOCAL-TEST-FREIGHT", "funding_source": source, "fulfillment": ["INTERNAL"], "shop_id": 1,
        "fixed_vnd": discount, "budget_vnd": discount, "usage_limit": 1, "per_customer_limit": 1,
        "starts_at": (now-timedelta(hours=1)).isoformat(), "ends_at": (now+timedelta(hours=1)).isoformat(),
    }
    if source == "PLATFORM_FUNDED":
        actor[0] = 1
        result, *_ = confirmed(funded_checkout, "/api/v1/admin/shipping-vouchers", policy)
    else:
        actor[0] = 3
        result = client.post("/seller/shipping-vouchers", json=policy)
    assert result.status_code == 201, result.text

    actor[0] = 2
    hold_id = str(uuid4())
    held = client.post("/orders/mixed/shipping-voucher-holds", json={
        "hold_id": hold_id, "voucher_code": policy["code"], "proofs": [freight_quote.json()["shipping_voucher_proof"]],
        "expected_discounts_vnd": {"1:INTERNAL": discount},
    })
    assert held.status_code == 201, held.text
    codes = {"voucher_code": "LOCAL-TEST-SHOP", "platform_voucher_code": "TEST-M2-FUND", "shipping_voucher_hold_id": hold_id}
    priced = client.get("/delivery-quote", params=params | codes)
    assert priced.status_code == 200, priced.text
    quote = priced.json()
    gross_goods, platform_discount = (550_000, 100_000) if journey == "free-line" else (500_000, 90_000)
    total = gross_goods - 50_000 - platform_discount + net
    assert Decimal(quote["total_amount"]) == total
    entitlement = (gross_fee * 8 + 5) // 10
    assert quote["shipping_voucher"]["driver_entitlement_vnd"] == entitlement
    payload = body | codes | {"expected_total": total, "delivery_quote_token": quote["delivery_quote_token"]}
    key = {"Idempotency-Key": uuid4().hex}
    if journey == "cancel":
        prepaid_quote = client.get("/delivery-quote", params=params | codes | {"payment_method": "PAYOS"})
        prepaid_checkout = client.post("/orders/checkout", json=payload | {"payment_method": "PAYOS"}, headers=key)
        assert prepaid_quote.status_code == prepaid_checkout.status_code == 422
        with sessions() as db:
            assert db.scalar(select(Order.id)) is None and db.scalar(select(Payment.id)) is None
            assert db.get(CartItem, body["cart_item_ids"][0]) is not None
            assert local_shipping_funding.balance_breakdown(db, 3) == (0, 0)
    if source == "SELLER_FUNDED":
        unsuccessful = client.post("/orders/checkout", json=payload, headers=key)
        assert unsuccessful.status_code == 409, unsuccessful.text
        with sessions.begin() as db:
            assert db.scalar(select(Order.id)) is None
            assert db.scalar(select(Payment.id)) is None
            assert db.get(CartItem, body["cart_item_ids"][0]) is not None
            assert seller_finance_service.available(db, proceeds(db, 20_000).id) == 20_000

    placed = client.post("/orders/checkout", json=payload, headers=key)
    assert placed.status_code == 201, placed.text
    order = placed.json()
    assert [(row["scope"], Decimal(row["discount_vnd"])) for row in order["applied_vouchers"]] == [
        ("SHOP", 50_000), ("PLATFORM", platform_discount), ("SHIPPING", discount),
    ]
    assert Decimal(order["payment"]["amount"]) == total
    assert Decimal(order["seller_orders"][0]["delivery"]["delivery_fee"]) == net
    assert client.post("/orders/checkout", json=payload, headers=key).json()["id"] == order["id"]
    with sessions() as db:
        assert local_shipping_funding.balance_breakdown(db, 3) == (discount if source == "SELLER_FUNDED" else 0, 0)
    if journey in {"deliver", "failed", "free-line"}:
        continue_delivery(local_target, funded_checkout, order, net, source, entitlement, tmp_path, monkeypatch,
                          failed=journey == "failed", free_line=journey == "free-line")
        return
    cancelled = client.post(f"/orders/{order['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    with sessions() as db:
        assert local_shipping_funding.balance_breakdown(db, 3) == (0, 0)
        assert db.scalar(text("SELECT count(*) FROM public.local_shop_voucher_releases")) == 1
        assert db.scalar(text("SELECT count(*) FROM public.local_shipping_voucher_releases")) == 1


def continue_delivery(local_target, funded_checkout, order, net, source, entitlement, tmp_path,
                      monkeypatch, *, failed=False, free_line=False):
    client, sessions, actor, _ = local_target
    parcel = order["seller_orders"][0]["id"]
    money = int(Decimal(order["total_amount"]))
    goods_due = money - net
    photos = tmp_path / "delivery_photos"
    photos.mkdir()
    monkeypatch.setattr(settings, "media_root", tmp_path)
    monkeypatch.setattr(routes, "_MEDIA_DIR", photos)
    monkeypatch.setattr(routes, "_road_distance_provider", SimulatedDemoRoadDistanceProvider)
    buf = BytesIO()
    Image.new("RGB", (3, 3), color="red").save(buf, format="PNG")
    image = buf.getvalue()

    def checked(response, status=200):
        assert response.status_code == status, response.text
        return response.json()

    actor[0] = 3
    for status in ("CONFIRMED", "PREPARING", "READY"):
        checked(client.patch(f"/seller/orders/{parcel}/status", params={"status": status}))
    with sessions.begin() as db:
        seller_order = db.get(SellerOrder, parcel)
        job_id = seller_order.delivery.job.id
        db.add(User(id=4, full_name="Tài Xế Thử", email="driver-local@example.invalid",
                    password_hash="unused", role="DRIVER"))
        db.flush()
        driver = DriverProfile(user_id=4, full_name="Tài Xế Thử", phone="0900000004", status="AVAILABLE",
                               current_lat=Decimal("21.03"), current_lng=Decimal("105.85"),
                               location_updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.add(driver)
        db.flush()
        driver_id = driver.id
    actor[0] = 1
    checked(client.post(f"/admin/delivery-jobs/{job_id}/assign", json={"driver_id": driver_id}))
    path = f"/drivers/jobs/{job_id}"
    actor[0] = 4
    checked(client.post(path + "/accept"))
    assert client.post(path + "/picked-up").status_code == 409
    checked(client.post(path + "/arrived-shop"))

    def upload(phase, lat, lon):
        checked(client.post(path + "/photos", data={"phase": phase, "latitude": lat, "longitude": lon},
                            files={"file": ("delivery.png", image, "image/png")}), 201)

    def cash_report(url, amount, extra=None, status=201):
        return checked(client.post(url, data={"amount": amount, **(extra or {})},
                       files={"evidence_file": ("cash.png", image, "image/png")}), status)

    def review_report(report_id):
        result, *_ = confirmed(funded_checkout, f"/api/v1/admin/cod-collection/reports/{report_id}/review",
                               {"approved": True, "reason": "Đã kiểm chứng từ TEST"})
        return checked(result)

    reversal_key = ("local_shipping_seller_reversed_vnd" if source == "SELLER_FUNDED"
                    else "local_shipping_platform_reversed_vnd")
    finance_api = f"/api/v1/admin/finance/parcels/{parcel}/reconciliation"

    def refund(evidence, reversal, customer_goods=0, seller_share=0, *, expected=201, lines=None):
        body = {"kind": "REFUND", "reason": "CUSTOMER_RETURN", "evidence_ref": evidence,
                "goods": customer_goods, "freight": 0, "seller_share": seller_share,
                "channel": "COD", "funded_by": "SELLER"}
        if reversal:
            body[reversal_key] = reversal
        if lines:
            body["refund_lines"] = lines
        case = checked(client.post(finance_api, json=body, headers={"Idempotency-Key": evidence}), expected)
        if expected != 201:
            return
        decision = {"status": "APPLIED", "reason": "EVIDENCE_VERIFIED", "evidence_ref": evidence + "-verified",
                    "verified_amount": customer_goods}
        if customer_goods:
            decision["movement_ref"] = evidence + "-cash"
        url = f"/api/v1/admin/finance/reconciliation/{case['id']}/decision"
        applied, *_ = confirmed(funded_checkout, url, decision)
        data = checked(applied)
        assert data["outcome"].get(reversal_key, 0) == reversal
        assert Decimal(data["outcome"]["amount"]) == customer_goods
        replay, *_ = confirmed(funded_checkout, url, decision)
        assert checked(replay)["id"] == case["id"]
        return case["id"]

    for _ in range(2):
        upload("PICKUP", "21.03", "105.85")
    advance = cash_report(path + "/cod-advance", goods_due)
    actor[0] = 3
    receipt = cash_report(f"/seller/orders/{parcel}/cod-collection/report", goods_due,
                          {"outcome": "COLLECTED", "reason_code": "FULL_AMOUNT_COLLECTED"})
    actor[0] = 1
    for report in (advance, receipt):
        assert review_report(report["report_id"])["payment_status"] == "PENDING"

    actor[0] = 4
    checked(client.post(path + "/picked-up"))
    checked(client.post(path + "/arrived-customer"))
    if failed:
        upload("FAILED_CALL", "21.04", "105.86")
        checked(client.post(path + "/failed-attempt", json={
            "reason_code": "RECIPIENT_UNAVAILABLE", "contact_outcome": "NO_ANSWER",
        }))
        upload("RETURN_TO_SHOP", "21.03", "105.85")
        checked(client.post(path + "/complete-return"))
        cash_report(path + "/cod-collection", money, status=409)
        actor[0] = 1
        refund("test-local-return-before-advance", 9003, expected=409)
        actor[0] = 3
        cash_report(f"/seller/orders/{parcel}/cod-advance-return", goods_due)
        actor[0] = 4
        cash_report(path + "/cod-advance-return-confirm", goods_due)
        actor[0] = 1
        refund("test-local-failed-sponsor-reversal", 9003)
        refund("test-local-duplicate-sponsor-reversal", 1, expected=409)
        with sessions() as db:
            assert local_shipping_funding.balance_breakdown(db, 3) == (0, 0)
            assert db.get(Order, order["id"]).payment.status == "PENDING"
            assert db.scalar(select(DriverEarning.id).where(DriverEarning.delivery_job_id == job_id)) is None
            assert db.scalar(text("SELECT count(*) FROM public.local_shipping_voucher_releases")) == 0
        return
    actor[0] = 2
    otp = checked(client.get(f"/orders/{order['id']}/delivery-otp"))["jobs"][0]["otp_code"]
    actor[0] = 4
    for _ in range(2):
        upload("DELIVERY", "21.04", "105.86")
    checked(client.post(path + "/complete", json={"otp": otp, "latitude": 21.04, "longitude": 105.86}))
    cash_report(path + "/cod-collection", money - 1, status=422)
    collection = cash_report(path + "/cod-collection", money)
    actor[0] = 1
    assert review_report(collection["report_id"])["payment_status"] == "PAID"

    with sessions() as db:
        earning = db.scalar(select(DriverEarning).where(DriverEarning.delivery_job_id == job_id))
        assert earning.driver_amount == entitlement
        assert db.get(DeliveryJob, job_id).status == "DELIVERED"
    remittance = max(net - entitlement, 0)
    support = max(entitlement - net, 0)
    snapshot = checked(client.get(f"/admin/local-cod-remittance/{job_id}"))
    assert snapshot["remittance_due_vnd"] == remittance
    assert snapshot["driver_support_due_vnd"] == support
    review = {"amount_vnd": remittance or support, "approved": True, "reason": "Đã kiểm chứng từ TEST"}
    if remittance:
        actor[0] = 4
        post = checked(client.post(path + "/local-cod-remittance", json={
            "amount_vnd": remittance, "evidence_ref": "test-cod-driver-remit",
        }))
        review["report_id"] = post["report_id"]
    else:
        review["evidence_ref"] = "test-cod-driver-support"
    actor[0] = 1
    result, *_ = confirmed(funded_checkout, f"/api/v1/admin/local-cod-remittance/{job_id}/review", review)
    checked(result)
    refund("test-local-before-settlement", 300)
    result, *_ = confirmed(funded_checkout, f"/api/v1/admin/finance/settlements/{parcel}", {
        "custody": "DIRECT", "evidence_ref": "test-local-cod-settlement",
        "shipping_cost": entitlement, "confirmed_amount": money,
    })
    checked(result)
    with sessions() as db:
        entry = db.execute(text("""
            SELECT buyer_cash_vnd, advance_vnd, driver_income_vnd, remittance_vnd, support_vnd
            FROM public.local_shipping_cod_accounting WHERE parcel_id=:id
        """), {"id": parcel}).one()
        assert entry == (money, goods_due, entitlement, remittance, support)
        assert local_shipping_funding.balance_breakdown(db, 3) == (0, 8_703 if source == "SELLER_FUNDED" else 0)
    today = datetime.now(timezone(timedelta(hours=7))).date()
    params = {"start": (today-timedelta(days=1)).isoformat(), "end": (today+timedelta(days=1)).isoformat()}
    mis_before = checked(client.get("/api/v1/admin/mis/finance", params=params))
    before = next(row for row in mis_before["rows"] if row["seller_order_id"] == parcel)
    assert before["refund_has_item_units"] is False
    if free_line:
        assert mis_before["summary"]["products_sold"] == sum(line["quantity"] for line in order["items"])
    if free_line:
        free = next(line for line in order["items"] if line["variant_id"] == 1)
        assert Decimal(free["line_total"]) == 0
        selection = [{"item_id": free["id"], "quantity": free["quantity"], "goods_vnd": 0}]
        case_id = refund("test-local-free-line-refund", 400, lines=selection)
        evidence = checked(client.get(f"/api/v1/admin/finance/reconciliation/{case_id}"))
        assert evidence["shop_voucher_adjustments"] == [{"voucher_id": evidence["shop_voucher_adjustments"][0]["voucher_id"],
            "code": "LOCAL-TEST-SHOP", "order_item_id": free["id"], "reversed_vnd": 50000, "budget_restored_vnd": 0}]
        refund("test-local-free-line-again", 0, lines=selection, expected=422)
    else:
        refund("test-local-after-settlement", 400, 180_000, 162_000)
    with sessions() as db:
        assert db.get(Order, order["id"]).payment_status == ("PAID" if free_line else "PARTIALLY_REFUNDED")
        assert local_shipping_funding.balance_breakdown(db, 3) == (0, 8_303 if source == "SELLER_FUNDED" else 0)
    budget = checked(client.get("/admin/shipping-vouchers/LOCAL-TEST-FREIGHT/budget"))
    assert budget["local_seller_reversed_vnd" if source == "SELLER_FUNDED" else "local_platform_reversed_vnd"] == 700
    mis = checked(client.get("/api/v1/admin/mis/finance", params=params))
    finance_row = next(row for row in mis["rows"] if row["seller_order_id"] == parcel)
    assert Decimal(finance_row["local_cod_driver_entitlement_vnd"]) == entitlement
    assert Decimal(finance_row["local_cod_remittance_vnd"]) == remittance
    assert Decimal(finance_row["local_cod_driver_support_vnd"]) == support
    assert Decimal(finance_row["refund_vnd"]) == (0 if free_line else 180_000)
    assert finance_row["gross_platform_profit_vnd"] == before["gross_platform_profit_vnd"]
    if source == "SELLER_FUNDED":
        assert Decimal(before["platform_shipping_revenue_vnd"]) == 8_703
        assert Decimal(finance_row["platform_shipping_revenue_vnd"]) == 8_303
    if free_line:
        assert finance_row["refund_has_item_units"] is True
        assert mis["summary"]["products_sold"] == 0
    exported = client.get("/api/v1/admin/mis/finance", params=params | {"format": "csv"})
    assert exported.status_code == 200, exported.text
    csv_rows = list(csv.DictReader(exported.text.lstrip("\ufeff").splitlines()))
    assert any(row["Quyền lợi Driver nội thành VND"] == str(entitlement) and
               row["Driver đã nộp VND"] == str(remittance) and
               row["Bù cước cho Driver VND"] == str(support) for row in csv_rows)


def test_text_search_uses_catalog_variant_through_checkout(local_target, monkeypatch):
    client, sessions, actor, body = local_target
    monkeypatch.setattr(settings, "ai_gemini_llm_enabled", False)
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", False)
    with sessions.begin() as db:
        rose = db.get(Product, 1)
        rose.name, rose.flower_type, rose.color = "Hoa hồng đỏ TEST", "Hồng", "Đỏ"
        lily = db.get(Product, 2)
        lily.name, lily.flower_type, lily.color = "Hoa ly đỏ TEST", "Ly", "Đỏ"
        db.get(ProductVariant, 2).price = 500_000
    actor[0] = 2
    no_match = client.post("/ai/search", json={"message": "Tìm hoa hồng đỏ dưới 1.000 đồng"})
    assert no_match.status_code == 200, no_match.text
    assert no_match.json()["products"] == []
    result = client.post("/ai/search", json={"message": "Tìm hoa hồng đỏ dưới 600.000 đồng"})
    assert result.status_code == 200, result.text
    products = result.json()["products"]
    assert [product["id"] for product in products] == [1]
    assert Decimal(products[0]["min_price"]) < 600_000
    with sessions.begin() as db:
        db.delete(db.get(CartItem, body["cart_item_ids"][0]))
    added = client.post("/cart/items", json={"product_id": products[0]["id"], "variant_id": 2, "quantity": 1})
    assert added.status_code in {200, 201}, added.text
    with sessions() as db:
        line = db.scalar(select(CartItem).where(CartItem.variant_id == 2))
        assert line.quantity == 1 and line.product_id == products[0]["id"]
        body = body | {"cart_item_ids": [line.id]}
    result = client.get("/delivery-quote", params=internal_params(body) | {"payment_method": "COD"})
    assert result.status_code == 200, result.text
    quote = result.json()
    assert Decimal(quote["total_amount"]) == 509_003
    placed = client.post("/orders/checkout", json=body | {
        "delivery_quote_token": quote["delivery_quote_token"], "expected_total": 509_003,
    }, headers={"Idempotency-Key": uuid4().hex})
    assert placed.status_code == 201, placed.text
    order = placed.json()
    assert Decimal(order["payment"]["amount"]) == 509_003
    assert [(line["product_id"], line["variant_id"]) for line in order["items"]] == [(1, 2)]


def test_domestic_checkout_requires_enabled_database_guards(local_target):
    _, sessions, _, _ = local_target
    with sessions() as db:
        assert local_goods_vouchers.available(db)
        db.execute(text("ALTER TABLE public.local_shop_vouchers DISABLE TRIGGER local_shop_voucher_order_proof"))
        assert not local_goods_vouchers.available(db)
        db.rollback()
        assert local_goods_vouchers.available(db)
