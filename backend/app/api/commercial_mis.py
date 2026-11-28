"""Aggregate, read-only reporting for the commercial database."""

import csv
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Delivery, DeliveryJob, InventoryBatch, Order, OrderItem, Payment, Review, SellerOrder, User, WalletTransaction

router = APIRouter()
EXTERNAL_METHODS = ("COD", "PAYOS")
CAPTURED_STATUSES = ("PAID", "PARTIALLY_REFUNDED", "REFUNDED")
BREAKDOWN_LIMIT = 20


def report(db: Session, start: date, end: date):
    if not 0 < (end - start).days <= 93:
        raise HTTPException(422, "Choose an interval of 1 to 93 days (exclusive end)")
    since, until = (datetime.combine(day, time.min) for day in (start, end))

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
    day = func.date(orders.c.created_at)
    by_day = [{"date": str(value), "orders": count, "placed_order_value_vnd": str(amount)} for value, count, amount in
              db.execute(select(day, func.count(), func.sum(orders.c.total_amount)).group_by(day).order_by(day))]
    collected = db.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
        window(Payment.paid_at), Payment.method.in_(EXTERNAL_METHODS),
        Payment.status.in_(CAPTURED_STATUSES),
    ))
    refunds = db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount), 0)).where(
        window(WalletTransaction.created_at), WalletTransaction.tx_type == "REFUND", WalletTransaction.status == "COMPLETED",
    ))
    today = datetime.now(timezone.utc).date()
    inventory = db.scalar(select(func.coalesce(func.sum(InventoryBatch.available_quantity), 0)).where(
        InventoryBatch.status == "ACTIVE", InventoryBatch.expires_at >= today,
    ))
    deliveries, within_sla = db.execute(select(
        func.count(), func.coalesce(func.sum(case((Delivery.sla_delivered_at <= Delivery.sla_deadline_at, 1), else_=0)), 0),
    ).where(window(Delivery.sla_delivered_at), Delivery.sla_deadline_at.is_not(None))).one()
    review_count, avg_rating = db.execute(select(func.count(), func.avg(Review.rating)).where(window(Review.created_at))).one()
    new_customers = db.scalar(select(func.count()).select_from(User).where(User.role == "CUSTOMER", window(User.created_at)))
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
        "data_mode": "LIVE", "timezone": "UTC", "from": start.isoformat(), "to_exclusive": end.isoformat(),
        "metrics": {
            "orders": order_count, "ordering_customers": buyers, "repeat_buyers_in_period": repeat_buyers,
            "new_customer_accounts": new_customers, "captured_payment_orders": captured_orders,
            "placed_order_value_vnd": str(order_value), "gross_external_collections_vnd": str(collected),
            "completed_wallet_refunds_vnd": str(refunds), "unexpired_available_batch_units_now": inventory,
            "sla_deliveries_evaluated": deliveries, "deliveries_within_sla": within_sla,
            "reviews_submitted": review_count, "avg_submitted_rating": round(float(avg_rating), 2) if review_count else None,
        },
        "order_status_counts": by_status, "orders_by_day": by_day,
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
    result = report(db, start, end)
    response.headers["Cache-Control"] = "no-store"
    if format == "json":
        return result
    output = StringIO()
    csv_output = csv.writer(output)
    period = (result["data_mode"], result["from"], result["to_exclusive"])
    csv_output.writerow(("data_mode", "from_utc", "to_utc_exclusive", "dimension", "metric", "value"))
    csv_output.writerows((*period, "all", key, value) for key, value in result["metrics"].items())
    for row in result["orders_by_day"]:
        csv_output.writerow((*period, row["date"], "orders", row["orders"]))
        csv_output.writerow((*period, row["date"], "placed_order_value_vnd", row["placed_order_value_vnd"]))
    for rows, dimension, metric in (
        (result["seller_parcels"], "seller_id", "parcels"),
        (result["top_products"], "product_id", "units"),
        (result["driver_deliveries"], "driver_id", "deliveries"),
    ):
        csv_output.writerows((*period, f"{dimension}:{row[dimension]}", metric, row[metric]) for row in rows)
    return Response(content=output.getvalue(), media_type="text/csv", headers={
        "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="commercial-mis.csv"',
    })
