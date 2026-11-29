"""Aggregate, read-only reporting for the commercial database."""

import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import Numeric, and_, case, distinct, func, select, text
from sqlalchemy.orm import Session, aliased

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Delivery, DeliveryEvent, DeliveryJob, FinancialCase, InventoryBatch, Order, OrderItem, Payment, Review, SellerOrder, User, WalletTransaction

router = APIRouter()
EXTERNAL_METHODS = ("COD", "PAYOS")
CAPTURED_STATUSES = ("PAID", "PARTIALLY_REFUNDED", "REFUNDED")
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
    deliveries, within_sla = db.execute(select(
        func.count(), func.coalesce(func.sum(case((Delivery.sla_delivered_at <= Delivery.sla_deadline_at, 1), else_=0)), 0),
    ).where(window(Delivery.sla_delivered_at), Delivery.sla_deadline_at.is_not(None))).one()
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
    sold_units = func.sum(OrderItem.quantity)
    products = db.execute(select(OrderItem.product_id, sold_units).join(orders, orders.c.id == OrderItem.order_id)
                          .where(orders.c.status == "DELIVERED", orders.c.payment_status == "PAID")
                          .group_by(OrderItem.product_id).order_by(sold_units.desc(), OrderItem.product_id)
                          .limit(BREAKDOWN_LIMIT))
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
        "top_products": [{"product_id": key, "units": value} for key, value in products],
        "driver_deliveries": [{"driver_id": key, "deliveries": value} for key, value in drivers],
    }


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
