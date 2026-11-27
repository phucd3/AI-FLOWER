"""Seed deterministic synthetic records for the PostgreSQL browser E2E."""

from datetime import date
from decimal import Decimal
import json
import os

from app.auth import hash_password
from app.config import settings
from app.database import SessionLocal
from app.models import (Delivery, DeliveryJob, Order, Payment, Seller, SellerObligationEntry, SellerOrder, Shop,
                        User)
from app.services import financial_reconciliation as reconciliation
from app.services.seller_finance_service import utc_now


password = os.environ["ADMIN_FINANCE_E2E_PASSWORD"]
settings.seller_finance_enabled = True
settings.financial_reconciliation_enabled = True
settings.financial_admin_user_ids = {20, 30}

with SessionLocal.begin() as db:
    now = utc_now()
    seller_user = User(id=10, full_name="E2E Seller", email="seller@example.com", password_hash=hash_password(password),
                       role="SELLER", status="ACTIVE", email_verified_at=now)
    maker = User(id=20, full_name="E2E Admin Maker", email="admin@example.com", password_hash=hash_password(password),
                 role="ADMIN", status="ACTIVE", email_verified_at=now)
    reviewer = User(id=30, full_name="E2E Admin Reviewer", email="second-admin@example.com",
                    password_hash=hash_password(password), role="ADMIN", status="ACTIVE", email_verified_at=now)
    outsider = User(id=40, full_name="E2E Customer", email="customer@example.com", password_hash=hash_password(password),
                    role="CUSTOMER", status="ACTIVE", email_verified_at=now)
    seller = Seller(user=seller_user, business_name="Synthetic browser seller", verification_status="VERIFIED")
    shop = Shop(seller=seller, name="Synthetic reconciliation shop", city="Hà Nội", address="Fixture address")
    db.add_all([shop, maker, reviewer, outsider])
    db.flush()

    order = Order(customer_id=outsider.id, total_amount=Decimal("100000"), subtotal=Decimal("90000"),
                  delivery_fee=Decimal("10000"), shipping_address="Fixture address", recipient_name="Fixture customer",
                  recipient_phone="0900000000", requested_delivery_date=date.today(), status="DELIVERED",
                  payment_status="PAID")
    db.add(order)
    db.flush()
    payment = Payment(order_id=order.id, method="COD", amount=Decimal("100000"), status="PAID",
                      paid_at=now, transaction_code="browser-fixture-cod-payment")
    parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=Decimal("90000"),
                         commission_amount=Decimal("5000"), seller_payout=Decimal("85000"), status="DELIVERED")
    db.add_all([payment, parcel])
    db.flush()
    delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Fixture customer",
                        recipient_phone="0900000000", address="Fixture address", delivery_date=date.today(),
                        time_slot="10:00-11:00", delivery_fee=Decimal("10000"), status="DELIVERED")
    db.add(delivery)
    db.flush()
    db.add(DeliveryJob(delivery_id=delivery.id, status="DELIVERED", delivered_at=now))
    case = reconciliation.submit_case(db, parcel.id, "SHIPPING", maker.id, "browser-shipping-case",
                                      "CARRIER_INVOICE", "fixture-carrier-invoice", {"actual": "12000"})
    db.add(SellerObligationEntry(parcel_id=parcel.id, kind="COMMISSION", amount=Decimal("5000"),
                                 source_ref="browser-cod-commission-debt", actor_id=maker.id))
    db.add(SellerObligationEntry(parcel_id=parcel.id, kind="REFUND", amount=Decimal("14000"),
                                 source_ref="browser-post-payout-refund-debt", actor_id=maker.id))
    result = {"case_id": case.id, "parcel_id": parcel.id, "shop_id": shop.id, "maker_id": maker.id,
              "reviewer_id": reviewer.id, "outsider_id": outsider.id}

print(json.dumps(result, separators=(",", ":")))
