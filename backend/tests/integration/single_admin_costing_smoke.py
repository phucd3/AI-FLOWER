"""PostgreSQL TEST probe for single Admin, returned stock and historical costing."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace

from fastapi import HTTPException, Response
from PIL import Image
from sqlalchemy.exc import DBAPIError
from sqlalchemy import select, text

from app.api import commercial_mis, inventory_costing, routes
from app.commercial_runtime import verify_ledger, verify_provenance
from app.config import settings
from app.database import engine, SessionLocal
from app.models import (Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, InventoryBatch, Order, OrderItem,
                        Payment, ProductVariant, Seller, SellerOrder, SellerSettlement, User, Voucher, VoucherRedemption,
                        Shop, WalletTransaction)
from app.schemas import VoucherCreateIn
from app.services import cod_service as cod, commercial_loyalty, inventory_costing_service as costing, inventory_service


def reject(status, operation):
    try:
        operation()
    except HTTPException as exc:
        assert exc.status_code == status, (exc.status_code, exc.detail)
    else:
        raise AssertionError(f"Expected HTTP {status}")


def probe_loyalty(db, buyer, admin, source):
    from app.crm_models import CRMPolicyVersion
    from app.models import FinancialCase

    now = commercial_loyalty.utcnow()
    wallet_entries = db.scalar(text("SELECT count(*) FROM wallet_transactions"))
    terms = {"earn_vnd": 10, "earn_points": 1, "redeem_vnd": 1, "expiry_days": 1, "max_redeem_percent": 10}
    draft = commercial_mis.create_crm_policy_draft(
        commercial_mis.CRMPolicyDraftIn(policy_type="LOYALTY", policy_json=terms), user=admin, db=db)
    commercial_mis.confirm_loyalty(draft["id"], user=admin, db=db)
    policy = db.get(CRMPolicyVersion, draft["id"])
    commercial_loyalty.snapshot_order(db, source.order, policy)
    assert commercial_loyalty.earned_points(Decimal("19.99"), terms) == 1
    # A paid/refunded sibling is not a verified cash collection for this parcel.
    commercial_loyalty.sync_order_award(db, source.order, now=now)
    assert commercial_mis.crm_customer_loyalty(user=buyer, db=db)["balance_points"] == 0
    job = source.delivery.job
    receipt = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type=cod.COLLECTION,
        actor_user_id=admin.id, to_status=job.status, metadata_json={"outcome":"COLLECTED","amount":"110","seller_order_id":source.id})
    db.add(receipt)
    db.flush()
    db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type=cod.REVIEW,
        actor_user_id=admin.id, to_status=job.status, metadata_json={"report_event_id":receipt.id,"approved":True}))
    db.flush()
    commercial_loyalty.sync_order_award(db, source.order, now=now)
    commercial_loyalty.sync_order_award(db, source.order, now=now)
    assert commercial_mis.crm_customer_loyalty(user=buyer, db=db)["balance_points"] == 5
    reject(403, lambda: commercial_mis.admin_crm_customer_loyalty(buyer.id, user=buyer, db=db))
    assert commercial_mis.admin_crm_customer_loyalty(buyer.id, user=admin, db=db)["balance_points"] == 5

    def new_order():
        original = source.order
        order = Order(customer_id=buyer.id, total_amount=100, subtotal=100,
            shipping_address=original.shipping_address, recipient_name=original.recipient_name,
            recipient_phone=original.recipient_phone, requested_delivery_date=original.requested_delivery_date)
        db.add(order)
        db.flush()
        commercial_loyalty.snapshot_order(db, order, policy)
        return order

    first, second = new_order(), new_order()
    candidate_ids = (first.id, second.id)
    target_customer, policy_id = buyer.id, policy.id
    db.commit()
    gate = Barrier(2, timeout=5)

    def hold_four(order_id):
        with SessionLocal() as worker:
            order = worker.get(Order, order_id)
            gate.wait()
            try:
                commercial_loyalty.Ledger(worker, target_customer, now).hold(order, policy_id, 4)
            except HTTPException as exc:
                assert exc.status_code == 409
                return None
            worker.commit()
            return order_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        winner, = [result for result in pool.map(hold_four, candidate_ids) if result]
    held = db.get(Order, winner)
    ledger = commercial_loyalty.Ledger(db, buyer.id, now)
    assert ledger.account.held == 4 and ledger.account.available == 1
    ledger.finish_hold(held, capture=True)
    ledger.finish_hold(held, capture=True)
    leftover = first if first.id != winner else second
    ledger.hold(leftover, policy_id, 1)
    db.commit()
    end = now + timedelta(days=1)
    expired = commercial_loyalty.Ledger(db, buyer.id, end)
    expired.finish_hold(leftover, capture=False)
    assert not expired.account.available and not expired.account.held
    db.commit()

    for number, goods, debt in ((1, 20, 1), (2, 10, 2), (3, 20, 4)):
        db.add(FinancialCase(id=f"{10 + number:032x}", parcel_id=source.id, kind="REFUND", status="APPLIED",
            request_key=f"test-loyalty-refund-{number}", submitted_by=admin.id,
            reason_code="CUSTOMER_RETURN", evidence_ref="loyalty-test",
            details={"goods": str(goods), "freight": "0", "seller_share": "0"}))
        db.flush()
        commercial_loyalty.sync_order_award(db, source.order, now=end)
        commercial_loyalty.sync_order_award(db, source.order, now=end)
        state = commercial_loyalty.Ledger(db, buyer.id, end).account
        assert state.available == 0 and state.debt == debt
        db.commit()
    grant_rows = commercial_loyalty.history(db, buyer.id)
    assert sum(row["entry_type"] == "EARN" for row in grant_rows) == 1
    assert sum(row["entry_type"] == "REDEEM" for row in grant_rows) == 1
    assert sum(row["entry_type"] == "REVERSAL" for row in grant_rows) == 3
    next_order = new_order()
    next_order.status = "DELIVERED"
    next_order.payment_status = "PAID"
    next_order.payment = Payment(method="WALLET", amount=100, status="PAID", paid_at=end)
    db.add(SellerOrder(order_id=next_order.id, seller_id=source.seller_id, shop_id=source.shop_id,
                      subtotal=100, status="DELIVERED"))
    db.flush()
    commercial_loyalty.sync_order_award(db, next_order, now=end)
    account = commercial_loyalty.Ledger(db, buyer.id, end).account
    assert account.available == 6 and account.debt == 0
    assert commercial_loyalty.Ledger(db, buyer.id, end + timedelta(days=1)).account.debt == 0
    second_shop = Shop(seller_id=source.seller_id, name="TEST redelivery")
    db.add(second_shop)
    db.flush()
    retry = SellerOrder(order=next_order, seller_id=source.seller_id, shop_id=second_shop.id,
                        subtotal=30, status="FAILED")
    next_order.subtotal = next_order.total_amount = next_order.payment.amount = 130
    db.add(retry)
    db.flush()
    for status, expected in (("FAILED", 6), ("DELIVERED", 9)):
        retry.status = status
        db.flush()
        commercial_loyalty.sync_order_award(db, next_order, now=end)
        commercial_loyalty.sync_order_award(db, next_order, now=end)
        balance = commercial_loyalty.Ledger(db, buyer.id, end).account.available
        assert balance == expected, (status, balance, expected)
    for number, goods, expected in ((1, 20, 7), (2, 20, 5)):
        db.add(FinancialCase(id=f"{40 + number:032x}", parcel_id=next_order.seller_orders[0].id,
            kind="REFUND", status="APPLIED", request_key=f"redelivery-refund-{number}",
            submitted_by=admin.id, reason_code="CUSTOMER_RETURN", evidence_ref="loyalty-test",
            details={"goods": str(goods), "freight": "0", "seller_share": "0"}))
        db.flush()
        commercial_loyalty.sync_order_award(db, next_order, now=end)
        commercial_loyalty.sync_order_award(db, next_order, now=end)
        assert commercial_loyalty.Ledger(db, buyer.id, end).account.available == expected
    # Source refund while a second order holds the last available points.
    spend = new_order()
    spend.payment = Payment(method="WALLET", amount=100, status="PAID", paid_at=end)
    basket = SellerOrder(order=spend, shop_id=source.shop_id, seller_id=source.seller_id,
                         status="CONFIRMED", subtotal=100)
    db.add(basket)
    db.flush()
    db.execute(text("""INSERT INTO commercial_loyalty_checkout(order_id,policy_id,points,rate_vnd,discount_vnd)
                       VALUES (:o,:p,5,1,5)"""), {"o": spend.id, "p": policy.id})
    db.execute(text("""INSERT INTO commercial_loyalty_parcel_discount(parcel_id,order_id,points,discount_vnd)
                       VALUES (:b,:o,5,5)"""), {"b": basket.id, "o": spend.id})
    ledger = commercial_loyalty.Ledger(db, buyer.id, end)
    ledger.hold(spend, policy.id, 5, parcel_id=basket.id)
    next_order.payment.status = "REFUNDED"
    commercial_loyalty.sync_order_award(db, next_order, now=end)
    ledger = commercial_loyalty.Ledger(db, buyer.id, end)
    assert ledger.account.held == 5 and ledger.account.available == 0
    ledger.finish_hold(spend, capture=True, parcel_id=basket.id)
    ledger.finish_hold(spend, capture=True, parcel_id=basket.id)
    # The source grant also paid four points of pre-existing debt. Refunding
    # it reopens those four in addition to the five just captured.
    assert ledger.account.debt == 9, ledger.account.debt
    # Subsequent earning covers the deficit. Returning the original spend
    # also releases the corresponding offset up to its original expiry.
    replacement = new_order()
    replacement.payment = Payment(method="WALLET", amount=90, status="PAID", paid_at=end)
    replacement.subtotal = replacement.total_amount = 90
    db.add(SellerOrder(order=replacement, shop_id=source.shop_id, seller_id=source.seller_id,
                       status="DELIVERED", subtotal=90))
    db.flush()
    commercial_loyalty.sync_order_award(db, replacement, now=end)
    for number, goods, restored, subsidy in ((1, 35, 1, 2), (2, 30, 3, 1), (3, 35, 5, 2)):
        details = {"goods": str(goods), "freight": "0", "seller_share": "0"}
        assert commercial_loyalty.refund_subsidy_vnd(db, basket, details) == subsidy
        db.add(FinancialCase(id=f"{60 + number:032x}", parcel_id=basket.id,
            kind="REFUND", status="APPLIED", request_key=f"redeemed-refund-{number}", submitted_by=admin.id,
            reason_code="CUSTOMER_RETURN", evidence_ref="loyalty-test", details=details))
        db.flush()
        commercial_loyalty.sync_spent_refunds(db, spend, now=end)
        commercial_loyalty.sync_spent_refunds(db, spend, now=end)
        account = commercial_loyalty.Ledger(db, buyer.id, end).account
        assert (account.available, account.debt, account.held) == (restored, 0, 0)
    assert commercial_loyalty.Ledger(db, buyer.id, end + timedelta(days=1)).account.available == 0
    assert db.scalar(text("SELECT count(*) FROM wallet_transactions")) == wallet_entries
    db.commit()


def run():
    if settings.commercial_data_mode != "TEST" or not settings.commercial_live:
        raise RuntimeError("Fixture is only available on Commercial TEST")
    verify_provenance(engine, "TEST")
    settings.commercial_finance_approval_mode = "SINGLE_ADMIN"
    settings.seller_finance_enabled = settings.financial_reconciliation_enabled = True
    with SessionLocal() as db:
        users = {user.role: user for user in db.scalars(select(User).where(
            User.email.in_(["admin@example.org", "customer@example.org", "seller@example.org", "driver@example.org"])))}
        admin, buyer, seller_user, driver = (users[role] for role in ("ADMIN", "CUSTOMER", "SELLER", "DRIVER"))
        settings.financial_admin_user_ids = {admin.id}
        seller = db.scalar(select(Seller).where(Seller.user_id == seller_user.id))
        shop = seller.shops[0]
        variant = db.scalar(select(ProductVariant).where(ProductVariant.sku == "TEST-ROSE"))
        today = datetime.now(inventory_costing.VN).date()
        vendor = inventory_costing.save_supplier(shop.id, "probe", inventory_costing.SupplierIn(code="probe", name="Probe Supplier"),
                                                 seller_user, db)
        inventory_costing.receive(shop.id, inventory_costing.ReceiptIn(
            variant_id=variant.id, supplier_id=vendor["id"], code="VERIFIED-TEST-SALE", quantity=10,
            unit_cost=30, received_on=today, expires_on=today + timedelta(days=10), policy="FEFO",
            evidence="invoice-probe"), "receipt-probe", seller_user, db)
        batch = db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant.id,
                                                     InventoryBatch.batch_code == "VERIFIED-TEST-SALE"))

        long_life = ProductVariant(product_id=variant.product_id, name="Long-life fixture", price=50,
                                   stock_quantity=0, sku="TEST-LONG-LIFE")
        db.add(long_life)
        db.flush()
        inventory_costing.receive(shop.id, inventory_costing.ReceiptIn(
            variant_id=long_life.id, supplier_id=vendor["id"], code="LONG-LIFE-OLDER", quantity=3,
            unit_cost=10, received_on=today-timedelta(days=10), expires_on=today+timedelta(days=30),
            policy="LONG_LIFE", evidence="invoice-old"), "receipt-old", seller_user, db)
        inventory_costing.receive(shop.id, inventory_costing.ReceiptIn(
            variant_id=long_life.id, supplier_id=vendor["id"], code="LONG-LIFE-NEWER", quantity=3,
            unit_cost=11, received_on=today-timedelta(days=2), expires_on=today+timedelta(days=5),
            policy="LONG_LIFE", evidence="invoice-new"), "receipt-new", seller_user, db)
        older_batch = db.scalar(select(InventoryBatch).where(InventoryBatch.batch_code == "LONG-LIFE-OLDER"))
        newer_batch = db.scalar(select(InventoryBatch).where(InventoryBatch.batch_code == "LONG-LIFE-NEWER"))
        allocation = []
        inventory_service.reserve_variant_batches(db, long_life, 1, required_date=today, lots=allocation)
        assert allocation == [{"batch_id": older_batch.id, "quantity": 1}]
        assert db.get(InventoryBatch, newer_batch.id).available_quantity == 3
        db.commit()

        fresh = ProductVariant(product_id=variant.product_id, name="Fresh flower fixture", price=50,
                               stock_quantity=0, sku="TEST-FEFO-SORT")
        db.add(fresh)
        db.flush()
        inventory_costing.receive(shop.id, inventory_costing.ReceiptIn(
            variant_id=fresh.id, supplier_id=vendor["id"], code="FRESH-OLDER", quantity=2,
            unit_cost=10, received_on=today-timedelta(days=10), expires_on=today+timedelta(days=30),
            policy="FEFO", evidence="fresh-old"), "fresh-old-key", seller_user, db)
        inventory_costing.receive(shop.id, inventory_costing.ReceiptIn(
            variant_id=fresh.id, supplier_id=vendor["id"], code="FRESH-SOONER", quantity=2,
            unit_cost=11, received_on=today-timedelta(days=2), expires_on=today+timedelta(days=5),
            policy="FEFO", evidence="fresh-sooner"), "fresh-sooner-key", seller_user, db)
        sooner_batch = db.scalar(select(InventoryBatch).where(InventoryBatch.batch_code == "FRESH-SOONER"))
        fresh_allocation = []
        inventory_service.reserve_variant_batches(db, fresh, 1, required_date=today, lots=fresh_allocation)
        assert fresh_allocation == [{"batch_id": sooner_batch.id, "quantity": 1}]
        db.commit()

        def parcel_fixture():
            order = Order(customer_id=buyer.id, total_amount=110, subtotal=100, delivery_fee=10, status="CONFIRMED",
                          payment_status="PENDING", requested_delivery_date=today, shipping_address="Fixture",
                          recipient_name="Fixture", recipient_phone="000",
                          payment=Payment(method="COD", amount=110, status="PENDING"))
            db.add(order)
            db.flush()
            parcel = SellerOrder(order_id=order.id, seller_id=seller.id, shop_id=shop.id,
                                 subtotal=100, commission_amount=5, seller_payout=95, status="READY")
            item = OrderItem(order_id=order.id, seller_id=seller.id, shop_id=shop.id, product_id=variant.product_id,
                 variant_id=variant.id, product_name="Fixture rose", quantity=2, unit_price=50, line_total=100,
                 inventory_reservation={"source":"BATCH", "lots":[{"batch_id":batch.id,"quantity":2}], "stock_quantity":2})
            batch.available_quantity -= 2
            db.add_all((parcel, item))
            db.flush()
            delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Fixture",
                recipient_phone="000", address="Fixture", delivery_date=today, delivery_type="STANDARD",
                time_slot="10:00-11:00", delivery_fee=10, status="ARRIVED_AT_SHOP")
            db.add(delivery)
            db.flush()
            profile = routes._require_driver(driver, db)
            job = DeliveryJob(delivery_id=delivery.id, driver_id=profile.id, status="ARRIVED_AT_SHOP")
            db.add(job)
            db.commit()
            return parcel, item, job

        def write_event(job, name, actor, metadata):
            row = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type=name,
                                actor_user_id=actor.id, to_status=job.status, metadata_json=metadata)
            db.add(row)
            db.flush()
            return row

        def issue(parcel, item, job):
            listing = inventory_costing.dispatches(shop.id, seller_user, db)
            assert any(entry["id"] == parcel.id for entry in listing)
            inventory_costing.confirm_dispatch(shop.id, parcel.id, inventory_costing.PickupIn(
                evidence=f"pick-{parcel.id}", lots=[{"item_id":item.id,"batch_id":batch.id,"quantity":2}]), seller_user, db)
            pickup = write_event(job, "PICKED_UP", driver, {})
            costing.record_pickup(db, parcel, pickup)
            costing.record_pickup(db, parcel, pickup)
            assert db.scalar(text("SELECT count(*) FROM inventory_issues WHERE parcel_id=:id"), {"id":parcel.id}) == 1

        failed, failed_item, fail_job = parcel_fixture()
        issue(failed, failed_item, fail_job)
        failed.status = fail_job.status = "FAILED"
        fail_job.delivery.status = "FAILED"
        evidence_path = routes._MEDIA_DIR / "p2-probe-evidence.png"
        Image.new("RGB", (16, 16), "#7cf").save(evidence_path, format="PNG")
        photo = DeliveryPhoto(delivery_job_id=fail_job.id, driver_id=fail_job.driver_id, file_path=str(evidence_path),
                              original_filename="proof.png", content_type="image/png", file_size_bytes=evidence_path.stat().st_size)
        db.add(photo)
        db.flush()
        write_event(fail_job, "PHOTO_UPLOADED", driver, {"photo_id":photo.id,"phase":"RETURN_TO_SHOP"})
        write_event(fail_job, "FAILED_DELIVERY_RETURNED", driver, {})
        inspection = write_event(fail_job, "INCIDENT_RETURN_INSPECTED", seller_user,
                                 {"photo_id":photo.id,"condition":"GOOD","reason":"Fixture returned"})
        for kind, actor in ((cod.DRIVER_ADVANCE, driver), (cod.SELLER_RECEIPT, seller_user)):
            proof = write_event(fail_job, kind, actor, {"outcome":"COLLECTED","amount":"100",
                                "evidence_file_path":str(evidence_path),"evidence_content_type":"image/png"})
            write_event(fail_job, cod.REVIEW, admin, {"report_event_id":proof.id,"approved":True})
        db.commit()
        fail_id, admin_id = fail_job.id, admin.id
        refund = inventory_costing.ReturnIn(batch_id=batch.id, quantity=1, condition="GOOD",
                                             evidence="receive-good", incident_event_id=inspection.id)
        reject(409, lambda: inventory_costing.return_item(shop.id, failed_item.id, refund, "return-blocked", seller_user, db))
        db.rollback()
        assert routes.admin_failed_advances(admin, db)[0]["proof"]["principal"] == "100"
        request = dict(action="REQUEST", evidence="approved-invoice", reason="Checked failed return",
                       policy="approved-policy-fixture", failed_fee=10, seller_fee=3, driver_fee=2, platform_fee=5)
        def post(action, key, **kwargs):
            data = routes.FailedAdvanceAction(action=action, evidence="proof-reference", reason="Checked proof", **kwargs)
            return routes.admin_record_failed_advance(fail_id, data, key, admin, db)

        reject(403, lambda: routes.admin_record_failed_advance(
            fail_id, routes.FailedAdvanceAction(**request), "forged-key", seller_user, db))
        routes.admin_record_failed_advance(fail_id, routes.FailedAdvanceAction(**request), "submit-probe", admin, db)
        gate = Barrier(2)
        def approve(number):
            with SessionLocal() as session:
                actor = session.get(User, admin_id)
                gate.wait(timeout=10)
                try:
                    routes.admin_record_failed_advance(fail_id, routes.FailedAdvanceAction(
                        action="APPROVE", reason="Checked policy", evidence="checked-proof"), f"approve-{number}", actor, session)
                    return 200
                except HTTPException as exc:
                    session.rollback()
                    return exc.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(approve, (1, 2))) == [200, 409]
        post("PAYMENT_REPORT", "payment-report", reference="tx-admin-probe", amount=100)
        result = post("PAYMENT_VERIFY", "payment-verify")
        assert result == post("PAYMENT_VERIFY", "payment-verify")
        assert not cod.job_cod(db.get(DeliveryJob, fail_id))["return_due"]
        post("RECOVERY_REPORT", "recovery-report", reference="tx-seller-probe", amount=40)
        post("RECOVERY_VERIFY", "recovery-verify")
        row = routes.seller_failed_advances(seller_user, db)[0]
        assert Decimal(row["seller_debt"]) == 60 and Decimal(row["admin_paid_driver"]) == 100
        receipt = inventory_costing.return_item(shop.id, failed_item.id, refund, "failed-return", seller_user, db)
        assert receipt == inventory_costing.return_item(shop.id, failed_item.id, refund, "failed-return", seller_user, db)
        assert db.get(InventoryBatch, batch.id).available_quantity == 9

        delivered, sold_item, sold_job = parcel_fixture()
        issue(delivered, sold_item, sold_job)
        delivered.status = sold_job.status = sold_job.delivery.status = "DELIVERED"
        delivered.order.status = "DELIVERED"
        delivered.order.payment.status = delivered.order.payment_status = "PARTIALLY_REFUNDED"
        delivered.order.payment.paid_at = datetime.now(timezone.utc).replace(tzinfo=None)
        yesterday = today - timedelta(days=1)
        db.add(SellerSettlement(seller_order_id=delivered.id, goods=100, commission=5, shipping_charge=10,
                  shipping_cost=10, seller_net=95, credit=0, custody="DIRECT", evidence_ref="settlement-p2-probe",
                  reviewed_by=admin.id, created_at=datetime.combine(yesterday, datetime.min.time()) + timedelta(hours=8)))
        from app.models import FinancialCase
        case = FinancialCase(id="ab" * 16, parcel_id=delivered.id, kind="REFUND", status="APPLIED", request_key="p2-return-test",
                             submitted_by=admin.id, reason_code="CUSTOMER_RETURN", evidence_ref="order-return-probe",
                             reviewed_by=admin.id, reviewed_at=datetime.now(timezone.utc).replace(tzinfo=None),
                             details={"goods":"50","freight":"0","seller_share":"20","channel":"COD","funded_by":"SELLER"})
        db.add(case)
        db.commit()
        db.execute(text("""INSERT INTO public.commercial_order_origin (order_id, data_mode, source, money_version)
                           VALUES (:order, 'TEST', 'TEST', 1)"""), {"order": delivered.order_id})
        reject(422, lambda: routes.finance_reconciliation.submit_case(
            db, delivered.id, "SHIPPING", admin.id, "vnd-reject", "CARRIER_INVOICE", "test-vnd",
            {"actual": "10.50"}))
        legacy_case = routes.finance_reconciliation.submit_case(
            db, failed.id, "SHIPPING", admin.id, "legacy-decimal", "CARRIER_INVOICE", "test-vnd",
            {"actual": "10.50"})
        assert legacy_case.details["actual"] == "10.50"
        db.commit()
        admin_crm = commercial_mis.admin_crm_customers(Response(), user=admin, db=db)
        seller_crm = commercial_mis.seller_crm_customers(Response(), user=seller_user, db=db)
        reject(403, lambda: commercial_mis.admin_crm_customers(Response(), user=seller_user, db=db))
        reject(403, lambda: commercial_mis.seller_crm_customers(Response(), user=buyer, db=db))
        admin_customer = next(row for row in admin_crm["customers"] if row["customer_id"] == buyer.id)
        seller_customer = next(row for row in seller_crm["customers"] if row["customer_id"] == buyer.id)
        assert admin_customer["transaction_count"] == seller_customer["transaction_count"] == 1
        assert Decimal(admin_customer["customer_refunded_vnd"]) == 50
        assert Decimal(admin_customer["seller_refund_share_vnd"]) == 20
        assert Decimal(admin_customer["net_purchase_vnd"]) == 60
        assert Decimal(seller_customer["customer_refunded_vnd"]) == 50
        assert Decimal(seller_customer["seller_refund_share_vnd"]) == 20
        assert Decimal(seller_customer["net_purchase_vnd"]) == 50
        assert seller_customer["customer_name"] == f"Khách hàng #{buyer.id}"
        from app.api.commercial_mis import CRMCampaignDraftIn, CRMConsentIn, CRMPolicyDraftIn, CRMTicketCreate
        rfm = CRMPolicyDraftIn(policy_type="RFM", policy_json={
            "new_order_count": 1, "returning_order_count_min": 2, "loyal_order_count_min": 5,
            "loyal_window_days": 180, "vip_spend_min_vnd": 5000000, "vip_window_days": 365,
            "at_risk_days": 90, "inactive_days": 180,
        })
        first_policy = commercial_mis.create_crm_policy_draft(rfm, user=admin, db=db)
        next_policy = commercial_mis.create_crm_policy_draft(rfm, user=admin, db=db)
        commercial_mis.confirm_crm_policy(first_policy["id"], user=admin, db=db)
        commercial_mis.confirm_crm_policy(next_policy["id"], user=admin, db=db)
        retired = db.get(commercial_mis.CRMPolicyVersion, first_policy["id"])
        assert retired.status == "RETIRED" and retired.approved_by == admin.id and retired.approved_at
        drafts = [commercial_mis.create_crm_policy_draft(rfm, user=admin, db=db)["id"] for _ in range(2)]
        policy_gate = Barrier(2, timeout=5)
        admin_id = admin.id

        def confirm_draft(policy_id):
            with SessionLocal() as worker:
                operator = worker.get(User, admin_id)
                policy_gate.wait()
                commercial_mis.confirm_crm_policy(policy_id, user=operator, db=worker)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(confirm_draft, drafts))
        db.expire_all()
        policies = db.scalars(select(commercial_mis.CRMPolicyVersion).where(
            commercial_mis.CRMPolicyVersion.policy_type == "RFM")).all()
        assert sum(policy.status == "APPROVED" for policy in policies) == 1
        assert all(policy.approved_by == admin_id and policy.approved_at for policy in policies)
        rejected_code = "P2-VOUCHER-OTHER-SKU"
        reject(422, lambda: routes.create_voucher(VoucherCreateIn(code=rejected_code, name="TEST wrong SKU",
            discount_type="FIXED", discount_value=50, scope="SHOP", shop_id=shop.id,
            budget_vnd=75, funded_by="SELLER", variant_ids=[variant.id + 100000]),
            user=seller_user, db=db))
        assert db.scalar(select(Voucher.id).where(Voucher.code == rejected_code)) is None
        voucher = routes.create_voucher(VoucherCreateIn(code="P2-SKU-BUDGET", name="TEST SKU budget",
            discount_type="FIXED", discount_value=50, scope="SHOP", shop_id=shop.id,
            budget_vnd=75, funded_by="SELLER", variant_ids=[variant.id], per_customer_limit=2, target_segment="NEW"),
            user=seller_user, db=db)
        assert voucher.is_active and voucher.budget_vnd == 75 and voucher.variant_ids == [variant.id]
        assert not db.get(Voucher, voucher.id).is_active
        funding = routes.VoucherFundingDraftIn(funded_by="CO_FUNDED", platform_bps=4500,
            commission_basis="SELLER_GOODS_BEFORE_COMMISSION", refund_budget="PRORATE_VERIFIED_LINES")
        reject(403, lambda: routes.create_voucher_funding_draft(voucher.id, funding, user=seller_user, db=db))
        reject(422, lambda: routes.create_voucher_funding_draft(
            voucher.id, funding.model_copy(update={"platform_bps": 0}), user=admin, db=db))
        draft_funding = routes.create_voucher_funding_draft(voucher.id, funding, user=admin, db=db)
        assert draft_funding["status"] == "DRAFT" and draft_funding["platform_bps"] == 4500
        assert routes.list_voucher_funding_drafts(voucher.id, user=admin, db=db)["drafts"][0]["id"] == draft_funding["id"]
        # Seed using the previous release's INSERT contract. No runtime UPDATE privilege.
        legacy_code = Voucher(code="TEST-OLD-TERMS", name="Old terms fixture", scope="SHOP", shop_id=shop.id,
                              discount_type="FIXED", discount_value=1, is_active=False)
        db.add(legacy_code)
        db.flush()
        db.execute(text("""INSERT INTO commercial_voucher_terms
            (voucher_id,budget_vnd,funded_by,product_ids,variant_ids,enabled)
            VALUES (:id,100,'SELLER','[]','[]',true)"""), {"id":legacy_code.id})
        legacy_draft = routes.create_voucher_funding_draft(legacy_code.id, funding, user=admin, db=db)
        routes.approve_voucher_funding(legacy_code.id, legacy_draft["id"], user=admin, db=db)
        assert db.execute(text("SELECT enabled,policy_enabled FROM commercial_voucher_terms WHERE voucher_id=:id"),
                          {"id":legacy_code.id}).one() == (False, True)
        assert routes.commercial_vouchers.get_terms(db, voucher.id)["funded_by"] == "SELLER"
        product = SimpleNamespace(shop_id=shop.id)
        eligible_line = SimpleNamespace(id=1, product=product, product_id=variant.product_id, variant_id=variant.id)
        other_line = SimpleNamespace(id=2, product=product, product_id=variant.product_id, variant_id=fresh.id)
        only_other = [(other_line, Decimal(50))]
        reject(400, lambda: routes._checkout_voucher(db, buyer.id, voucher.code, {shop.id: Decimal(50)}, lines=only_other))
        outsider = User(email="voucher-probe@example.org", full_name="Voucher TEST", role="CUSTOMER", password_hash="unused")
        db.add(outsider)
        db.commit()
        reject(400, lambda: routes._checkout_voucher(db, outsider.id, voucher.code, {shop.id: Decimal(125)},
                                                     lines=[(eligible_line, Decimal(125))]))
        arguments = (buyer.id, voucher.code, {shop.id: Decimal(175)})
        priced = [(eligible_line, Decimal(125)), *only_other]
        _, discount, subtotal, eligible_ids = routes._checkout_voucher(db, *arguments, lines=priced)
        assert discount == 50 and subtotal == 125 and eligible_ids == {1}
        use_gate = Barrier(2, timeout=5)
        redemption_orders = (failed.order_id, delivered.order_id)

        def reserve_voucher(order_id):
            with SessionLocal() as worker:
                use_gate.wait()
                try:
                    locked, amount, _, _ = routes._checkout_voucher(worker, *arguments, lines=priced, lock=True)
                except HTTPException as exc:
                    assert exc.status_code == 409 and "ngân sách" in exc.detail
                    return False
                locked.used_count += 1
                worker.add(VoucherRedemption(voucher_id=locked.id, customer_id=arguments[0],
                    order_id=order_id, code=locked.code, discount_amount=amount))
                worker.commit()
                return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sum(pool.map(reserve_voucher, redemption_orders)) == 1
        assert db.scalar(select(Voucher.used_count).where(Voucher.id == voucher.id)) == 1
        draft = commercial_mis.create_crm_campaign_draft(CRMCampaignDraftIn(
            name="Chăm sóc khách TEST", scope="SHOP", shop_id=shop.id,
            budget_vnd=10000, funded_by="PLATFORM"), user=admin, db=db)
        reject(403, lambda: commercial_mis.preview_crm_campaign(draft["id"], user=seller_user, db=db))
        preview = commercial_mis.preview_crm_campaign(draft["id"], user=admin, db=db)
        expected_ids = set(db.scalars(select(Order.customer_id).join(SellerOrder).join(Payment).where(
            SellerOrder.shop_id == shop.id, SellerOrder.status == "DELIVERED",
            Order.status == "DELIVERED", Payment.status.in_(("PAID", "PARTIALLY_REFUNDED")),
            Payment.paid_at.is_not(None),
        ).distinct()))
        assert buyer.id in expected_ids and preview["audience_count"] == len(expected_ids)
        consent = commercial_mis.set_crm_customer_consent(CRMConsentIn(channel="EMAIL", decision="GRANTED"),
            idempotency_key="pg-crm-consent-1", user=buyer, db=db)
        repeated_consent = commercial_mis.set_crm_customer_consent(CRMConsentIn(channel="EMAIL", decision="GRANTED"),
            idempotency_key="pg-crm-consent-1", user=buyer, db=db)
        assert consent == repeated_consent
        updated_preview = commercial_mis.preview_crm_campaign(draft["id"], user=admin, db=db)
        assert updated_preview["consented_by_channel"]["EMAIL"] == preview["consented_by_channel"]["EMAIL"] + 1
        assert commercial_mis.approve_crm_campaign(draft["id"], user=admin, db=db)["status"] == "APPROVED"
        assert commercial_mis.pause_crm_campaign(draft["id"], user=admin, db=db)["status"] == "PAUSED"
        campaign = db.get(commercial_mis.CRMCampaign, draft["id"])
        assert campaign.approved_by == admin.id and campaign.approved_at <= campaign.paused_at
        report = commercial_mis.report_crm_campaign(campaign.id, user=admin, db=db)
        assert report["budget_vnd"] == "10000.00" and report["redemptions"] is None
        ticket = commercial_mis.create_crm_ticket(CRMTicketCreate(category="GENERAL", subject="Hỗ trợ TEST",
            description="Kiểm tra lưu yêu cầu hỗ trợ CRM."), user=buyer, db=db)
        assert ticket["status"] == "OPEN" and ticket["sla_status"] == "NOT_CONFIGURED"
        assert commercial_mis.crm_customer_tickets(user=buyer, db=db)["tickets"][0]["id"] == ticket["id"]
        try:
            db.execute(text("UPDATE crm_marketing_consent_events SET source='TAMPERED' WHERE customer_id=:id"), {"id": buyer.id})
            raise AssertionError("Runtime role must not update append-only consent history")
        except DBAPIError:
            db.rollback()
        earlier = inventory_costing.report(shop.id, yesterday, today, seller_user, db)
        assert earlier["cogs_vnd"] == Decimal(60) and earlier["seller_net_revenue_vnd"] == Decimal(95)
        completed_return = inventory_costing.ReturnIn(batch_id=batch.id, quantity=1, condition="GOOD",
                                          evidence="return-sold-unit", refund_case_id=case.id)
        inventory_costing.return_item(shop.id, sold_item.id, completed_return, "sold-return-key", seller_user, db)
        assert inventory_costing.report(shop.id, yesterday, today, seller_user, db)["cogs_vnd"] == Decimal(60)
        current = inventory_costing.report(shop.id, today, today + timedelta(days=1), seller_user, db)
        assert current["returned_cogs_adjustment_vnd"] == 30 and current["seller_net_revenue_vnd"] == -20
        assert inventory_costing.report_csv(shop.id, today, today + timedelta(days=1), seller_user, db).body.startswith(b"\xef\xbb\xbf")
        reject(403, lambda: inventory_costing.report(shop.id, today, today + timedelta(days=1), buyer, db))
        assert any(row["detail"] == f"Kiện #{failed.id}" for row in routes.delivery_incident_notifications(driver, db))
        assert not [row for row in db.scalars(select(WalletTransaction).where(
            WalletTransaction.reference_id.in_(["tx-admin-probe","tx-seller-probe"])))]
        probe_loyalty(db, buyer, admin, delivered)
        inventory_costing.receive(shop.id, inventory_costing.ReceiptIn(
            variant_id=variant.id, supplier_id=vendor["id"], code="TEST-FINANCE", quantity=10,
            unit_cost=30, received_on=today, expires_on=today + timedelta(days=10), policy="FEFO",
            evidence="finance-fixture"), "finance-receipt", seller_user, db)
        batch = db.scalar(select(InventoryBatch).where(InventoryBatch.batch_code == "TEST-FINANCE"))
        from app.services import commercial_vouchers as vouchers, financial_reconciliation as recon
        from app.services import seller_finance_service as finance, wallet_funding, wallet_service
        from app.services.payment_providers import PaymentObservation, PaymentStatus
        from uuid import uuid4
        for method in ("WALLET", "PAYOS", "COD"):
            parcel, item, job = parcel_fixture()
            order = parcel.order
            order.status = parcel.status = job.status = parcel.delivery.status = "DELIVERED"
            job.delivered_at = order.payment.paid_at = commercial_loyalty.utcnow()
            order.payment.method = method
            order.payment.status = order.payment_status = "PAID"
            order.payment.transaction_code = f"TEST-{method}-{order.id}"
            # Customer pays 100 in goods plus 10 freight. Of the original
            # 120 in goods, the Seller funds 11 and the platform funds 9.
            order.subtotal, order.discount_amount, order.voucher_code = 120, 20, voucher.code
            parcel.seller_payout = 104
            active = routes.approve_voucher_funding(voucher.id, draft_funding["id"], user=admin, db=db)
            assert active["id"] == draft_funding["id"]
            # Both deployed generations must refuse a policy they cannot price:
            # pre-terms reads vouchers.is_active; 3f073a1 reads terms.enabled.
            legacy_flags = db.execute(text("""
                SELECT v.is_active, t.enabled FROM vouchers v
                JOIN commercial_voucher_terms t ON t.voucher_id=v.id WHERE v.id=:id
            """), {"id": voucher.id}).one()
            assert legacy_flags == (False, False), ("old voucher checkout still active", legacy_flags)
            assert vouchers.get_terms(db, voucher.id)["enabled"] is True
            vouchers.snapshot_funding(db, db.get(Voucher, voucher.id),
                                      [(item, Decimal(120), Decimal(20), 5, Decimal(9))], active)
            db.add(VoucherRedemption(voucher_id=voucher.id, customer_id=buyer.id, order_id=order.id,
                                     code=voucher.code, discount_amount=20))
            if method == "WALLET":
                topup, created = wallet_funding.reserve(db, buyer.id, str(uuid4()), wallet_funding.MIN_AMOUNT)
                assert created
                wallet_funding.apply_observation(db, topup, PaymentObservation(
                    PaymentStatus.PAID, f"TEST-funding-{order.id}", uuid4().hex))
                wallet_service.pay_with_wallet(db, buyer.id, Decimal(110), order.id)
            if method == "COD":
                report = write_event(job, cod.COLLECTION, driver, {"outcome":"COLLECTED","amount":"110","seller_order_id":parcel.id})
                write_event(job, cod.REVIEW, admin, {"report_event_id":report.id,"approved":True})
            db.flush()
            custody = "DIRECT" if method == "COD" else "PLATFORM"
            settlement = finance.reconcile_parcel(db, parcel.id, admin.id, custody,
                f"proof-{method}", Decimal(10), Decimal(110))
            assert settlement.credit == (9 if method == "COD" else 104)
            assert db.get(WalletTransaction, settlement.ledger_id).amount == settlement.credit
            for seq, goods, expected in ((1, 40, 4), (2, 60, 5)):
                key = f"promo-refund-{method}-{seq}"
                details = {"goods":str(goods), "freight":"0", "seller_share":str(goods - 5),
                           "funded_by":"SELLER" if method == "COD" else "PLATFORM", "channel":method,
                           "refund_lines":[{"item_id":item.id, "goods_vnd":goods}]}
                record = recon.submit_case(db, parcel.id, "REFUND", admin.id, key, "TEST_RETURN", key, details)
                args = (record.id, admin.id, "APPLIED", "VERIFIED", key,
                        None if method == "WALLET" else key, Decimal(goods))
                if method == "PAYOS":
                    from base64 import b64encode
                    from app.api import seller_finance
                    approve = seller_finance.CaseDecisionIn(status="APPROVED", evidence_ref=key,
                        reason="EVIDENCE_VERIFIED", verified_amount=goods)
                    seller_finance._apply_finance_decision(db, record.id, approve, admin.id, Decimal(goods))
                    db.flush()
                    executed = approve.model_copy(update={"status":"APPLIED", "movement_ref":key,
                        "transfer_image":b64encode(evidence_path.read_bytes()).decode("ascii")})
                    first = seller_finance._apply_finance_decision(db, record.id, executed, admin.id, Decimal(goods))
                    db.flush()
                    assert first.outcome["proof_sha256"]
                    assert seller_finance._apply_finance_decision(db, record.id, executed, admin.id, Decimal(goods)).id == first.id
                else:
                    first = recon.decide_case(db, *args)
                    assert recon.decide_case(db, *args).id == first.id
                assert Decimal(first.outcome["platform_subsidy_reversed_vnd"]) == expected
                db.commit()
            assert db.execute(text("""SELECT SUM(goods_vnd), SUM(seller_vnd), SUM(platform_vnd)
                FROM commercial_voucher_funding_refunds WHERE order_item_id=:id"""),
                {"id":item.id}).one() == (100,11,9)
        print("PASS Wallet/payOS/COD settlement, per-item voucher refund, replay and budget accounting")
        # A fully funded line can have a positive Seller payout and zero cash.
        # The cash refund covers freight; line evidence also returns the promotion.
        from app.services import commercial_subsidies
        from app.api import seller_finance
        parcel, item, job = parcel_fixture()
        order = parcel.order
        order.status = parcel.status = job.status = parcel.delivery.status = "DELIVERED"
        order.payment.status = order.payment_status = "PAID"
        order.payment.method, order.payment.transaction_code = "WALLET", "test-free-line"
        order.payment.paid_at = job.delivered_at = commercial_loyalty.utcnow()
        order.subtotal = order.discount_amount = 200
        order.total_amount = order.payment.amount = 10
        item.line_total = item.unit_price = parcel.subtotal = 0
        parcel.seller_payout, parcel.commission_amount = 85, 5
        vouchers.snapshot_funding(db, voucher, [(item, Decimal(200), Decimal(200), 5, Decimal(90))], active)
        commercial_subsidies.snapshot_commission(db, parcel.id, 5, 90, 0)
        wallet_service.pay_with_wallet(db, buyer.id, Decimal(10), order.id)
        db.flush()
        assert finance.reconcile_parcel(db, parcel.id, admin.id, "PLATFORM", "test-free-line", Decimal(10), Decimal(10)).credit == 85
        for role in (buyer, seller_user, driver):
            reject(403, lambda: seller_finance.refund_lines(parcel.id, user=role, db=db))
        assert seller_finance.refund_lines(parcel.id, user=admin, db=db)[0]["fully_funded"]
        details = {"goods":"0","freight":"10","seller_share":"0","funded_by":"PLATFORM","channel":"WALLET",
                   "refund_lines":[{"item_id":item.id,"goods_vnd":0}]}
        with db.begin_nested() as separate:
            funding_only = dict(details, freight="0")
            previous_balance = wallet_service.get_or_create_wallet(db, buyer.id).balance
            case = recon.submit_case(db, parcel.id, "REFUND", admin.id, "return-free-only", "CUSTOMER_RETURN",
                                     "free-line-proof", funding_only)
            case = recon.decide_case(db, case.id, admin.id, "APPLIED", "VERIFIED", "free-line-proof", None, Decimal(0))
            db.flush()
            assert order.payment.status == "PAID" and case.outcome["buyer_ledger_id"] is None
            assert seller_finance.case_view(case, parcel.seller_id, order.id, parcel.shop_id, db=db)["funding_return"] == {
                "seller_vnd": 110, "platform_vnd": 90}
            assert previous_balance == wallet_service.get_or_create_wallet(db, buyer.id).balance
            assert Decimal(case.outcome["recovered_from_wallet"]) == 85
            reject(422, lambda: recon.submit_case(db, parcel.id, "REFUND", admin.id, "dup-free-line",
                                                  "CUSTOMER_RETURN", "duplicate-proof", funding_only))
            separate.rollback()
        case = recon.submit_case(db, parcel.id, "REFUND", admin.id, "return-free", "TEST_RETURN", "free-line-proof", details)
        case = recon.decide_case(db, case.id, admin.id, "APPLIED", "VERIFIED", "free-line-proof", None, Decimal(10))
        db.flush()
        assert Decimal(case.outcome["platform_subsidy_reversed_vnd"]) == 90
        assert Decimal(case.outcome["subsidy_commission_relief_vnd"]) == 5
        assert Decimal(case.outcome["recovered_from_wallet"]) == 85
        assert not seller_finance.refund_lines(parcel.id, user=admin, db=db)[0]["fully_funded"]
        db.commit()
        print("PASS returned zero-cash SKU: refund freight 10, restore subsidy 90, recover seller credit 85, release commission 5")
        verify_ledger(engine)
        from app.services import loyalty_checkout, payos_orders
        policy = commercial_loyalty.active_policy(db)
        for late in (True, False):
            parcel, item, job = parcel_fixture()
            order = parcel.order
            order.requested_delivery_date = today + timedelta(days=1)
            order.status, parcel.status = "PENDING_PAYMENT", "PENDING"
            order.payment.method = "PAYOS"
            db.flush()
            commercial_loyalty.snapshot_order(db, order, policy)
            redemption = loyalty_checkout.price(db, buyer.id, 1, {item.id: (parcel.shop_id, Decimal(100))}, lock=True)
            order.discount_amount = 1
            parcel.subtotal = item.line_total = 99
            order.total_amount = order.payment.amount = 109
            loyalty_checkout.reserve(db, order, redemption, {parcel.shop_id: parcel}, {item.id: item}, capture=False)
            deadline = datetime.now(timezone.utc) + timedelta(minutes=-1 if late else 8)
            attempt = payos_orders.create_payos_attempt(db, attempt_id=uuid4(), order_id=order.id,
                                                        amount=109, expires_at=deadline)
            observed = PaymentObservation(PaymentStatus.PAID, f"TEST-points-{order.id}")
            for _ in range(2):
                payos_orders.apply_observation(db, order, attempt, observed)
            if late:
                payos_orders.apply_observation(db, order, attempt, PaymentObservation(PaymentStatus.EXPIRED))
            events = [r["entry_type"] for r in commercial_loyalty.history(db, buyer.id) if r["order_id"] == order.id]
            assert events == (["HOLD"] if late else ["HOLD", "REDEEM"]), events
            assert order.payment.status == ("PENDING" if late else "PAID")
            db.commit()
        print("PASS PostgreSQL payOS captured points exactly once; late receipt preserved hold for review")

    print("PASS PostgreSQL single Admin, COD evidence/concurrency/partial recovery, issue/retry idempotency, failed/partial stock return, period MIS/CSV and role scope", flush=True)


if __name__ == "__main__":
    run()
