"""Aggregate, read-only reporting for the commercial database."""

import csv
import json
import re
from hashlib import sha256
from functools import wraps
from inspect import signature
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Numeric, and_, case, cast, column, distinct, func, literal, or_, select, table, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, selectinload

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Conversation, Delivery, DeliveryEvent, DeliveryJob, FinancialCase, InventoryBatch, Message, Order, OrderItem, Payment, Product, ProductVariant, Review, Seller, SellerOrder, SellerObligationEntry, SellerSettlement, SellerWithdrawal, Shop, User, Voucher, VoucherRedemption, Wallet, WalletTransaction
from app.crm_models import CRMCustomerProfile, CRMMarketingConsentEvent, CRMLoyaltyLedger, CRMPolicyVersion, CRMSupportTicket, CRMSupportTicketEvent, CRMCampaign
from app.services import cod_service as cod, dispatch_cutoff, commercial_loyalty, commercial_subsidies, financial_reconciliation as reconciliation, seller_finance_service
from app.services.delivery_service import DeliveryValidationError, delivery_window
from app.services import finance_approval
from app.services.delivery_attempts import RETRY_EVENT, SCHEDULE_ACCEPTED
from app.services.driver_service import ACTIVE_JOB_STATUSES
from app.services.inventory_service import sellable_stock

router = APIRouter()
EXTERNAL_METHODS = ("COD", "PAYOS")
CAPTURED_STATUSES = ("PAID", "PARTIALLY_REFUNDED", "REFUNDED")
RFM_PAYMENT_STATUSES = ("PAID", "PARTIALLY_REFUNDED")
BREAKDOWN_LIMIT = 20
VN_OFFSET = timedelta(hours=7)
ORDER_SOURCES = {"TEST": ("TEST",), "LIVE": ("LIVE_OWNER_PILOT", "LIVE_CUSTOMER", "LIVE_UNATTRIBUTED")}


def source_breakdown(db, since, until):
    mode = settings.commercial_data_mode
    rows = {source: {"source": source, "orders": 0, "placed_order_value_vnd": "0", "gross_external_collections_vnd": "0"}
            for source in ORDER_SOURCES[mode]}
    result = db.execute(text("""
        SELECT coalesce(origin.source, :unattributed) AS source,
               count(*) FILTER (WHERE o.created_at >= :since AND o.created_at < :until) AS orders,
               coalesce(sum(o.total_amount) FILTER (WHERE o.created_at >= :since AND o.created_at < :until), 0) AS placed,
               coalesce(sum(p.amount) FILTER (WHERE p.method IN ('COD', 'PAYOS')
                   AND p.status IN ('PAID', 'PARTIALLY_REFUNDED', 'REFUNDED')
                   AND p.paid_at >= :since AND p.paid_at < :until), 0) AS collected
        FROM public.orders o JOIN public.payments p ON p.order_id = o.id
        LEFT JOIN public.commercial_order_origin origin ON origin.order_id = o.id
        WHERE p.method IN ('COD', 'PAYOS', 'WALLET')
            AND ((o.created_at >= :since AND o.created_at < :until) OR (p.paid_at >= :since AND p.paid_at < :until))
        GROUP BY 1
    """), {"unattributed": "TEST" if mode == "TEST" else "LIVE_UNATTRIBUTED", "since": since, "until": until})
    for source, orders, placed, collected in result:
        if source in rows:
            rows[source].update(orders=orders, placed_order_value_vnd=str(placed), gross_external_collections_vnd=str(collected))
    return list(rows.values())


def _reporting_snapshot(endpoint):
    parameters = signature(endpoint)

    @wraps(endpoint)
    def read(*args, **kwargs):
        bound = parameters.bind(*args, **kwargs)
        db = bound.arguments["db"]
        if db.get_bind().dialect.name != "postgresql":
            return endpoint(*args, **kwargs)
        with db.get_bind().connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with Session(bind=connection) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                bound.arguments["db"] = reader
                return endpoint(*bound.args, **bound.kwargs)

    return read


def _ai_followup(db, since, until, observed_at):
    return db.execute(text("""
        WITH advice AS (
            SELECT customer_id, created_at, gemini_used,
                   created_at + interval '7 days' <= :observed_at AS complete
            FROM public.commercial_ai_advice WHERE created_at >= :since AND created_at < :until
        )
        SELECT count(DISTINCT a.customer_id), count(DISTINCT a.customer_id) FILTER (WHERE a.complete),
               count(DISTINCT a.customer_id) FILTER (WHERE a.complete AND EXISTS (
                   SELECT 1 FROM public.orders o JOIN public.payments p ON p.order_id = o.id
                   WHERE o.customer_id = a.customer_id AND p.paid_at >= a.created_at
                       AND p.paid_at < a.created_at + interval '7 days'
                       AND p.method IN ('COD','PAYOS','WALLET') AND p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')
               )), count(*) FILTER (WHERE a.gemini_used)
        FROM advice a
    """), {"since": since, "until": until, "observed_at": observed_at}).one()


def report(db: Session, start: date, end: date):
    if not 0 < (end - start).days <= 93:
        raise HTTPException(422, "Choose an interval of 1 to 93 days (exclusive end)")
    since, until = (datetime.combine(day, time.min) - VN_OFFSET for day in (start, end))

    def window(column):
        return and_(column >= since, column < until)

    orders = (select(Order.id, Order.customer_id, Order.status, Order.total_amount, Order.created_at, Payment.status.label("payment_status"))
              .join(Payment).where(window(Order.created_at), Payment.method.in_((*EXTERNAL_METHODS, "WALLET")))
              .subquery())
    by_status = dict(db.execute(select(orders.c.status, func.count()).group_by(orders.c.status)).all())
    order_count, buyers, order_value = db.execute(select(
        func.count(), func.count(distinct(orders.c.customer_id)), func.coalesce(func.sum(orders.c.total_amount), 0),
    ).select_from(orders)).one()
    repeat_buyers = db.scalar(select(func.count()).select_from(
        select(orders.c.customer_id).group_by(orders.c.customer_id).having(func.count() > 1).subquery(),
    ))
    captured_orders = db.scalar(select(func.count()).select_from(orders).where(orders.c.payment_status.in_(CAPTURED_STATUSES)))
    is_postgres = db.get_bind().dialect.name == "postgresql"
    day = func.date(orders.c.created_at + VN_OFFSET) if is_postgres else func.date(orders.c.created_at, "+7 hours")
    by_day = [{"date": str(value), "orders": count, "placed_order_value_vnd": str(amount)} for value, count, amount in
              db.execute(select(day, func.count(), func.sum(orders.c.total_amount)).group_by(day).order_by(day))]
    collected = db.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
        window(Payment.paid_at), Payment.method.in_(EXTERNAL_METHODS),
        Payment.status.in_(CAPTURED_STATUSES),
    ))
    refunds = db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount), 0)).where(
        window(WalletTransaction.created_at), WalletTransaction.tx_type == "REFUND", WalletTransaction.status == "COMPLETED",
    ))
    customer_funding, seller_funding = db.execute(select(
        func.coalesce(func.sum(WalletTransaction.amount).filter(WalletTransaction.tx_type == "PAYOS_TOPUP"), 0),
        func.coalesce(func.sum(WalletTransaction.amount).filter(WalletTransaction.tx_type == "SELLER_PAYOS_TOPUP"), 0),
    ).where(window(WalletTransaction.created_at), WalletTransaction.status == "COMPLETED",
            WalletTransaction.tx_type.in_(("PAYOS_TOPUP", "SELLER_PAYOS_TOPUP")))).one()
    driver_credits = None
    if is_postgres and db.scalar(text("SELECT to_regclass('public.driver_wallet_credits') IS NOT NULL")):
        driver_credits = db.scalar(text("""
            SELECT COALESCE(SUM(amount), 0) FROM public.driver_wallet_credits
            WHERE created_at >= :since AND created_at < :until
        """), {"since": since, "until": until})
    today = datetime.now(timezone(VN_OFFSET)).date()
    inventory = db.scalar(select(func.coalesce(func.sum(InventoryBatch.available_quantity), 0)).where(
        InventoryBatch.status == "ACTIVE", InventoryBatch.expires_at >= today,
    ))
    delivered_in_period = db.scalars(select(Delivery).outerjoin(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
        .where(Delivery.status == "DELIVERED", window(func.coalesce(Delivery.sla_delivered_at, DeliveryJob.delivered_at))))
    sla_records = [parcel_sla(delivery, "DELIVERED", datetime.now(timezone.utc).replace(tzinfo=None))["sla_status"]
                   for delivery in delivered_in_period]
    deliveries = sum(status in SLA_COMPLETED for status in sla_records)
    within_sla = sla_records.count("ON_TIME")
    review_count, avg_rating = db.execute(select(func.count(), func.avg(Review.rating)).where(window(Review.created_at))).one()
    new_customers = db.scalar(select(func.count()).select_from(User).where(User.role == "CUSTOMER", window(User.created_at)))
    new_customers_paid = db.scalar(select(func.count(distinct(User.id))).join(orders, orders.c.customer_id == User.id).where(
        User.role == "CUSTOMER", window(User.created_at), orders.c.payment_status.in_(CAPTURED_STATUSES),
    ))
    cancelled = db.scalar(select(func.count()).select_from(orders).where(orders.c.status == "CANCELLED"))

    cod_amount = DeliveryEvent.metadata_json["amount"].as_string().cast(Numeric(14, 2))
    cod_reported = db.scalar(select(func.coalesce(func.sum(cod_amount), 0)).where(
        window(DeliveryEvent.created_at), DeliveryEvent.event_type == "COD_COLLECTION_REPORTED",
        DeliveryEvent.metadata_json["outcome"].as_string() == "COLLECTED",
    ))
    source_event = aliased(DeliveryEvent)
    cod_reconciled = db.scalar(select(func.coalesce(func.sum(cod_amount), 0)).join(
        source_event, source_event.id == DeliveryEvent.metadata_json["report_event_id"].as_integer(),
    ).where(window(DeliveryEvent.created_at), DeliveryEvent.event_type == "COD_COLLECTION_REVIEWED",
            DeliveryEvent.metadata_json["approved"].as_boolean().is_(True),
            DeliveryEvent.metadata_json["outcome"].as_string() == "COLLECTED",
            source_event.event_type == "COD_COLLECTION_REPORTED"))
    external_refunds = None
    if settings.financial_reconciliation_enabled:
        external_refunds = db.scalar(select(func.coalesce(func.sum(
            FinancialCase.details["goods"].as_string().cast(Numeric(14, 2))
            + FinancialCase.details["freight"].as_string().cast(Numeric(14, 2)),
        ), 0)).where(window(FinancialCase.reviewed_at), FinancialCase.kind == "REFUND",
                    FinancialCase.status == "APPLIED", FinancialCase.details["channel"].as_string() != "WALLET"))
    observed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    advice_users = mature_users = assisted_buyers = gemini_queries = None
    if is_postgres:
        advice_users, mature_users, assisted_buyers, gemini_queries = _ai_followup(db, since, until, observed_at)
    seller_parcels = func.count(SellerOrder.id)
    sellers = db.execute(select(SellerOrder.seller_id, seller_parcels).join(orders, orders.c.id == SellerOrder.order_id)
                         .group_by(SellerOrder.seller_id).order_by(seller_parcels.desc(), SellerOrder.seller_id)
                         .limit(BREAKDOWN_LIMIT))
    products = sold_products(db, window(Order.created_at))[:BREAKDOWN_LIMIT]
    driver_deliveries = func.count(DeliveryJob.id)
    drivers = db.execute(select(DeliveryJob.driver_id, driver_deliveries).where(
        DeliveryJob.driver_id.is_not(None), DeliveryJob.status == "DELIVERED", window(DeliveryJob.delivered_at),
    ).group_by(DeliveryJob.driver_id).order_by(driver_deliveries.desc(), DeliveryJob.driver_id).limit(BREAKDOWN_LIMIT))
    return {
        "data_mode": settings.commercial_data_mode, "timezone": "Asia/Ho_Chi_Minh", "from": start.isoformat(), "to_exclusive": end.isoformat(),
        "metrics": {
            "orders": order_count, "ordering_customers": buyers, "repeat_buyers_in_period": repeat_buyers,
            "new_customer_accounts": new_customers, "captured_payment_orders": captured_orders,
            "cancelled_orders": cancelled, "new_customer_accounts_with_paid_order": new_customers_paid,
            "paid_order_pct": round(100 * captured_orders / order_count, 2) if order_count else None,
            "new_customer_paid_pct": round(100 * new_customers_paid / new_customers, 2) if new_customers else None,
            "placed_order_value_vnd": str(order_value), "gross_external_collections_vnd": str(collected),
            "reported_cod_cash_vnd": str(cod_reported), "reconciled_cod_cash_vnd": str(cod_reconciled),
            "external_refunds_vnd": str(external_refunds) if external_refunds is not None else None,
            "net_collected_after_external_refunds_vnd": str(Decimal(collected) - external_refunds) if external_refunds is not None else None,
            "completed_wallet_refunds_vnd": str(refunds), "unexpired_available_batch_units_now": inventory,
            "customer_payos_wallet_funding_vnd": str(customer_funding),
            "seller_payos_wallet_funding_vnd": str(seller_funding),
            "driver_prepaid_credits_vnd": str(driver_credits) if driver_credits is not None else None,
            "sla_deliveries_evaluated": deliveries, "deliveries_within_sla": within_sla,
            "sla_on_time_pct": round(100 * within_sla / deliveries, 2) if deliveries else None,
            "reviews_submitted": review_count, "avg_submitted_rating": round(float(avg_rating), 2) if review_count else None,
            "ai_advised_customers": advice_users, "ai_advised_customers_with_paid_order_within_7d": assisted_buyers,
            "ai_advised_customers_with_complete_7d": mature_users,
            "ai_advised_customer_paid_pct": round(100 * assisted_buyers / mature_users, 2) if mature_users else None,
            "ai_gemini_advice_queries": gemini_queries,
        },
        "ai_followup": {"observed_at": _vn_timestamp(observed_at),
            "definition": "Tỷ lệ quan sát trên khách đủ 7 ngày theo dõi. Khách được tính một lần theo ngày thanh toán. Không đo doanh số tăng thêm do AI."},
        "order_status_counts": by_status, "orders_by_day": by_day,
        "orders_by_source": source_breakdown(db, since, until) if is_postgres else [],
        "seller_parcels": [{"seller_id": key, "parcels": value} for key, value in sellers],
        "top_products": [{"product_id": row["product_id"], "units": row["units"]} for row in products],
        "driver_deliveries": [{"driver_id": key, "deliveries": value} for key, value in drivers],
    }


def _vn_timestamp(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone(VN_OFFSET)).isoformat()


def _refund_has_item_units(db):
    details = FinancialCase.details
    if db.get_bind().dialect.name == "postgresql":
        allocation = cast(details["unit_allocation"], JSONB)
        array = case((func.jsonb_typeof(allocation) == "array", allocation), else_=cast(literal("[]"), JSONB))
        entries = func.jsonb_array_elements(array).table_valued(column("value", JSONB))
        quantity = entries.c.value["quantity"]
        positive_quantity = and_(func.jsonb_typeof(quantity) == "number", quantity.astext.op("~")(r"^[1-9][0-9]*$"))
    else:
        path = "$.unit_allocation"
        array = case((func.json_type(details, path) == "array", func.json_extract(details, path)), else_="[]")
        entries = func.json_each(array).table_valued("type", "value")
        item = case((entries.c.type == "object", entries.c.value), else_="{}")
        positive_quantity = and_(func.json_type(item, "$.quantity") == "integer",
                                 func.json_extract(item, "$.quantity") > 0)
    unit_allocation = select(1).select_from(entries).where(positive_quantity).exists()
    if (db.get_bind().dialect.name == "postgresql" and settings.commercial_data_mode == "TEST"
            and db.scalar(text("SELECT to_regclass('public.local_shop_voucher_adjustments') IS NOT NULL"))):
        # The ledger links to a verified refund line even when the buyer paid 0 VND for it.
        adjustments = table("local_shop_voucher_adjustments", column("case_id"), schema="public")
        shop_return = select(1).where(adjustments.c.case_id == FinancialCase.id).exists()
        return or_(unit_allocation, shop_return)
    return unit_allocation


def _finance_rows(db, start, end, *, date_basis="created", shop_id=None, parcel_status=None, payment_method=None, seller_id=None):
    if not 0 < (end - start).days <= 366:
        raise HTTPException(422, "Khoảng thời gian phải từ 1 đến 366 ngày (ngày kết thúc không gồm).")
    since, until = (datetime.combine(day, time.min) - VN_OFFSET for day in (start, end))
    dates = {"created": Order.created_at, "paid": Payment.paid_at, "settled": SellerSettlement.created_at}
    if date_basis not in dates:
        raise HTTPException(422, "Mốc ngày không hợp lệ")
    stamp = dates[date_basis]
    query = (select(SellerOrder, Order, Payment, Shop, Seller, User, SellerSettlement, Delivery)
             .join(Order, Order.id == SellerOrder.order_id)
             .join(Payment, Payment.order_id == Order.id)
             .join(Shop, Shop.id == SellerOrder.shop_id)
             .join(Seller, Seller.id == SellerOrder.seller_id)
             .join(User, User.id == Seller.user_id)
             .outerjoin(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
             .outerjoin(Delivery, Delivery.seller_order_id == SellerOrder.id)
             .where(stamp >= since, stamp < until, Payment.method.in_((*EXTERNAL_METHODS, "WALLET"))))
    if shop_id is not None:
        query = query.where(SellerOrder.shop_id == shop_id)
    if parcel_status:
        query = query.where(SellerOrder.status == parcel_status)
    if payment_method:
        query = query.where(Payment.method == payment_method)
    if seller_id is not None:
        query = query.where(SellerOrder.seller_id == seller_id)
    found = db.execute(query.order_by(stamp.desc(), SellerOrder.id.desc())).all()
    ids = list({row[1].id for row in found})
    sources = {}
    if ids and db.get_bind().dialect.name == "postgresql":
        has_origin = db.scalar(text("SELECT to_regclass('public.commercial_order_origin') IS NOT NULL"))
        if has_origin:
            sources = dict(db.execute(text(
                "SELECT order_id, source FROM public.commercial_order_origin WHERE order_id = ANY(:ids)"),
                {"ids": ids}).all())
    mode = settings.commercial_data_mode
    results = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    parcel_ids = [row[0].id for row in found]
    incident_by_parcel = {}
    if parcel_ids and seller_id is None:
        incidents = db.execute(select(DeliveryEvent, Delivery.seller_order_id).join(Delivery)
            .where(Delivery.seller_order_id.in_(parcel_ids), DeliveryEvent.event_type.in_(
                ("INCIDENT_REQUEST", "INCIDENT_REQUEST_REVIEWED"))).order_by(DeliveryEvent.id.desc())).all()
        reviewed = {event.metadata_json["request_id"]: event.metadata_json["decision"] for event, _ in incidents
                    if event.event_type == "INCIDENT_REQUEST_REVIEWED"}
        for event, parcel_id in incidents:
            if event.event_type != "INCIDENT_REQUEST":
                continue
            decision = reviewed.get(event.id, "PENDING")
            if decision == "PENDING" or (decision == "REFERRED" and event.metadata_json["kind"] == "REDELIVER"):
                incident_by_parcel.setdefault(parcel_id, []).append({"id": event.id, "kind": event.metadata_json["kind"],
                    "reason": event.metadata_json["reason"], "state": decision})
    from app.external_shipping_models import ExternalShipment
    carrier_freight={row.parcel_id:Decimal(row.freight_vnd) for row in db.scalars(select(ExternalShipment).where(ExternalShipment.parcel_id.in_(parcel_ids)))} if any(row[0].fulfillment_method=="EXTERNAL" for row in found) else {}
    carrier_ids={row[0].id for row in found if row[0].fulfillment_method=="EXTERNAL"}
    carrier_recovery={}
    shipping_funding_returns={}
    seller_shipping_returns={}
    funding_by_parcel = commercial_subsidies.for_parcels(db, parcel_ids)
    subsidy_returns = {}
    subsidy_commission_relief = {}
    refunds = {}
    refunded_item_parcels = set()
    missing_refund_allocation = set()
    if parcel_ids:
        for case_row, has_item_units in db.execute(select(FinancialCase, _refund_has_item_units(db)).where(
                FinancialCase.parcel_id.in_(parcel_ids), FinancialCase.kind == "REFUND",
                FinancialCase.status == "APPLIED")):
            details = case_row.details or {}
            if has_item_units:
                refunded_item_parcels.add(case_row.parcel_id)
            subsidy_returns[case_row.parcel_id] = (subsidy_returns.get(case_row.parcel_id, Decimal(0))
                                                   + commercial_subsidies.recovered(case_row))
            subsidy_commission_relief[case_row.parcel_id] = (subsidy_commission_relief.get(case_row.parcel_id, Decimal(0))
                                                            + commercial_subsidies.commission_relief(case_row))
            refund = refunds.setdefault(case_row.parcel_id, {"goods": Decimal("0"), "total": Decimal("0"), "margin_adjustment": Decimal("0"), "seller_share": Decimal("0")})
            try:
                goods = Decimal(str(details.get("goods", 0)))
                freight = Decimal(str(details.get("freight", 0)))
                refund["goods"] += goods
                refund["total"] += goods + freight
                if details.get("seller_share") is None:
                    missing_refund_allocation.add(case_row.parcel_id)
                    continue
                share = Decimal(str(details["seller_share"]))
                freight_recovery=Decimal(str(details.get("seller_freight_share",0))) if case_row.parcel_id in carrier_ids else Decimal(0)
                carrier_recovery[case_row.parcel_id]=carrier_recovery.get(case_row.parcel_id,Decimal(0))+freight_recovery
                if case_row.parcel_id in carrier_ids:
                    grant_return = Decimal(str(details.get('platform_freight_reversal_vnd',0)))
                    shipping_funding_returns[case_row.parcel_id] = shipping_funding_returns.get(case_row.parcel_id, Decimal(0)) + grant_return
                else:
                    outcome = case_row.outcome or {}
                    for field, totals in (("local_shipping_platform_reversed_vnd", shipping_funding_returns),
                                          ("local_shipping_seller_reversed_vnd", seller_shipping_returns)):
                        value = Decimal(outcome.get(field, 0))
                        totals[case_row.parcel_id] = totals.get(case_row.parcel_id, Decimal(0)) + value
                refund["margin_adjustment"] += goods + freight - share - freight_recovery
                refund["seller_share"] += share
            except (ArithmeticError, TypeError, ValueError):
                missing_refund_allocation.add(case_row.parcel_id)
    cod_by_parcel = _cod_evidence(db, parcel_ids)
    parcel_due_by_id = {}
    due_by_order = {}
    orders_by_id = {row[1].id: row[1] for row in found}
    payments_by_order = {row[1].id: row[2] for row in found}
    if orders_by_id:
        allocation_rows = db.execute(select(SellerOrder, Delivery, SellerSettlement)
            .outerjoin(Delivery, Delivery.seller_order_id == SellerOrder.id)
            .outerjoin(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
            .where(SellerOrder.order_id.in_(orders_by_id))).all()
    else:
        allocation_rows = []
    # Payment allocation uses the complete order, including shops hidden by the
    # requested output filter. Missing a sibling carrier fee changes every ratio.
    external_ids=[row[0].id for row in allocation_rows if row[0].fulfillment_method=="EXTERNAL"]
    from app.services import local_shipping_vouchers, shipping_voucher_orders
    shipping_vouchers = shipping_voucher_orders.snapshots_by_parcel(db, external_ids)
    local_vouchers = local_shipping_vouchers.snapshots_by_parcel(
        db, [row[0].id for row in allocation_rows if row[0].fulfillment_method == "INTERNAL"])
    local_cash = {}
    if local_vouchers and db.scalar(text("SELECT to_regclass('public.local_shipping_cod_accounting') IS NOT NULL")):
        local_cash = {row.parcel_id: row for row in db.execute(text("""
            SELECT cash.parcel_id, cash.advance_vnd, cash.driver_income_vnd, cash.remittance_vnd, cash.support_vnd,
                   coalesce(sponsor.amount_vnd,0) AS seller_captured_vnd
            FROM public.local_shipping_cod_accounting cash
            LEFT JOIN public.local_shipping_funding_events sponsor
              ON sponsor.parcel_id=cash.parcel_id AND sponsor.kind='CAPTURE'
            WHERE cash.parcel_id=ANY(:ids)
        """), {"ids": list(local_vouchers)})}
    shipping_vouchers.update(local_vouchers)
    if external_ids:
        carrier_freight.update({row.parcel_id:Decimal(row.freight_vnd) for row in db.scalars(select(ExternalShipment).where(ExternalShipment.parcel_id.in_(external_ids)))})
    parcel_goods = {}
    for parcel, _, _ in allocation_rows:
        parcel_goods[parcel.order_id] = parcel_goods.get(parcel.order_id, Decimal(0)) + Decimal(parcel.subtotal or 0)
    residual_discounts = {}
    for parcel, delivery, settlement in allocation_rows:
        order = orders_by_id[parcel.order_id]
        subtotal = Decimal(parcel.subtotal or 0)
        # Current checkout stores net parcel subtotals. Legacy rows can store gross.
        residual = min(Decimal(order.discount_amount or 0),
                       max(Decimal(0), parcel_goods[order.id] - (Decimal(order.subtotal or 0) - Decimal(order.discount_amount or 0))))
        discount_share = residual * subtotal / parcel_goods[order.id] if parcel_goods[order.id] else Decimal(0)
        residual_discounts[parcel.id] = discount_share
        shipping = Decimal(settlement.shipping_charge if settlement else delivery.delivery_fee if delivery else carrier_freight.get(parcel.id,0))
        due = max(Decimal("0"), subtotal - discount_share + shipping)
        parcel_due_by_id[parcel.id] = due
        due_by_order[order.id] = due_by_order.get(order.id, Decimal("0")) + due
    allocation_by_order = {}
    for parcel, delivery, settlement in allocation_rows:
        allocation_by_order.setdefault(parcel.order_id, []).append(parcel.id)
    collected_by_parcel = {}
    for order_id, parcel_ids in allocation_by_order.items():
        payment = payments_by_order[order_id]
        amount = Decimal(payment.amount or 0) if payment.status in CAPTURED_STATUSES else Decimal("0")
        total_due = due_by_order[order_id]
        remaining = amount
        ordered_ids = sorted(parcel_ids, key=lambda pid: (parcel_due_by_id[pid] > 0, pid))
        for index, parcel_id in enumerate(ordered_ids):
            if index == len(ordered_ids) - 1:
                allocated = remaining
            elif total_due > 0:
                allocated = (amount * parcel_due_by_id[parcel_id] / total_due).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                allocated = min(max(allocated, Decimal("0")), remaining)
            else:
                allocated = Decimal("0")
            collected_by_parcel[parcel_id] = allocated
            remaining -= allocated
    for parcel, order, payment, shop, seller, owner, settlement, delivery in found:
        source = sources.get(order.id, "TEST" if mode == "TEST" else "LIVE_UNATTRIBUTED")
        if source not in ORDER_SOURCES[mode]:
            continue
        funding = funding_by_parcel.get(parcel.id, commercial_subsidies.Funding())
        marketing_net = funding.platform - subsidy_returns.get(parcel.id, 0)
        commission_relief = subsidy_commission_relief.get(parcel.id, 0)
        discount = residual_discounts[parcel.id]
        collected = collected_by_parcel.get(parcel.id, Decimal("0"))
        goods = Decimal(settlement.goods if settlement else parcel.subtotal or 0)
        commission = Decimal(settlement.commission if settlement else parcel.commission_amount or 0)
        carrier=parcel.id in carrier_ids
        shipping_estimate = Decimal(delivery.delivery_fee if delivery else carrier_freight.get(parcel.id,0))
        shipping_charge = Decimal(settlement.shipping_charge) if settlement else shipping_estimate
        voucher_freight = shipping_vouchers.get(parcel.id, {})
        shipping_grant = Decimal(voucher_freight.get('platform_funded_vnd', 0))
        shipping_funding_return = shipping_funding_returns.get(parcel.id, Decimal(0))
        net_shipping_grant = shipping_grant - shipping_funding_return
        shipping_seller_discount = Decimal(voucher_freight.get('seller_funded_vnd', 0))
        local = parcel.id in local_vouchers
        cash = local_cash.get(parcel.id)
        seller_shipping_reversed = seller_shipping_returns.get(parcel.id, Decimal(0))
        seller_local_cost = shipping_seller_discount - seller_shipping_reversed if local and cash else Decimal(0)
        shipping_cost = Decimal(settlement.shipping_cost) if settlement else None
        seller_net = Decimal(settlement.seller_net if settlement else parcel.seller_payout or 0)
        refund = refunds.get(parcel.id, {"goods": Decimal("0"), "total": Decimal("0"), "margin_adjustment": Decimal("0"), "seller_share": Decimal("0")})
        evidence = cod_by_parcel.get(parcel.id, [])
        approved_cod = sum((Decimal(item["amount_vnd"]) for item in evidence if item["status"] == "APPROVED"), Decimal(0))
        pending_cod = sum((Decimal(item["amount_vnd"]) for item in evidence if item["status"] == "PENDING"), Decimal(0))
        cod_unconfirmed = max(Decimal(0), parcel_due_by_id[parcel.id] - approved_cod) if (
            payment.method == "COD" and payment.status not in CAPTURED_STATUSES and parcel.status not in {"FAILED", "CANCELLED"}) else Decimal(0)
        eligible_payment = payment.status in {"PAID", "PARTIALLY_REFUNDED"} and order.payment_status == payment.status
        if settlement:
            stage = "SETTLED"
        elif parcel.status in {"CANCELLED", "FAILED"} or order.status == "CANCELLED" or payment.status == "REFUNDED":
            stage = "EXCLUDED"
        elif parcel.status != "DELIVERED":
            stage = "NOT_DELIVERED"
        elif not eligible_payment:
            stage = "RECONCILIATION" if pending_cod or approved_cod else "NOT_PAID"
        elif (owner.status != "ACTIVE" or not (payment.paid_at and payment.transaction_code and delivery and delivery.status == "DELIVERED"
                   and delivery.job and delivery.job.status == "DELIVERED" and delivery.job.delivered_at)
              or (payment.method == "COD" and approved_cod != goods + shipping_charge)
              or (payment.method != "COD" and payment.amount != order.total_amount)):
            stage = "RECONCILIATION"
        else:
            stage = "ELIGIBLE"
        if carrier and stage not in {"SETTLED","NOT_DELIVERED","NOT_PAID"} and parcel.status not in {"CANCELLED","FAILED"}:
            from app.services import external_finance
            try:external_finance.settlement_proof(db,parcel);stage="ELIGIBLE"
            except HTTPException:stage="RECONCILIATION"
        seller_freight=shipping_charge+net_shipping_grant-carrier_recovery.get(parcel.id,Decimal(0)) if carrier else Decimal(0)
        platform_shipping=Decimal(0) if carrier else shipping_charge
        platform_shipping_cost=Decimal(0) if carrier else shipping_cost
        gross_platform_shipping = platform_shipping
        if local:
            # Customer freight belongs to the COD cash split. Only proven remittance and
            # captured Seller sponsorship enter platform freight proceeds.
            platform_shipping = Decimal(cash.remittance_vnd) + seller_local_cost if cash else Decimal(0)
            gross_platform_shipping = Decimal(cash.remittance_vnd + cash.seller_captured_vnd) if cash else Decimal(0)
            platform_shipping_cost = Decimal(cash.support_vnd) if cash else None
        platform_margin_grant = Decimal(0) if local else net_shipping_grant
        platform_initial_grant = Decimal(0) if local else shipping_grant
        sla = parcel_sla(delivery, parcel.status, now)
        ledger = db.get(WalletTransaction, settlement.ledger_id) if settlement and settlement.ledger_id else None
        ledger_status = None
        if settlement:
            if settlement.credit == 0 and not settlement.ledger_id:
                ledger_status = "NO_CREDIT"
            elif (ledger and ledger.status == "COMPLETED" and ledger.tx_type == seller_finance_service.CREDIT
                  and ledger.amount == settlement.credit and ledger.reference_id == str(parcel.id)
                  and ledger.wallet.user_id == owner.id):
                ledger_status = "MATCHED"
            else:
                ledger_status = "REVIEW"
        if payment.method == "COD" and payment.status in {"PENDING", "PARTIALLY_PAID"}:
            payment_stage = "COD_REVIEW" if pending_cod else "COD_UNCONFIRMED"
        elif payment.status in {"FAILED", "ERROR", "EXPIRED"} or (payment.status in CAPTURED_STATUSES and not eligible_payment
                and (payment.status != "REFUNDED" or order.payment_status != payment.status)):
            payment_stage = "PAYMENT_REVIEW"
        else:
            payment_stage = payment.status
        has_refund_allocation = parcel.id not in missing_refund_allocation
        failed_payment = None
        job = delivery.job if delivery else None
        if job and (parcel.status in {"FAILED", "EXPIRED"} or job.status == "RETURN_PENDING") and (
                payment.status in CAPTURED_STATUSES or approved_cod > 0):
            from app.api.routes import _admin_refund_preview

            preview = _admin_refund_preview(db, job)
            if preview and preview["status"] == "REFUNDED":
                failed_payment = "REFUNDED"
            elif job.status == "RETURN_PENDING":
                failed_payment = "WAIT_RETURN"
            elif any(item["kind"] == "REDELIVER" for item in incident_by_parcel.get(parcel.id, [])):
                failed_payment = "WAIT_REDELIVERY"
            elif preview and preview["eligible"]:
                failed_payment = "WAIT_REFUND"
            else:
                failed_payment = "REVIEW"
            if failed_payment == "REFUNDED" and not refund["total"]:
                amount = Decimal(preview["amount"])
                refund["total"] = amount
                refund["goods"] = max(Decimal(0), amount - shipping_charge)
        outstanding = max(Decimal(0), (approved_cod or collected) - refund["total"]) if failed_payment else Decimal(0)
        results.append({
            "order_id": order.id, "order_code": order.order_code or f"ORD-{order.id}",
            "seller_order_id": parcel.id, "job_id": delivery.job.id if delivery and delivery.job else None, "shop_id": shop.id, "shop_name": shop.name,
            "seller_id": seller.id, "seller_name": owner.full_name,
            "created_at": _vn_timestamp(order.created_at), "paid_at": _vn_timestamp(payment.paid_at),
            "settled_at": _vn_timestamp(settlement.created_at if settlement else None),
            "report_at": _vn_timestamp({"created": order.created_at, "paid": payment.paid_at,
                                         "settled": settlement.created_at if settlement else None}[date_basis]),
            "revenue_stage": stage, "ledger_status": ledger_status,
            "ledger_id": settlement.ledger_id if settlement else None,
            "wallet_credit_vnd": str(settlement.credit) if settlement else None,
            "shipping_estimated_vnd": str(shipping_estimate),
            "external_receipts_vnd": str(approved_cod if payment.method == "COD" else collected if payment.method == "PAYOS" else 0),
            "pending_incidents": incident_by_parcel.get(parcel.id, []),
            "dispatch_no_driver": bool(dispatch_cutoff.stopped_event(job)),
            "dispatch_accepted": bool(job and job.accepted_at),
            "delivery_attempt_count": 1 + sum(event.event_type == RETRY_EVENT for event in job.events) if job else 0,
            "failed_attempt_count": sum(event.event_type == "FAILED_DELIVERY_RETURN_STARTED" for event in job.events) if job else 0,
            "prior_sla_breaches": sum(event.event_type == SCHEDULE_ACCEPTED and bool((event.metadata_json or {})
                                     .get("previous", {}).get("sla_breached")) for event in job.events) if job else 0,
            "failed_payment_state": failed_payment, "failed_payment_due_vnd": str(outstanding),
            "cod_unconfirmed_vnd": str(cod_unconfirmed), "cod_pending_vnd": str(pending_cod),
            **sla,
            "sla_on_time": sla["sla_status"] == "ON_TIME" if sla["sla_status"] in SLA_COMPLETED else None,
            "gross_profit_after_refunds_vnd": str(commission - commission_relief + platform_shipping - platform_shipping_cost - refund["margin_adjustment"] - marketing_net - platform_margin_grant) if settlement and platform_shipping_cost is not None and has_refund_allocation else None,
            "platform_marketing_cost_vnd": str(marketing_net + net_shipping_grant) if settlement else None,
            "platform_voucher_vnd": str(funding.voucher_platform),
            "seller_voucher_vnd": str(funding.voucher_seller),
            "platform_loyalty_vnd": str(funding.points_platform),
            "order_status": order.status, "parcel_status": parcel.status,
            "payment_status": payment.status, "payment_stage": payment_stage, "payment_method": payment.method, "source": source,
            "goods_vnd": str(goods), "commission_vnd": str(commission),
            "fulfillment_method":parcel.fulfillment_method,
            "platform_shipping_revenue_vnd":str(platform_shipping),
            "platform_shipping_cost_vnd":str(platform_shipping_cost) if platform_shipping_cost is not None else None,
            "seller_freight_vnd":str(seller_freight),
            "shipping_charge_vnd": str(shipping_charge),
            "original_shipping_vnd": str(voucher_freight.get('original_shipping_vnd', shipping_charge)),
            "platform_shipping_voucher_vnd": str(shipping_grant),
            "platform_shipping_funding_reversed_vnd": str(shipping_funding_return),
            "platform_shipping_funding_net_vnd": str(net_shipping_grant),
            "seller_shipping_voucher_vnd": str(shipping_seller_discount),
            "seller_shipping_funding_reversed_vnd": str(seller_shipping_reversed) if local else None,
            "local_cod_driver_entitlement_vnd": str(voucher_freight["driver_entitlement_vnd"]) if local else None,
            "local_cod_advance_vnd": str(cash.advance_vnd) if cash else None,
            "local_cod_remittance_vnd": str(cash.remittance_vnd) if cash else None,
            "local_cod_driver_support_vnd": str(cash.support_vnd) if cash else None,
            "shipping_cost_vnd": str(shipping_cost) if shipping_cost is not None else None,
            "discount_vnd": str(discount), "refund_vnd": str(refund["total"]),
            "refund_goods_vnd": str(refund["goods"]),
            "refund_has_item_units": parcel.id in refunded_item_parcels,
            "seller_revenue_after_refunds_vnd": str(max(Decimal(0), goods + marketing_net - commission + commission_relief - refund["seller_share"]) + seller_freight - seller_local_cost) if settlement and has_refund_allocation else None,
            "seller_revenue_vnd": str(seller_net + (settlement.credit-settlement.seller_net if carrier and settlement else seller_freight)
                                      - (cash.seller_captured_vnd if cash else 0)), "seller_revenue_estimated": settlement is None,
            "collected_allocated_vnd": str(collected),
            "gross_platform_profit_vnd": str(commission + gross_platform_shipping - platform_shipping_cost - funding.platform - platform_initial_grant) if settlement and platform_shipping_cost is not None else None,
            "settlement_status": "SETTLED" if settlement else "PENDING",
            "settlement_custody": settlement.custody if settlement else None,
        })
    return results


SLA_COMPLETED = {"EARLY", "ON_TIME", "LATE"}
PARCEL_EXCLUDED = {"CANCELLED"}
PARCEL_TERMINAL = {"CANCELLED", "FAILED", "EXPIRED", "RETURNED", "DELIVERED"}


def parcel_sla(delivery, parcel_status, now):
    stage, minutes = "UNKNOWN", None
    start = end = actual = None
    mode = delivery.delivery_type if delivery else None
    if delivery:
        actual = delivery.sla_delivered_at or (delivery.job.delivered_at if delivery.job else None)
        if mode in {"STANDARD", "SCHEDULED"}:
            try:
                start, end = delivery_window(delivery.delivery_date, delivery.time_slot)
                start, end = start.replace(tzinfo=None), end.replace(tzinfo=None)
            except (DeliveryValidationError, TypeError, AttributeError):
                pass
        elif mode in {"EXPRESS", "FAST"}:
            start, end = delivery.sla_started_at, delivery.sla_deadline_at
        if end and parcel_status == "DELIVERED" and actual:
            if actual > end:
                stage, minutes = "LATE", (actual - end).total_seconds() / 60
            elif mode in {"STANDARD", "SCHEDULED"} and actual < start:
                stage, minutes = "EARLY", (start - actual).total_seconds() / 60
            else:
                stage = "ON_TIME"
        elif (end and parcel_status not in PARCEL_TERMINAL
              and not dispatch_cutoff.stopped_event(delivery.job)
              and getattr(delivery, "status", None) != "RETURN_PENDING" and getattr(delivery.job, "status", None) != "RETURN_PENDING"):
            if now > end:
                stage, minutes = "OVERDUE", (now - end).total_seconds() / 60
            else:
                job = delivery.job
                eta = getattr(job, "route_eta_at", None)
                if eta and job.status in ACTIVE_JOB_STATUSES and eta >= now and eta > end:
                    stage, minutes = "AT_RISK", (eta - end).total_seconds() / 60
                elif (end - now) <= timedelta(minutes=30):
                    stage = "AT_RISK"
                else:
                    stage = "OPEN"
    return {"sla_status": stage, "sla_minutes": round(minutes, 1) if minutes is not None else None,
            "delivery_mode": mode, "sla_start_at": _vn_timestamp(start),
            "sla_end_at": _vn_timestamp(end), "delivered_at": _vn_timestamp(actual)}


def delivery_rates(rows):
    orders = {row["order_id"]: row["order_status"] for row in rows}
    complete = sum(status == "DELIVERED" for status in orders.values())
    delivery_total = sum(row["parcel_status"] not in PARCEL_EXCLUDED for row in rows)
    delivered = sum(row["parcel_status"] == "DELIVERED" for row in rows)
    failed = sum(row["parcel_status"] in {"FAILED", "EXPIRED", "RETURNED"} for row in rows)
    outcomes = delivered + failed
    statuses = {status: 0 for status in ("EARLY", "ON_TIME", "LATE", "AT_RISK", "OVERDUE", "OPEN", "UNKNOWN")}
    for row in rows:
        statuses[row["sla_status"]] += 1
    measured = sum(statuses[key] for key in SLA_COMPLETED)
    no_driver = sum(bool(row.get("dispatch_no_driver")) for row in rows)
    dispatch_outcomes = sum(bool(row.get("dispatch_no_driver") or row.get("dispatch_accepted")) for row in rows)
    return {
        "dispatch_no_driver_parcels": no_driver, "dispatch_outcomes": dispatch_outcomes,
        "dispatch_no_driver_pct": round(100 * no_driver / dispatch_outcomes, 2) if dispatch_outcomes else None,
        "order_completion_pct": round(100 * complete / len(orders), 2) if orders else None,
        "completed_orders": complete, "order_denominator": len(orders),
        "delivery_progress_pct": round(100 * delivered / delivery_total, 2) if delivery_total else None,
        "delivery_success_pct": round(100 * delivered / outcomes, 2) if outcomes else None,
        "delivered_parcels": delivered, "delivery_denominator": delivery_total,
        "delivery_outcomes": outcomes, "failed_parcels": failed,
        "sla_on_time_pct": round(100 * statuses["ON_TIME"] / measured, 2) if measured else None,
        "sla_evaluated": measured, "sla_counts": statuses,
    }


def delivery_kpis(db, seller_id=None):
    query = (select(SellerOrder, Order, Delivery).join(Order, SellerOrder.order_id == Order.id)
             .join(Payment, Payment.order_id == Order.id)
             .outerjoin(Delivery, Delivery.seller_order_id == SellerOrder.id)
             .where(Payment.method.in_((*EXTERNAL_METHODS, "WALLET"))))
    if seller_id is not None:
        query = query.where(SellerOrder.seller_id == seller_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = [{"order_id": order.id, "order_status": order.status, "parcel_status": parcel.status,
             "order_code": order.order_code or f"#{order.id}", "seller_order_id": parcel.id,
             "goods_vnd": str(parcel.subtotal),
             "dispatch_no_driver": bool(delivery and dispatch_cutoff.stopped_event(delivery.job)),
             "dispatch_accepted": bool(delivery and delivery.job and delivery.job.accepted_at),
             **parcel_sla(delivery, parcel.status, now)}
            for parcel, order, delivery in db.execute(query)]
    return delivery_rates(rows), delivery_alerts(rows)


def delivery_alerts(rows):
    urgent = [row for row in rows if row["sla_status"] in {"OVERDUE", "AT_RISK"}]
    return sorted(urgent, key=lambda row: (row["sla_status"] != "OVERDUE", -(row["sla_minutes"] or 0)))[:8]


def _cod_evidence(db, parcel_ids, *, include_handoffs=False):
    if not parcel_ids:
        return {}
    report_types = cod.REPORT_TYPES if include_handoffs else (cod.COLLECTION,)
    evidence = db.execute(select(DeliveryEvent, Delivery.seller_order_id)
        .join(Delivery, Delivery.id == DeliveryEvent.delivery_id)
        .where(Delivery.seller_order_id.in_(parcel_ids), DeliveryEvent.event_type.in_((*report_types, cod.REVIEW)))
        .order_by(DeliveryEvent.id)).all()
    reviews = {(event.delivery_job_id, str(event.metadata_json.get("report_event_id"))): event
               for event, _ in evidence if event.event_type == cod.REVIEW}
    grouped = {}
    for event, parcel_id in evidence:
        info = event.metadata_json
        if event.event_type not in report_types or info.get("outcome") != "COLLECTED":
            continue
        try:
            amount = cod.collection_amount(info)
        except HTTPException:
            continue
        review = reviews.get((event.delivery_job_id, str(event.id)))
        status = "PENDING" if review is None else "APPROVED" if review.metadata_json.get("approved") is True else "REJECTED"
        reports = grouped.setdefault(parcel_id, [])
        if status == "PENDING":
            # Surface only the latest unresolved report per job.
            reports[:] = [row for row in reports if row["job_id"] != event.delivery_job_id or row["status"] != "PENDING" or row["event_type"] != event.event_type]
        reports.append({"report_id": event.id, "seller_order_id": parcel_id, "job_id": event.delivery_job_id,
                        "reported_by": event.actor_user_id, "kind": cod.report_kind(event), "status": status,
                        "event_type": event.event_type,
                        "custody_hint": "DRIVER_REPORTED" if cod.report_kind(event) == "DRIVER_COLLECTION" and status == "PENDING" else None,
                        "amount_vnd": str(amount), "reported_at": _vn_timestamp(event.created_at),
                        "has_evidence": bool(info.get("evidence_file_path")),
                        "evidence_url": f"/api/v1/admin/cod-collection/reports/{event.id}/evidence"})
    return grouped


def _finance_summary(rows):
    dec = lambda key: sum((Decimal(row[key] or "0") for row in rows), Decimal("0"))
    settled = [row for row in rows if row["settlement_status"] == "SETTLED"]
    recognized = [row for row in rows if row["payment_status"] in CAPTURED_STATUSES and row["parcel_status"] == "DELIVERED"]
    pending = [row for row in rows if row["revenue_stage"] not in {"SETTLED", "EXCLUDED"}]
    orders = len({row["order_id"] for row in rows})
    gmv = dec("goods_vnd")
    profit_known = all(row["gross_profit_after_refunds_vnd"] is not None for row in settled)
    revenue_stages = {stage: str(sum((Decimal(row["seller_revenue_vnd"]) for row in rows
                                    if row["revenue_stage"] == stage), Decimal(0)))
                      for stage in ("NOT_DELIVERED", "NOT_PAID", "RECONCILIATION", "ELIGIBLE", "SETTLED")}
    return {
        "orders": orders, "parcels": len(rows), "gmv_vnd": str(gmv),
        "quantity_review_parcels": sum(row["parcel_status"] == "DELIVERED" and row["payment_status"] != "REFUNDED"
                                       and (Decimal(row["refund_goods_vnd"]) > 0 or row.get("refund_has_item_units", False))
                                       for row in rows),
        "settlement_pct": round(100 * len(settled) / (len(settled) + len(pending)), 2) if settled or pending else None,
        "seller_revenue_after_refunds_vnd": str(dec("seller_revenue_after_refunds_vnd")) if profit_known else None,
        "failed_paid_unresolved_orders": len({row["order_id"] for row in rows if Decimal(row["failed_payment_due_vnd"]) > 0}),
        "failed_paid_outstanding_vnd": str(dec("failed_payment_due_vnd")),
        "payment_review_orders": len({row["order_id"] for row in rows if row["payment_stage"] == "PAYMENT_REVIEW"}),
        "aov_vnd": str(gmv / orders) if orders else None,
        **delivery_rates(rows), "revenue_stages": revenue_stages,
        "delivery_attempt_count": sum(row["delivery_attempt_count"] for row in rows),
        "failed_attempt_count": sum(row["failed_attempt_count"] for row in rows),
        "prior_sla_breaches": sum(row["prior_sla_breaches"] for row in rows),
        "commission_expected_vnd": str(sum((Decimal(row["commission_vnd"]) for row in pending), Decimal(0))),
        "commission_settled_vnd": str(sum((Decimal(row["commission_vnd"]) for row in settled), Decimal(0))),
        "shipping_estimated_vnd": str(dec("shipping_estimated_vnd")),
        "shipping_settled_vnd": str(sum((Decimal(row["shipping_charge_vnd"]) for row in settled), Decimal(0))),
        "platform_shipping_settled_vnd":str(sum((Decimal(row.get("platform_shipping_revenue_vnd",row["shipping_charge_vnd"])) for row in settled),Decimal(0))),
        "carrier_seller_freight_vnd":str(sum((Decimal(row.get("seller_freight_vnd") or 0) for row in settled),Decimal(0))),
        "carrier_seller_cost_vnd":str(sum((Decimal(row["shipping_cost_vnd"] or 0) for row in settled if row.get("fulfillment_method")=="EXTERNAL"),Decimal(0))),
        "external_receipts_vnd": str(dec("external_receipts_vnd")),
        "cod_unconfirmed_vnd": str(dec("cod_unconfirmed_vnd")),
        "cod_pending_vnd": str(dec("cod_pending_vnd")),
        "wallet_credit_vnd": str(dec("wallet_credit_vnd")), "collected_vnd": str(dec("collected_allocated_vnd")),
        "paid_goods_after_refunds_vnd": str(sum((max(Decimal(0), Decimal(row["goods_vnd"])
            - Decimal(row["discount_vnd"]) - Decimal(row["refund_goods_vnd"]))
            for row in rows if row["payment_status"] in CAPTURED_STATUSES), Decimal(0))),
        "sales_after_refunds_vnd": str(sum((Decimal(row["goods_vnd"]) - Decimal(row["discount_vnd"])
                                             - Decimal(row["refund_goods_vnd"])
                                             for row in recognized), Decimal("0"))),
        "commission_vnd": str(dec("commission_vnd")), "shipping_revenue_vnd": str(sum((Decimal(row.get("platform_shipping_revenue_vnd",row["shipping_charge_vnd"])) for row in rows),Decimal(0))),
        "shipping_cost_verified_vnd": str(sum((Decimal(row.get("platform_shipping_cost_vnd",row["shipping_cost_vnd"]) or "0") for row in settled), Decimal("0"))),
        "gross_platform_profit_verified_vnd": str(sum((Decimal(row["gross_platform_profit_vnd"] or "0") for row in settled), Decimal("0"))),
        "gross_profit_after_refunds_vnd": str(dec("gross_profit_after_refunds_vnd")) if profit_known else None,
        "platform_marketing_cost_vnd": str(sum((Decimal(row.get("platform_marketing_cost_vnd") or 0) for row in settled), Decimal(0))),
        "platform_shipping_voucher_vnd": str(sum((Decimal(row.get('platform_shipping_voucher_vnd') or 0) for row in settled), Decimal(0))),
        "platform_shipping_funding_reversed_vnd": str(sum((Decimal(row.get("platform_shipping_funding_reversed_vnd") or 0) for row in settled), Decimal(0))),
        "pending_shipment_funding_reversed_vnd": str(sum((Decimal(row.get("platform_shipping_funding_reversed_vnd") or 0)
            for row in rows if row["settlement_status"] != "SETTLED"), Decimal(0))),
        "platform_shipping_funding_net_vnd": str(sum((Decimal(row.get("platform_shipping_funding_net_vnd") or 0) for row in settled), Decimal(0))),
        "seller_shipping_voucher_vnd": str(sum((Decimal(row.get("seller_shipping_voucher_vnd") or 0) for row in settled), Decimal(0))),
        "carrier_customer_freight_vnd": str(sum((Decimal(row["shipping_charge_vnd"]) for row in settled
                                                 if row.get("fulfillment_method") == "EXTERNAL"), Decimal(0))),
        "platform_revenue_vnd": str(sum((Decimal(row["commission_vnd"]) + Decimal(row.get("platform_shipping_revenue_vnd",row["shipping_charge_vnd"]))
                                        for row in settled), Decimal(0))),
        "gross_platform_profit_scope": "Đã quyết toán; chưa trừ hoàn tiền và chi phí vận hành khác",
        "refunds_vnd": str(dec("refund_vnd")), "discounts_vnd": str(dec("discount_vnd")),
        "seller_revenue_settled_vnd": str(sum((Decimal(row["seller_revenue_vnd"]) for row in settled), Decimal("0"))),
        "seller_revenue_pending_estimate_vnd": str(sum((Decimal(row["seller_revenue_vnd"]) for row in pending), Decimal("0"))),
        "settled_parcels": len(settled), "pending_parcels": len(rows) - len(settled),
        "sources": sorted({row["source"] for row in rows}),
    }


def sold_products(db, *filters, by_variant=False):
    """Rank delivered, fully paid parcels whose sold quantities are known."""
    goods_refunded = select(FinancialCase.id).where(
        FinancialCase.parcel_id == SellerOrder.id, FinancialCase.kind == "REFUND",
        FinancialCase.status == "APPLIED",
        or_(FinancialCase.details["goods"].as_string().cast(Numeric) > 0, _refund_has_item_units(db)),
    ).exists()
    units = func.sum(OrderItem.quantity)
    product_key = OrderItem.variant_id if by_variant else OrderItem.product_id
    result = db.execute(select(product_key, func.min(OrderItem.product_name), units, func.sum(OrderItem.line_total))
        .join(SellerOrder, and_(SellerOrder.order_id == OrderItem.order_id, SellerOrder.shop_id == OrderItem.shop_id,
                                SellerOrder.seller_id == OrderItem.seller_id))
        .join(Order, Order.id == SellerOrder.order_id)
        .join(Payment, Payment.order_id == Order.id)
        .where(SellerOrder.status == "DELIVERED", Order.status.notin_(("CANCELLED", "FAILED")),
               Payment.method.in_((*EXTERNAL_METHODS, "WALLET")), Payment.status.in_(("PAID", "PARTIALLY_REFUNDED")),
               Order.payment_status == Payment.status, ~goods_refunded, *filters)
        .group_by(product_key).order_by(units.desc(), product_key))
    return [{"product_id": pid, "product_name": name, "units": int(quantity), "sales_vnd": str(amount)}
            for pid, name, quantity, amount in result]


def _sold_products(db, rows):
    ids = [row["seller_order_id"] for row in rows]
    return sold_products(db, SellerOrder.id.in_(ids)) if ids else []


def _trends(rows, start, end, bucket):
    def key(day):
        if bucket == "week":
            day -= timedelta(days=day.weekday())
        elif bucket == "month":
            day = day.replace(day=1)
        return day.isoformat()

    groups = {key(start + timedelta(days=offset)): [] for offset in range((end - start).days)}
    for row in rows:
        groups[key(date.fromisoformat(row["report_at"][:10]))].append(row)
    return [{"date": stamp, "gmv_vnd": result["gmv_vnd"], "commission_vnd": result["commission_settled_vnd"],
             "shipping_revenue_vnd": result["platform_shipping_settled_vnd"],
             "gross_profit_verified_vnd": result["gross_platform_profit_verified_vnd"],
             "seller_net_vnd": result["seller_revenue_settled_vnd"],
             "platform_revenue_vnd": result["platform_revenue_vnd"],
             "delivery_cost_vnd": result["shipping_cost_verified_vnd"],
             "platform_shipping_voucher_vnd": result["platform_shipping_voucher_vnd"],
             "platform_shipping_funding_reversed_vnd": result["platform_shipping_funding_reversed_vnd"],
             "profit_after_refunds_vnd": result["gross_profit_after_refunds_vnd"]}
            for stamp, selected in groups.items() for result in [_finance_summary(selected)]]


def _finance_csv(rows, response, filename, date_basis):
    output = StringIO()
    writer = csv.writer(output)
    columns = (
        ("Mã đơn", "order_code"), ("Mã kiện", "seller_order_id"), ("Cửa hàng", "shop_name"), ("Nhà bán", "seller_name"),
        ("Ngày tạo", "created_at"), ("Ngày thanh toán", "paid_at"), ("Ngày quyết toán", "settled_at"),
        ("Ngày lọc (Việt Nam)", "report_at"), ("Nguồn", "source"), ("Trạng thái kiện", "parcel_status"),
        ("Thanh toán", "payment_status"), ("Theo dõi thanh toán", "payment_stage"), ("Phương thức", "payment_method"), ("GMV VND", "goods_vnd"),
        ("Hoa hồng VND", "commission_vnd"), ("Phí giao dự kiến VND", "shipping_estimated_vnd"),
        ("Phí giao ghi nhận VND", "shipping_charge_vnd"), ("Chi phí giao xác minh VND", "shipping_cost_vnd"),
        ("Giảm giá chưa trừ VND", "discount_vnd"), ("Hoàn tiền VND", "refund_vnd"),
        ("Doanh thu nhà bán VND", "seller_revenue_vnd"), ("Doanh thu nhà bán sau hoàn VND", "seller_revenue_after_refunds_vnd"), ("Lãi gộp sau hoàn VND", "gross_profit_after_refunds_vnd"), ("Thanh toán ghi nhận VND", "collected_allocated_vnd"),
        ("Thu ngoài ví VND", "external_receipts_vnd"), ("COD chưa xác nhận VND", "cod_unconfirmed_vnd"),
        ("COD báo thu chờ đối soát VND", "cod_pending_vnd"), ("Lãi gộp VND", "gross_platform_profit_vnd"),
        ("Trạng thái quyết toán", "settlement_status"), ("Giai đoạn doanh thu", "revenue_stage"),
        ("Lãi gộp sau điều chỉnh VND", "gross_profit_after_refunds_vnd"),
        ("Chi ưu đãi sàn sau hoàn VND", "platform_marketing_cost_vnd"),
        ("Voucher do shop tài trợ VND", "seller_voucher_vnd"), ("Voucher do sàn tài trợ VND", "platform_voucher_vnd"),
        ("Điểm do sàn tài trợ VND", "platform_loyalty_vnd"),
        ("Xử lý thanh toán giao lỗi", "failed_payment_state"), ("Còn phải xử lý VND", "failed_payment_due_vnd"),
        ("Số lần giao", "delivery_attempt_count"), ("Số lần lỗi", "failed_attempt_count"),
        ("SLA cũ đã vi phạm", "prior_sla_breaches"), ("Trạng thái SLA", "sla_status"), ("Chênh lệch SLA (phút)", "sla_minutes"), ("Hạn giao VN", "sla_end_at"),
        ("Giao thực tế VN", "delivered_at"), ("Bút toán ví", "ledger_id"), ("Ghi có ví VND", "wallet_credit_vnd"), ("Giao đúng hạn", "sla_on_time"),
        ("Phương thức giao", "fulfillment_method"), ("Cước còn thuộc Seller VND", "seller_freight_vnd"),
        ("Doanh thu phí giao nền tảng VND", "platform_shipping_revenue_vnd"), ("Chi phí giao nền tảng VND", "platform_shipping_cost_vnd"),
        ("Cước gốc VND", "original_shipping_vnd"), ("Sàn tài trợ cước VND", "platform_shipping_voucher_vnd"),
        ("Seller tài trợ cước VND", "seller_shipping_voucher_vnd"),
        ("Đã đảo tài trợ cước sàn VND", "platform_shipping_funding_reversed_vnd"),
        ("Tài trợ cước sàn sau điều chỉnh VND", "platform_shipping_funding_net_vnd"),
        ("Đã đảo tài trợ cước Seller VND", "seller_shipping_funding_reversed_vnd"),
        ("Quyền lợi Driver nội thành VND", "local_cod_driver_entitlement_vnd"),
        ("Driver đã ứng VND", "local_cod_advance_vnd"),
        ("Driver đã nộp VND", "local_cod_remittance_vnd"),
        ("Bù cước cho Driver VND", "local_cod_driver_support_vnd"),
    )
    writer.writerow([label for label, _ in columns] + ["Mốc lọc"])
    for row in rows:
        values = []
        for _, key in columns:
            value = row.get(key)
            if key in {"order_code", "shop_name", "seller_name"} and value.lstrip().startswith(("=", "+", "-", "@")):
                value = "'" + value
            values.append(value)
        writer.writerow([*values, date_basis])
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Report-Generated-At": response.headers["X-Report-Generated-At"],
    })


@router.get("/admin/mis/finance")
@_reporting_snapshot
def admin_finance_mis(start: date, end: date, response: Response,
                      shop_id: int | None = None, parcel_status: str | None = None, settlement_status: str | None = None,
                      payment_method: str | None = None, source: str | None = None,
                      bucket: str = "day", format: str = "json", date_basis: str = "created",
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.commercial_live:
        raise HTTPException(404, "Commercial reporting is unavailable")
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if parcel_status and parcel_status not in {"CONFIRMED", "PREPARING", "READY", "DELIVERING", "DELIVERED", "CANCELLED", "FAILED", "PENDING"}:
        raise HTTPException(422, "Trạng thái kiện không hợp lệ")
    if payment_method and payment_method not in {"COD", "PAYOS", "WALLET"}:
        raise HTTPException(422, "Phương thức thanh toán không hợp lệ")
    if source and source not in {"TEST", "LIVE", *ORDER_SOURCES["LIVE"]}:
        raise HTTPException(422, "Nguồn dữ liệu không hợp lệ")
    if bucket not in {"day", "week", "month"} or format not in {"json", "csv"}:
        raise HTTPException(422, "Kiểu tổng hợp hoặc xuất dữ liệu không hợp lệ")
    if settlement_status and settlement_status not in {"SETTLED", "PENDING"}:
        raise HTTPException(422, "Trạng thái quyết toán không hợp lệ")

    def period_rows(first, last):
        selected = _finance_rows(db, first, last, date_basis=date_basis, shop_id=shop_id,
                                 parcel_status=parcel_status, payment_method=payment_method)
        return [row for row in selected if
                (not settlement_status or row["settlement_status"] == settlement_status)
                and (not source or row["source"] in ORDER_SOURCES.get(source, (source,)))]

    rows = period_rows(start, end)
    summary = _finance_summary(rows)
    generated_at = _vn_timestamp(datetime.now(timezone.utc))
    response.headers["X-Report-Generated-At"] = generated_at
    if format == "csv":
        return _finance_csv(rows, response, "admin-finance-mis.csv", date_basis)
    previous = period_rows(start - (end - start), start)
    shops = {}
    methods = {}
    for row in rows:
        shops.setdefault(row["shop_id"], []).append(row)
        method = methods.setdefault(row["payment_method"], {"orders": set(), "collected_vnd": Decimal(0)})
        method["orders"].add(row["order_id"])
        method["collected_vnd"] += Decimal(row["collected_allocated_vnd"])
    shop_options = db.execute(select(Shop.id, Shop.name).order_by(Shop.name)).all()
    shop_reports = [{"shop_id": sid, "shop_name": name, **_finance_summary(shops.get(sid, []))}
                    for sid, name in shop_options if shop_id is None or sid == shop_id]
    products = _sold_products(db, rows)
    summary["products_sold"] = sum(row["units"] for row in products)
    seller_wallets = select(Wallet.id.label("wallet_id")).join(User, User.id == Wallet.user_id).where(User.role == "SELLER").subquery()
    available = seller_finance_service.available_amount(seller_wallets.c.wallet_id).correlate(seller_wallets)
    seller_available = db.scalar(select(func.coalesce(func.sum(available), 0)).select_from(seller_wallets))
    seller_paid = db.scalar(select(func.coalesce(func.sum(SellerWithdrawal.amount), 0)).join(Wallet)
                            .join(User, User.id == Wallet.user_id).where(User.role == "SELLER", SellerWithdrawal.status == "PAID"))
    seller_reserved = db.scalar(select(func.coalesce(func.sum(SellerWithdrawal.amount), 0)).join(Wallet)
                                .join(User, User.id == Wallet.user_id).where(User.role == "SELLER", SellerWithdrawal.status.in_(("PENDING", "APPROVED", "PROCESSING"))))
    evidence = _cod_evidence(db, [row["seller_order_id"] for row in rows if row["payment_method"] == "COD"], include_handoffs=True)
    obligations = {}
    if settings.financial_reconciliation_enabled and rows:
        obligations = dict(db.execute(select(SellerObligationEntry.kind, func.sum(SellerObligationEntry.amount))
            .where(SellerObligationEntry.parcel_id.in_([row["seller_order_id"] for row in rows]))
            .group_by(SellerObligationEntry.kind)).all())
    driver_wallet_snapshot = None
    if db.get_bind().dialect.name == "postgresql" and db.scalar(text(
            "SELECT to_regclass('public.driver_wallet_credits') IS NOT NULL AND to_regclass('public.driver_withdrawals') IS NOT NULL")):
        driver_wallet_snapshot = db.execute(text("""
            SELECT COALESCE((SELECT SUM(amount) FROM public.driver_wallet_credits), 0) AS credited,
                   COALESCE((SELECT SUM(amount) FROM public.driver_withdrawals WHERE status IN ('PENDING','APPROVED','PROCESSING')), 0) AS reserved,
                   COALESCE((SELECT SUM(amount) FROM public.driver_withdrawals WHERE status = 'PAID'), 0) AS withdrawn
        """)).mappings().one()
    response.headers["Cache-Control"] = "no-store"
    response_body = {"data_mode": settings.commercial_data_mode, "timezone": "Asia/Ho_Chi_Minh",
        "from": start.isoformat(), "to_exclusive": end.isoformat(), "bucket": bucket, "date_basis": date_basis, "generated_at": generated_at,
        "updated_at": _vn_timestamp(datetime.now(timezone.utc)),
        "filters": {"shop_id": shop_id, "parcel_status": parcel_status, "settlement_status": settlement_status, "payment_method": payment_method, "source": source},
        "summary": summary, "rows": rows, "alerts": delivery_alerts(rows),
        "shops": [{"shop_id": shop_id, "shop_name": shop_name} for shop_id, shop_name in shop_options],
        "trends": _trends(rows, start, end, bucket),
        "previous_summary": _finance_summary(previous),
        "top_shops": sorted(shop_reports, key=lambda item: Decimal(item["gmv_vnd"]), reverse=True),
        "top_products": products[:20],
        "cod_evidence": [item for reports in evidence.values() for item in reports],
        "obligations": {"refund_vnd": str(obligations.get("REFUND", 0)), "commission_vnd": str(obligations.get("COMMISSION", 0))}
                       if settings.financial_reconciliation_enabled else None,
        "payment_methods": [{"method": key, "orders": len(item["orders"]), "collected_vnd": str(item["collected_vnd"])}
                            for key, item in methods.items()],
        "balances": {"seller_wallet_current_vnd": str(seller_available),
                     "seller_withdrawal_reserved_vnd": str(seller_reserved or 0), "seller_paid_vnd": str(seller_paid or 0),
                     "pending_settlement_estimate_vnd": summary["seller_revenue_pending_estimate_vnd"],
                     "cod_reported_waiting_reconciliation_vnd": summary["cod_pending_vnd"],
                     "driver_wallet_credited_vnd": str(driver_wallet_snapshot["credited"]) if driver_wallet_snapshot else None,
                     "driver_withdrawal_reserved_vnd": str(driver_wallet_snapshot["reserved"]) if driver_wallet_snapshot else None,
                     "driver_paid_vnd": str(driver_wallet_snapshot["withdrawn"]) if driver_wallet_snapshot else None,
                     "driver_wallet_available_vnd": str(Decimal(driver_wallet_snapshot["credited"])
                         - Decimal(driver_wallet_snapshot["reserved"]) - Decimal(driver_wallet_snapshot["withdrawn"])) if driver_wallet_snapshot else None},
    }
    return response_body


def seller_inventory(db, seller_id, shop_id=None):
    today = datetime.now(timezone(VN_OFFSET)).date()
    query = (select(ProductVariant, Product.name, Product.shop_id)
             .join(Product, Product.id == ProductVariant.product_id)
             .join(Shop, Shop.id == Product.shop_id)
             .options(selectinload(ProductVariant.inventory_batches))
             .where(Shop.seller_id == seller_id, ProductVariant.is_active.is_(True)))
    if shop_id is not None:
        query = query.where(Shop.id == shop_id)
    reservations = {}
    for item in db.scalars(select(OrderItem).join(SellerOrder,
            and_(SellerOrder.order_id == OrderItem.order_id, SellerOrder.shop_id == OrderItem.shop_id))
            .where(OrderItem.seller_id == seller_id, SellerOrder.status.notin_(tuple(PARCEL_TERMINAL)),
                   OrderItem.shop_id == shop_id if shop_id is not None else True)):
        allocation = item.inventory_reservation
        if isinstance(allocation, dict) and not allocation.get("released"):
            reservations[item.variant_id] = reservations.get(item.variant_id, 0) + int(allocation.get("stock_quantity") or 0)
    sales_28d = {row["product_id"]: row["units"] for row in sold_products(
        db, SellerOrder.seller_id == seller_id,
        Order.created_at >= datetime.combine(today - timedelta(days=27), time.min) - VN_OFFSET, by_variant=True)}
    report = []
    for variant, name, _ in db.execute(query.order_by(Product.name, ProductVariant.id)):
        if variant.availability_type != "IN_STOCK":
            continue
        batches = sorted(variant.inventory_batches, key=lambda batch: (batch.expires_at, batch.id))
        available = sellable_stock(variant, today)
        held = reservations.get(variant.id, 0)
        expires_soon = sum(batch.available_quantity for batch in batches if batch.status == "ACTIVE"
                           and today <= batch.expires_at <= today + timedelta(days=3))
        expired = sum(batch.available_quantity for batch in batches
                      if batch.expires_at < today or batch.status == "EXPIRED")
        report.append({"variant_id": variant.id, "product_name": name, "variant_name": variant.name, "sku": variant.sku,
                       "available": available, "held": held, "observed_stock": available + held + expired,
                       "expires_soon": expires_soon, "expired": expired, "wasted": sum(batch.wasted_quantity for batch in batches),
                       "product_units_28d": sales_28d.get(variant.id, 0),
                       "batches": [{"code": batch.batch_code, "received_at": _vn_timestamp(batch.received_at),
                                    "expiry": str(batch.expires_at), "available": batch.available_quantity,
                                    "wasted": batch.wasted_quantity} for batch in batches]})
    return report


@router.get("/seller/finance/mis")
@_reporting_snapshot
def seller_finance_mis(start: date, end: date, response: Response, shop_id: int | None = None,
                       bucket: str = "day", format: str = "json", date_basis: str = "created",
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller:
        raise HTTPException(403, "Seller profile required")
    if shop_id is not None and not db.scalar(select(Shop.id).where(Shop.id == shop_id, Shop.seller_id == seller.id)):
        raise HTTPException(404, "Shop not found")
    if bucket not in {"day", "week", "month"} or format not in {"json", "csv"}:
        raise HTTPException(422, "Kiểu tổng hợp hoặc xuất dữ liệu không hợp lệ")
    rows = _finance_rows(db, start, end, date_basis=date_basis, shop_id=shop_id, seller_id=seller.id)
    summary = _finance_summary(rows)
    generated_at = _vn_timestamp(datetime.now(timezone.utc))
    response.headers["X-Report-Generated-At"] = generated_at
    if format == "csv":
        return _finance_csv(rows, response, "seller-finance-mis.csv", date_basis)
    since, until = (datetime.combine(day, time.min) - VN_OFFSET for day in (start, end))
    history = db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount), 0)).join(Wallet)
                        .where(Wallet.user_id == user.id, WalletTransaction.tx_type == "SELLER_PAYOS_TOPUP",
                               WalletTransaction.status == "COMPLETED", WalletTransaction.created_at >= since,
                               WalletTransaction.created_at < until))
    products = _sold_products(db, rows)
    previous = _finance_rows(db, start - (end - start), start, date_basis=date_basis,
                             shop_id=shop_id, seller_id=seller.id)
    all_time = seller_finance_service.seller_summary(db, seller)
    if settings.financial_reconciliation_enabled:
        all_time.update(refund_debt=str(reconciliation.seller_obligation(db, seller.id, "REFUND")),
                        commission_debt=str(reconciliation.seller_obligation(db, seller.id, "COMMISSION")))
    response.headers["Cache-Control"] = "no-store"
    return {"data_mode": settings.commercial_data_mode, "timezone": "Asia/Ho_Chi_Minh", "from": start.isoformat(),
        "to_exclusive": end.isoformat(), "bucket": bucket, "date_basis": date_basis, "generated_at": generated_at,
        "updated_at": _vn_timestamp(datetime.now(timezone.utc)), "shop_id": shop_id,
        "summary": {**summary, "products_sold": sum(row["units"] for row in products)},
        "wallet": {**all_time, "funding_excluded_from_revenue_vnd": str(history or 0)},
        "trends": _trends(rows, start, end, bucket),
        "previous_summary": _finance_summary(previous),
        "top_products": products[:20], "inventory": seller_inventory(db, seller.id, shop_id),
        "shops": [{"shop_id": sid, "shop_name": name} for sid, name in db.execute(select(Shop.id, Shop.name).where(Shop.seller_id == seller.id).order_by(Shop.name))],
        "rows": rows}


def _partial_refunds_without_cases(db, order_ids):
    if not order_ids:
        return set()
    documented = set(db.scalars(select(SellerOrder.order_id).join(FinancialCase, FinancialCase.parcel_id == SellerOrder.id)
        .where(SellerOrder.order_id.in_(order_ids), FinancialCase.kind == "REFUND",
               FinancialCase.status == "APPLIED").distinct()))
    return order_ids - documented


def _crm_customer_rows(db: Session, *, seller_id: int | None = None,
                       start: date | None = None, end: date | None = None, shop_id: int | None = None,
                       customer_id: int | None = None, evaluated_at: datetime | None = None):
    """Build an RFM fact set from paid and delivered orders in one snapshot.

    Customer refunds (goods + freight) are distinct from seller_share, which is
    the seller's allocated exposure and must never be presented as cash refunded.
    A Seller transaction is an Order even if it contains several of that Seller's
    shops; both shop parcels contribute value exactly once.
    """
    since = until = None
    if start or end:
        if not start or not end or not 0 < (end - start).days <= 366:
            raise HTTPException(422, "Khoảng thời gian phải từ 1 đến 366 ngày, ngày kết thúc không gồm")
        since, until = (datetime.combine(day, time.min) - VN_OFFSET for day in (start, end))
    now = evaluated_at or datetime.now(timezone.utc).replace(tzinfo=None)
    filters = [Payment.status.in_(RFM_PAYMENT_STATUSES), Payment.paid_at.is_not(None),
               Payment.method.in_(("PAYOS", "WALLET", "COD")), Payment.amount > 0]
    if customer_id is not None:
        filters.append(Order.customer_id == customer_id)
    if since is not None:
        filters.extend((Payment.paid_at >= since, Payment.paid_at < until))
    if seller_id is None:
        records = db.execute(select(Order, Payment, User).join(Payment, Payment.order_id == Order.id)
            .join(User, User.id == Order.customer_id).where(Order.status == "DELIVERED", *filters)
            .order_by(Payment.paid_at.desc(), Order.id.desc())).all()
        selected_order_ids = [order.id for order, _, _ in records]
        parcel_rows = (db.execute(select(SellerOrder, Order).join(Order, Order.id == SellerOrder.order_id)
                                  .where(Order.id.in_(selected_order_ids))).all() if selected_order_ids else [])
        parcel_ids_by_order = {}
        for parcel, order in parcel_rows:
            parcel_ids_by_order.setdefault(order.id, []).append(parcel.id)
    else:
        parcel_filters = [SellerOrder.seller_id == seller_id, SellerOrder.status == "DELIVERED",
                          Order.status.notin_(("CANCELLED", "FAILED", "PENDING_PAYMENT"))]
        if shop_id is not None:
            parcel_filters.append(SellerOrder.shop_id == shop_id)
        records = db.execute(select(SellerOrder, Order, Payment, User)
            .join(Order, Order.id == SellerOrder.order_id).join(Payment, Payment.order_id == Order.id)
            .join(User, User.id == Order.customer_id)
            .where(*parcel_filters, *filters)
            .order_by(Payment.paid_at.desc(), Order.id.desc(), SellerOrder.id.desc())).all()
        parcel_ids_by_order = {}
        for parcel, order, _, _ in records:
            parcel_ids_by_order.setdefault(order.id, []).append(parcel.id)

    all_parcel_ids = sorted({pid for pids in parcel_ids_by_order.values() for pid in pids})
    refunds = {}
    if all_parcel_ids:
        for case in db.scalars(select(FinancialCase).where(FinancialCase.parcel_id.in_(all_parcel_ids),
                FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED")):
            refunds.setdefault(case.parcel_id, []).append(case.details or {})

    order_payments = ((order, payment) for order, payment, _ in records) if seller_id is None else (
        (order, payment) for _, order, payment, _ in records)
    unallocated = _partial_refunds_without_cases(db, {
        order.id for order, payment in order_payments if payment.status == "PARTIALLY_REFUNDED"
    })
    transactions = {}
    for record in records:
        if seller_id is None:
            order, payment, customer = record
            customer_id, customer_name = customer.id, customer.full_name
            key = (customer_id, order.id)
            tx = transactions.setdefault(key, {"customer_id": customer_id, "customer_name": customer_name,
                "order_id": order.id, "paid_at": payment.paid_at, "gross": Decimal(order.total_amount or 0),
                "customer_refund": Decimal(0), "seller_share": Decimal(0), "refund_known": True,
                "seller_share_known": True})
            for parcel_id in parcel_ids_by_order.get(order.id, []):
                for details in refunds.get(parcel_id, []):
                    try:
                        if not {"goods", "freight"}.issubset(details):
                            tx["refund_known"] = False
                        else:
                            tx["customer_refund"] += Decimal(str(details["goods"])) + Decimal(str(details["freight"]))
                        if details.get("seller_share") is None:
                            tx["seller_share_known"] = False
                        else:
                            tx["seller_share"] += Decimal(str(details["seller_share"]))
                    except (ArithmeticError, TypeError, ValueError):
                        tx["refund_known"] = tx["seller_share_known"] = False
        else:
            parcel, order, payment, customer = record
            key = (customer.id, order.id)
            tx = transactions.setdefault(key, {"customer_id": customer.id, "customer_name": customer.full_name,
                "order_id": order.id, "paid_at": payment.paid_at, "gross": Decimal(0),
                "customer_refund": Decimal(0), "seller_share": Decimal(0), "refund_known": True,
                "seller_share_known": True})
            scoped_refunds = refunds.get(parcel.id, [])
            try:
                returned_goods = sum((Decimal(str(details["goods"])) for details in scoped_refunds), Decimal(0))
            except (ArithmeticError, KeyError, TypeError, ValueError):
                returned_goods = None
            parcel_goods = Decimal(parcel.subtotal or 0)
            if returned_goods is not None and returned_goods.is_finite() and 0 < returned_goods == parcel_goods:
                if not tx["gross"]:
                    transactions.pop(key)
                continue
            tx["gross"] += parcel_goods
            for details in scoped_refunds:
                try:
                    if not {"goods", "freight"}.issubset(details):
                        tx["refund_known"] = False
                    else:
                        tx["customer_refund"] += Decimal(str(details["goods"])) + Decimal(str(details["freight"]))
                    if details.get("seller_share") is None:
                        tx["seller_share_known"] = False
                    else:
                        tx["seller_share"] += Decimal(str(details["seller_share"]))
                except (ArithmeticError, TypeError, ValueError):
                    tx["refund_known"] = tx["seller_share_known"] = False

    grouped = {}
    for tx in transactions.values():
        if tx["order_id"] in unallocated:
            tx["refund_known"] = tx["seller_share_known"] = False
        if not tx["customer_refund"].is_finite() or tx["customer_refund"] < 0:
            tx["refund_known"] = False
            tx["customer_refund"] = Decimal(0)
        if not tx["seller_share"].is_finite() or tx["seller_share"] < 0:
            tx["seller_share_known"] = False
            tx["seller_share"] = Decimal(0)
        item = grouped.setdefault(tx["customer_id"], {"customer_id": tx["customer_id"],
            "customer_name": tx["customer_name"], "orders": {}, "last_paid_at": tx["paid_at"]})
        item["orders"][tx["order_id"]] = tx
        if tx["paid_at"] and (item["last_paid_at"] is None or tx["paid_at"] > item["last_paid_at"]):
            item["last_paid_at"] = tx["paid_at"]

    cutoff_180 = now - timedelta(days=180)
    cutoff_365 = now - timedelta(days=365)
    result = []
    for item in grouped.values():
        txs = list(item["orders"].values())
        gross = sum((tx["gross"] for tx in txs), Decimal(0))
        customer_refund = sum((tx["customer_refund"] for tx in txs), Decimal(0))
        seller_share = sum((tx["seller_share"] for tx in txs), Decimal(0))
        refund_known = all(tx["refund_known"] for tx in txs)
        share_known = all(tx["seller_share_known"] for tx in txs)
        recent_180 = [tx for tx in txs if tx["paid_at"] and tx["paid_at"] >= cutoff_180]
        recent_365 = [tx for tx in txs if tx["paid_at"] and tx["paid_at"] >= cutoff_365]
        recent_365_known = all(tx["refund_known"] for tx in recent_365)
        recent_365_spend = sum((max(Decimal(0), tx["gross"] - tx["customer_refund"])
                               for tx in recent_365), Decimal(0))
        last = item["last_paid_at"]
        result.append({"customer_id": item["customer_id"],
            "customer_name": item["customer_name"],
            "transaction_count": len(txs), "last_purchase_at": _vn_timestamp(last),
            "recency_days": max(0, (now - last).days) if last else None,
            "gross_purchase_vnd": str(gross),
            "customer_refunded_vnd": str(customer_refund) if refund_known else None,
            "seller_refund_share_vnd": str(seller_share) if share_known else None,
            "net_purchase_vnd": str(max(Decimal(0), gross - customer_refund)) if refund_known else None,
            "orders_180d": len(recent_180),
            "spend_365d_vnd": str(recent_365_spend) if recent_365_known else None,
            "_paid_at_dates": [tx["paid_at"].isoformat() for tx in txs if tx["paid_at"]],
            "_order_spend_dates": [{"paid_at": tx["paid_at"].isoformat(),
                "net_vnd": str(max(Decimal(0), tx["gross"] - tx["customer_refund"])) if tx["refund_known"] else None}
                for tx in txs if tx["paid_at"]],
            "rfm_status": "MEASURED" if refund_known else "CUSTOMER_REFUND_UNKNOWN"})
    return sorted(result, key=lambda row: (row["last_purchase_at"] or "", row["customer_id"]), reverse=True)


def _crm_csv(rows, response, filename):
    output = StringIO()
    writer = csv.writer(output)
    fields = (("Mã khách hàng", "customer_id"), ("Khách hàng", "customer_name"),
              ("Số giao dịch hợp lệ", "transaction_count"), ("Lần mua gần nhất (VN)", "last_purchase_at"),
              ("Số ngày từ lần mua gần nhất", "recency_days"), ("Tổng mua trước hoàn (VND)", "gross_purchase_vnd"),
              ("Tổng mua sau hoàn (VND)", "net_purchase_vnd"), ("Phân nhóm", "segment"), ("Trạng thái RFM", "rfm_status"))
    writer.writerow([label for label, _ in fields])
    for row in rows:
        values = [row[key] for _, key in fields]
        values = ["'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
                  for value in values]
        writer.writerow(values)
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{filename}"',
                             "X-Report-Generated-At": response.headers.get("X-Report-Generated-At", _vn_timestamp(datetime.now(timezone.utc)))})


def _crm_list_snapshot(db, *, admin: bool, seller_id: int | None, start: date | None, end: date | None,
                       search: str | None, segment: str, offset: int, limit: int):
    def build(reader):
        evaluated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        rows = _crm_customer_rows(reader, seller_id=seller_id, start=start, end=end, evaluated_at=evaluated_at)
        active_policy = reader.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == "RFM",
            CRMPolicyVersion.status == "APPROVED").order_by(CRMPolicyVersion.version.desc()))
        lifetime_rows = _crm_customer_rows(reader, seller_id=seller_id, evaluated_at=evaluated_at) if start else rows
        alltime = {row["customer_id"]: row for row in lifetime_rows}
        observed = {row["customer_id"] for row in rows}
        scope = ((customer.id, customer.full_name)
                 for customer in reader.scalars(select(User).where(User.role == "CUSTOMER").order_by(User.id))) if admin else (
                    (row["customer_id"], row["customer_name"]) for row in alltime.values())
        for cid, name in scope:
            if cid not in observed:
                rows.append({"customer_id": cid, "customer_name": name,
                    "transaction_count": 0, "last_purchase_at": None, "recency_days": None,
                    "gross_purchase_vnd": "0", "customer_refunded_vnd": "0",
                    "seller_refund_share_vnd": "0", "net_purchase_vnd": "0",
                    "orders_180d": 0, "spend_365d_vnd": "0",
                    "rfm_status": "NO_QUALIFYING_TRANSACTIONS"})
        if active_policy:
            for row in rows:
                row["segment"] = _crm_rfm_segment(alltime.get(row["customer_id"]), active_policy.policy_json, evaluated_at=evaluated_at)
        else:
            for row in rows:
                row["segment"] = "UNCONFIGURED"
        since = datetime.combine(start, time.min) - VN_OFFSET if start else None
        first_purchases = {cid: min(fact["_paid_at_dates"]) for cid, fact in alltime.items() if fact["_paid_at_dates"]}
        for row in rows:
            cid = row["customer_id"]
            row["has_prior_purchase"] = bool(since and cid in first_purchases and datetime.fromisoformat(first_purchases[cid]) < since)
            row["lifetime_qualifying_purchase"] = cid in alltime
            row.pop("_paid_at_dates", None)
            row.pop("_order_spend_dates", None)
        if search:
            needle = search.casefold()
            rows = [row for row in rows if (row["customer_id"] == int(needle) if needle.isdecimal() else
                    needle in (row["customer_name"] or "").casefold())]
        if segment != "ALL":
            if not active_policy:
                raise HTTPException(409, "Chưa có chính sách RFM được Admin xác nhận")
            rows = [row for row in rows if row["segment"] == segment]
        count = len(rows)
        unknown_refunds = sum(row["net_purchase_vnd"] is None for row in rows)
        measured_net = str(sum((Decimal(row["net_purchase_vnd"]) for row in rows
                                if row["net_purchase_vnd"] is not None), Decimal(0)))
        summary = {"customers": count, "qualifying_transactions": sum(row["transaction_count"] for row in rows),
            "repeat_customers": sum(row["transaction_count"] >= 2 for row in rows),
            "new_customers": sum(row["transaction_count"] == 1 for row in rows),
            "never_purchased_customers": sum(not row["lifetime_qualifying_purchase"] for row in rows),
            "no_purchase_in_period_customers": sum(row["transaction_count"] == 0 for row in rows),
            "first_purchase_customers": sum(row["transaction_count"] > 0 and not row["has_prior_purchase"] for row in rows),
            "returning_buyers_in_period": sum(row["transaction_count"] > 0 and row["has_prior_purchase"] for row in rows),
            "dormant_90d_customers": sum(row["recency_days"] is not None and row["recency_days"] > 90 for row in rows),
            "gross_purchase_vnd": str(sum((Decimal(row["gross_purchase_vnd"]) for row in rows), Decimal(0))),
            "customer_refunded_vnd": None if unknown_refunds else str(sum(
                (Decimal(row["customer_refunded_vnd"]) for row in rows), Decimal(0))),
            "net_purchase_vnd": None if unknown_refunds else measured_net,
            "measured_net_purchase_vnd": measured_net,
            "measured_net_customers": sum(row["net_purchase_vnd"] is not None and row["transaction_count"] > 0 for row in rows),
            "unknown_refund_allocations": unknown_refunds,
            "lifetime_qualifying_customers": sum(row["lifetime_qualifying_purchase"] for row in rows),
            "segment_counts": {value: sum(row["segment"] == value for row in rows)
                for value in ("NEW", "RETURNING", "LOYAL", "VIP", "AT_RISK", "INACTIVE", "POTENTIAL", "UNCONFIGURED")}}
        return rows[offset:offset + limit], count, summary, active_policy, _vn_timestamp(evaluated_at)

    if db.get_bind().dialect.name == "postgresql":
        with db.get_bind().connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with Session(bind=connection) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                return build(reader)
    return build(db)


def _validate_crm_query(format: str, offset: int, limit: int, segment: str):
    if format not in {"json", "csv"}:
        raise HTTPException(422, "Kiểu xuất dữ liệu không hợp lệ")
    if offset < 0 or not 1 <= limit <= 200:
        raise HTTPException(422, "Phân trang không hợp lệ; giới hạn mỗi trang tối đa 200")
    if segment not in {"ALL", "NEW", "RETURNING", "LOYAL", "VIP", "AT_RISK", "INACTIVE", "POTENTIAL"}:
        raise HTTPException(422, "Nhóm RFM không hợp lệ")


def _crm_rfm_segment(row: dict | None, policy: dict, *, evaluated_at: datetime | None = None) -> str:
    if not row or row["transaction_count"] == 0:
        return "POTENTIAL"
    recency = row.get("recency_days")
    if recency is None:
        return "UNCONFIGURED"
    if recency >= policy["inactive_days"]:
        return "INACTIVE"
    if recency >= policy["at_risk_days"]:
        return "AT_RISK"
    now = evaluated_at or datetime.now(timezone.utc).replace(tzinfo=None)
    vip_cutoff = now - timedelta(days=policy["vip_window_days"])
    vip_facts = [fact for fact in row.get("_order_spend_dates", []) if datetime.fromisoformat(fact["paid_at"]) >= vip_cutoff]
    vip_spend_known = all(fact["net_vnd"] is not None for fact in vip_facts)
    vip_spend = sum((Decimal(fact["net_vnd"]) for fact in vip_facts if fact["net_vnd"] is not None), Decimal(0))
    if vip_spend_known and vip_spend >= Decimal(str(policy["vip_spend_min_vnd"])):
        return "VIP"
    cutoff = now - timedelta(days=policy["loyal_window_days"])
    orders_in_window = sum(datetime.fromisoformat(value) >= cutoff for value in row.get("_paid_at_dates", []))
    if orders_in_window >= policy["loyal_order_count_min"]:
        return "LOYAL"
    if row["transaction_count"] >= policy["returning_order_count_min"]:
        return "RETURNING"
    return "NEW"


def _validate_crm_search(search: str | None):
    if search is not None and (len(search) > 100 or any(ord(char) < 32 for char in search)):
        raise HTTPException(422, "Từ khóa tìm kiếm không hợp lệ")


@router.get("/admin/crm/customers")
def admin_crm_customers(response: Response, format: str = "json", start: date | None = None,
                        end: date | None = None, search: str | None = None, segment: str = "ALL",
                        offset: int = 0, limit: int = 50,
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    _validate_crm_query(format, offset, limit, segment)
    _validate_crm_search(search)
    rows, total, summary, policy, evaluated_at = _crm_list_snapshot(db, admin=True, seller_id=None, start=start, end=end,
                                               search=search, segment=segment, offset=offset, limit=limit)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Report-Generated-At"] = evaluated_at
    if format == "csv":
        return _crm_csv(rows, response, "admin-crm-customers.csv")
    return {"updated_at": evaluated_at, "rfm_evaluated_at": evaluated_at, "from": start.isoformat() if start else None,
            "to_exclusive": end.isoformat() if end else None, "timezone": "Asia/Ho_Chi_Minh",
            "offset": offset, "limit": limit, "total": total, "summary": summary, "transaction_definition":
            "Đơn đã giao và có thanh toán được ghi nhận; loại trừ đơn hủy, giao lỗi và chưa thanh toán.",
            "segmentation_status": "ACTIVE" if policy else "UNCONFIGURED", "segmentation_version": policy.version if policy else None,
            "segmentation_note": "Phân nhóm dùng phiên bản đã Admin xác nhận; kỳ doanh thu vẫn lọc theo ngày thanh toán.",
            "rfm_available": summary["lifetime_qualifying_customers"] > 0, "customers": rows}


@router.get("/seller/crm/customers")
def seller_crm_customers(response: Response, format: str = "json", start: date | None = None,
                         end: date | None = None, search: str | None = None, segment: str = "ALL",
                         offset: int = 0, limit: int = 50,
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller:
        raise HTTPException(403, "Seller profile required")
    _validate_crm_query(format, offset, limit, segment)
    _validate_crm_search(search)
    rows, total, summary, policy, evaluated_at = _crm_list_snapshot(db, admin=False, seller_id=seller.id, start=start, end=end,
                                               search=search, segment=segment, offset=offset, limit=limit)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Report-Generated-At"] = evaluated_at
    if format == "csv":
        return _crm_csv(rows, response, "seller-crm-customers.csv")
    return {"updated_at": evaluated_at, "rfm_evaluated_at": evaluated_at, "seller_id": seller.id,
            "from": start.isoformat() if start else None, "to_exclusive": end.isoformat() if end else None,
            "timezone": "Asia/Ho_Chi_Minh", "offset": offset, "limit": limit, "total": total, "summary": summary,
            "transaction_definition": "Kiện đã giao thuộc shop của nhà bán và có thanh toán ghi nhận.",
            "segmentation_status": "ACTIVE" if policy else "UNCONFIGURED", "segmentation_version": policy.version if policy else None,
            "segmentation_note": "Phân nhóm dùng phiên bản CRM đã Admin xác nhận.",
            "pii_policy": "Tên người mua và mã khách trong phạm vi shop; không cung cấp email, điện thoại hoặc địa chỉ liên hệ ngoài xử lý đơn.",
            "rfm_available": summary["lifetime_qualifying_customers"] > 0, "customers": rows}


def _crm_profile_snapshot(reader, customer_id: int, *, seller_id: int | None):
    customer = reader.scalar(select(User).where(User.id == customer_id, User.role == "CUSTOMER"))
    if not customer:
        raise HTTPException(404, "Không tìm thấy khách hàng")
    query = (select(Order, Payment, SellerOrder, Shop)
        .join(Payment, Payment.order_id == Order.id)
        .outerjoin(SellerOrder, SellerOrder.order_id == Order.id)
        .outerjoin(Shop, Shop.id == SellerOrder.shop_id)
        .where(Order.customer_id == customer_id))
    if seller_id is not None:
        query = query.where(SellerOrder.seller_id == seller_id)
    records = reader.execute(query.order_by(Order.created_at.desc(), Order.id.desc(), SellerOrder.id.desc())).all()
    parcel_ids = [parcel.id for _, _, parcel, _ in records if parcel]
    refund_by_parcel = {}
    if parcel_ids:
        for case in reader.scalars(select(FinancialCase).where(FinancialCase.parcel_id.in_(parcel_ids),
                FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED")):
            refund_by_parcel.setdefault(case.parcel_id, []).append(case.details or {})

    orders = {}
    for order, payment, parcel, shop in records:
        item = orders.setdefault(order.id, {"order_id": order.id, "order_code": order.order_code or f"ORD-{order.id}",
            "created_at": _vn_timestamp(order.created_at), "paid_at": _vn_timestamp(payment.paid_at),
            "order_status": order.status, "payment_status": payment.status,
            "shops": set(), "gross": Decimal(0), "customer_refund": Decimal(0), "seller_share": Decimal(0),
            "refund_known": True, "seller_share_known": True})
        if seller_id is None:
            item["gross"] = Decimal(order.total_amount or 0)
        elif parcel:
            item["gross"] += Decimal(parcel.subtotal or 0)
        if parcel:
            item["shops"].add(shop.name if shop else f"Shop #{parcel.shop_id}")
            for details in refund_by_parcel.get(parcel.id, []):
                try:
                    if not {"goods", "freight"}.issubset(details):
                        item["refund_known"] = False
                    else:
                        item["customer_refund"] += Decimal(str(details["goods"])) + Decimal(str(details["freight"]))
                    if details.get("seller_share") is None:
                        item["seller_share_known"] = False
                    else:
                        item["seller_share"] += Decimal(str(details["seller_share"]))
                except (ArithmeticError, TypeError, ValueError):
                    item["refund_known"] = item["seller_share_known"] = False
    unallocated = _partial_refunds_without_cases(reader, {item["order_id"] for item in orders.values()
                                                          if item["payment_status"] == "PARTIALLY_REFUNDED"})
    order_rows = []
    for item in orders.values():
        if item["order_id"] in unallocated:
            item["refund_known"] = item["seller_share_known"] = False
        order_rows.append({**item, "shops": sorted(item["shops"]), "gross_vnd": str(item["gross"]),
            "customer_refunded_vnd": str(item["customer_refund"]) if item["refund_known"] else None,
            "seller_refund_share_vnd": str(item["seller_share"]) if item["seller_share_known"] else None,
            "net_purchase_vnd": str(max(Decimal(0), item["gross"] - item["customer_refund"])) if item["refund_known"] else None})

    review_query = (select(Review, Product.name, Shop.name).join(Product, Product.id == Review.product_id)
                    .join(Shop, Shop.id == Product.shop_id).where(Review.customer_id == customer_id))
    if seller_id is not None:
        review_query = review_query.where(Shop.seller_id == seller_id)
    reviews = [{"id": review.id, "rating": review.rating, "comment": review.comment,
                "product_name": product_name, "shop_name": shop_name,
                "created_at": _vn_timestamp(review.created_at)}
               for review, product_name, shop_name in reader.execute(
                   review_query.order_by(Review.created_at.desc(), Review.id.desc()).limit(100))]

    convo_query = (select(Conversation, Shop.name, func.count(Message.id))
        .join(Shop, Shop.id == Conversation.shop_id).outerjoin(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.customer_id == customer_id).group_by(Conversation.id, Shop.name))
    if seller_id is not None:
        convo_query = convo_query.where(Shop.seller_id == seller_id)
    conversations = [{"id": conversation.id, "shop_name": shop_name, "message_count": count,
                      "last_message_at": _vn_timestamp(conversation.last_message_at)}
                     for conversation, shop_name, count in reader.execute(
                         convo_query.order_by(Conversation.last_message_at.desc()).limit(100))]
    profile = reader.get(CRMCustomerProfile, customer_id) if seller_id is None else None
    ticket_query = select(CRMSupportTicket).where(CRMSupportTicket.customer_id == customer_id)
    if seller_id is not None:
        ticket_query = ticket_query.join(SellerOrder, SellerOrder.id == CRMSupportTicket.parcel_id).where(
            SellerOrder.seller_id == seller_id)
    tickets = [_ticket_json(reader, ticket) for ticket in reader.scalars(
        ticket_query.order_by(CRMSupportTicket.created_at.desc()).limit(100))]
    evaluated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    lifetime = _crm_customer_rows(reader, seller_id=seller_id, customer_id=customer.id, evaluated_at=evaluated_at)
    policy = reader.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == "RFM",
        CRMPolicyVersion.status == "APPROVED").order_by(CRMPolicyVersion.version.desc()).limit(1))
    return {"customer_id": customer.id,
        "rfm": {"version": policy.version if policy else None, "evaluated_at": _vn_timestamp(evaluated_at),
                "segment": _crm_rfm_segment(lifetime[0] if lifetime else None, policy.policy_json,
                                            evaluated_at=evaluated_at) if policy else "UNCONFIGURED"},
        "customer_name": customer.full_name,
        "seller_pii_policy": "Chỉ tên người mua và lịch sử tại shop; thông tin liên hệ xử lý đơn nằm trong hồ sơ đơn theo quyền.",
        "preferences": _crm_profile_json(profile) if seller_id is None else None,
        "order_history": order_rows, "reviews": reviews, "conversations": conversations,
        "tickets": tickets, "tickets_status": "AVAILABLE",
        "loyalty": _loyalty_balance(reader, customer_id) if seller_id is None else None}


@router.get("/admin/crm/customers/{customer_id}")
def admin_crm_customer_detail(customer_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if db.get_bind().dialect.name == "postgresql":
        with db.get_bind().connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with Session(bind=connection) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                result = _crm_profile_snapshot(reader, customer_id, seller_id=None)
    else:
        result = _crm_profile_snapshot(db, customer_id, seller_id=None)
    return result


@router.get("/seller/crm/customers/{customer_id}")
def seller_crm_customer_detail(customer_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller:
        raise HTTPException(403, "Seller profile required")
    if db.get_bind().dialect.name == "postgresql":
        with db.get_bind().connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with Session(bind=connection) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                result = _crm_profile_snapshot(reader, customer_id, seller_id=seller.id)
    else:
        result = _crm_profile_snapshot(db, customer_id, seller_id=seller.id)
    if not result["order_history"]:
        raise HTTPException(404, "Không tìm thấy khách hàng trong phạm vi shop của bạn")
    return result


class CRMProfileUpdate(BaseModel):
    preferred_flowers: list[str] = Field(default_factory=list, max_length=30)
    preferred_colors: list[str] = Field(default_factory=list, max_length=30)
    budget_min_vnd: Decimal | None = Field(default=None, ge=0, le=100_000_000)
    budget_max_vnd: Decimal | None = Field(default=None, ge=0, le=100_000_000)
    special_occasions: list[dict] = Field(default_factory=list, max_length=50)


class CRMConsentIn(BaseModel):
    channel: str = Field(pattern="^(EMAIL|SMS|PUSH)$")
    decision: str = Field(pattern="^(GRANTED|REVOKED)$")


class CRMTicketCreate(BaseModel):
    order_id: int | None = Field(default=None, ge=1)
    parcel_id: int | None = Field(default=None, ge=1)
    category: str = Field(pattern="^(GENERAL|ACCOUNT|PRIVACY|ORDER|DELIVERY|PAYMENT|REFUND|PRODUCT)$")
    subject: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=5, max_length=5000)

    @field_validator("category", "subject", "description", mode="before")
    @classmethod
    def normalize_ticket_input(cls, value, info):
        if isinstance(value, str):
            value = value.strip()
            return value.upper() if info.field_name == "category" else value
        return value


class CRMTicketAction(BaseModel):
    status: str = Field(pattern="^(IN_PROGRESS|WAITING_CUSTOMER|RESOLVED|CLOSED)$")
    message: str = Field(min_length=2, max_length=5000)
    priority: str | None = Field(default=None, pattern="^(URGENT|HIGH|NORMAL|LOW)$")

    @field_validator("message", mode="before")
    @classmethod
    def normalize_message(cls, value):
        return value.strip() if isinstance(value, str) else value


class CRMPolicyDraftIn(BaseModel):
    policy_type: str = Field(pattern="^(RFM|LOYALTY|SUPPORT)$")
    policy_json: dict


class CRMCampaignDraftIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    scope: str = Field(pattern="^(PLATFORM|SHOP)$")
    shop_id: int | None = Field(default=None, ge=1)
    voucher_id: int | None = Field(default=None, ge=1)
    target_segment: str = Field(default="ALL", pattern="^(ALL|NEW|RETURNING|LOYAL|VIP|AT_RISK|INACTIVE|POTENTIAL)$")
    budget_vnd: Decimal = Field(ge=0, le=1_000_000_000, decimal_places=2)
    funded_by: str = Field(pattern="^(PLATFORM|SELLER|SHARED)$")


def _crm_customer(user: User):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng được quản lý hồ sơ cá nhân")


def _crm_profile_json(profile: CRMCustomerProfile | None):
    return {"preferred_flowers": (profile.preferred_flowers or []) if profile else [],
            "preferred_colors": (profile.preferred_colors or []) if profile else [],
            "budget_min_vnd": str(profile.budget_min_vnd) if profile and profile.budget_min_vnd is not None else None,
            "budget_max_vnd": str(profile.budget_max_vnd) if profile and profile.budget_max_vnd is not None else None,
            "special_occasions": (profile.special_occasions or []) if profile else [],
            "updated_at": _vn_timestamp(profile.updated_at) if profile else None}


@router.get("/customer/crm/profile")
def crm_customer_profile(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _crm_customer(user)
    return _crm_profile_json(db.get(CRMCustomerProfile, user.id))


@router.put("/customer/crm/profile")
def update_crm_customer_profile(body: CRMProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _crm_customer(user)
    if body.budget_min_vnd is not None and body.budget_max_vnd is not None and body.budget_max_vnd < body.budget_min_vnd:
        raise HTTPException(422, "Ngân sách tối đa phải lớn hơn hoặc bằng ngân sách tối thiểu")
    profile = db.get(CRMCustomerProfile, user.id)
    if profile is None:
        profile = CRMCustomerProfile(customer_id=user.id)
        db.add(profile)
    profile.preferred_flowers = [value.strip()[:80] for value in body.preferred_flowers if value.strip()]
    profile.preferred_colors = [value.strip()[:80] for value in body.preferred_colors if value.strip()]
    profile.budget_min_vnd = body.budget_min_vnd
    profile.budget_max_vnd = body.budget_max_vnd
    profile.special_occasions = body.special_occasions
    db.commit()
    db.refresh(profile)
    return _crm_profile_json(profile)


@router.get("/customer/crm/consents")
def crm_customer_consents(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _crm_customer(user)
    latest = {}
    for event in db.scalars(select(CRMMarketingConsentEvent).where(CRMMarketingConsentEvent.customer_id == user.id)
                            .order_by(CRMMarketingConsentEvent.created_at.desc(), CRMMarketingConsentEvent.id.desc())):
        latest.setdefault(event.channel, {"channel": event.channel, "decision": event.decision,
            "changed_at": _vn_timestamp(event.created_at), "source": event.source})
    history = [{"channel": event.channel, "decision": event.decision, "changed_at": _vn_timestamp(event.created_at)}
        for event in db.scalars(select(CRMMarketingConsentEvent).where(CRMMarketingConsentEvent.customer_id == user.id)
                                .order_by(CRMMarketingConsentEvent.created_at.desc(), CRMMarketingConsentEvent.id.desc()).limit(100))]
    return {"current": list(latest.values()), "history": history}


@router.post("/customer/crm/consents")
def set_crm_customer_consent(body: CRMConsentIn, idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=100),
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    _crm_customer(user)
    existing = db.scalar(select(CRMMarketingConsentEvent).where(CRMMarketingConsentEvent.customer_id == user.id,
        CRMMarketingConsentEvent.channel == body.channel, CRMMarketingConsentEvent.idempotency_key == idempotency_key))
    if existing:
        if existing.decision != body.decision:
            raise HTTPException(409, "Mã yêu cầu đã được sử dụng cho lựa chọn khác")
        return {"channel": existing.channel, "decision": existing.decision, "changed_at": _vn_timestamp(existing.created_at)}
    event = CRMMarketingConsentEvent(customer_id=user.id, channel=body.channel, decision=body.decision,
        source="CUSTOMER_SETTINGS", idempotency_key=idempotency_key)
    db.add(event)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(CRMMarketingConsentEvent).where(CRMMarketingConsentEvent.customer_id == user.id,
            CRMMarketingConsentEvent.channel == body.channel, CRMMarketingConsentEvent.idempotency_key == idempotency_key))
        if existing and existing.decision == body.decision:
            return {"channel": existing.channel, "decision": existing.decision, "changed_at": _vn_timestamp(existing.created_at)}
        raise HTTPException(409, "Lựa chọn đồng ý đang được cập nhật đồng thời")
    return {"channel": event.channel, "decision": event.decision, "changed_at": _vn_timestamp(event.created_at)}


@router.get("/customer/crm/loyalty")
def crm_customer_loyalty(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _crm_customer(user)
    return _loyalty_balance(db, user.id)


def _loyalty_balance(db, customer_id):
    if commercial_loyalty.enabled(db):
        entries = commercial_loyalty.history(db, customer_id)
    else:
        fields = (CRMLoyaltyLedger.id, CRMLoyaltyLedger.entry_type, CRMLoyaltyLedger.points_delta,
                  CRMLoyaltyLedger.points_balance_after, CRMLoyaltyLedger.order_id,
                  CRMLoyaltyLedger.expires_at, CRMLoyaltyLedger.created_at, CRMLoyaltyLedger.reverses_entry_id)
        entries = list(db.execute(select(*fields).where(CRMLoyaltyLedger.customer_id == customer_id)
                                  .order_by(CRMLoyaltyLedger.id)).mappings())
    policy = commercial_loyalty.active_policy(db)
    account = commercial_loyalty.account_from_rows(entries, commercial_loyalty.utcnow())
    return {"balance_points": account.available, "held_points": account.held, "debt_points": account.debt,
        "policy_status": "ACTIVE" if policy else "NOT_ACTIVATED",
        "note": "Điểm thưởng không phải tiền mặt và không thể rút về ngân hàng.",
        "entries": [{"id": entry["id"], "type": entry["entry_type"], "points_delta": entry["points_delta"],
            "quantity": entry.get("points_quantity"), "order_id": entry["order_id"], "policy_id": entry.get("policy_id"),
            "balance_after": entry["points_balance_after"], "expires_at": _vn_timestamp(entry["expires_at"]),
            "created_at": _vn_timestamp(entry["created_at"])} for entry in reversed(entries[-100:])]}


@router.get("/admin/crm/customers/{customer_id}/loyalty")
def admin_crm_customer_loyalty(customer_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền quản trị")
    if not db.scalar(select(User.id).where(User.id == customer_id, User.role == "CUSTOMER")):
        raise HTTPException(404, "Không tìm thấy khách hàng")
    return _loyalty_balance(db, customer_id)


def _ticket_json(db: Session, ticket: CRMSupportTicket):
    events = db.scalars(select(CRMSupportTicketEvent).where(CRMSupportTicketEvent.ticket_id == ticket.id)
                        .order_by(CRMSupportTicketEvent.created_at, CRMSupportTicketEvent.id)).all()
    parcel = db.get(SellerOrder, ticket.parcel_id) if ticket.parcel_id else None
    return {"id": ticket.id, "customer_id": ticket.customer_id, "order_id": ticket.order_id,
        "parcel_id": ticket.parcel_id, "category": ticket.category, "priority": ticket.priority,
        "status": ticket.status, "subject": ticket.subject, "description": ticket.description,
        "shop_id": parcel.shop_id if parcel else None, "created_at": _vn_timestamp(ticket.created_at),
        "sla_due_at": _vn_timestamp(ticket.sla_due_at), "first_response_at": _vn_timestamp(ticket.first_response_at),
        "resolved_at": _vn_timestamp(ticket.resolved_at),
        "sla_status": "NOT_CONFIGURED" if ticket.sla_due_at is None else ("MET" if ticket.first_response_at and ticket.first_response_at <= ticket.sla_due_at else "OVERDUE" if not ticket.first_response_at and ticket.sla_due_at < datetime.now(timezone.utc).replace(tzinfo=None) else "OPEN" if not ticket.first_response_at else "BREACHED"),
        "history": [{"actor_id": event.actor_id, "type": event.event_type, "status": event.status,
            "message": event.message, "evidence_ref": event.evidence_ref, "created_at": _vn_timestamp(event.created_at)} for event in events]}


def _crm_sla_due(start_utc: datetime, minutes: int, business_hours: dict) -> datetime:
    if not business_hours.get("enabled", False):
        return start_utc + timedelta(minutes=minutes)
    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    weekdays = set(business_hours["weekdays"])
    opening = time.fromisoformat(business_hours["start"])
    closing = time.fromisoformat(business_hours["end"])
    cursor = start_utc.replace(tzinfo=timezone.utc).astimezone(zone)
    remaining = timedelta(minutes=minutes)
    for _ in range(370):
        if cursor.weekday() not in weekdays:
            cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            continue
        open_at = cursor.replace(hour=opening.hour, minute=opening.minute, second=0, microsecond=0)
        close_at = cursor.replace(hour=closing.hour, minute=closing.minute, second=0, microsecond=0)
        cursor = max(cursor, open_at)
        if cursor >= close_at:
            cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            continue
        available = close_at - cursor
        if remaining <= available:
            return (cursor + remaining).astimezone(timezone.utc).replace(tzinfo=None)
        remaining -= available
        cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    raise HTTPException(422, "Không tính được hạn SLA từ lịch làm việc")


def _ticket_request(db, key, body, *, actor_id, event_type, ticket_id=None):
    if key is None:
        return None, None
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,100}", key):
        raise HTTPException(422, "Mã chống gửi trùng không hợp lệ")
    prefix = f"crm:{key}:"
    reference = prefix + sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    filters = [CRMSupportTicketEvent.actor_id == actor_id, CRMSupportTicketEvent.event_type == event_type,
               func.substr(CRMSupportTicketEvent.evidence_ref, 1, len(prefix)) == prefix]
    if ticket_id is not None:
        filters.append(CRMSupportTicketEvent.ticket_id == ticket_id)
    previous = db.scalar(select(CRMSupportTicketEvent).where(*filters))
    if previous is not None and previous.evidence_ref != reference:
        raise HTTPException(409, "Mã yêu cầu đã dùng với nội dung khác")
    return reference, previous


@router.post("/customer/crm/tickets")
def create_crm_ticket(body: CRMTicketCreate, user: User = Depends(current_user), db: Session = Depends(get_db),
                      idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    _crm_customer(user)
    if isinstance(idempotency_key, str):
        db.execute(select(User.id).where(User.id == user.id).with_for_update())
    key = idempotency_key if isinstance(idempotency_key, str) else None
    evidence, replay = _ticket_request(db, key, body, actor_id=user.id, event_type="CREATED")
    if replay:
        return _ticket_json(db, db.get(CRMSupportTicket, replay.ticket_id))
    order = db.get(Order, body.order_id) if body.order_id else None
    parcel = db.get(SellerOrder, body.parcel_id) if body.parcel_id else None
    if body.order_id and (not order or order.customer_id != user.id):
        raise HTTPException(404, "Đơn hàng không thuộc tài khoản này")
    if body.parcel_id and (not parcel or (order and parcel.order_id != order.id)):
        raise HTTPException(404, "Kiện hàng không khớp đơn hàng")
    if parcel and not order:
        order = db.get(Order, parcel.order_id)
        if not order or order.customer_id != user.id:
            raise HTTPException(404, "Kiện hàng không thuộc tài khoản này")
    if not order and body.category not in {"GENERAL", "ACCOUNT", "PRIVACY"}:
        raise HTTPException(422, "Yêu cầu cần gắn với đơn hàng hoặc kiện hàng")
    support_policy = db.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == "SUPPORT",
        CRMPolicyVersion.status == "APPROVED").order_by(CRMPolicyVersion.version.desc()))
    sla_due_at = None
    if support_policy:
        minutes = support_policy.policy_json["response_minutes"]["NORMAL"]
        sla_due_at = _crm_sla_due(datetime.now(timezone.utc).replace(tzinfo=None), minutes,
                                   support_policy.policy_json["business_hours"])
    ticket = CRMSupportTicket(customer_id=user.id, order_id=order.id if order else None,
        parcel_id=parcel.id if parcel else None, category=body.category.strip().upper(),
        subject=body.subject.strip(), description=body.description.strip(), priority="NORMAL", status="OPEN",
        sla_due_at=sla_due_at)
    db.add(ticket)
    db.flush()
    db.add(CRMSupportTicketEvent(ticket_id=ticket.id, actor_id=user.id, event_type="CREATED",
        status="OPEN", message="Khách hàng gửi yêu cầu", evidence_ref=evidence))
    db.commit()
    db.refresh(ticket)
    return _ticket_json(db, ticket)


def _ticket_page(db, query, offset, limit):
    if offset < 0 or not 1 <= limit <= 200:
        raise HTTPException(422, "Phân trang yêu cầu hỗ trợ không hợp lệ")
    rows = list(db.scalars(query.offset(offset).limit(limit + 1)))
    return {"tickets": [_ticket_json(db, ticket) for ticket in rows[:limit]],
            "offset": offset, "limit": limit, "has_more": len(rows) > limit}


@router.get("/customer/crm/tickets")
def crm_customer_tickets(user: User = Depends(current_user), db: Session = Depends(get_db),
                         offset: int = 0, limit: int = 100):
    _crm_customer(user)
    query = select(CRMSupportTicket).where(CRMSupportTicket.customer_id == user.id).order_by(
        CRMSupportTicket.created_at.desc(), CRMSupportTicket.id.desc())
    return _ticket_page(db, query, offset, limit)


@router.get("/admin/crm/tickets")
def admin_crm_tickets(user: User = Depends(current_user), db: Session = Depends(get_db),
                      offset: int = 0, limit: int = 200):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    query = select(CRMSupportTicket).where(CRMSupportTicket.status.notin_(("RESOLVED", "CLOSED"))).order_by(
        CRMSupportTicket.sla_due_at.asc().nulls_last(), CRMSupportTicket.created_at, CRMSupportTicket.id)
    return _ticket_page(db, query, offset, limit)


@router.post("/admin/crm/tickets/{ticket_id}/actions")
def admin_crm_ticket_action(ticket_id: int, body: CRMTicketAction,
                            user: User = Depends(current_user), db: Session = Depends(get_db),
                            idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    ticket = db.scalar(select(CRMSupportTicket).where(CRMSupportTicket.id == ticket_id).with_for_update())
    if not ticket:
        raise HTTPException(404, "Không tìm thấy yêu cầu hỗ trợ")
    key = idempotency_key if isinstance(idempotency_key, str) else None
    evidence, replay = _ticket_request(db, key, body, actor_id=user.id, event_type="ADMIN_ACTION", ticket_id=ticket.id)
    if replay:
        return _ticket_json(db, ticket)
    if ticket.status in {"RESOLVED", "CLOSED"}:
        raise HTTPException(409, "Yêu cầu đã kết thúc")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ticket.status = body.status
    if body.priority:
        ticket.priority = body.priority
    if body.priority and not ticket.first_response_at and ticket.sla_due_at:
        support_policy = db.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == "SUPPORT",
            CRMPolicyVersion.status == "APPROVED").order_by(CRMPolicyVersion.version.desc()))
        if support_policy:
            minutes = int(support_policy.policy_json["response_minutes"][body.priority])
            due = _crm_sla_due(ticket.created_at, minutes, support_policy.policy_json["business_hours"])
            ticket.sla_due_at = min(ticket.sla_due_at, due)
    ticket.first_response_at = ticket.first_response_at or now
    ticket.resolved_at = now if body.status in {"RESOLVED", "CLOSED"} else None
    db.add(CRMSupportTicketEvent(ticket_id=ticket.id, actor_id=user.id, event_type="ADMIN_ACTION",
        status=body.status, message=body.message, evidence_ref=evidence))
    db.commit()
    db.refresh(ticket)
    return _ticket_json(db, ticket)


def _lock_crm_policy_changes(db: Session):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(414914080, 1)"))


@router.post("/admin/crm/policies/drafts")
def create_crm_policy_draft(body: CRMPolicyDraftIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if body.policy_type == "RFM":
        required = {"new_order_count", "returning_order_count_min", "loyal_order_count_min", "loyal_window_days",
                    "vip_spend_min_vnd", "vip_window_days", "at_risk_days", "inactive_days"}
        if set(body.policy_json) != required:
            raise HTTPException(422, "Thiếu ngưỡng RFM hoặc có trường không hỗ trợ")
        for key in required - {"vip_spend_min_vnd"}:
            if type(body.policy_json[key]) is not int or not 1 <= body.policy_json[key] <= 1_000_000_000:
                raise HTTPException(422, f"Ngưỡng {key} phải là số nguyên dương")
        vip_spend = body.policy_json["vip_spend_min_vnd"]
        if type(vip_spend) is not int or not 1 <= vip_spend <= 999_999_999_999:
            raise HTTPException(422, "Ngưỡng chi tiêu VIP phải là VND nguyên dương trong hạn mức")
        if body.policy_json["new_order_count"] != 1 or body.policy_json["returning_order_count_min"] < 2:
            raise HTTPException(422, "Ngưỡng doanh thu hoặc số đơn không hợp lệ")
        if body.policy_json["inactive_days"] <= body.policy_json["at_risk_days"]:
            raise HTTPException(422, "Ngưỡng không hoạt động phải lớn hơn nguy cơ rời bỏ")
    elif body.policy_type == "LOYALTY":
        required = {"earn_vnd", "earn_points", "redeem_vnd", "expiry_days", "max_redeem_percent"}
        if set(body.policy_json) != required or any(
                type(body.policy_json[key]) is not int or not 1 <= body.policy_json[key] <= 1_000_000_000
                for key in required):
            raise HTTPException(422, "Cấu hình điểm thưởng không hợp lệ")
        if (body.policy_json["max_redeem_percent"] > 10 or body.policy_json["expiry_days"] > 3650
                or body.policy_json["earn_points"] > body.policy_json["earn_vnd"]):
            raise HTTPException(422, "Hệ số tích điểm, hạn điểm hoặc tỷ lệ đổi điểm ngoài phạm vi")
    elif body.policy_type == "SUPPORT":
        expected = {"URGENT": 30, "HIGH": 120, "NORMAL": 1440, "LOW": 2880}
        if body.policy_json.get("response_minutes") != expected or body.policy_json.get("business_hours") is None:
            raise HTTPException(422, "Cấu hình SLA phải đủ thời hạn phản hồi và giờ làm việc")
        business = body.policy_json["business_hours"]
        if not isinstance(business, dict) or business.get("timezone") != "Asia/Ho_Chi_Minh":
            raise HTTPException(422, "Giờ làm việc cần múi giờ Việt Nam")
        if not isinstance(business.get("enabled"), bool):
            raise HTTPException(422, "Cần xác định có áp dụng giờ làm việc hay không")
        if business["enabled"]:
            try:
                days = business["weekdays"]
                opens, closes = time.fromisoformat(business["start"]), time.fromisoformat(business["end"])
                if not days or any(not isinstance(day, int) or not 0 <= day <= 6 for day in days) or opens >= closes:
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise HTTPException(422, "Lịch làm việc cần ngày và giờ mở/đóng hợp lệ") from None
    _lock_crm_policy_changes(db)
    max_version = db.scalar(select(func.max(CRMPolicyVersion.version)).where(CRMPolicyVersion.policy_type == body.policy_type)) or 0
    policy = CRMPolicyVersion(policy_type=body.policy_type, version=max_version + 1,
        status="DRAFT", policy_json=body.policy_json, created_by=user.id)
    db.add(policy)
    db.commit()
    return {"id": policy.id, "policy_type": policy.policy_type, "version": policy.version,
        "status": "DRAFT", "activation_status": "ADMIN_CONFIRMATION_REQUIRED", "policy_json": policy.policy_json}


@router.get("/admin/crm/policies")
def list_crm_policies(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    rows = db.scalars(select(CRMPolicyVersion).order_by(CRMPolicyVersion.policy_type, CRMPolicyVersion.version.desc())).all()
    return {"loyalty_test_approval": commercial_loyalty.enabled(db) and settings.commercial_data_mode == "TEST",
        "policies": [{"id": row.id, "policy_type": row.policy_type, "version": row.version,
        "status": row.status, "policy_json": row.policy_json, "created_at": _vn_timestamp(row.created_at),
        "approved_at": _vn_timestamp(row.approved_at)} for row in rows]}


@router.get("/admin/crm/policies/{policy_id}/preview")
def preview_crm_policy(policy_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    policy = db.get(CRMPolicyVersion, policy_id)
    if not policy or policy.status != "DRAFT" or policy.policy_type != "RFM":
        raise HTTPException(404, "Chỉ có thể xem trước chính sách RFM DRAFT")
    def build(reader):
        rows = _crm_customer_rows(reader)
        seen = {row["customer_id"] for row in rows}
        for customer in reader.scalars(select(User).where(User.role == "CUSTOMER")):
            if customer.id not in seen:
                rows.append({"customer_id": customer.id, "customer_name": customer.full_name,
                    "transaction_count": 0, "last_purchase_at": None, "recency_days": None,
                    "gross_purchase_vnd": "0", "customer_refunded_vnd": "0", "seller_refund_share_vnd": "0",
                    "net_purchase_vnd": "0", "orders_180d": 0, "spend_365d_vnd": "0", "_paid_at_dates": [], "_order_spend_dates": []})
        for row in rows:
            row["segment"] = _crm_rfm_segment(row, policy.policy_json)
        return {key: sum(row["segment"] == key for row in rows)
            for key in ("NEW", "RETURNING", "LOYAL", "VIP", "AT_RISK", "INACTIVE", "POTENTIAL")}, rows[:100]
    if db.get_bind().dialect.name == "postgresql":
        with db.get_bind().connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with Session(bind=connection) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                counts, sample = build(reader)
    else:
        counts, sample = build(db)
    return {"status": "DRAFT_PREVIEW", "policy_id": policy.id, "version": policy.version,
        "counts": counts, "sample": [{"customer_id": row["customer_id"], "customer_name": row["customer_name"],
            "segment": row["segment"], "orders": row["transaction_count"], "last_purchase_at": row["last_purchase_at"]}
            for row in sample]}


@router.post("/admin/crm/policies/{policy_id}/confirm")
def confirm_crm_policy(policy_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _approve_policy(db, user, policy_id, loyalty=False)


@router.post("/admin/crm/policies/{policy_id}/confirm-loyalty", dependencies=[Depends(finance_approval.confirm_sensitive)])
def confirm_loyalty(policy_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not commercial_loyalty.enabled(db) or settings.commercial_data_mode != "TEST":
        raise HTTPException(409, "Chương trình điểm chưa mở phê duyệt trong môi trường này")
    return _approve_policy(db, user, policy_id, loyalty=True)


def _approve_policy(db, user, policy_id, *, loyalty):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    _lock_crm_policy_changes(db)
    policy = db.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.id == policy_id).with_for_update())
    if not policy:
        raise HTTPException(404, "Không tìm thấy phiên bản chính sách")
    if policy.status != "DRAFT":
        raise HTTPException(409, "Chỉ chính sách DRAFT mới được xác nhận")
    if (policy.policy_type == "LOYALTY") != loyalty:
        raise HTTPException(409, "Dùng quy trình phê duyệt tương ứng với loại chính sách")
    if loyalty and (not reconciliation.can_review(user) or finance_approval.requires_distinct(user.id, policy.created_by)):
        raise HTTPException(403, "Cần người duyệt tài chính phù hợp với chế độ phê duyệt")
    for old in db.scalars(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == policy.policy_type,
            CRMPolicyVersion.status == "APPROVED").with_for_update()):
        old.status = "RETIRED"
    db.flush()
    policy.status, policy.approved_by = "APPROVED", user.id
    policy.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"id": policy.id, "policy_type": policy.policy_type, "version": policy.version,
        "status": "APPROVED", "approved_by": user.id, "approved_at": _vn_timestamp(policy.approved_at)}


@router.post("/admin/crm/campaigns/drafts")
def create_crm_campaign_draft(body: CRMCampaignDraftIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if (body.scope == "PLATFORM") != (body.shop_id is None):
        raise HTTPException(422, "Phạm vi shop của chiến dịch không hợp lệ")
    if not body.name.strip() or (body.scope == "PLATFORM" and body.funded_by != "PLATFORM"):
        raise HTTPException(422, "Tên hoặc nguồn tài trợ không hợp lệ")
    if body.shop_id is not None and not db.get(Shop, body.shop_id):
        raise HTTPException(404, "Không tìm thấy shop")
    if body.voucher_id is not None:
        voucher = db.scalar(select(Voucher).where(Voucher.id == body.voucher_id).with_for_update())
        if not voucher or (voucher.scope, voucher.shop_id) != (body.scope, body.shop_id):
            raise HTTPException(422, "Voucher không cùng phạm vi với chiến dịch")
        if db.scalar(select(CRMCampaign.id).where(CRMCampaign.voucher_id == voucher.id).limit(1)):
            raise HTTPException(409, "Voucher đã được gắn với một chiến dịch")
    campaign = CRMCampaign(name=body.name.strip(), scope=body.scope, shop_id=body.shop_id,
        target_segment=body.target_segment, budget_vnd=body.budget_vnd, funded_by=body.funded_by,
        voucher_id=body.voucher_id, status="DRAFT", created_by=user.id)
    db.add(campaign)
    db.commit()
    return {"id": campaign.id, "status": campaign.status, "message": "Đã lưu bản nháp; chưa gửi chiến dịch hoặc chi ngân sách."}


@router.get("/admin/crm/campaigns")
def list_crm_campaigns(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    return {"campaigns": [{"id": row.id, "name": row.name, "scope": row.scope, "shop_id": row.shop_id,
        "target_segment": row.target_segment, "budget_vnd": str(row.budget_vnd), "funded_by": row.funded_by,
        "status": row.status, "voucher_id": row.voucher_id, "created_at": _vn_timestamp(row.created_at)}
        for row in db.scalars(select(CRMCampaign).order_by(CRMCampaign.created_at.desc(), CRMCampaign.id.desc()).limit(200))]}


@router.get("/admin/crm/campaigns/{campaign_id}/preview")
@_reporting_snapshot
def preview_crm_campaign(campaign_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    campaign = db.get(CRMCampaign, campaign_id)
    if not campaign or campaign.status != "DRAFT":
        raise HTTPException(404, "Chỉ xem trước chiến dịch DRAFT")
    if campaign.target_segment != "ALL" and not db.scalar(select(CRMPolicyVersion.id).where(
        CRMPolicyVersion.policy_type == "RFM", CRMPolicyVersion.status == "APPROVED")):
        raise HTTPException(409, "Chính sách RFM chưa được xác nhận")
    shop = db.get(Shop, campaign.shop_id) if campaign.shop_id else None
    evaluated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    customers = _crm_customer_rows(db, seller_id=shop.seller_id if shop else None,
                                  shop_id=shop.id if shop else None, evaluated_at=evaluated_at)
    policy = db.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == "RFM",
        CRMPolicyVersion.status == "APPROVED").order_by(CRMPolicyVersion.version.desc()))
    if campaign.target_segment == "POTENTIAL":
        purchased = {row["customer_id"] for row in customers}
        ids = [cid for cid in db.scalars(select(User.id).where(User.role == "CUSTOMER")) if cid not in purchased]
    else:
        ids = [row["customer_id"] for row in customers if campaign.target_segment == "ALL" or
            (policy and _crm_rfm_segment(row, policy.policy_json, evaluated_at=evaluated_at) == campaign.target_segment)]
    latest = {}
    if ids:
        for event in db.scalars(select(CRMMarketingConsentEvent).where(CRMMarketingConsentEvent.customer_id.in_(ids))
                                .order_by(CRMMarketingConsentEvent.created_at.desc(), CRMMarketingConsentEvent.id.desc())):
            latest.setdefault((event.customer_id, event.channel), event.decision)
    consented = {channel: sum(latest.get((customer_id, channel)) == "GRANTED" for customer_id in ids)
        for channel in ("EMAIL", "SMS", "PUSH")}
    return {"status": "DRAFT_PREVIEW", "campaign_id": campaign.id, "audience_count": len(ids), "rfm_evaluated_at": _vn_timestamp(evaluated_at),
        "consented_by_channel": consented, "budget_vnd": str(campaign.budget_vnd),
        "message": "Xem trước không gửi marketing; khi gửi phải lọc lại consent hiện hành."}


@router.post("/admin/crm/campaigns/{campaign_id}/approve")
def approve_crm_campaign(campaign_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    campaign = db.scalar(select(CRMCampaign).where(CRMCampaign.id == campaign_id).with_for_update())
    if not campaign or campaign.status != "DRAFT":
        raise HTTPException(409, "Chỉ bản nháp mới được phê duyệt")
    if campaign.target_segment != "ALL" and not db.scalar(select(CRMPolicyVersion.id).where(
        CRMPolicyVersion.policy_type == "RFM", CRMPolicyVersion.status == "APPROVED")):
        raise HTTPException(409, "Chính sách RFM chưa được xác nhận")
    campaign.status = "APPROVED"
    campaign.approved_by = user.id
    campaign.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"id": campaign.id, "status": campaign.status, "message": "Đã phê duyệt cấu hình; không gửi chiến dịch."}


@router.post("/admin/crm/campaigns/{campaign_id}/pause")
def pause_crm_campaign(campaign_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    campaign = db.scalar(select(CRMCampaign).where(CRMCampaign.id == campaign_id).with_for_update())
    if not campaign or campaign.status != "APPROVED":
        raise HTTPException(409, "Chỉ chiến dịch đã phê duyệt mới tạm dừng được")
    campaign.status = "PAUSED"
    campaign.paused_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"id": campaign.id, "status": campaign.status}


@router.get("/admin/crm/campaigns/{campaign_id}/report")
def report_crm_campaign(campaign_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services import carrier_voucher_stack, local_goods_vouchers, mixed_voucher_reservations

    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    campaign = db.get(CRMCampaign, campaign_id)
    if not campaign:
        raise HTTPException(404, "Không tìm thấy chiến dịch")
    base = {"campaign_id": campaign.id, "budget_vnd": str(campaign.budget_vnd), "redemptions": None,
            "discount_cost_vnd": None, "goods_at_checkout_vnd": None, "historical_net_revenue_vnd": None}
    if not campaign.voucher_id or not campaign.approved_at:
        return {**base, "status": "INSUFFICIENT_DATA", "note": "Cần chiến dịch đã duyệt và có voucher liên kết."}
    active_window = [VoucherRedemption.created_at >= campaign.approved_at]
    if campaign.paused_at:
        active_window.append(VoucherRedemption.created_at < campaign.paused_at)
    stack_prefixes = [
        prefix for prefix, stack in (("carrier", carrier_voucher_stack), ("local", local_goods_vouchers))
        if stack.installed(db)
    ]
    for prefix in stack_prefixes:
        active_window.append(text(f"""
            NOT EXISTS (SELECT FROM public.{prefix}_shop_vouchers stacked
                        WHERE stacked.order_id=voucher_redemptions.order_id
                          AND stacked.voucher_id=voucher_redemptions.voucher_id)
        """))
    if campaign.shop_id:
        delivered_parcel = select(SellerOrder.subtotal).where(
            SellerOrder.order_id == Order.id, SellerOrder.shop_id == campaign.shop_id,
            SellerOrder.status == "DELIVERED",
        ).correlate(Order)
        goods = delivered_parcel.scalar_subquery()
        completion = delivered_parcel.exists()
    else:
        goods = Order.subtotal - Order.discount_amount
        completion = ~select(SellerOrder.id).where(
            SellerOrder.order_id == Order.id, SellerOrder.status != "DELIVERED",
        ).correlate(Order).exists()
    count, discount, goods = db.execute(select(
        func.count(VoucherRedemption.id),
        func.coalesce(func.sum(VoucherRedemption.discount_amount), 0),
        func.coalesce(func.sum(goods), 0),
    ).join(Order, Order.id == VoucherRedemption.order_id).join(Payment, Payment.order_id == Order.id).where(
        VoucherRedemption.voucher_id == campaign.voucher_id,
        *active_window,
        Order.status == "DELIVERED", Payment.status == "PAID", Payment.paid_at.is_not(None),
        completion,
    )).one()
    if mixed_voucher_reservations.schema_present(db):
        shared_count, shared_discount, shared_goods = db.execute(text("""
            SELECT count(DISTINCT p.id), coalesce(sum(g.discount_vnd), 0),
                   coalesce(sum(CASE WHEN CAST(:shop_id AS integer) IS NULL
                                    THEN o.subtotal-o.discount_amount ELSE s.subtotal END), 0)
            FROM public.mixed_voucher_plans p JOIN public.mixed_voucher_groups g ON g.plan_id=p.id
            JOIN public.mixed_voucher_orders a USING (plan_id, shop_id, fulfillment)
            JOIN public.orders o ON o.id=a.order_id JOIN public.payments payment ON payment.order_id=o.id
            JOIN public.seller_orders s ON s.order_id=o.id AND s.shop_id=g.shop_id
            WHERE p.voucher_id=:voucher_id AND o.status='DELIVERED' AND s.status='DELIVERED'
                AND payment.status='PAID' AND payment.paid_at IS NOT NULL
                AND (CAST(:shop_id AS integer) IS NULL OR g.shop_id=:shop_id)
                AND a.created_at AT TIME ZONE 'UTC'>=:approved_at
                AND (CAST(:paused_at AS timestamp) IS NULL OR a.created_at AT TIME ZONE 'UTC'<:paused_at)
        """), {'shop_id': campaign.shop_id, 'voucher_id': campaign.voucher_id,
               'approved_at': campaign.approved_at, 'paused_at': campaign.paused_at}).one()
        count += shared_count
        discount += shared_discount
        goods += shared_goods
    for prefix in stack_prefixes:
        stacked_count, stacked_discount, stacked_goods = db.execute(text(f"""
            SELECT count(*), coalesce(sum(stacked.discount_vnd), 0), coalesce(sum(parcel.subtotal), 0)
            FROM public.{prefix}_shop_vouchers stacked
            JOIN public.orders o ON o.id=stacked.order_id
            JOIN public.payments payment ON payment.order_id=o.id
            JOIN public.seller_orders parcel ON parcel.id=stacked.parcel_id AND parcel.order_id=o.id
            WHERE stacked.voucher_id=:voucher_id
                AND (CAST(:shop_id AS integer) IS NULL OR parcel.shop_id=:shop_id)
                AND o.status='DELIVERED' AND parcel.status='DELIVERED'
                AND payment.status='PAID' AND payment.paid_at IS NOT NULL
                AND stacked.created_at AT TIME ZONE 'UTC'>=:approved_at
                AND (CAST(:paused_at AS timestamp) IS NULL OR stacked.created_at AT TIME ZONE 'UTC'<:paused_at)
                AND NOT EXISTS (SELECT FROM public.{prefix}_shop_voucher_releases release
                                WHERE release.order_id=stacked.order_id)
        """), {"shop_id": campaign.shop_id, "voucher_id": campaign.voucher_id,
               "approved_at": campaign.approved_at, "paused_at": campaign.paused_at}).one()
        count += stacked_count
        discount += stacked_discount
        goods += stacked_goods
    return {**base, "status": "MEASURED", "redemptions": count, "discount_cost_vnd": str(discount),
        "goods_at_checkout_vnd": str(goods),
        "note": "Chỉ gồm đơn giao đủ và thanh toán đủ. Chi phí ròng sau hoàn và chuyển đổi marketing chưa xác định."}


@router.get("/admin/mis/overview")
def overview(start: date, end: date, response: Response, format: str = "json",
             user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.commercial_live:
        raise HTTPException(404, "Commercial reporting is unavailable")
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if format not in {"json", "csv"}:
        raise HTTPException(422, "Choose json or csv")
    if db.get_bind().dialect.name == "postgresql":
        with db.get_bind().connect().execution_options(isolation_level="REPEATABLE READ") as connection, Session(bind=connection) as reader:
            reader.execute(text("SET TRANSACTION READ ONLY"))
            result = report(reader, start, end)
    else:
        result = report(db, start, end)
    response.headers["Cache-Control"] = "no-store"
    if format == "json":
        return result
    output = StringIO()
    csv_output = csv.writer(output)
    period = (result["data_mode"], result["from"], result["to_exclusive"])
    csv_output.writerow(("data_mode", "from_vn", "to_vn_exclusive", "dimension", "metric", "value"))
    csv_output.writerows((*period, "all", key, value) for key, value in result["metrics"].items())
    for row in result["orders_by_day"]:
        csv_output.writerow((*period, row["date"], "orders", row["orders"]))
        csv_output.writerow((*period, row["date"], "placed_order_value_vnd", row["placed_order_value_vnd"]))
    for row in result["orders_by_source"]:
        for metric in ("orders", "placed_order_value_vnd", "gross_external_collections_vnd"):
            csv_output.writerow((*period, row["source"], metric, row[metric]))
    for rows, dimension, metric in (
        (result["seller_parcels"], "seller_id", "parcels"),
        (result["top_products"], "product_id", "units"),
        (result["driver_deliveries"], "driver_id", "deliveries"),
    ):
        csv_output.writerows((*period, f"{dimension}:{row[dimension]}", metric, row[metric]) for row in rows)
    return Response(content=output.getvalue(), media_type="text/csv", headers={
        "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="commercial-mis.csv"',
    })
