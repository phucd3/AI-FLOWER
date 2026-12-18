"""Public purchased units, independent of seller settlement timing.

Only delivered line receipts + captured money + LIVE provenance establish a
sale. Historical records are eligible without enrolling them in a write cohort.
Unattributed goods returns/unknown proof never manufacture quantities; callers
receive an evidence state alongside the independently verified lower bound.
"""
from sqlalchemy import BigInteger, Integer, Numeric, String, and_, case, cast, column, false, func, inspect, literal, or_, select, table, union_all
from sqlalchemy.orm import aliased
from app.config import settings
from app.models import (Delivery, DeliveryEvent, DeliveryJob, FinancialCase, Order, OrderItem, Payment,
                        ProductVariant, Seller, DriverProfile, SellerOrder, User, Wallet, WalletTransaction)
from app.services.refund_reporting import has_returned_item_units

class SalesMap(dict):
    def __init__(self):
        super().__init__(); self.uncertain=set()
    def evidence(self, identity):
        if identity in self.uncertain: return 'PARTIAL' if self.get(identity,0)>0 else 'UNAVAILABLE'
        return 'VERIFIED' if self.get(identity,0)>0 else 'NONE'

def sales_view(values, identity):
    if values is None: return {'sold_quantity':None,'sold_quantity_status':None}
    state=values.evidence(identity) if isinstance(values,SalesMap) else 'VERIFIED'
    return {'sold_quantity':None if state=='UNAVAILABLE' else values.get(identity,0),'sold_quantity_status':state}

def _tables(db):
    key='catalog_sales_schema_tables'
    if key not in db.info: db.info[key]=set(inspect(db.get_bind()).get_table_names())
    return db.info[key]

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


def _captured_payment(db):
    # New COD is server-recorded under immutable origin. Old prepaid purchases
    # need the original collection evidence, never a seller settlement proxy.
    report=aliased(DeliveryEvent);review=aliased(DeliveryEvent)
    if db.get_bind().dialect.name=='sqlite':
        strict_bool=func.json_type(review.metadata_json,'$.approved')=='true'
    else:
        from sqlalchemy.dialects.postgresql import JSONB
        strict_bool=and_(func.jsonb_typeof(cast(review.metadata_json,JSONB)['approved'])=='boolean',
            review.metadata_json['approved'].as_string()=='true')
    decision=select(review.delivery_job_id.label('job_id'),_evidence_integer(review.metadata_json['report_event_id']).label('report_id'),
        strict_bool.label('approved'),review.actor_user_id.label('actor_id'),review.delivery_id.label('delivery_id'),
        func.row_number().over(partition_by=(review.delivery_job_id,_evidence_integer(review.metadata_json['report_event_id'])),order_by=review.id.desc()).label('sequence')
        ).where(review.event_type=='COD_COLLECTION_REVIEWED').subquery()
    amount_text=report.metadata_json['amount'].as_string().cast(String)
    safe_amount=case((amount_text.regexp_match(r'^[0-9]{1,15}([.]0+)?$'),amount_text.cast(Numeric(18,2))))
    reviewer=aliased(User);maker=aliased(User)
    driver_maker=select(DriverProfile.id).where(DriverProfile.id==DeliveryJob.driver_id,DriverProfile.user_id==report.actor_user_id).correlate(DeliveryJob,report).exists()
    seller_maker=select(Seller.id).where(Seller.id==SellerOrder.seller_id,Seller.user_id==report.actor_user_id).correlate(SellerOrder,report).exists()
    kind=report.metadata_json['kind'].as_string()
    valid_maker=or_(and_(kind=='DRIVER_COLLECTION',driver_maker,maker.role=='DRIVER'),
        and_(or_(kind.is_(None),kind=='LEGACY_COLLECTION'),seller_maker,maker.role=='SELLER'))
    collected=select(func.sum(safe_amount)).select_from(report).join(decision,and_(decision.c.job_id==report.delivery_job_id,
        decision.c.report_id==report.id,decision.c.sequence==1,decision.c.approved.is_(True))).join(reviewer,reviewer.id==decision.c.actor_id).join(maker,maker.id==report.actor_user_id).where(
        reviewer.role=='ADMIN',valid_maker,decision.c.delivery_id==Delivery.id,report.delivery_id==Delivery.id,
        report.delivery_job_id==DeliveryJob.id,report.event_type=='COD_COLLECTION_REPORTED',
        report.metadata_json['outcome'].as_string()=='COLLECTED',
        _evidence_integer(report.metadata_json['seller_order_id'])==SellerOrder.id).correlate(DeliveryJob,SellerOrder,Delivery).scalar_subquery()
    cod=and_(Payment.method=='COD',collected==SellerOrder.subtotal+Delivery.delivery_fee)
    wallet=aliased(Wallet);ledger=aliased(WalletTransaction)
    wallet_paid=select(ledger.id).join(wallet,wallet.id==ledger.wallet_id).where(
        ledger.tx_type=='PAYMENT',ledger.status=='COMPLETED',ledger.amount==Payment.amount,
        ledger.reference_id==Order.id.cast(String),wallet.user_id==Order.customer_id,
        wallet.currency=='VND').exists()
    payos_paid=false()
    if {'external_payment_attempts','external_payment_receipts'} <= _tables(db):
        attempt=table('external_payment_attempts',column('id'),column('order_id',Integer),column('provider',String),
            column('status',String),column('amount_vnd',BigInteger),column('reference',String),
            column('provider_link_id',String),column('provider_transaction_id',String))
        receipt=table('external_payment_receipts',column('attempt_id'),column('provider',String),
            column('transaction_id',String),column('amount_vnd',BigInteger),column('disposition',String))
        payos_paid=select(attempt.c.id).join(receipt,receipt.c.attempt_id==attempt.c.id).where(
            attempt.c.order_id==Order.id,attempt.c.provider=='PAYOS',attempt.c.status=='PAID',
            attempt.c.amount_vnd==Payment.amount,func.length(func.trim(attempt.c.provider_link_id))>0,
            Payment.transaction_code==literal('PAYOS-')+attempt.c.reference,
            receipt.c.provider=='PAYOS',receipt.c.disposition=='APPLIED',
            receipt.c.amount_vnd==attempt.c.amount_vnd,
            receipt.c.transaction_id==attempt.c.provider_transaction_id).exists()
    return or_(cod,and_(Payment.method=='PAYOS',payos_paid),and_(Payment.method=='WALLET',wallet_paid))

def _origin(db, *, uncertain=False):
    if not settings.commercial_live:return literal(True)
    if 'commercial_order_origin' not in _tables(db):return literal(uncertain)
    origin=table('commercial_order_origin',column('order_id',Integer),column('data_mode',String),column('source',String),column('money_version',Integer))
    sources=('TEST',) if settings.commercial_data_mode=='TEST' else ('LIVE_OWNER_PILOT','LIVE_CUSTOMER','LIVE_UNATTRIBUTED')
    valid=select(origin.c.order_id).where(origin.c.order_id==Order.id,origin.c.data_mode==settings.commercial_data_mode,origin.c.source.in_(sources))
    if not uncertain:valid=valid.where(or_(origin.c.money_version==1,origin.c.money_version.is_(None)))
    proof=valid.exists()
    return or_(proof,~select(origin.c.order_id).where(origin.c.order_id==Order.id).exists()) if uncertain else proof

def _base_lines():
    return (select(OrderItem.id,OrderItem.product_id,OrderItem.variant_id,OrderItem.quantity)
        .select_from(OrderItem).join(SellerOrder,and_(SellerOrder.order_id==OrderItem.order_id,
            SellerOrder.shop_id==OrderItem.shop_id,SellerOrder.seller_id==OrderItem.seller_id))
        .join(Order,Order.id==OrderItem.order_id).join(Payment,Payment.order_id==Order.id)
        .where(Order.status=='DELIVERED',SellerOrder.status=='DELIVERED',OrderItem.quantity>0,
               Payment.method.in_(('COD','PAYOS','WALLET')),
               Payment.status.in_(('PAID','PARTIALLY_REFUNDED'))))


def _completed_history_lines():
    """Find fulfilment history even when its payment/parcel proof is missing.

    These rows never add sold units. They prevent incomplete delivered history
    (including absent or conflicting payment records) from becoming a verified
    zero merely because it failed the stricter sale-proof join above.
    """
    delivered = select(Delivery.id).outerjoin(DeliveryJob, DeliveryJob.delivery_id==Delivery.id).where(
        Delivery.seller_order_id==SellerOrder.id,
        or_(Delivery.status=='DELIVERED', DeliveryJob.status=='DELIVERED',
            DeliveryJob.delivered_at.is_not(None))).exists()
    return (select(OrderItem.id,OrderItem.product_id,OrderItem.variant_id,OrderItem.quantity)
        .select_from(OrderItem).join(Order,Order.id==OrderItem.order_id)
        .outerjoin(SellerOrder,and_(SellerOrder.order_id==OrderItem.order_id,
            SellerOrder.shop_id==OrderItem.shop_id,SellerOrder.seller_id==OrderItem.seller_id))
        .where(OrderItem.quantity>0,
               ~and_(Order.status.in_(('FAILED','CANCELLED')),
                     or_(SellerOrder.id.is_(None),SellerOrder.status.in_(('FAILED','CANCELLED')))),
               or_(Order.status=='DELIVERED',SellerOrder.status=='DELIVERED',delivered)))

def _verified_lines(db,product_ids=None):
    refund_goods=FinancialCase.details['goods'].as_string().cast(String)
    zero_goods=refund_goods.regexp_match(r'^[+-]?0+([.]0+)?([eE][+-]?[0-9]+)?$')
    if db.get_bind().dialect.name=='sqlite':
        zero_goods=and_(func.json_type(FinancialCase.details,'$.goods').in_(('integer','real','text')),zero_goods)
    uncertain_return=select(FinancialCase.id).where(FinancialCase.parcel_id==SellerOrder.id,
        and_(FinancialCase.kind=='REFUND',FinancialCase.status.in_(('PENDING','APPLIED')),
            or_(refund_goods.is_(None),~zero_goods,
                and_(FinancialCase.status=='APPLIED',has_returned_item_units(db))))).exists()
    refunded_parcel=aliased(SellerOrder)
    attributed=select(FinancialCase.id).join(refunded_parcel,refunded_parcel.id==FinancialCase.parcel_id).where(
        refunded_parcel.order_id==Order.id,FinancialCase.kind=='REFUND',FinancialCase.status=='APPLIED').exists()
    receipts=_verified_receipts()
    query=(_base_lines().join(ProductVariant,and_(ProductVariant.id==OrderItem.variant_id,ProductVariant.product_id==OrderItem.product_id))
        .join(Delivery,and_(Delivery.seller_order_id==SellerOrder.id,Delivery.shop_id==SellerOrder.shop_id))
        .join(DeliveryJob,DeliveryJob.delivery_id==Delivery.id)
        .join(receipts,and_(receipts.c.job_id==DeliveryJob.id,receipts.c.item_id==OrderItem.id,
            receipts.c.quantity==OrderItem.quantity))
        .where(Delivery.status=='DELIVERED',DeliveryJob.status=='DELIVERED',DeliveryJob.delivered_at.is_not(None),
            Payment.paid_at.is_not(None),Payment.amount>0,Payment.amount==Order.total_amount,
            Order.payment_status==Payment.status,func.length(func.trim(Payment.transaction_code))>0,
            or_(Payment.status=='PAID',attributed),~uncertain_return,_captured_payment(db),_origin(db)))
    if product_ids is not None:query=query.where(OrderItem.product_id.in_(product_ids))
    return query

def verified_units_query(db, *, product_ids=None, by_variant=False):
    lines=_verified_lines(db,product_ids).subquery();columns=[lines.c.product_id]
    if by_variant:columns.append(lines.c.variant_id)
    return select(*columns,func.sum(lines.c.quantity).label('sold_quantity')).group_by(*columns)

def verified_sales_projection(db,product_ids=None,*,by_variant=True):
    lines=_verified_lines(db,product_ids).cte('verified_sales_lines')
    # This state is deliberately independent of reviews and of seller settlement.
    # Unknown line attribution is omitted, not converted from a refund amount.
    missing=_completed_history_lines().where(_origin(db,uncertain=True),~OrderItem.id.in_(select(lines.c.id)))
    if product_ids is not None:missing=missing.where(OrderItem.product_id.in_(product_ids))
    combined=union_all(
        select(lines.c.product_id,lines.c.variant_id,lines.c.quantity,literal(0).label('uncertain')),
        missing.with_only_columns(OrderItem.product_id,OrderItem.variant_id,literal(0),literal(1)),
    ).subquery()
    columns=[combined.c.product_id]
    if by_variant:columns.append(combined.c.variant_id)
    return select(*columns,func.sum(combined.c.quantity).label('sold_quantity'),
        func.max(combined.c.uncertain).label('uncertain')).group_by(*columns).subquery()


def verified_quantities(db,product_ids):
    ids=list(dict.fromkeys(product_ids));products,variants=SalesMap(),SalesMap()
    if not ids:return products,variants
    for pid,vid,quantity,uncertain in db.execute(select(verified_sales_projection(db,ids))):
        units=int(quantity)
        if units:products[pid]=products.get(pid,0)+units;variants[vid]=variants.get(vid,0)+units
        if uncertain:products.uncertain.add(pid);variants.uncertain.add(vid)
    return products,variants
