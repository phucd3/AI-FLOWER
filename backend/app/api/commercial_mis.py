"""Aggregate, read-only reporting for the commercial database."""

import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import Numeric, and_, case, distinct, func, select, text
from sqlalchemy.orm import Session, aliased

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Delivery, DeliveryEvent, DeliveryJob, FinancialCase, InventoryBatch, Order, OrderItem, Payment, Review, Seller, SellerOrder, SellerSettlement, SellerWithdrawal, Shop, User, Wallet, WalletTransaction
from app.services import seller_finance_service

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


def _finance_rows(db, start, end, *, shop_id=None, parcel_status=None, payment_method=None, seller_id=None):
    if not 0 < (end - start).days <= 366:
        raise HTTPException(422, "Khoảng thời gian phải từ 1 đến 366 ngày (ngày kết thúc không gồm).")
    since, until = (datetime.combine(day, time.min) - VN_OFFSET for day in (start, end))
    query = (select(SellerOrder, Order, Payment, Shop, Seller, User, SellerSettlement, Delivery)
             .join(Order, Order.id == SellerOrder.order_id)
             .join(Payment, Payment.order_id == Order.id)
             .join(Shop, Shop.id == SellerOrder.shop_id)
             .join(Seller, Seller.id == SellerOrder.seller_id)
             .join(User, User.id == Seller.user_id)
             .outerjoin(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
             .outerjoin(Delivery, Delivery.seller_order_id == SellerOrder.id)
             .where(Order.created_at >= since, Order.created_at < until))
    if shop_id is not None:
        query = query.where(SellerOrder.shop_id == shop_id)
    if parcel_status:
        query = query.where(SellerOrder.status == parcel_status)
    if payment_method:
        query = query.where(Payment.method == payment_method)
    if seller_id is not None:
        query = query.where(SellerOrder.seller_id == seller_id)
    found = db.execute(query.order_by(Order.created_at.desc(), SellerOrder.id.desc())).all()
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
    parcel_ids = [row[0].id for row in found]
    refunds = {}
    if parcel_ids:
        for case_row in db.scalars(select(FinancialCase).where(
                FinancialCase.parcel_id.in_(parcel_ids), FinancialCase.kind == "REFUND",
                FinancialCase.status == "APPLIED")):
            details = case_row.details or {}
            refund = refunds.setdefault(case_row.parcel_id, {"goods": Decimal("0"), "total": Decimal("0")})
            try:
                goods = Decimal(str(details.get("goods", 0)))
                freight = Decimal(str(details.get("freight", 0)))
                refund["goods"] += goods
                refund["total"] += goods + freight
            except Exception:
                continue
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
    for parcel, delivery, settlement in allocation_rows:
        order = orders_by_id[parcel.order_id]
        subtotal = Decimal(parcel.subtotal or 0)
        discount_share = Decimal(order.discount_amount or 0) * (
            subtotal / Decimal(order.subtotal or 0) if Decimal(order.subtotal or 0) > 0 else Decimal("0")
        )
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
        ordered_ids = sorted(parcel_ids)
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
        divisor = Decimal(order.subtotal or 0)
        share = Decimal(parcel.subtotal or 0) / divisor if divisor > 0 else Decimal("0")
        discount = Decimal(order.discount_amount or 0) * share
        collected = collected_by_parcel.get(parcel.id, Decimal("0"))
        goods = Decimal(settlement.goods if settlement else parcel.subtotal or 0)
        commission = Decimal(settlement.commission if settlement else parcel.commission_amount or 0)
        shipping_charge = Decimal(settlement.shipping_charge if settlement else delivery.delivery_fee if delivery else 0)
        shipping_cost = Decimal(settlement.shipping_cost) if settlement else None
        seller_net = Decimal(settlement.seller_net if settlement else parcel.seller_payout or 0)
        refund = refunds.get(parcel.id, {"goods": Decimal("0"), "total": Decimal("0")})
        results.append({
            "order_id": order.id, "order_code": order.order_code or f"ORD-{order.id}",
            "seller_order_id": parcel.id, "shop_id": shop.id, "shop_name": shop.name,
            "seller_id": seller.id, "seller_name": owner.full_name,
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "order_status": order.status, "parcel_status": parcel.status,
            "payment_status": payment.status, "payment_method": payment.method, "source": source,
            "goods_vnd": str(goods), "commission_vnd": str(commission),
            "shipping_charge_vnd": str(shipping_charge),
            "shipping_cost_vnd": str(shipping_cost) if shipping_cost is not None else None,
            "discount_vnd": str(discount), "refund_vnd": str(refund["total"]),
            "refund_goods_vnd": str(refund["goods"]),
            "seller_revenue_vnd": str(seller_net), "seller_revenue_estimated": settlement is None,
            "collected_allocated_vnd": str(collected),
            "gross_platform_profit_vnd": str(commission + shipping_charge - shipping_cost) if settlement else None,
            "settlement_status": "SETTLED" if settlement else "PENDING",
            "settlement_custody": settlement.custody if settlement else None,
        })
    return results


def _finance_summary(rows):
    dec = lambda key: sum((Decimal(row[key] or "0") for row in rows), Decimal("0"))
    settled = [row for row in rows if row["settlement_status"] == "SETTLED"]
    recognized = [row for row in rows if row["payment_status"] in CAPTURED_STATUSES
                  and row["parcel_status"] not in {"CANCELLED", "FAILED"}]
    pending = [row for row in rows if row["settlement_status"] == "PENDING"
               and row["parcel_status"] not in {"CANCELLED", "FAILED"}]
    return {
        "orders": len({row["order_id"] for row in rows}), "parcels": len(rows),
        "gmv_vnd": str(dec("goods_vnd")), "collected_vnd": str(dec("collected_allocated_vnd")),
        "sales_after_refunds_vnd": str(sum((Decimal(row["goods_vnd"]) - Decimal(row["discount_vnd"])
                                             - Decimal(row["refund_goods_vnd"])
                                             for row in recognized), Decimal("0"))),
        "commission_vnd": str(dec("commission_vnd")), "shipping_revenue_vnd": str(dec("shipping_charge_vnd")),
        "shipping_cost_verified_vnd": str(sum((Decimal(row["shipping_cost_vnd"] or "0") for row in settled), Decimal("0"))),
        "gross_platform_profit_verified_vnd": str(sum((Decimal(row["gross_platform_profit_vnd"] or "0") for row in settled), Decimal("0"))),
        "gross_platform_profit_scope": "Đã quyết toán; chưa trừ hoàn tiền và chi phí vận hành khác",
        "refunds_vnd": str(dec("refund_vnd")), "discounts_vnd": str(dec("discount_vnd")),
        "seller_revenue_settled_vnd": str(sum((Decimal(row["seller_revenue_vnd"]) for row in settled), Decimal("0"))),
        "seller_revenue_pending_estimate_vnd": str(sum((Decimal(row["seller_revenue_vnd"]) for row in pending), Decimal("0"))),
        "settled_parcels": len(settled), "pending_parcels": len(rows) - len(settled),
        "sources": sorted({row["source"] for row in rows}),
    }


def _finance_csv(rows, summary, response, filename):
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(("Mã đơn", "Mã kiện", "Cửa hàng", "Seller", "Ngày", "Nguồn", "Trạng thái đơn", "Trạng thái kiện",
                     "Thanh toán", "Phương thức", "Tiền hàng VND", "Hoa hồng VND", "Phí ship VND", "Chi phí giao VND",
                     "Giảm giá VND", "Hoàn tiền VND", "Doanh thu Seller VND", "Đã thu phân bổ VND",
                     "Lãi gộp nền tảng đã quyết toán VND", "Trạng thái quyết toán"))
    for row in rows:
        writer.writerow((row["order_code"], row["seller_order_id"], row["shop_name"], row["seller_name"], row["created_at"],
                         row["source"], row["order_status"], row["parcel_status"], row["payment_status"], row["payment_method"],
                         row["goods_vnd"], row["commission_vnd"], row["shipping_charge_vnd"], row["shipping_cost_vnd"] or "",
                         row["discount_vnd"], row["refund_vnd"], row["seller_revenue_vnd"], row["collected_allocated_vnd"],
                         row["gross_platform_profit_vnd"] or "", row["settlement_status"]))
    response.headers["Cache-Control"] = "no-store"
    return Response(content=output.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{filename}"',
    })


@router.get("/admin/mis/finance")
def admin_finance_mis(start: date, end: date, response: Response,
                      shop_id: int | None = None, parcel_status: str | None = None, settlement_status: str | None = None,
                      payment_method: str | None = None, source: str | None = None,
                      bucket: str = "day", format: str = "json",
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
    rows = _finance_rows(db, start, end, shop_id=shop_id, parcel_status=parcel_status, payment_method=payment_method)
    if settlement_status:
        if settlement_status not in {"SETTLED", "PENDING"}:
            raise HTTPException(422, "Trạng thái quyết toán không hợp lệ")
        rows = [row for row in rows if row["settlement_status"] == settlement_status]
    if source:
        rows = [row for row in rows if (row["source"] == "TEST") == (source == "TEST")]
    summary = _finance_summary(rows)
    if format == "csv":
        return _finance_csv(rows, summary, response, "admin-finance-mis.csv")
    trends = {}
    for row in rows:
        stamp = date.fromisoformat(row["created_at"][:10]) if row["created_at"] else start
        key = stamp.isoformat() if bucket == "day" else (stamp - timedelta(days=stamp.weekday())).isoformat() if bucket == "week" else stamp.replace(day=1).isoformat()
        trend = trends.setdefault(key, {"date": key, "gmv_vnd": Decimal("0"), "commission_vnd": Decimal("0"),
                                        "shipping_revenue_vnd": Decimal("0"), "shipping_cost_verified_vnd": Decimal("0"),
                                        "gross_profit_verified_vnd": Decimal("0")})
        trend["gmv_vnd"] += Decimal(row["goods_vnd"])
        trend["commission_vnd"] += Decimal(row["commission_vnd"])
        trend["shipping_revenue_vnd"] += Decimal(row["shipping_charge_vnd"])
        if row["settlement_status"] == "SETTLED":
            trend["shipping_cost_verified_vnd"] += Decimal(row["shipping_cost_vnd"] or "0")
            trend["gross_profit_verified_vnd"] += Decimal(row["gross_platform_profit_vnd"] or "0")
    shops = {}
    methods = {}
    for row in rows:
        shops.setdefault(row["shop_id"], {"shop_id": row["shop_id"], "shop_name": row["shop_name"], "gmv_vnd": Decimal(0), "parcels": 0})
        shops[row["shop_id"]]["gmv_vnd"] += Decimal(row["goods_vnd"])
        shops[row["shop_id"]]["parcels"] += 1
        methods.setdefault(row["payment_method"], {"method": row["payment_method"], "orders": set(), "collected_vnd": Decimal(0)})
        methods[row["payment_method"]]["orders"].add(row["order_id"])
        methods[row["payment_method"]]["collected_vnd"] += Decimal(row["collected_allocated_vnd"])
    role_balances = db.execute(select(User.role, func.coalesce(func.sum(Wallet.balance), 0))
                               .join(Wallet, Wallet.user_id == User.id).where(User.role == "SELLER")
                               .group_by(User.role)).all()
    balances = {role: str(amount) for role, amount in role_balances}
    seller_paid = db.scalar(select(func.coalesce(func.sum(SellerWithdrawal.amount), 0)).join(Wallet)
                            .join(User, User.id == Wallet.user_id).where(User.role == "SELLER", SellerWithdrawal.status == "PAID"))
    seller_reserved = db.scalar(select(func.coalesce(func.sum(SellerWithdrawal.amount), 0)).join(Wallet)
                                .join(User, User.id == Wallet.user_id).where(User.role == "SELLER", SellerWithdrawal.status.in_(("PENDING", "APPROVED", "PROCESSING"))))
    pending_settlement = sum((Decimal(row["seller_revenue_vnd"]) for row in rows if row["settlement_status"] == "PENDING"), Decimal("0"))
    cod_pending = Decimal("0")
    driver_wallet_snapshot = None
    if rows:
        parcel_ids = [row["seller_order_id"] for row in rows]
        collection_events = db.scalars(select(DeliveryEvent).join(DeliveryJob, DeliveryJob.id == DeliveryEvent.delivery_job_id)
            .join(Delivery, Delivery.id == DeliveryJob.delivery_id).where(
                Delivery.seller_order_id.in_(parcel_ids), DeliveryEvent.event_type == "COD_COLLECTION_REPORTED")).all()
        reports = {event.id: event for event in collection_events
                   if (event.metadata_json or {}).get("outcome") == "COLLECTED"}
        if reports:
            reviews = db.scalars(select(DeliveryEvent).where(
                DeliveryEvent.event_type == "COD_COLLECTION_REVIEWED",
                DeliveryEvent.metadata_json["report_event_id"].as_string().in_([str(report_id) for report_id in reports]),
            )).all()
            reviewed_ids = {str((event.metadata_json or {}).get("report_event_id")) for event in reviews}
            for report_id, event in reports.items():
                if str(report_id) not in reviewed_ids:
                    try:
                        cod_pending += Decimal(str((event.metadata_json or {}).get("amount", 0)))
                    except Exception:
                        continue
    if db.get_bind().dialect.name == "postgresql" and db.scalar(text(
            "SELECT to_regclass('public.driver_wallet_credits') IS NOT NULL AND to_regclass('public.driver_withdrawals') IS NOT NULL")):
        driver_wallet_snapshot = db.execute(text("""
            SELECT COALESCE((SELECT SUM(amount) FROM public.driver_wallet_credits), 0) AS credited,
                   COALESCE((SELECT SUM(amount) FROM public.driver_withdrawals WHERE status IN ('PENDING','APPROVED','PROCESSING')), 0) AS reserved,
                   COALESCE((SELECT SUM(amount) FROM public.driver_withdrawals WHERE status = 'PAID'), 0) AS withdrawn
        """)).mappings().one()
    response.headers["Cache-Control"] = "no-store"
    response_body = {"data_mode": settings.commercial_data_mode, "timezone": "Asia/Ho_Chi_Minh",
        "from": start.isoformat(), "to_exclusive": end.isoformat(), "bucket": bucket,
        "filters": {"shop_id": shop_id, "parcel_status": parcel_status, "settlement_status": settlement_status, "payment_method": payment_method, "source": source},
        "summary": summary, "rows": rows,
        "shops": [{"shop_id": shop_id, "shop_name": shop_name} for shop_id, shop_name in db.execute(select(Shop.id, Shop.name).order_by(Shop.name))],
        "trends": [{key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()} for row in sorted(trends.values(), key=lambda item: item["date"])],
        "top_shops": [{**{key: str(value) if isinstance(value, Decimal) else value for key, value in item.items()}} for item in sorted(shops.values(), key=lambda item: item["gmv_vnd"], reverse=True)],
        "payment_methods": [{"method": item["method"], "orders": len(item["orders"]), "collected_vnd": str(item["collected_vnd"])} for item in methods.values()],
        "balances": {"seller_wallet_current_vnd": balances.get("SELLER", "0"),
                     "seller_withdrawal_reserved_vnd": str(seller_reserved or 0), "seller_paid_vnd": str(seller_paid or 0),
                     "pending_settlement_estimate_vnd": str(pending_settlement),
                     "cod_reported_waiting_reconciliation_vnd": str(cod_pending),
                     "driver_wallet_credited_vnd": str(driver_wallet_snapshot["credited"]) if driver_wallet_snapshot else None,
                     "driver_withdrawal_reserved_vnd": str(driver_wallet_snapshot["reserved"]) if driver_wallet_snapshot else None,
                     "driver_paid_vnd": str(driver_wallet_snapshot["withdrawn"]) if driver_wallet_snapshot else None,
                     "driver_wallet_available_vnd": str(Decimal(driver_wallet_snapshot["credited"])
                         - Decimal(driver_wallet_snapshot["reserved"]) - Decimal(driver_wallet_snapshot["withdrawn"])) if driver_wallet_snapshot else None},
    }
    return response_body


@router.get("/seller/finance/mis")
def seller_finance_mis(start: date, end: date, response: Response, shop_id: int | None = None,
                       bucket: str = "day", format: str = "json",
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
    rows = _finance_rows(db, start, end, shop_id=shop_id, seller_id=seller.id)
    summary = _finance_summary(rows)
    if format == "csv":
        return _finance_csv(rows, summary, response, "seller-finance-mis.csv")
    since, until = (datetime.combine(day, time.min) - VN_OFFSET for day in (start, end))
    history = db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount), 0)).join(Wallet)
                        .where(Wallet.user_id == user.id, WalletTransaction.tx_type == "SELLER_PAYOS_TOPUP",
                               WalletTransaction.status == "COMPLETED", WalletTransaction.created_at >= since,
                               WalletTransaction.created_at < until))
    trends = {}
    for row in rows:
        stamp = date.fromisoformat(row["created_at"][:10]) if row["created_at"] else start
        key = stamp.isoformat() if bucket == "day" else (stamp - timedelta(days=stamp.weekday())).isoformat() if bucket == "week" else stamp.replace(day=1).isoformat()
        trend = trends.setdefault(key, {"date": key, "gmv_vnd": Decimal("0"), "seller_net_vnd": Decimal("0"), "commission_vnd": Decimal("0")})
        trend["gmv_vnd"] += Decimal(row["goods_vnd"])
        trend["seller_net_vnd"] += Decimal(row["seller_revenue_vnd"])
        trend["commission_vnd"] += Decimal(row["commission_vnd"])
    product_filters = (OrderItem.seller_id == seller.id, Order.created_at >= since,
                       Order.created_at < until, SellerOrder.status.notin_(("CANCELLED", "FAILED")),
                       Order.status.notin_(("CANCELLED", "FAILED", "PENDING_PAYMENT")),
                       Payment.status.in_(CAPTURED_STATUSES),
                       OrderItem.shop_id == shop_id if shop_id is not None else True)
    product_join = (select(func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(Order, Order.id == OrderItem.order_id)
        .join(SellerOrder, (SellerOrder.order_id == OrderItem.order_id) & (SellerOrder.seller_id == OrderItem.seller_id)
              & (SellerOrder.shop_id == OrderItem.shop_id))
        .join(Payment, Payment.order_id == Order.id)
        .where(*product_filters))
    products_sold = db.scalar(product_join)
    products = db.execute(select(OrderItem.product_id, OrderItem.product_name,
                                 func.sum(OrderItem.quantity), func.sum(OrderItem.line_total))
        .join(Order, Order.id == OrderItem.order_id)
        .join(SellerOrder, (SellerOrder.order_id == OrderItem.order_id) & (SellerOrder.seller_id == OrderItem.seller_id)
              & (SellerOrder.shop_id == OrderItem.shop_id))
        .join(Payment, Payment.order_id == Order.id)
        .where(*product_filters)
        .group_by(OrderItem.product_id, OrderItem.product_name).order_by(func.sum(OrderItem.line_total).desc()).limit(20)).all()
    all_time = seller_finance_service.seller_summary(db, seller)
    response.headers["Cache-Control"] = "no-store"
    return {"data_mode": settings.commercial_data_mode, "timezone": "Asia/Ho_Chi_Minh", "from": start.isoformat(),
        "to_exclusive": end.isoformat(), "bucket": bucket, "shop_id": shop_id,
        "summary": {**summary, "products_sold": int(products_sold or 0)},
        "wallet": {**all_time, "funding_excluded_from_revenue_vnd": str(history or 0)},
        "trends": [{key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()} for row in sorted(trends.values(), key=lambda item: item["date"])],
        "top_products": [{"product_id": pid, "product_name": name, "units": int(units), "sales_vnd": str(amount)} for pid, name, units, amount in products],
        "shops": [{"shop_id": sid, "shop_name": name} for sid, name in db.execute(select(Shop.id, Shop.name).where(Shop.seller_id == seller.id).order_by(Shop.name))],
        "rows": rows}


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
