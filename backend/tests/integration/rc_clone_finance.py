"""Approved policies and real checkout on the migrated Commercial TEST clone."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
from threading import Barrier
from urllib.parse import urlencode
from uuid import uuid4

import jwt
from sqlalchemy import func, select, text

from app.api import commercial_mis, inventory_costing, routes
from app.auth import ACADEMIC_SESSION, hash_password
from app.commercial_runtime import verify_provenance
from app.config import settings
from app.crm_models import CRMSupportTicket, CRMSupportTicketEvent
from app.database import SessionLocal, engine
from app.models import (
    DeliveryEvent, DeliveryPhoto, DeliverySlot, DeliveryZone, DriverProfile, InventoryBatch, Order,
    Message, Product, ProductVariant, Seller, SellerSettlement, Shop, User, Wallet, WalletTransaction,
)
from app.schemas import VoucherCreateIn
from app.services import (
    commercial_loyalty as loyalty, financial_reconciliation as recon,
    inventory_costing_service as costing, seller_finance_service as finance,
)


AI_PROVIDER_CALLS = Path("/tmp/final-rc-ai-provider-probe")


def install_ai_fixture():
    verify_provenance(engine, "TEST")
    if not settings.commercial_live or settings.commercial_data_mode != "TEST":
        raise RuntimeError("AI probe requires Commercial TEST")
    AI_PROVIDER_CALLS.write_text("", encoding="ascii")

    def advice_stub(result, _context):
        with AI_PROVIDER_CALLS.open("a", encoding="ascii") as calls:
            calls.write("called\n")
        return result

    routes.academic_gemini.commercial_advice = advice_stub


def verify_support_access(call, customer, admin, seller, peer, buyer_id, order_id, first_id, second_id):
    endpoint = "/customer/crm/tickets"
    payload = {"order_id": order_id, "parcel_id": first_id, "category": "DELIVERY",
               "subject": "RC fixture support", "description": "RC private shop A support message"}
    created, _ = call(endpoint, 200, auth=customer, method="POST", data=payload)
    ticket_id = created["id"]
    action = f"/admin/crm/tickets/{ticket_id}/actions"
    update = {"status": "IN_PROGRESS", "message": "RC fixture Admin response"}
    ai = {"message": "Ý nghĩa hoa hồng"}
    claim = SimpleCookie(customer["Cookie"])[ACADEMIC_SESSION].value
    secret = settings.jwt_secret.get_secret_value()
    token = jwt.encode({**jwt.decode(claim, secret, algorithms=["HS256"]),
                        "exp": datetime.now(timezone.utc) - timedelta(seconds=1)}, secret, algorithm="HS256")

    def state():
        with SessionLocal() as db:
            ticket = db.get(CRMSupportTicket, ticket_id)
            counts = [db.scalar(select(func.count(table.id))) for table in
                      (CRMSupportTicket, CRMSupportTicketEvent, Message)]
            advice = db.scalar(text("SELECT count(*) FROM commercial_ai_advice"))
            return ticket.status, counts, advice, AI_PROVIDER_CALLS.read_text(encoding="ascii")

    before = state()
    for auth, denied in ((None, 401), (seller, 403), (peer["DRIVER"], 403),
                         ({"Cookie": f"{ACADEMIC_SESSION}={token}"}, 401)):
        call(endpoint, denied, auth=auth)
        call(endpoint, denied, auth=auth, method="POST", data=payload)
        call(action, denied, auth=auth, method="POST", data=update)
        call("/ai/search", denied, auth=auth, method="POST", data=ai)
    call(endpoint, 404, auth=peer["CUSTOMER"], method="POST", data=payload)
    call(endpoint, 404, auth=peer["CUSTOMER"], method="POST",
         data={**payload, "order_id": None, "parcel_id": second_id})
    call(action, 403, auth=peer["CUSTOMER"], method="POST", data=update)
    other, _ = call(endpoint, 200, auth=peer["CUSTOMER"])
    assert other["tickets"] == []
    own, _ = call(endpoint, 200, auth=customer)
    assert any(row["id"] == ticket_id and row["description"] == payload["description"] for row in own["tickets"])

    profile = f"/seller/crm/customers/{buyer_id}"
    same_shop, _ = call(profile, 200, auth=seller)
    other_shop, _ = call(profile, 200, auth=peer["SELLER"])
    assert ticket_id in {row["id"] for row in same_shop["tickets"]}
    assert ticket_id not in {row["id"] for row in other_shop["tickets"]}
    call(profile, 403, auth=peer["DRIVER"])

    with SessionLocal.begin() as db:
        db.get(User, buyer_id).status = "LOCKED"
        peer_seller = db.scalar(select(User).where(User.email == "rc-seller@example.org"))
        pending_seller_id = peer_seller.id
        peer_seller.status = "PENDING_REVIEW"
    for auth, denied in ((customer, 401), (peer["SELLER"], 403)):
        call(endpoint, denied, auth=auth)
        call(endpoint, denied, auth=auth, method="POST", data=payload)
        call(action, denied, auth=auth, method="POST", data=update)
        call("/ai/search", denied, auth=auth, method="POST", data=ai)
    call(profile, 403, auth=peer["SELLER"])
    with SessionLocal.begin() as db:
        db.get(User, buyer_id).status = "ACTIVE"
        db.get(User, pending_seller_id).status = "ACTIVE"
    call("/ai/chat", 200, method="POST", data=ai)  # Public rules-based chat stays available.
    assert state() == before

    response, _ = call("/ai/search", 200, auth=customer, method="POST", data=ai)
    assert response["intent"] in {"FLOWER_MEANING", "PRODUCT_SEARCH"}
    reviewed, _ = call(action, 200, auth=admin, method="POST", data=update)
    assert reviewed["status"] == update["status"]
    assert [entry["message"] for entry in reviewed["history"]][-1] == update["message"]
    assert AI_PROVIDER_CALLS.read_text(encoding="ascii") == before[3] + "called\n"


def run(call, login, address, date, base_checkout):
    if not (settings.commercial_live and settings.commercial_data_mode == "TEST" and recon.enabled()):
        raise RuntimeError("Final RC finance fixture requires Commercial TEST")
    verify_provenance(engine, "TEST")
    from app.crm_models import CRMPolicyVersion

    today = routes._business_today()
    with SessionLocal() as db:
        people = {u.role: u for u in db.scalars(select(User).where(User.email.in_(
            ["admin@example.org", "customer@example.org", "seller@example.org", "driver@example.org"])))}
        admin, buyer, seller_a, driver = (people[k] for k in ("ADMIN", "CUSTOMER", "SELLER", "DRIVER"))
        shop_a = db.scalar(select(Shop).join(Seller).where(Seller.user_id == seller_a.id))
        peers = {}
        for role in ("SELLER", "CUSTOMER", "DRIVER"):
            user = User(email=f"rc-{role.lower()}@example.org", full_name=f"RC Fixture {role}",
                        role=role, status="ACTIVE", password_hash=hash_password(os.environ[f"FIXTURE_{role}_PASSWORD"]))
            db.add(user)
            peers[role] = user
        db.flush()
        seller_b = peers["SELLER"]
        db.add(DriverProfile(user_id=peers["DRIVER"].id, full_name="RC Fixture Driver", phone="0900000011",
                             vehicle_type="MOTORBIKE", status="AVAILABLE"))
        shop_b = Shop(seller=Seller(user=seller_b, business_name="RC Fixture B", verification_status="VERIFIED",
                                    commission_rate=5),
                      name="RC Fixture B", address="Fixture pickup B", city="Hồ Chí Minh", district="Quận 1",
                      latitude=Decimal("10.774"), longitude=Decimal("106.70"), delivery_radius_km=12,
                      express_radius_km=8, opening_time="07:00", closing_time="21:00", status="ACTIVE")
        db.add_all([DeliverySlot(shop=shop_b, time_slot="17:00-18:00", capacity=10),
                    DeliveryZone(shop=shop_b, zone_name="RC Zone", radius_km=12, pricing_modifier=1)])
        variants = []
        for label, shop, price in (("A", shop_a, 40000), ("B", shop_b, 30000)):
            product = Product(shop=shop, name=f"RC Fixture Bouquet {label}", base_price=price, status="ACTIVE")
            variant = ProductVariant(product=product, sku=f"RC-FLOWER-{label}", name="Gói hoa TEST",
                                     price=price, stock_quantity=0)
            db.add(variant)
            variants.append(variant)
        db.flush()
        a, b = variants
        db.add(InventoryBatch(variant=b, batch_code="RC-UNCOSTED", quantity=5, available_quantity=5,
                              expires_at=today + timedelta(days=10)))
        db.commit()
        vendor = inventory_costing.save_supplier(shop_a.id, "rc-vendor",
            inventory_costing.SupplierIn(code="rc-vendor", name="RC Supplier"), seller_a, db)
        inventory_costing.receive(shop_a.id, inventory_costing.ReceiptIn(
            variant_id=a.id, supplier_id=vendor["id"], code="RC-COSTED", quantity=5, unit_cost=15000,
            received_on=today, expires_on=today + timedelta(days=10), policy="FEFO", evidence="rc-intake"),
            str(uuid4()), seller_a, db)
        lot_a, lot_b = (db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant.id))
                        for variant in variants)
        identity = (buyer.id, admin.id, driver.id)
        stock = (lot_a.id, lot_b.id)
        selection = [
            {"product_id": variant.product_id, "variant_id": variant.id, "quantity": 2}
            for variant in variants
        ]
        terms = {"earn_vnd": 1000000, "earn_points": 1, "redeem_vnd": 100, "expiry_days": 365, "max_redeem_percent": 10}
        draft = commercial_mis.create_crm_policy_draft(
            commercial_mis.CRMPolicyDraftIn(policy_type="LOYALTY", policy_json=terms), user=admin, db=db)
        commercial_mis.confirm_loyalty(draft["id"], user=admin, db=db)
        policy = db.get(CRMPolicyVersion, draft["id"])
        original = Order(order_code="TEST-RC-POINT-FIXTURE", customer_id=buyer.id, total_amount=50000,
                         shipping_address="TEST address", recipient_name="Fixture Recipient",
                         recipient_phone="0900000001", requested_delivery_date=today)
        db.add(original)
        db.flush()
        loyalty.snapshot_order(db, original, policy)
        now = loyalty.utcnow()
        old = loyalty.Ledger(db, buyer.id, now - timedelta(days=2))
        old.append(original, policy.id, "EARN", "rc-expired-seed", 4, expires_at=now - timedelta(days=1))
        live = loyalty.Ledger(db, buyer.id, now)
        live.append(original, policy.id, "EARN", "rc-available-seed", 50, expires_at=now + timedelta(days=30))
        assert live.account.available == 50
        db.commit()
        for name, source, rate, discount, author in (
            ("RC-SHOP", "SELLER", 0, 1001, seller_a),
            ("RC-PLATFORM", "PLATFORM", 10000, 1001, admin),
            ("RC-SHARED", "CO_FUNDED", 4500, 10001, admin),
        ):
            all_shops = source == "PLATFORM"
            voucher = routes.create_voucher(VoucherCreateIn(
                code=name, name=name, discount_type="FIXED", discount_value=discount,
                scope="PLATFORM" if all_shops else "SHOP", shop_id=None if all_shops else shop_a.id,
                budget_vnd=50000, funded_by=source), user=author, db=db)
            if source != "SELLER":
                proposed = routes.create_voucher_funding_draft(voucher.id, routes.VoucherFundingDraftIn(
                    funded_by=source, platform_bps=rate, commission_basis="SELLER_GOODS_BEFORE_COMMISSION",
                    refund_budget="PRORATE_VERIFIED_LINES"), user=admin, db=db)
                routes.approve_voucher_funding(voucher.id, proposed["id"], user=admin, db=db)
        shops = (shop_a.id, shop_b.id)
        owners = (seller_a.id, seller_b.id)

    customer = login("CUSTOMER")
    admin = login("ADMIN")
    seller_session = login("SELLER")
    peer = {role: login(role, f"rc-{role.lower()}@example.org")
            for role in ("CUSTOMER", "SELLER", "DRIVER")}
    non_finance = login("ADMIN", "historical-maker@example.org")
    location = f"/admin/routing-locations/shop/{shops[1]}"
    result, _ = call(location, 200, auth=admin)
    call(location, 200, auth=admin, method="PUT", data={"fingerprint": result["fingerprint"], "evidence_reference": "RC fixture B"})

    def quote(code, points, expected=200):
        query = urlencode(dict(address_id=address["id"], delivery_date=date, delivery_type="STANDARD",
                               voucher_code=code, loyalty_points=points))
        result, _ = call("/delivery-quote?" + query, expected, auth=customer)
        return result

    def checkout(code, points, method, expected_total):
        offer = quote(code, points)
        assert offer["eligible"] and Decimal(offer["total_amount"]) == expected_total
        data = {**base_checkout, "payment_method": method, "voucher_code": code, "loyalty_points": points,
                "delivery_quote_token": offer["delivery_quote_token"], "expected_total": offer["total_amount"]}
        extra = {"Idempotency-Key": str(uuid4())}
        order, _ = call("/orders/checkout", 201, auth=customer, method="POST", data=data, extra=extra)
        retry, _ = call("/orders/checkout", 200, auth=customer, method="POST", data=data, extra=extra)
        assert order["id"] == retry["id"]
        return order["id"]

    for code, points, split in (("RC-SHOP", 3, (1001, 0)), ("RC-PLATFORM", 0, (0, 1001))):
        call("/cart/items", 200, auth=customer, method="POST", data={**selection[0], "quantity": 1})
        if points:
            quote(code, 39, 409) # 10% of 38,999 VND permits at most 38 points.
        order_id = checkout(code, points, "COD", 47999 - points * 100)
        with SessionLocal.begin() as db:
            assert db.execute(text("""
                SELECT f.seller_vnd,f.platform_vnd FROM commercial_voucher_item_funding f
                JOIN order_items i ON i.id=f.order_item_id WHERE i.order_id=:id
            """), {"id": order_id}).one() == split
            assert loyalty.Ledger(db, identity[0]).account.held == points
        call(f"/orders/{order_id}/cancel", 200, auth=customer, method="POST")
        with SessionLocal.begin() as db:
            ledger = loyalty.Ledger(db, identity[0]).account
            assert ledger.available == 50 and not ledger.held

    for item in selection:
        call("/cart/items", 200, auth=customer, method="POST", data=item)
    order_id = checkout("RC-SHARED", 10, "WALLET", 146999)

    call(f"/orders/{order_id}", 404, auth=peer["CUSTOMER"])
    call(f"/orders/{order_id}/cancel", 403, method="POST", auth=peer["CUSTOMER"])
    call(f"/orders/{order_id}/delivery-otp", 404, auth=peer["CUSTOMER"])
    call(f"/orders/{order_id}/delivery-photos", 403, auth=peer["CUSTOMER"])
    call(f"/seller/products/{selection[0]['product_id']}", 404, method="DELETE", auth=peer["SELLER"])
    with SessionLocal() as db:
        photo = db.scalar(select(DeliveryPhoto.id).order_by(DeliveryPhoto.id).limit(1))
    call(f"/delivery-photos/{photo}/content", 404, auth=peer["DRIVER"])
    call(f"/delivery-photos/{photo}/content", 404, auth=peer["SELLER"])
    call(f"/delivery-photos/{photo}/content", 404, auth=peer["CUSTOMER"])
    thread, _ = call("/conversations", 201, auth=customer, method="POST", data={"shop_id":shops[0]})
    conversation = f"/conversations/{thread['id']}/messages"
    for principal in ("CUSTOMER","SELLER"):
        call(conversation, 403, auth=peer[principal])
        call(conversation, 403, method="POST", auth=peer[principal], data={"content":"RC isolated fixture"})
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Message.id)).where(Message.conversation_id == thread["id"])) == 0
        assert db.get(Product, selection[0]["product_id"]).status == "ACTIVE"
    call("/admin/finance/settlements", 403, auth=non_finance)
    call("/admin/finance/settlements", 403, auth=peer["SELLER"])
    call("/drivers/wallet", 403, auth=peer["CUSTOMER"])
    call("/seller/finance", 403, auth=peer["DRIVER"])
    with SessionLocal() as db:
        parcel_id = next(parcel.id for parcel in db.get(Order, order_id).seller_orders if parcel.shop_id == shops[0])
    path = f"/admin/finance/settlements/{parcel_id}"
    settlement_data = {"custody":"PLATFORM", "evidence_ref":"RC-denied-payment-proof",
                       "shipping_cost":9000, "confirmed_amount":78499}
    confirmation, _ = call("/admin/finance/confirmation", 200, method="POST", auth=non_finance,
         data={"password": os.environ["FIXTURE_ADMIN_PASSWORD"], "path": path,
               "fingerprint": sha256(json.dumps(settlement_data).encode()).hexdigest()})
    call(path, 403, method="POST", auth=non_finance, data=settlement_data,
         extra={"X-Finance-Confirmation":confirmation["confirmation"]})
    with SessionLocal() as db:
        assert db.get(SellerSettlement, parcel_id) is None

    with SessionLocal() as db:
        order = db.get(Order, order_id)
        assert order.payment.amount == order.total_amount == 146999
        assert (order.subtotal, order.delivery_fee, order.discount_amount) == (140000, 18000, 11001)
        parcels = {parcel.shop_id: parcel for parcel in order.seller_orders}
        items = {item.shop_id: item for item in order.items}
        assert set(parcels) == set(items) == set(shops)
        first, second = [parcels[shop] for shop in shops]
        assert (first.subtotal, first.commission_amount, first.seller_payout) == (69499, 3725, 70774)
        assert (second.subtotal, second.commission_amount, second.seller_payout) == (59500, 2975, 57025)
        buyer_wallet = db.scalar(select(Wallet).where(Wallet.user_id == identity[0]))
        buyer_wallet_id = buyer_wallet.id
        assert buyer_wallet.balance == 112001
        assert loyalty.Ledger(db, identity[0]).account.available == 40
        assert len([r for r in loyalty.history(db, identity[0]) if r["order_id"] == order.id and r["entry_type"] == "REDEEM"]) == 2
        assert db.execute(text("""
            SELECT f.discount_vnd,f.seller_vnd,f.platform_vnd FROM commercial_voucher_item_funding f
            WHERE f.order_item_id=:id
        """), {"id":items[shops[0]].id}).one() == (10001, 5501, 4500)
        assert [db.get(InventoryBatch, batch).available_quantity for batch in stock] == [3, 3]
        seller_wallet_before = {}
        for shop, seller_id in zip(shops, owners):
            seller = db.get(User, seller_id)
            wallet = db.scalar(select(Wallet).where(Wallet.user_id == seller_id))
            seller_wallet_before[shop] = finance.available(db, wallet.id) if wallet else Decimal(0)
            parcel = parcels[shop]
            lots = costing.allocation(db, parcel)
            inventory_costing.confirm_dispatch(shop, parcel.id, inventory_costing.PickupIn(
                lots=lots, evidence="RC fixture packing"), seller, db)
            job = parcel.delivery.job
            job.driver_id = db.scalar(select(DriverProfile.id).where(DriverProfile.user_id == identity[2]))
            job.picked_up_at = job.delivered_at = loyalty.utcnow()
            pickup = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="PICKED_UP",
                                   actor_user_id=identity[2], to_status="PICKED_UP", metadata_json={})
            db.add(pickup)
            db.flush()
            costing.record_pickup(db, parcel, pickup)
            costing.record_pickup(db, parcel, pickup)
            parcel.status = parcel.delivery.status = job.status = "DELIVERED"
        order.status = "DELIVERED"
        db.commit()
        first_id, second_id = first.id, second.id
        first_job = first.delivery.job.id
        first_item_id = items[shops[0]].id
        issue_rows = db.execute(text("""
            SELECT parcel_id,quantity,unit_cost FROM inventory_issues WHERE parcel_id IN (:a,:b)
            ORDER BY parcel_id
        """), {"a":first_id,"b":second_id}).all()
        assert {pid:(count,cost) for pid,count,cost in issue_rows} == {first_id:(2,15000),second_id:(2,None)}

    call(f"/drivers/jobs/{first_job}", 404, auth=peer["DRIVER"])
    with SessionLocal.begin() as db:
        db.get(User, owners[1]).status = "PENDING_REVIEW"
    call("/seller/products", 403, auth=peer["SELLER"])
    with SessionLocal.begin() as db:
        db.get(User, owners[1]).status = "ACTIVE"

    def refund(number, amount, share):
        def submit(session):
            return recon.submit_case(session, first_id, "REFUND", identity[1], f"rc-refund-{number}", "TEST_RETURN",
                f"rc-proof-{number}", {"goods":str(amount), "freight":"0", "seller_share":str(share),
                "funded_by":"PLATFORM", "channel":"WALLET",
                "refund_lines":[{"item_id":first_item_id,"goods_vnd":amount}]}).id
        with SessionLocal.begin() as db:
            case_id = submit(db)
        gate = Barrier(2, timeout=8)
        def apply(_):
            with SessionLocal.begin() as worker:
                gate.wait()
                assert submit(worker) == case_id
                applied = recon.decide_case(worker, case_id, identity[1], "APPLIED", "VERIFIED",
                                            f"rc-proof-{number}", None, Decimal(amount))
                return (applied.id, applied.outcome)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, replay = list(pool.map(apply, range(2)))
        assert first == replay
        return first

    pre_case, before = refund(1, 10000, 8000)
    assert Decimal(before["platform_subsidy_reversed_vnd"]) == 719
    with SessionLocal.begin() as db:
        settlements = []
        for parcel_id, paid in ((first_id, 78499), (second_id, 68500)):
            # Each parcel needs its own unique evidence reference; a replay must keep it.
            args = (db, parcel_id, identity[1], "PLATFORM", f"rc-capture-parcel-{parcel_id}",
                    Decimal(9000), Decimal(paid))
            record = finance.reconcile_parcel(*args)
            assert finance.reconcile_parcel(*args).ledger_id == record.ledger_id
            assert db.get(WalletTransaction, record.ledger_id).amount == record.credit
            settlements.append(record.credit)
        assert settlements == [62091, 57025]
    post_case, after = refund(2, 20000, 16000)
    assert Decimal(after["platform_subsidy_reversed_vnd"]) == 1439
    assert Decimal(after["recovered_from_wallet"]) == 17367 and Decimal(after["refund_debt"]) == 0

    with SessionLocal() as db:
        assert db.get(Wallet, buyer_wallet_id).balance == 142001
        ledger = loyalty.Ledger(db, identity[0]).account
        assert ledger.available == 42 and ledger.debt == ledger.held == 0
        expected_entries = [
            ("PAYMENT", str(order_id), 146999, 112001),
            ("REFUND", f"order:{order_id}:finance-refund:{pre_case}", 10000, 122001),
            ("REFUND", f"order:{order_id}:finance-refund:{post_case}", 20000, 142001),
        ]
        entries = db.execute(select(WalletTransaction.tx_type, WalletTransaction.reference_id,
            WalletTransaction.amount, WalletTransaction.balance_after).where(
            WalletTransaction.wallet_id == buyer_wallet_id,
            WalletTransaction.reference_id.in_([entry[1] for entry in expected_entries]),
            WalletTransaction.status == "COMPLETED").order_by(WalletTransaction.id)).all()
        assert entries == expected_entries
        recoveries = db.scalars(select(WalletTransaction.amount).where(
            WalletTransaction.tx_type == finance.REFUND_RECOVERY,
            WalletTransaction.reference_id.in_((pre_case, post_case)))).all()
        assert recoveries == [17367]
        for parcel_id in (first_id, second_id):
            assert recon.obligation(db, parcel_id, "REFUND") == 0
            assert recon.obligation(db, parcel_id, "COMMISSION") == 0
        owed = [finance.available(db, db.scalar(select(Wallet.id).where(Wallet.user_id == owner))) -
                seller_wallet_before[shop] for shop, owner in zip(shops, owners)]
        assert owed == [44724, 57025]
        assert db.execute(text("""
            SELECT count(*),sum(goods_vnd),sum(seller_vnd),sum(platform_vnd)
            FROM commercial_voucher_funding_refunds WHERE order_item_id=:id
        """), {"id":first_item_id}).one() == (2,30000,2375,1942)
        db.commit()
        for case, condition in ((pre_case,"GOOD"), (post_case,"DAMAGED")):
            entry = inventory_costing.ReturnIn(batch_id=stock[0], quantity=1, condition=condition,
                evidence=f"rc-return-{condition}", refund_case_id=case)
            seller = db.get(User, owners[0])
            idem = str(uuid4())
            assert inventory_costing.return_item(shops[0], first_item_id, entry, idem, seller, db) == (
                inventory_costing.return_item(shops[0], first_item_id, entry, idem, seller, db))
        assert (db.get(InventoryBatch,stock[0]).available_quantity, db.get(InventoryBatch,stock[0]).wasted_quantity,
                db.get(InventoryBatch,stock[1]).available_quantity) == (4,1,3)

    period = urlencode({"start": today - timedelta(days=1), "end": today + timedelta(days=1), "source":"TEST"})
    from csv import DictReader
    from io import StringIO
    report, _ = call("/admin/mis/finance?" + period, 200, auth=admin)
    export, _ = call("/admin/mis/finance?" + period + "&format=csv", 200, auth=admin)
    by_parcel = {int(row["Mã kiện"]):row for row in DictReader(StringIO(export))}
    selected = {row["seller_order_id"]:row for row in report["rows"] if row["order_id"] == order_id}
    assert set(selected) == {first_id, second_id}
    def money_fields(row, *fields):
        return tuple(Decimal(row[field]) for field in fields)

    assert {pid: money_fields(row, "goods_vnd", "shipping_charge_vnd", "collected_allocated_vnd",
                              "commission_vnd", "refund_vnd", "wallet_credit_vnd")
            for pid, row in selected.items()} == {first_id: (69499, 9000, 78499, 3725, 30000, 62091),
                                                second_id: (59500, 9000, 68500, 2975, 0, 57025)}
    for pid, row in selected.items():
        assert Decimal(by_parcel[pid]["Hoàn tiền VND"]) == Decimal(row["refund_vnd"])
        assert Decimal(by_parcel[pid]["GMV VND"]) == Decimal(row["goods_vnd"])


    costing_period = urlencode({"start": today - timedelta(days=1), "end": today + timedelta(days=1)})
    for shop, participant, sku, known in ((shops[0], seller_session, "RC-FLOWER-A", True),
                                          (shops[1], peer["SELLER"], "RC-FLOWER-B", False)):
        path = f"/seller/inventory-costing/{shop}/report"
        model, _ = call(path + "?" + costing_period, 200, auth=participant)
        data, _ = call(path + ".csv?" + costing_period, 200, auth=participant)
        product = next(row for row in model["skus"] if row["sku"] == sku)
        csv_product = next(row for row in DictReader(StringIO(data)) if row["Mã"] == sku)
        assert product["sold_units"] == 2 and product["costed_units"] == (2 if known else 0)
        assert product["known"] == known and product["returned_units"] == (2 if known else 0)
        if known:
            assert Decimal(product["cogs"]) == Decimal(csv_product["Giá vốn VND"]) == 15000
        else:
            assert model["cogs_vnd"] is None and model["gross_profit_vnd"] is None
            assert csv_product["Giá vốn VND"] == ""
    call(f"/seller/inventory-costing/{shops[0]}/report?" + costing_period, 404, auth=peer["SELLER"])
    verify_support_access(call, customer, admin, seller_session, peer, identity[0], order_id,
                          first_id, second_id)
