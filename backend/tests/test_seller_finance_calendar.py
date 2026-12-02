"""API contract for real seller accounting workflows on a disposable database."""

from datetime import timedelta
from decimal import Decimal

from cryptography.fernet import Fernet
from sqlalchemy import select

from app.api import routes
from app.auth import create_token
from app.models import DeliveryAppointment, DeliveryJob, Seller, SellerBankAccount, SellerFinanceEvent, SellerOrder, User, Wallet, WalletTransaction
from app.services.delivery_service import delivery_window
from app.services.seller_finance_service import CREDIT, HOLD, PAYOUT, RELEASE, utc_now
from test_cod_handoffs import cash, demo_db  # noqa: F401


def test_direct_cod_approved_refund_before_settlement_preserves_commission_adjustment(cash, monkeypatch):
    from app.models import DeliveryEvent
    from app.services import cod_service as cod, financial_reconciliation as reconcile, seller_finance_service as finance

    db = cash.db
    monkeypatch.setattr(routes.settings, "seller_finance_enabled", True)
    monkeypatch.setattr(routes.settings, "financial_reconciliation_enabled", True)
    cash.order([(1, 90000, 10000, "DELIVERED")])
    parcel = db.get(SellerOrder, 1)
    parcel.commission_amount, parcel.seller_payout = Decimal(5000), Decimal(85000)
    job = db.get(DeliveryJob, 1)
    job.delivered_at = utc_now()
    db.add(DeliveryEvent(delivery_id=1, delivery_job_id=1, event_type=cod.DRIVER_ADVANCE,
                         to_status="DELIVERED", metadata_json={"outcome": "COLLECTED", "amount": "90000"}))
    db.commit()
    collection = cash.handoff("collection", 100000)
    assert collection.status_code == 201
    assert cash.review(collection.json()["report_id"]).status_code == 200
    db.expire_all()
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    monkeypatch.setattr(routes.settings, "commercial_finance_approval_mode", "SINGLE_ADMIN")
    case = reconcile.submit_case(db, parcel.id, "REFUND", 99, "test-direct-refund", "CUSTOMER_RETURN",
        "receipt-for-return", {"goods": "4000", "freight": "0", "seller_share": "3000",
                               "channel": "COD", "funded_by": "SELLER"})
    reconcile.decide_case(db, case.id, 99, "APPLIED", "EVIDENCE_VERIFIED",
                          "receipt-for-return", "test-pay-ref", Decimal(4000))
    row = finance.reconcile_parcel(db, parcel.id, 99, "DIRECT", "test-direct-cash", Decimal(10000), Decimal(100000))
    assert row.seller_net == 82000
    assert reconcile.obligation(db, parcel.id, "COMMISSION") == 4000


def test_cod_evidence_seller_credit_and_manual_withdrawal(cash, monkeypatch):
    monkeypatch.setattr(routes.settings, "seller_finance_enabled", True)
    monkeypatch.setattr(routes.settings, "seller_bank_encryption_key",
                        type(routes.settings.seller_bank_encryption_key)(Fernet.generate_key().decode("ascii")))
    db = cash.db
    cash.order([(1, 90_000, 10_000, "DELIVERED")])
    db.get(DeliveryJob, 1).delivered_at = utc_now()
    parcel = db.get(SellerOrder, 1)
    parcel.commission_amount, parcel.seller_payout = 5000, 85_000
    second_admin = User(email="payout-reviewer@example.com", full_name="Payout Review", password_hash="test", role="ADMIN")
    other = User(email="other-finance@example.com", full_name="Other Test Seller", password_hash="test", role="SELLER")
    db.add_all([second_admin, Seller(user=other, business_name="Other")])
    db.commit()
    headers = {**cash.headers, "reviewer": {"Authorization": "Bearer " + create_token(second_admin)},
               "other": {"Authorization": "Bearer " + create_token(other)}}

    def call(method, path, who, status, data=None, key=None):
        auth = dict(headers[who])
        if key:
            auth["Idempotency-Key"] = key
        res = cash.client.request(method, "/api/v1/" + path, headers=auth, json=data)
        assert res.status_code == status, res.json()
        return res.json()

    settlement = dict(custody="PLATFORM", evidence_ref="fixture-cod-receipt", shipping_cost="10000", confirmed_amount="100000")
    assert Decimal(call("GET", "seller/finance", "seller", 200)["pending_estimate"]) == 85000
    call("POST", "admin/finance/settlements/1", "admin", 409, settlement)
    collection = cash.handoff("collection", 100_000)
    assert collection.status_code == 201
    assert cash.review(collection.json()["report_id"]).status_code == 200
    call("POST", "admin/finance/settlements/1", "admin", 409, {**settlement, "shipping_cost": "1"})
    for _ in range(2):
        assert Decimal(call("POST", "admin/finance/settlements/1", "admin", 200, settlement)["credit"]) == 85000
    call("GET", "seller/finance", "customer", 403)
    assert Decimal(call("GET", "seller/finance", "other", 200)["available"]) == 0
    bank_details = dict(bank_code="TESTBANK", account_number="000000012345", account_holder="Fixture Beneficiary")
    bank = call("POST", "seller/finance/bank-accounts", "seller", 201, bank_details)
    assert "account_number" not in bank and bank["last_four"] == "2345"
    db.expire_all()
    encrypted = db.get(SellerBankAccount, bank["id"]).encrypted_details
    assert bank_details["account_number"].encode() not in encrypted
    invalid = call("POST", "seller/finance/bank-accounts", "seller", 422, {**bank_details, "bank_code": "private-canary"})
    assert "private-canary" not in str(invalid)
    monkeypatch.setattr(routes.settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(routes.settings, "financial_admin_user_ids", {cash.db.get(User, 99).id, second_admin.id})
    seller_bank_details = call("POST", f"admin/finance/bank-accounts/{bank['id']}/beneficiary", "admin", 200)
    assert seller_bank_details == {**bank_details, "account_holder": "FIXTURE BENEFICIARY"}
    call("POST", f"admin/finance/bank-accounts/{bank['id']}/beneficiary", "seller", 403)
    db.expire_all()
    bank_view_event = db.scalar(select(SellerFinanceEvent).where(
        SellerFinanceEvent.subject_type == "BANK", SellerFinanceEvent.subject_id == str(bank["id"]),
        SellerFinanceEvent.action == "BENEFICIARY_VIEWED"))
    assert bank_view_event and bank_details["account_number"] not in str(bank_view_event.evidence_ref)
    withdrawal = {"bank_account_id": bank["id"], "amount": 40_000}
    call("POST", "seller/finance/withdrawals", "customer", 403, withdrawal, "fixture-customer-denied")
    call("POST", "seller/finance/withdrawals", "seller", 409, withdrawal, "fixture-unverified")
    verify_url = f"admin/finance/bank-accounts/{bank['id']}/verify"
    proof = {**bank_details, "evidence_ref": "fixture-bank-proof"}
    call("POST", verify_url, "admin", 409, {**proof, "account_number": "100000012345"})
    call("POST", verify_url, "admin", 200, proof)
    call("POST", "seller/finance/withdrawals", "other", 404, withdrawal, "fixture-foreign")
    row = call("POST", "seller/finance/withdrawals", "seller", 201, withdrawal, "fixture-request")
    assert call("POST", "seller/finance/withdrawals", "seller", 201, withdrawal, "fixture-request")["id"] == row["id"]
    call("POST", "seller/finance/withdrawals", "seller", 409, {**withdrawal, "amount": 90000}, "fixture-overdraw")
    assert call("GET", "seller/finance/withdrawals", "other", 200) == []
    review = f"admin/finance/withdrawals/{row['id']}/review"
    call("POST", review, "admin", 409, {"status": "PAID"})
    call("POST", review, "admin", 200, {"status": "APPROVED"})
    call("POST", review, "admin", 200, {"status": "PROCESSING"})
    processing_rows = call("GET", "admin/finance/withdrawals", "admin", 200)
    processing_row = next(item for item in processing_rows if item["id"] == row["id"])
    assert processing_row["can_view_beneficiary"] is True
    assert processing_row["can_finish_manual"] is False
    other_row = next(item for item in call("GET", "admin/finance/withdrawals", "reviewer", 200)
                     if item["id"] == row["id"])
    assert other_row["can_view_beneficiary"] is False
    assert other_row["can_finish_manual"] is True
    beneficiary_url = f"admin/finance/withdrawals/{row['id']}/beneficiary"
    call("POST", beneficiary_url, "reviewer", 404)
    revealed = call("POST", beneficiary_url, "admin", 200)
    assert revealed == {**bank_details, "account_holder": "FIXTURE BENEFICIARY"}
    history = call("GET", "seller/finance/withdrawals", "seller", 200)[0]["history"]
    assert [item["action"] for item in history].count("BENEFICIARY_VIEWED") == 1
    paid = dict(status="PAID", amount=40000, beneficiary_last_four="2345", evidence_ref="fixture-transfer-verified")
    call("POST", review, "admin", 409, paid)
    call("POST", review, "reviewer", 409, {**paid, "amount": 39999})
    for _ in range(2):
        assert call("POST", review, "reviewer", 200, paid)["status"] == "PAID"

    retry = call("POST", "seller/finance/withdrawals", "seller", 201, withdrawal, "fixture-failed")
    review = f"admin/finance/withdrawals/{retry['id']}/review"
    call("POST", review, "admin", 200, {"status": "APPROVED"})
    call("POST", review, "admin", 200, {"status": "PROCESSING"})
    failure = dict(status="FAILED", reason="BANK_REJECTED", evidence_ref="fixture-transfer-failed")
    for _ in range(2):
        call("POST", review, "reviewer", 200, failure)
    summary = call("GET", "seller/finance", "seller", 200)
    assert [Decimal(summary[name]) for name in ("available", "reserved", "withdrawn", "reconciliation_difference")] == [
        45000, 0, 40000, 0
    ]
    db.expire_all()
    movements = list(db.scalars(select(WalletTransaction.tx_type).order_by(WalletTransaction.id)))
    assert movements == [CREDIT, HOLD, PAYOUT, HOLD, RELEASE]
    buyer_wallet = Wallet(user_id=1, balance=5000)
    db.add(buyer_wallet)
    db.flush()
    db.add(WalletTransaction(wallet_id=buyer_wallet.id, amount=5000, balance_after=5000, tx_type="REFUND",
                             reference_id="order:31:delivery:1", status="COMPLETED"))
    db.commit()
    refunds = call("GET", "seller/finance/history", "seller", 200)["refunds"]
    assert len(refunds) == 1 and refunds[0]["seller_order_id"] == 1 and Decimal(refunds[0]["amount"]) == 5000
    assert call("GET", "seller/finance/history", "other", 200)["refunds"] == []


def test_calendar_closure_and_signed_quote_revalidation(cash, monkeypatch):
    monkeypatch.setattr(routes.settings, "delivery_calendar_enabled", True)
    future = routes._business_today() + timedelta(days=1)
    seller, customer = cash.headers["seller"], cash.headers["customer"]
    api = cash.client
    date_slot = {"delivery_date": future.isoformat(), "time_slot": "10:00-11:00", "delivery_type": "EXPRESS"}
    closure = f"/api/v1/seller/shops/1/delivery-closures/{future}"
    assert api.put(closure, headers=seller, json={"closed": True}).status_code == 200
    assert api.get("/api/v1/seller/shops/1/delivery-closures", headers=seller).json() == [str(future)]
    cart = api.post("/api/v1/cart/items", headers=customer, json={"product_id": 1, "variant_id": 1, "quantity": 1})
    assert cart.status_code in (200, 201), cart.json()
    slots = api.get("/api/v1/delivery-slots", headers=customer, params=date_slot).json()["slots"]
    assert slots[0]["shops"][0]["reason"] == "shop_closed_date"
    assert api.put(closure, headers=seller, json={"closed": False}).status_code == 200
    location = dict(latitude="10.7900", longitude="106.7100")
    quote_params = {**date_slot, **location}
    quote = api.get("/api/v1/delivery-quote", headers=customer, params=quote_params).json()
    assert quote["eligible"] and quote["quote_id"] and quote["quote_expires_at"]
    assert quote["fee"] == 20000
    checkout = dict(delivery_type="EXPRESS", requested_delivery_date=str(future), requested_time_slot="10:00-11:00",
                    payment_method="COD", recipient_name="Fixture Customer", recipient_phone="0900000001",
                    shipping_address="Fixture address",
                    delivery_quote_token=quote["delivery_quote_token"], expected_total=quote["total_amount"])
    changed = api.post("/api/v1/orders/checkout", headers=customer, json={**checkout, **location, "latitude": "10.79" + "1"})
    assert changed.status_code == 409
    success = api.post("/api/v1/orders/checkout", headers=customer, json={**checkout, **location})
    assert success.status_code in (200, 201), success.json()
    assert api.put(closure, headers=seller, json={"closed": True}).status_code == 409
    appointment = cash.db.scalar(select(DeliveryAppointment))
    assert tuple(value.replace(tzinfo=None) for value in delivery_window(future, "10:00-11:00")) == (
        appointment.starts_at, appointment.ends_at)


def test_shipping_profile_changes_invalidate_quote_even_without_price_change(cash, monkeypatch):
    from app.config import ParcelPricing
    from app.models import DeliveryPackingSnapshot

    monkeypatch.setattr(routes.settings, "parcel_pricing", ParcelPricing(
        version="local-fixture", max_mass_g=3000, max_length_mm=500, max_width_mm=500, max_height_mm=250,
        volumetric_mm3_per_gram=5000, included_grams=250, step_grams=500,
        standard_step_fee_vnd=1000, express_step_fee_vnd=2000,
    ))
    day = routes._business_today() + timedelta(days=1)
    api, h = cash.client, cash.headers
    path = "/api/v1/seller/variants/1/shipping-profile"
    profile = {"mass_g": 450, "length_mm": 200, "width_mm": 100, "height_mm": 100}
    assert api.put(path, headers=h["customer"], json=profile).status_code == 403
    assert api.post("/api/v1/cart/items", headers=h["customer"], json={
        "product_id": 1, "variant_id": 1, "quantity": 2
    }).status_code in (200, 201)
    location = {"latitude": "10.79", "longitude": "106.71"}
    params = {"delivery_date": str(day), "time_slot": "10:00-11:00", "delivery_type": "STANDARD", **location}
    url = "/api/v1/delivery-quote"
    missing = api.get(url, params=params, headers=h["customer"]).json()
    assert not missing["eligible"] and missing["total_fee"] is None and missing["reason"] == "PACKING_PROFILE_REQUIRED"
    assert api.put(path, headers=h["seller"], json=profile).status_code == 200
    quote = api.get(url, params=params, headers=h["customer"]).json()
    assert quote["total_fee"] == 14000 and quote["shops"][0]["packing"]["billable_g"] == 900
    assert api.put(path, headers=h["seller"], json={**profile, "mass_g": 460}).status_code == 200
    checkout = dict(delivery_type="STANDARD", requested_delivery_date=str(day), requested_time_slot="10:00-11:00",
                    payment_method="COD", recipient_name="Fixture Customer", recipient_phone="0900000001",
                    shipping_address="Fixture address", **location)
    place = "/api/v1/orders/checkout"
    changed = api.post(place, headers=h["customer"], json={
        **checkout, "delivery_quote_token": quote["delivery_quote_token"], "expected_total": quote["total_amount"],
    })
    assert changed.status_code == 409 and changed.json()["detail"] == "DELIVERY_QUOTE_CHANGED"
    assert api.put(path, headers=h["seller"], json={**profile, "height_mm": 150}).status_code == 200
    assert api.get(url, params=params, headers=h["customer"]).json()["reason"] == "PARCEL_OUTSIDE_LIMITS"
    assert api.put(path, headers=h["seller"], json={**profile, "mass_g": 460}).status_code == 200
    fresh = api.get(url, params=params, headers=h["customer"]).json()
    res = api.post(place, headers=h["customer"], json={
        **checkout, "delivery_quote_token": fresh["delivery_quote_token"], "expected_total": fresh["total_amount"],
    })
    assert res.status_code in (200, 201), res.json()
    assert Decimal(res.json()["delivery_fee"]) == fresh["total_fee"]
    snapshot = cash.db.scalar(select(DeliveryPackingSnapshot))
    assert snapshot.details == fresh["shops"][0]["packing"]
