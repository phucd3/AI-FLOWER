"""Aggregate, read-only reporting for the commercial database."""

import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import Numeric, and_, distinct, func, select, text
from sqlalchemy.orm import Session, aliased, selectinload

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Delivery, DeliveryEvent, DeliveryJob, FinancialCase, InventoryBatch, Order, OrderItem, Payment, Product, ProductVariant, Review, Seller, SellerOrder, SellerObligationEntry, SellerSettlement, SellerWithdrawal, Shop, User, Wallet, WalletTransaction
from app.services import cod_service as cod, financial_reconciliation as reconciliation, seller_finance_service
from app.services.delivery_service import DeliveryValidationError, delivery_window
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
        rows[source].update(orders=orders, placed_order_value_vnd=str(placed), gross_external_collections_vnd=str(collected))
    return list(rows.values())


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
    advice_users = assisted_buyers = gemini_queries = None
    if is_postgres:
        advice_users, assisted_buyers, gemini_queries = db.execute(text("""
            SELECT count(DISTINCT a.customer_id),
                   count(DISTINCT a.customer_id) FILTER (WHERE EXISTS (
                       SELECT 1 FROM public.orders o JOIN public.payments p ON p.order_id = o.id
                       WHERE o.customer_id = a.customer_id AND o.created_at >= a.created_at
                           AND o.created_at < a.created_at + interval '7 days'
                           AND p.method IN ('COD','PAYOS','WALLET') AND p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')
                   )), count(*) FILTER (WHERE a.gemini_used)
            FROM public.commercial_ai_advice a WHERE a.created_at >= :since AND a.created_at < :until
        """), {"since": since, "until": until}).one()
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
            "ai_advised_customer_paid_pct": round(100 * assisted_buyers / advice_users, 2) if advice_users else None,
            "ai_gemini_advice_queries": gemini_queries,
        },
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
    refunds = {}
    missing_refund_allocation = set()
    if parcel_ids:
        for case_row in db.scalars(select(FinancialCase).where(
                FinancialCase.parcel_id.in_(parcel_ids), FinancialCase.kind == "REFUND",
                FinancialCase.status == "APPLIED")):
            details = case_row.details or {}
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
                refund["margin_adjustment"] += goods + freight - share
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
        shipping = Decimal(settlement.shipping_charge if settlement else delivery.delivery_fee if delivery else 0)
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
        if source == "TEST" and mode == "LIVE":
            source = "LIVE_UNATTRIBUTED"
        discount = residual_discounts[parcel.id]
        collected = collected_by_parcel.get(parcel.id, Decimal("0"))
        goods = Decimal(settlement.goods if settlement else parcel.subtotal or 0)
        commission = Decimal(settlement.commission if settlement else parcel.commission_amount or 0)
        shipping_estimate = Decimal(delivery.delivery_fee if delivery else 0)
        shipping_charge = Decimal(settlement.shipping_charge) if settlement else shipping_estimate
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
            "delivery_attempt_count": 1 + sum(event.event_type == RETRY_EVENT for event in job.events) if job else 0,
            "failed_attempt_count": sum(event.event_type == "FAILED_DELIVERY_RETURN_STARTED" for event in job.events) if job else 0,
            "prior_sla_breaches": sum(event.event_type == SCHEDULE_ACCEPTED and bool((event.metadata_json or {})
                                     .get("previous", {}).get("sla_breached")) for event in job.events) if job else 0,
            "failed_payment_state": failed_payment, "failed_payment_due_vnd": str(outstanding),
            "cod_unconfirmed_vnd": str(cod_unconfirmed), "cod_pending_vnd": str(pending_cod),
            **sla,
            "sla_on_time": sla["sla_status"] == "ON_TIME" if sla["sla_status"] in SLA_COMPLETED else None,
            "gross_profit_after_refunds_vnd": str(commission + shipping_charge - shipping_cost - refund["margin_adjustment"]) if settlement and has_refund_allocation else None,
            "order_status": order.status, "parcel_status": parcel.status,
            "payment_status": payment.status, "payment_stage": payment_stage, "payment_method": payment.method, "source": source,
            "goods_vnd": str(goods), "commission_vnd": str(commission),
            "shipping_charge_vnd": str(shipping_charge),
            "shipping_cost_vnd": str(shipping_cost) if shipping_cost is not None else None,
            "discount_vnd": str(discount), "refund_vnd": str(refund["total"]),
            "refund_goods_vnd": str(refund["goods"]),
            "seller_revenue_after_refunds_vnd": str(max(Decimal(0), goods - commission - refund["seller_share"])) if settlement and has_refund_allocation else None,
            "seller_revenue_vnd": str(seller_net), "seller_revenue_estimated": settlement is None,
            "collected_allocated_vnd": str(collected),
            "gross_platform_profit_vnd": str(commission + shipping_charge - shipping_cost) if settlement else None,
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
    return {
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
             "goods_vnd": str(parcel.subtotal), **parcel_sla(delivery, parcel.status, now)}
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
        "quantity_review_parcels": sum(row["parcel_status"] == "DELIVERED" and Decimal(row["refund_goods_vnd"]) > 0
                                       and row["payment_status"] != "REFUNDED" for row in rows),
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
        "commission_vnd": str(dec("commission_vnd")), "shipping_revenue_vnd": str(dec("shipping_charge_vnd")),
        "shipping_cost_verified_vnd": str(sum((Decimal(row["shipping_cost_vnd"] or "0") for row in settled), Decimal("0"))),
        "gross_platform_profit_verified_vnd": str(sum((Decimal(row["gross_platform_profit_vnd"] or "0") for row in settled), Decimal("0"))),
        "gross_profit_after_refunds_vnd": str(dec("gross_profit_after_refunds_vnd")) if profit_known else None,
        "platform_revenue_vnd": str(sum((Decimal(row["commission_vnd"]) + Decimal(row["shipping_charge_vnd"])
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
        FinancialCase.status == "APPLIED", FinancialCase.details["goods"].as_string().cast(Numeric) > 0,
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
             "shipping_revenue_vnd": result["shipping_settled_vnd"],
             "gross_profit_verified_vnd": result["gross_platform_profit_verified_vnd"],
             "seller_net_vnd": result["seller_revenue_settled_vnd"],
             "platform_revenue_vnd": str(Decimal(result["commission_settled_vnd"]) + Decimal(result["shipping_settled_vnd"])),
             "delivery_cost_vnd": result["shipping_cost_verified_vnd"],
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
        ("Doanh thu nhà bán VND", "seller_revenue_vnd"), ("Thanh toán ghi nhận VND", "collected_allocated_vnd"),
        ("Thu ngoài ví VND", "external_receipts_vnd"), ("COD chưa xác nhận VND", "cod_unconfirmed_vnd"),
        ("COD báo thu chờ đối soát VND", "cod_pending_vnd"), ("Lãi gộp VND", "gross_platform_profit_vnd"),
        ("Trạng thái quyết toán", "settlement_status"), ("Giai đoạn doanh thu", "revenue_stage"),
        ("Lãi gộp sau điều chỉnh VND", "gross_profit_after_refunds_vnd"),
        ("Xử lý thanh toán giao lỗi", "failed_payment_state"), ("Còn phải xử lý VND", "failed_payment_due_vnd"),
        ("Số lần giao", "delivery_attempt_count"), ("Số lần lỗi", "failed_attempt_count"),
        ("SLA cũ đã vi phạm", "prior_sla_breaches"), ("Trạng thái SLA", "sla_status"), ("Chênh lệch SLA (phút)", "sla_minutes"), ("Hạn giao VN", "sla_end_at"),
        ("Giao thực tế VN", "delivered_at"), ("Bút toán ví", "ledger_id"), ("Ghi có ví VND", "wallet_credit_vnd"), ("Giao đúng hạn", "sla_on_time"),
    )
    writer.writerow([label for label, _ in columns] + ["Mốc lọc"])
    for row in rows:
        values = []
        for _, key in columns:
            value = row[key]
            if key in {"order_code", "shop_name", "seller_name"} and value.lstrip().startswith(("=", "+", "-", "@")):
                value = "'" + value
            values.append(value)
        writer.writerow([*values, date_basis])
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{filename}"',
    })


@router.get("/admin/mis/finance")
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
    if source and source not in {"TEST", "LIVE"}:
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
                and (not source or (row["source"] == "TEST") == (source == "TEST"))]

    rows = period_rows(start, end)
    summary = _finance_summary(rows)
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
        "from": start.isoformat(), "to_exclusive": end.isoformat(), "bucket": bucket, "date_basis": date_basis,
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
        "to_exclusive": end.isoformat(), "bucket": bucket, "date_basis": date_basis,
        "updated_at": _vn_timestamp(datetime.now(timezone.utc)), "shop_id": shop_id,
        "summary": {**summary, "products_sold": sum(row["units"] for row in products)},
        "wallet": {**all_time, "funding_excluded_from_revenue_vnd": str(history or 0)},
        "trends": _trends(rows, start, end, bucket),
        "previous_summary": _finance_summary(previous),
        "top_products": products[:20], "inventory": seller_inventory(db, seller.id, shop_id),
        "shops": [{"shop_id": sid, "shop_name": name} for sid, name in db.execute(select(Shop.id, Shop.name).where(Shop.seller_id == seller.id).order_by(Shop.name))],
        "rows": rows}


def _crm_customer_rows(db: Session, *, seller_id: int | None = None):
    """Read-only customer RFM base, scoped to delivered and captured transactions.

    Seller amounts are limited to that seller's delivered parcels and never include
    customer contact fields. Refunds without a seller allocation make monetary RFM
    unknown instead of silently overstating customer value.
    """
    if seller_id is None:
        records = db.execute(
            select(Order, Payment, User)
            .join(Payment, Payment.order_id == Order.id)
            .join(User, User.id == Order.customer_id)
            .where(Order.status == "DELIVERED", Payment.status.in_(RFM_PAYMENT_STATUSES), Payment.paid_at.is_not(None))
            .order_by(Payment.paid_at.desc(), Order.id.desc())
        ).all()
        parcel_rows = db.execute(select(SellerOrder, Order).join(Order, Order.id == SellerOrder.order_id)
                                 .where(Order.status == "DELIVERED")).all()
        parcel_ids_by_order = {}
        for parcel, order in parcel_rows:
            parcel_ids_by_order.setdefault(order.id, []).append(parcel.id)
    else:
        records = db.execute(
            select(SellerOrder, Order, Payment, User)
            .join(Order, Order.id == SellerOrder.order_id)
            .join(Payment, Payment.order_id == Order.id)
            .join(User, User.id == Order.customer_id)
            .where(SellerOrder.seller_id == seller_id, SellerOrder.status == "DELIVERED",
                   Order.status != "CANCELLED", Payment.status.in_(RFM_PAYMENT_STATUSES), Payment.paid_at.is_not(None))
            .order_by(Payment.paid_at.desc(), Order.id.desc(), SellerOrder.id.desc())
        ).all()
        parcel_ids_by_order = {}
        for parcel, _, _, _ in records:
            parcel_ids_by_order.setdefault(parcel.order_id, []).append(parcel.id)

    all_parcel_ids = sorted({pid for pids in parcel_ids_by_order.values() for pid in pids})
    refund_by_parcel = {}
    if all_parcel_ids:
        for case in db.scalars(select(FinancialCase).where(
                FinancialCase.parcel_id.in_(all_parcel_ids), FinancialCase.kind == "REFUND",
                FinancialCase.status == "APPLIED")):
            details = case.details or {}
            refund_by_parcel.setdefault(case.parcel_id, []).append(details)

    grouped = {}
    for record in records:
        if seller_id is None:
            order, payment, customer = record
            customer_id = customer.id
            gross = Decimal(order.total_amount or 0)
            refunds = []
            refund_known = True
            for pid in parcel_ids_by_order.get(order.id, []):
                for details in refund_by_parcel.get(pid, []):
                    if not {"goods", "freight"}.issubset(details):
                        refund_known = False
                        continue
                    try:
                        refunds.append(Decimal(str(details.get("goods", 0))) + Decimal(str(details.get("freight", 0))))
                    except (ArithmeticError, TypeError, ValueError):
                        refund_known = False
            net = max(Decimal(0), gross - sum(refunds, Decimal(0))) if refund_known else None
            customer_name = customer.full_name
            paid_at = payment.paid_at
            order_id = order.id
        else:
            parcel, order, payment, customer = record
            customer_id = customer.id
            gross = Decimal(parcel.subtotal or 0)
            refund_amount = Decimal(0)
            refund_known = True
            for details in refund_by_parcel.get(parcel.id, []):
                if details.get("seller_share") is None:
                    refund_known = False
                    break
                try:
                    refund_amount += Decimal(str(details["seller_share"]))
                except (ArithmeticError, TypeError, ValueError):
                    refund_known = False
                    break
            net = max(Decimal(0), gross - refund_amount) if refund_known else None
            customer_name = None
            paid_at = payment.paid_at
            order_id = order.id
        item = grouped.setdefault(customer_id, {"customer_id": customer_id, "customer_name": customer_name,
            "orders": set(), "gross": Decimal(0), "net": Decimal(0), "net_known": True, "last_paid_at": paid_at})
        item["orders"].add(order_id)
        item["gross"] += gross
        if net is None:
            item["net_known"] = False
        else:
            item["net"] += net
        if paid_at and (item["last_paid_at"] is None or paid_at > item["last_paid_at"]):
            item["last_paid_at"] = paid_at

    now = datetime.now(timezone.utc)
    result = []
    for item in grouped.values():
        last = item["last_paid_at"]
        recency_days = max(0, (now.replace(tzinfo=None) - last).days) if last else None
        result.append({
            "customer_id": item["customer_id"],
            "customer_name": item["customer_name"] if seller_id is None else f"Khách hàng #{item['customer_id']}",
            "transaction_count": len(item["orders"]),
            "last_purchase_at": _vn_timestamp(last),
            "recency_days": recency_days,
            "gross_purchase_vnd": str(item["gross"]),
            "net_purchase_vnd": str(item["net"]) if item["net_known"] else None,
            "rfm_status": "MEASURED" if item["net_known"] else "REFUND_ALLOCATION_UNKNOWN",
        })
    return sorted(result, key=lambda row: (row["last_purchase_at"] or "", row["customer_id"]), reverse=True)


def _crm_csv(rows, response, filename):
    output = StringIO()
    writer = csv.writer(output)
    fields = (("Mã khách hàng", "customer_id"), ("Khách hàng", "customer_name"),
              ("Số giao dịch hợp lệ", "transaction_count"), ("Lần mua gần nhất (VN)", "last_purchase_at"),
              ("Số ngày từ lần mua gần nhất", "recency_days"), ("Tổng mua trước hoàn (VND)", "gross_purchase_vnd"),
              ("Tổng mua sau hoàn (VND)", "net_purchase_vnd"), ("Trạng thái RFM", "rfm_status"))
    writer.writerow([label for label, _ in fields])
    for row in rows:
        values = [row[key] for _, key in fields]
        if isinstance(values[1], str) and values[1].lstrip().startswith(("=", "+", "-", "@")):
            values[1] = "'" + values[1]
        writer.writerow(values)
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/admin/crm/customers")
def admin_crm_customers(response: Response, format: str = "json",
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if format not in {"json", "csv"}:
        raise HTTPException(422, "Kiểu xuất dữ liệu không hợp lệ")
    rows = _crm_customer_rows(db)
    observed = {row["customer_id"] for row in rows}
    for customer in db.scalars(select(User).where(User.role == "CUSTOMER").order_by(User.id)):
        if customer.id not in observed:
            rows.append({"customer_id": customer.id, "customer_name": customer.full_name,
                         "transaction_count": 0, "last_purchase_at": None, "recency_days": None,
                         "gross_purchase_vnd": "0", "net_purchase_vnd": "0",
                         "rfm_status": "NO_QUALIFYING_TRANSACTIONS"})
    response.headers["Cache-Control"] = "no-store"
    if format == "csv":
        return _crm_csv(rows, response, "admin-crm-customers.csv")
    return {"updated_at": _vn_timestamp(datetime.now(timezone.utc)), "transaction_definition":
            "Đơn đã giao và có thanh toán được ghi nhận; loại trừ đơn hủy, giao lỗi và chưa thanh toán.",
            "segmentation_status": "UNCONFIGURED", "segmentation_note":
            "Ngưỡng khách mới, thường xuyên, VIP và lâu chưa mua cần được cấu hình theo chính sách doanh nghiệp.",
            "rfm_available": any(row["transaction_count"] > 0 for row in rows), "customers": rows}


@router.get("/seller/crm/customers")
def seller_crm_customers(response: Response, format: str = "json",
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller:
        raise HTTPException(403, "Seller profile required")
    if format not in {"json", "csv"}:
        raise HTTPException(422, "Kiểu xuất dữ liệu không hợp lệ")
    rows = _crm_customer_rows(db, seller_id=seller.id)
    response.headers["Cache-Control"] = "no-store"
    if format == "csv":
        return _crm_csv(rows, response, "seller-crm-customers.csv")
    return {"updated_at": _vn_timestamp(datetime.now(timezone.utc)), "seller_id": seller.id,
            "transaction_definition": "Kiện đã giao thuộc shop của nhà bán và có thanh toán ghi nhận.",
            "segmentation_status": "UNCONFIGURED", "segmentation_note":
            "Ngưỡng khách mới, quay lại, thân thiết và lâu chưa mua cần được cấu hình theo chính sách doanh nghiệp.",
            "pii_policy": "Ẩn email, số điện thoại và địa chỉ; mỗi khách hàng chỉ hiện trong phạm vi nhà bán.",
            "rfm_available": any(row["transaction_count"] > 0 for row in rows), "customers": rows}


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
