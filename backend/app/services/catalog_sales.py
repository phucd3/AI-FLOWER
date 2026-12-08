"""Public, verified units sold; never infer units from a refunded amount.

A sale is complete only after delivery, captured payment and Financial Admin
settlement agree. Parcel-level goods refunds do not identify which line/variant
was returned, so that parcel's units stay outside this verified count. A pure
freight refund does not change goods quantities. The query is one aggregate,
not one receipt/settlement query per card.
"""
from datetime import timezone

from sqlalchemy import BigInteger, Integer, String, and_, case, column, false, func, inspect, or_, select, table
from sqlalchemy.orm import aliased

from app.config import settings
from app.models import (Delivery, DeliveryEvent, DeliveryJob, FinancialCase, Order, OrderItem, Payment, ProductVariant,
                        Seller, SellerOrder, SellerSettlement, User, Wallet, WalletTransaction)


def _evidence_integer(field):
    value = field.as_string().cast(String)
    return case((value.regexp_match(r'^[0-9]{1,10}$'), value.cast(BigInteger)))


def _verified_receipts():
    """Fold latest buyer/admin quantity decisions per immutable handoff in SQL.

    Corrections change occurrence time only, never the verified quantity. The
    join remains one row per line/job, so multiple handoffs cannot multiply units.
    """
    metadata = DeliveryEvent.metadata_json
    handoff_id = _evidence_integer(metadata['handoff_id'])
    decisions = select(
        DeliveryEvent.delivery_job_id.label('job_id'), handoff_id.label('handoff_id'),
        metadata['status'].as_string().label('status'),
        _evidence_integer(metadata['verified_quantity']).label('quantity'),
        metadata['effective_at'].as_string().label('effective_at'),
        func.row_number().over(partition_by=(DeliveryEvent.delivery_job_id, handoff_id),
                               order_by=DeliveryEvent.id.desc()).label('sequence'),
    ).where(DeliveryEvent.event_type.in_(('RECEIPT_BUYER_CONFIRM', 'RECEIPT_ADMIN_RESOLVE'))).subquery()
    handoff = aliased(DeliveryEvent)
    item_id = _evidence_integer(handoff.metadata_json['order_item_id'])
    return select(
        decisions.c.job_id, item_id.label('item_id'),
        func.sum(decisions.c.quantity).label('quantity'),
    ).join(handoff, and_(handoff.id == decisions.c.handoff_id,
                        handoff.delivery_job_id == decisions.c.job_id,
                        handoff.event_type == 'RECEIPT_DRIVER_HANDOFF')).where(
        decisions.c.sequence == 1, decisions.c.status == 'VERIFIED', decisions.c.quantity > 0,
        decisions.c.quantity <= _evidence_integer(handoff.metadata_json['quantity']),
        func.length(func.trim(decisions.c.effective_at)) > 0,
    ).group_by(decisions.c.job_id, item_id).subquery()


def verified_units_query(db, *, product_ids=None, by_variant=False):
    reviewer = aliased(User)
    ledger = aliased(WalletTransaction)
    wallet = aliased(Wallet)
    refund_goods = FinancialCase.details['goods'].as_string().cast(String)
    # The financial contract serializes nonnegative Decimal values. Only a
    # demonstrably zero goods component is safe; absent/malformed is unknown.
    zero_goods = refund_goods.regexp_match(r'^[+-]?0+([.]0+)?([eE][+-]?[0-9]+)?$')
    if db.get_bind().dialect.name == 'sqlite':
        zero_goods = and_(func.json_type(FinancialCase.details, '$.goods').in_(('integer', 'real', 'text')), zero_goods)
    unresolved = select(FinancialCase.id).where(
        FinancialCase.parcel_id == SellerOrder.id,
        or_(FinancialCase.status == 'PENDING', and_(
            FinancialCase.kind == 'REFUND', FinancialCase.status == 'APPLIED',
            or_(refund_goods.is_(None), ~zero_goods),
        )),
    ).exists()
    valid_credit = or_(
        and_(SellerSettlement.credit == 0, SellerSettlement.ledger_id.is_(None)),
        and_(SellerSettlement.credit > 0, ledger.status == 'COMPLETED',
             ledger.tx_type == 'SELLER_SETTLEMENT', ledger.amount == SellerSettlement.credit,
             ledger.reference_id == SellerOrder.id.cast(String), wallet.user_id == Seller.user_id),
    )
    refunded_parcel = aliased(SellerOrder)
    attributed_refund = select(FinancialCase.id).join(
        refunded_parcel, refunded_parcel.id == FinancialCase.parcel_id,
    ).where(refunded_parcel.order_id == Order.id, FinancialCase.kind == 'REFUND',
            FinancialCase.status == 'APPLIED').exists()
    columns = [OrderItem.product_id]
    if by_variant:
        columns.append(OrderItem.variant_id)
    receipts = _verified_receipts()
    query = (select(*columns, func.sum(OrderItem.quantity).label('sold_quantity'))
        .select_from(OrderItem)
        .join(ProductVariant, and_(ProductVariant.id == OrderItem.variant_id,
                                  ProductVariant.product_id == OrderItem.product_id))
        .join(SellerOrder, and_(SellerOrder.order_id == OrderItem.order_id,
                              SellerOrder.shop_id == OrderItem.shop_id,
                              SellerOrder.seller_id == OrderItem.seller_id))
        .join(Order, Order.id == OrderItem.order_id)
        .join(Payment, Payment.order_id == Order.id)
        .join(Delivery, Delivery.seller_order_id == SellerOrder.id)
        .join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
        .join(receipts, and_(receipts.c.job_id == DeliveryJob.id,
                             receipts.c.item_id == OrderItem.id, receipts.c.quantity == OrderItem.quantity))
        .join(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
        .join(reviewer, reviewer.id == SellerSettlement.reviewed_by)
        .join(Seller, Seller.id == SellerOrder.seller_id)
        .outerjoin(ledger, ledger.id == SellerSettlement.ledger_id)
        .outerjoin(wallet, wallet.id == ledger.wallet_id)
        .where(Order.status == 'DELIVERED', SellerOrder.status == 'DELIVERED',
               Delivery.status == 'DELIVERED', DeliveryJob.status == 'DELIVERED',
               DeliveryJob.delivered_at.is_not(None), OrderItem.quantity > 0,
               Payment.method.in_(('COD', 'PAYOS', 'WALLET')),
               Payment.status.in_(('PAID', 'PARTIALLY_REFUNDED')),
               or_(Payment.status == 'PAID', attributed_refund),
               Order.payment_status == Payment.status, Payment.paid_at.is_not(None),
               func.length(func.trim(Payment.transaction_code)) > 0,
               Payment.amount > 0, Payment.amount == Order.total_amount, reviewer.role == 'ADMIN',
               func.length(func.trim(SellerSettlement.evidence_ref)) > 0,
               SellerSettlement.goods > 0, SellerSettlement.goods == SellerOrder.subtotal,
               Delivery.shop_id == SellerOrder.shop_id,
               SellerSettlement.shipping_charge == Delivery.delivery_fee,
               SellerSettlement.custody.in_(('DIRECT', 'PLATFORM')), valid_credit, ~unresolved)
        .group_by(*columns))
    if product_ids is not None:
        query = query.where(OrderItem.product_id.in_(product_ids))
    if settings.commercial_live:
        if db.get_bind().dialect.name == 'sqlite' and not inspect(db.get_bind()).has_table('commercial_order_origin'):
            # Old SQLite-only unit fixtures do not have the Commercial migration
            # tables. Their absence can never manufacture verified LIVE sales.
            return query.where(false())
        origin = table('commercial_order_origin', column('order_id', Integer), column('data_mode', String),
                       column('source', String), column('money_version', Integer))
        sources = ('TEST',) if settings.commercial_data_mode == 'TEST' else ('LIVE_OWNER_PILOT', 'LIVE_CUSTOMER')
        query = query.where(select(origin.c.order_id).where(
            origin.c.order_id == Order.id, origin.c.data_mode == settings.commercial_data_mode,
            origin.c.source.in_(sources), origin.c.money_version == 1,
        ).exists())
        if settings.commercial_operational_guard_enabled:
            start, floor = settings.commercial_cod_new_orders_from, settings.commercial_cod_after_order_id
            if start is None or floor is None:
                return query.where(false())
            start = start.astimezone(timezone.utc).replace(tzinfo=None)
            query = query.where(Order.id > floor, Order.created_at >= start, Payment.method == 'COD',
                                SellerSettlement.custody == 'DIRECT', SellerSettlement.credit == 0,
                                SellerSettlement.ledger_id.is_(None))
    return query


def verified_quantities(db, product_ids):
    ids = list(dict.fromkeys(product_ids))
    if not ids:
        return {}, {}
    products, variants = {}, {}
    for product_id, variant_id, quantity in db.execute(verified_units_query(db, product_ids=ids, by_variant=True)):
        units = int(quantity)
        products[product_id] = products.get(product_id, 0) + units
        variants[variant_id] = variants.get(variant_id, 0) + units
    return products, variants
