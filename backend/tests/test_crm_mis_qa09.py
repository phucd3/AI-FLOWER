from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from app.api import commercial_mis as mis
from app.models import Order, Payment, SellerOrder
from test_full_demo_acceptance import demo_db


def purchase(fixture, paid_at, *, order_status="DELIVERED", parcel_status="DELIVERED", payment_status="PAID"):
    db = fixture["db"]
    order = Order(customer_id=fixture["users"]["customer"].id, total_amount=120000, subtotal=100000,
                  status=order_status, payment_status=payment_status, shipping_address="Fixture",
                  recipient_name="Fixture", recipient_phone="0900000001",
                  requested_delivery_date=paid_at.date(), created_at=paid_at)
    order.payment = Payment(method="PAYOS", amount=120000, status=payment_status, paid_at=paid_at)
    db.add(order)
    db.flush()
    db.add(SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=100000, status=parcel_status))
    db.commit()
    return order


def test_crm_period_boundary_and_lifetime_counts(demo_db):
    purchase(demo_db, datetime(2026, 11, 29, 16, 59, 59))
    args = dict(db=demo_db["db"], user=demo_db["users"]["admin"])
    dates = dict(start=date(2026, 11, 30), end=date(2026, 12, 1))
    report = mis.admin_crm_customers(Response(), **args, **dates)
    assert report["summary"]["never_purchased_customers"] == 0
    assert report["summary"]["no_purchase_in_period_customers"] == 1
    purchase(demo_db, datetime(2026, 11, 29, 17))
    purchase(demo_db, datetime(2026, 11, 30, 17))
    report = mis.admin_crm_customers(Response(), **args, **dates)
    assert report["summary"]["qualifying_transactions"] == 1
    assert report["summary"]["first_purchase_customers"] == 0
    assert report["summary"]["returning_buyers_in_period"] == 1
    assert mis.admin_crm_customers(Response(), **args, **dates, offset=200)["rfm_available"]


def test_seller_counts_only_delivered_parcel_even_if_order_open(demo_db):
    active = purchase(demo_db, datetime(2026, 11, 29, 17), order_status="DELIVERING")
    purchase(demo_db, datetime(2026, 11, 30, 17), parcel_status="FAILED")
    args = dict(db=demo_db["db"], user=demo_db["users"]["seller"])
    report = mis.seller_crm_customers(Response(), **args)
    assert report["summary"]["qualifying_transactions"] == 1
    assert report["customers"][0]["last_purchase_at"] == mis._vn_timestamp(active.payment.paid_at)
    assert Decimal(report["summary"]["gross_purchase_vnd"]) == 100000


def test_crm_missing_partial_refund_is_not_zero(demo_db):
    purchase(demo_db, datetime(2026, 11, 29, 17), payment_status="PARTIALLY_REFUNDED")
    report = mis.admin_crm_customers(Response(), db=demo_db["db"], user=demo_db["users"]["admin"])
    assert report["customers"][0]["net_purchase_vnd"] is None
    assert report["summary"]["customer_refunded_vnd"] is None
    assert report["summary"]["net_purchase_vnd"] is None


@pytest.mark.parametrize("field,value", [("subject","   "), ("description","     "), ("category","unsupported")])
def test_ticket_rejects_invalid_trimmed_fields(field, value):
    with pytest.raises(ValidationError):
        mis.CRMTicketCreate(**({"category":"GENERAL","subject":"Fixture","description":"Fixture details"} | {field:value}))


def test_ticket_replays_create_and_closed_action_and_paginates(demo_db):
    db, users = demo_db["db"], demo_db["users"]
    body = mis.CRMTicketCreate(category=" general ", subject=" Fixture subject ", description=" Fixture message ")
    create = lambda payload: mis.create_crm_ticket(payload, user=users["customer"], db=db,
                                                   idempotency_key="fixture-ticket-key-09")
    first = create(body)
    assert first["id"] == create(body)["id"] and len(first["history"]) == 1
    with pytest.raises(HTTPException) as duplicate:
        create(body.model_copy(update={"subject": "Changed subject"}))
    assert duplicate.value.status_code == 409
    db.rollback()
    db.add_all(mis.CRMSupportTicket(customer_id=users["customer"].id, category="GENERAL", subject=f"Ticket {i}",
        description="Fixture description", priority="NORMAL", status="OPEN") for i in range(200))
    db.commit()
    customer = dict(user=users["customer"], db=db)
    admin = dict(user=users["admin"], db=db)
    first_page = mis.crm_customer_tickets(**customer)
    later = mis.crm_customer_tickets(**customer, offset=100)
    assert first_page["has_more"] and later["has_more"]
    assert not ({row["id"] for row in first_page["tickets"]} & {row["id"] for row in later["tickets"]})
    assert mis.admin_crm_tickets(**admin)["has_more"]
    assert len(mis.admin_crm_tickets(**admin, offset=200)["tickets"]) == 1
    close = mis.CRMTicketAction(status="RESOLVED", message="Reconciled fixture")
    saved = mis.admin_crm_ticket_action(first["id"], close, **admin, idempotency_key="fixture-admin-action-09")
    replay = mis.admin_crm_ticket_action(first["id"], close, **admin, idempotency_key="fixture-admin-action-09")
    assert len(saved["history"]) == len(replay["history"]) == 2
    assert replay["status"] == "RESOLVED"


def test_potential_preview_matches_voucher_and_latest_consent(demo_db):
    from app.models import Voucher
    from app.services import commercial_vouchers

    db, users = demo_db["db"], demo_db["users"]
    draft = mis.create_crm_policy_draft(mis.CRMPolicyDraftIn(policy_type="RFM",
        policy_json={"new_order_count":1, "returning_order_count_min":2, "loyal_order_count_min":5,
                     "loyal_window_days":180, "vip_spend_min_vnd":5000000, "vip_window_days":365,
                     "at_risk_days":90, "inactive_days":180}), user=users["admin"], db=db)
    mis.confirm_crm_policy(draft["id"], user=users["admin"], db=db)
    voucher = Voucher(code="QA09-POTENTIAL", name="Fixture", discount_type="FIXED", discount_value=100,
                      scope="SHOP", shop_id=1)
    db.add(voucher)
    db.flush()
    campaign = mis.create_crm_campaign_draft(mis.CRMCampaignDraftIn(name="Potential fixture",
        scope="SHOP", shop_id=1, voucher_id=voucher.id, target_segment="POTENTIAL",
        budget_vnd=500, funded_by="SELLER"), user=users["admin"], db=db)
    db.add_all(mis.CRMMarketingConsentEvent(customer_id=users["customer"].id, channel="EMAIL", decision=decision,
                source="CUSTOMER_SETTINGS", idempotency_key=decision)
               for decision in ("GRANTED", "REVOKED"))
    db.commit()
    commercial_vouchers.require_segment(db, voucher, {"target_segment":"POTENTIAL"}, users["customer"].id)
    report = mis.preview_crm_campaign(campaign["id"], user=users["admin"], db=db)
    assert report["audience_count"] == 1
    assert report["consented_by_channel"]["EMAIL"] == 0
