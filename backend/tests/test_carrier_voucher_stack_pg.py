"""Actual checkout, Payment and refund for three independent voucher layers."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import secrets
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api import payos_routes, routes
from app.crm_models import CRMCampaign
from app.models import CartItem, InventoryBatch, Order, Payment, ProductVariant, SellerSettlement, Voucher, VoucherRedemption, WalletTransaction
from app.services import carrier_voucher_stack, commercial_subsidies, payos_orders
from app.services.payment_attempts import payos_attempt
from app.services.payment_providers import PaymentObservation, PaymentStatus
from app.services.payos import PayOSCheckout
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_claims import append, claims, upload
from test_external_finance import apply, carrier_finance, confirmed, submit
from test_external_lifecycle import action, handoff, lifecycle, path
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_marketplace_postgres_migrations import script
from test_mixed_voucher_reservations_pg import mixed_voucher_target, shipping_order_target, shipping_voucher_target
from test_payos_checkout import LINK, fixture_qr, signed


@pytest.fixture
def stack_target(shipping_order_target, funded_checkout, request):
    client, sessions, actor, _, external = shipping_order_target
    client.app.include_router(routes.router, prefix="/api/v1")
    with sessions.begin() as db:
        script(db, "20261218_carrier_voucher_stack_test.up.sql")
        quantity = getattr(request, "param", 1)
        db.get(ProductVariant, 1).price = 500_000 // quantity
        db.get(CartItem, external["cart_item_ids"][0]).quantity = quantity
        platform = db.scalar(select(Voucher).where(Voucher.code == "TEST-M2-FUND"))
        platform.discount_type, platform.discount_value, platform.min_subtotal = "PERCENTAGE", 20, 450_000
        shop = Voucher(code="SHOP-STACK", name="Voucher Shop TEST", discount_type="PERCENTAGE", discount_value=10,
                       min_subtotal=500_000, scope="SHOP", shop_id=1, usage_limit=1, per_customer_limit=1)
        db.add(shop)
        if quantity > 1:
            db.flush()
            db.execute(text("""
                INSERT INTO commercial_voucher_terms
                    (voucher_id,budget_vnd,enabled,funded_by,product_ids,variant_ids,policy_enabled)
                VALUES (:id,50000,false,'SELLER','[1]','[]',true)
            """), {"id": shop.id})
            draft = db.scalar(text("""
                INSERT INTO commercial_voucher_funding_drafts
                    (voucher_id,funded_by,platform_bps,commission_basis,refund_budget,created_by)
                VALUES (:id,'SELLER',0,'CUSTOMER_GOODS','PRORATE_VERIFIED_LINES',1) RETURNING id
            """), {"id": shop.id})
            db.execute(text("INSERT INTO commercial_voucher_funding_approvals(draft_id,approved_by) VALUES (:id,1)"),
                       {"id": draft})
    try:
        actor[0] = 2
        quote = client.post("/orders/external/quote", json=external)
        assert quote.status_code == 200, quote.text
        gross_shipping = int(Decimal(quote.json()["delivery_fee"]))
        now = datetime.now(timezone.utc)
        actor[0] = 1
        policy = dict(code="SHIP-STACK-THREE", funding_source="PLATFORM_FUNDED", fulfillment=["EXTERNAL"],
                      shop_id=1, fixed_vnd=gross_shipping, starts_at=(now-timedelta(hours=1)).isoformat(),
                      ends_at=(now+timedelta(hours=1)).isoformat(), usage_limit=1, per_customer_limit=1,
                      budget_vnd=gross_shipping)
        issued, _, _ = confirmed(funded_checkout, "/api/v1/admin/shipping-vouchers", policy)
        assert issued.status_code == 201, issued.text
        actor[0] = 2
        hold_id = str(uuid4())
        held = client.post("/orders/mixed/shipping-voucher-holds", json={
            "hold_id": hold_id, "voucher_code": policy["code"], "proofs": [quote.json()["shipping_voucher_proof"]],
            "expected_discounts_vnd": {"1:EXTERNAL": gross_shipping},
        })
        assert held.status_code == 201, held.text
        yield client, sessions, actor, external | {
            "voucher_code": "SHOP-STACK", "platform_voucher_code": "TEST-M2-FUND",
            "shipping_voucher_hold_id": hold_id,
        }, gross_shipping, quantity
    finally:
        with sessions.begin() as db:
            db.execute(text("DROP TRIGGER carrier_shop_voucher_applied_refund ON public.financial_cases"))
            db.execute(text("DROP TRIGGER carrier_shop_voucher_manifest_proof ON public.external_shipments"))
            db.execute(text("DROP TABLE carrier_shop_voucher_releases,carrier_shop_voucher_refunds,carrier_shop_voucher_items,carrier_shop_vouchers"))
            db.execute(text("DROP FUNCTION record_carrier_shop_voucher_refund(),guard_carrier_shop_voucher(),preserve_carrier_shop_voucher(),guard_carrier_shop_voucher_release()"))


def place_stack(target):
    client, sessions, _, body, gross_shipping, _ = target
    quoted = client.post("/orders/external/quote", json=body)
    assert quoted.status_code == 200, quoted.text
    quote = quoted.json()
    assert Decimal(quote["subtotal"]) == 500_000
    assert Decimal(quote["discount_amount"]) == 140_000
    assert Decimal(quote["delivery_fee"]) == 0
    assert Decimal(quote["shipping_voucher"]["shipping_discount_vnd"]) == gross_shipping
    assert [(layer["scope"], Decimal(layer["discount_vnd"])) for layer in quote["goods_vouchers"]] == [
        ("SHOP", 50_000), ("PLATFORM", 90_000),
    ]
    payload = body | dict(delivery_quote_token=quote["delivery_quote_token"], expected_total=360_000)
    key = {"Idempotency-Key": uuid4().hex}
    assert client.post("/orders/checkout", json=payload | {"loyalty_points": 1}, headers=key).status_code == 422
    assert client.post("/orders/checkout", json=payload | {"expected_total": 360_001}, headers=key).status_code == 409
    with sessions() as db:
        assert db.scalar(select(Order.id)) is None
        assert db.scalar(select(Payment.id)) is None
        assert db.scalar(select(VoucherRedemption.id)) is None
        assert db.scalar(select(InventoryBatch.available_quantity).where(InventoryBatch.variant_id == 1)) == 20
    placed = client.post("/orders/checkout", json=payload, headers=key)
    assert placed.status_code == 201, placed.text
    order = placed.json()
    assert Decimal(order["total_amount"]) == 360_000
    assert [(row["scope"], Decimal(row["discount_vnd"])) for row in order["applied_vouchers"]] == [
        ("SHOP", 50_000), ("PLATFORM", 90_000), ("SHIPPING", gross_shipping),
    ]
    assert client.post("/orders/checkout", json=payload, headers=key).json()["id"] == order["id"]
    return order["id"], order["seller_orders"][0]["id"]


def test_three_layer_carrier_order_preserves_funding_and_unpaid_release(stack_target):
    client, sessions, *_ = stack_target
    assert stack_target[-2] == 35_000
    order, parcel = place_stack(stack_target)
    with sessions() as db:
        redemption = db.execute(select(VoucherRedemption.code, VoucherRedemption.discount_amount)).all()
        assert dict(redemption) == {"TEST-M2-FUND": 90_000}
        assert db.execute(text("SELECT terms->>'code',discount_vnd FROM carrier_shop_vouchers")).one() == ("SHOP-STACK", 50_000)
        shares = commercial_subsidies.for_parcels(db, [parcel])[parcel]
        assert (shares.voucher_seller, shares.voucher_platform) == (50_000, 90_000)
        assert db.scalar(select(Payment.amount)) == 360_000
        assert db.scalar(select(InventoryBatch.available_quantity).where(InventoryBatch.variant_id == 1)) == 19
        with pytest.raises(DBAPIError, match="immutable"):
            db.execute(text("UPDATE carrier_shop_voucher_items SET discount_vnd=discount_vnd+1"))
        db.rollback()
    cancelled = client.post(f"/orders/{order}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    with sessions() as db:
        assert db.scalar(select(VoucherRedemption.id)) is None
        assert db.scalars(select(Voucher.used_count).where(Voucher.code.in_(["SHOP-STACK","TEST-M2-FUND"]))).all() == [0, 0]
        assert db.scalar(select(InventoryBatch.available_quantity).where(InventoryBatch.variant_id == 1)) == 20
        assert db.scalar(text("SELECT sum(discount_vnd) FROM carrier_shop_voucher_items")) == 50_000
        assert db.scalar(text("SELECT count(*) FROM carrier_shop_voucher_releases")) == 1
        assert db.scalar(text("SELECT count(*) FROM shipping_voucher_order_releases")) == 1


def test_unresolved_payos_attempt_blocks_cancel_when_only_goods_vouchers_are_stacked(stack_target):
    client, sessions, _, body, gross_shipping, _ = stack_target
    payload = {key: value for key, value in body.items() if key != "shipping_voucher_hold_id"}
    quoted = client.post("/orders/external/quote", json=payload)
    assert quoted.status_code == 200, quoted.text
    created = client.post("/orders/checkout", json=payload | {
        "delivery_quote_token": quoted.json()["delivery_quote_token"], "expected_total": 360_000 + gross_shipping,
    }, headers={"Idempotency-Key": uuid4().hex})
    assert created.status_code == 201, created.text
    oid = created.json()["id"]
    with sessions.begin() as db:
        payos_orders.reserve_attempt(db, payos_orders.lock_order(db, oid))
    cancel = client.post(f"/orders/{oid}/cancel")
    assert cancel.status_code == 409
    with sessions() as db:
        assert db.get(Order, oid).status == "PENDING_PAYMENT"
        assert carrier_voucher_stack.active_shop(db, oid)
        assert db.scalar(text("SELECT count(*) FROM carrier_shop_voucher_releases")) == 0


def test_three_layer_carrier_paid_cancellation_refunds_cash_and_tracks_original_shop_discount(stack_target, funded_checkout, monkeypatch):
    client, sessions, actor, _, gross_shipping, _ = stack_target
    assert gross_shipping == 35_000
    oid, pid = place_stack(stack_target)
    client.app.include_router(payos_routes.router, prefix="/api/v1")
    monkeypatch.setattr(payos_routes, "checkout_available", lambda db, user_id: user_id == 2)
    monkeypatch.setattr(payos_routes, "reconciliation_available", lambda: True)
    key = secrets.token_hex(32)
    order_payment = f"/api/v1/orders/{oid}/payments/payos"
    return_url = f"https://frontend.example.com/orders/{oid}/payment"
    calls = []

    def transport(method, path, data, headers):
        assert (method, path) == ("POST", "/v2/payment-requests")
        assert data["amount"] == 360_000
        assert data["returnUrl"] == data["cancelUrl"] == return_url
        calls.append(data)
        return signed(key, dict(orderCode=data["orderCode"], amount=data["amount"], status="PENDING", currency="VND",
                                paymentLinkId=LINK, checkoutUrl=f"https://pay.payos.vn/web/{LINK}",
                                qrCode=fixture_qr(data["description"], data["amount"])))

    monkeypatch.setattr(payos_routes, "gateway", lambda order_id=None:
                        PayOSCheckout("fixture", "fixture", key, return_url, transport))
    actor[0] = 3
    assert client.get(order_payment).status_code == 403
    assert client.post(order_payment).status_code == 403
    actor[0] = 2
    status = client.get(order_payment)
    assert status.status_code == 200 and status.json()["can_create"]
    link = client.post(order_payment)
    assert link.status_code == 200, link.text
    assert link.json()["status"] == "PENDING" and link.json()["checkout_url"].endswith(LINK)
    assert link.json()["qr_payload"] == fixture_qr(calls[0]["description"], 360_000)
    assert datetime.fromisoformat(link.json()["expires_at"]).timestamp() == pytest.approx(calls[0]["expiredAt"], abs=1)
    assert client.get(order_payment).json() == client.post(order_payment).json() == link.json()
    with sessions() as db:
        assert db.get(Order, oid).status == "PENDING_PAYMENT"
        assert db.scalar(select(Payment.status).where(Payment.order_id == oid)) == "PENDING"

    event = signed(key, dict(orderCode=calls[0]["orderCode"], amount=360_000, currency="VND", paymentLinkId=LINK,
                             code="00", reference="TEST-CARRIER-STACK"))
    for _ in range(2):
        assert client.post("/api/v1/payments/payos/webhook", json=event).status_code == 204
    status = client.get(order_payment).json()
    assert status["status"] == "PAID" and not status["can_create"]
    assert "expires_at" not in status and status["qr_payload"] is status["checkout_url"] is None
    assert client.post(order_payment).json() == status and len(calls) == 1
    with sessions() as db:
        assert db.get(Order, oid).status == "CONFIRMED"
        assert db.execute(select(Payment.amount, Payment.status).where(Payment.order_id == oid)).one() == (360_000, "PAID")
        assert db.execute(text("SELECT amount_vnd,disposition FROM external_payment_receipts")).one() == (360_000, "APPLIED")
        assert db.scalar(select(InventoryBatch.available_quantity).where(InventoryBatch.variant_id == 1)) == 19
        assert db.scalars(select(Voucher.used_count).where(Voucher.code.in_(["SHOP-STACK", "TEST-M2-FUND"]))).all() == [1, 1]
        assert db.scalar(select(WalletTransaction.id)) is None
    actor[0] = 1
    today = datetime.now(timezone(timedelta(hours=7))).date()
    mis = client.get("/api/v1/admin/mis/finance", params={"start": (today - timedelta(days=1)).isoformat(),
                                                          "end": (today + timedelta(days=1)).isoformat()})
    assert mis.status_code == 200, mis.text
    assert Decimal(mis.json()["summary"]["collected_vnd"]) == 360_000
    proposed, _, _ = submit(funded_checkout, pid, goods=360_000, freight=0)
    assert proposed.status_code == 201, proposed.text
    cid = proposed.json()["id"]
    applied, body, headers = apply(funded_checkout, cid, 360_000)
    assert Decimal(applied.json()["outcome"]["amount"]) == 360_000
    assert client.post(f"/api/v1/admin/finance/reconciliation/{cid}/decision",content=body,headers=headers).status_code == 200
    with sessions() as db:
        assert db.get(Order, oid).payment_status == "REFUNDED"
        assert db.execute(text("SELECT reversed_vnd,budget_restored_vnd FROM carrier_shop_voucher_refunds")).one() == (50_000, 0)
        assert db.scalar(text("SELECT sum(platform_vnd) FROM commercial_voucher_funding_refunds")) == 90_000
        assert db.scalar(text("SELECT count(*) FROM shipping_voucher_order_releases")) == 1
        assert db.scalar(text("SELECT count(*) FROM external_refund_verifications")) == 1


@pytest.mark.parametrize("stack_target", [2], indirect=True)
def test_partial_post_settlement_refund_uses_distinct_shop_and_platform_snapshots(stack_target, funded_checkout):
    client, sessions, actor, _, gross_shipping, _ = stack_target
    with sessions.begin() as db:
        shop_voucher = db.scalar(select(Voucher).where(Voucher.code == "SHOP-STACK"))
        campaign = CRMCampaign(name="Carrier shop stack TEST", scope="SHOP", shop_id=1, voucher_id=shop_voucher.id,
                               target_segment="NEW", budget_vnd=50_000, funded_by="SELLER", status="APPROVED",
                               created_by=1, approved_by=1,
                               approved_at=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=1))
        db.add(campaign)
        db.flush()
        campaign_id = campaign.id
    oid, pid = place_stack(stack_target)
    with sessions.begin() as db:
        payos_orders.reserve_attempt(db, payos_orders.lock_order(db, oid))
    with sessions.begin() as db:
        order = payos_orders.lock_order(db, oid)
        payos_orders.apply_observation(db, order, payos_attempt(db, oid, lock=True),
                                       PaymentObservation(PaymentStatus.PAID, "TEST-CARRIER-STACK-PARTIAL"))
    handoff(funded_checkout, pid)
    actor[0] = 2
    delivery = client.get(path(pid)).json()
    result, _ = action(client, pid, "RECEIVE", handoff_event_id=delivery["handoff_event_id"],
                       receipt_lines=delivery["receipt_lines"])
    assert result.status_code == 200, result.text
    actor[0] = 3
    document, _ = upload(funded_checkout, pid)
    actor[0] = 1
    settled, _, _ = confirmed(funded_checkout, f"/api/v1/admin/finance/settlements/{pid}", {
        "custody": "PLATFORM", "evidence_ref": "external-doc:" + document["id"],
        "shipping_cost": 30_000, "confirmed_amount": 360_000,
    })
    assert settled.status_code == 200, settled.text
    campaign_report = client.get(f"/api/v1/admin/crm/campaigns/{campaign_id}/report")
    assert campaign_report.status_code == 200, campaign_report.text
    assert campaign_report.json()["redemptions"] == 1
    assert Decimal(campaign_report.json()["discount_cost_vnd"]) == 50_000
    assert Decimal(campaign_report.json()["goods_at_checkout_vnd"]) == 360_000
    actor[0] = 2
    assert action(client, pid, "DISPUTE")[0].status_code == 200
    item = delivery["receipt_lines"][0]["order_item_id"]
    selected = [dict(order_item_id=item, quantity=1)]
    opened, _, _ = append(funded_checkout, pid, "OPEN", {
        "claim_type": "DAMAGED", "lines": selected, "document_ids": [],
    })
    assert opened.status_code == 200, opened.text
    actor[0] = 3
    evidence, _ = upload(funded_checkout, pid)
    actor[0] = 1
    resolved, _, _ = append(funded_checkout, pid, "RESOLVE", {
        "document_ids": [evidence["id"]], "outcome": "REFUND_AUTHORIZED", "responsibility": "CARRIER",
        "goods_vnd": 180_000, "freight_vnd": 0, "refund_units": selected,
    }, root=opened.json()["event_id"], admin=True)
    assert resolved.status_code == 200, resolved.text
    with sessions.begin() as db:
        db.get(ProductVariant, 1).price = 900_000
    proposed, _, _ = submit(funded_checkout, pid, goods=180_000, freight=0, seller_share=162_000,
                             cancel_unfulfilled=False, external_resolution_id=resolved.json()["event_id"],
                             refund_lines=[{"item_id": item, "quantity": 1, "goods_vnd": 180_000}])
    assert proposed.status_code == 201, proposed.text
    applied, _, _ = apply(funded_checkout, proposed.json()["id"], 180_000)
    assert Decimal(applied.json()["outcome"]["amount"]) == 180_000
    detail = client.get(f"/api/v1/admin/finance/reconciliation/{proposed.json()['id']}")
    assert detail.status_code == 200, detail.text
    assert [(line["code"], line["reversed_vnd"]) for line in detail.json()["shop_voucher_adjustments"]] == [
        ("SHOP-STACK", 25_000),
    ]
    with sessions() as db:
        assert db.get(Order, oid).payment_status == "PARTIALLY_REFUNDED"
        assert db.get(SellerSettlement, pid).credit == 405_000 + gross_shipping
        assert db.execute(text("SELECT reversed_vnd,budget_restored_vnd FROM carrier_shop_voucher_refunds")).one() == (25_000, 25_000)
        shop = db.scalar(select(Voucher).where(Voucher.code == "SHOP-STACK"))
        assert carrier_voucher_stack.active_budget(db, shop.id) == 25_000
        assert carrier_voucher_stack.active_customer_uses(db, shop.id, 2) == 1
        assert db.scalar(text("SELECT sum(platform_vnd) FROM commercial_voucher_funding_refunds")) == 45_000
        assert db.scalar(select(WalletTransaction.amount).where(WalletTransaction.tx_type == "SELLER_REFUND_RECOVERY")) == 202_500
        assert db.scalar(text("SELECT count(*) FROM shipping_voucher_order_releases")) == 0
