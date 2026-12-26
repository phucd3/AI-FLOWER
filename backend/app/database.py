from contextvars import ContextVar

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from app.config import settings

class Base(DeclarativeBase):
    pass

connect_args = {"check_same_thread": False} if "sqlite" in settings.database_url else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=connect_args)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
demo_read_transaction = ContextVar("demo_read_transaction", default=False)


def set_read_only(_session, _transaction, connection):
    if settings.commercial_live and (settings.commercial_operational_guard_enabled
                                     or settings.live_standalone_image_search_available):
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    else:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")

def get_db():
    db = SessionLocal()
    try:
        if demo_read_transaction.get():
            # Limit request data sessions only. The ingress security and session
            # rate counters use their own transactions.
            event.listen(db, "after_begin", set_read_only)
        yield db
    finally:
        db.close()


@event.listens_for(Session, 'before_flush')
def protect_cod_scope_identity(db, _context, _instances):
    from app import commercial_cod
    if not commercial_cod.guarded():
        return
    from fastapi import HTTPException
    from sqlalchemy import inspect
    from app.models import Order, Payment
    for row in db.dirty:
        fields = ('id', 'created_at', 'customer_id') if isinstance(row, Order) else ('id', 'order_id', 'method') if isinstance(row, Payment) else ()
        state = inspect(row)
        if any(state.attrs[field].history.has_changes() for field in fields):
            raise HTTPException(409, 'Không được đổi danh tính, thời gian hoặc phương thức của hồ sơ COD.')

    from app.models import (Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverEarning,
                            FinancialCase, OrderItem, SellerOrder, Wallet, WalletTransaction)
    from sqlalchemy import select

    pilot_order_ids = {value for key in ('payos_pilot_creating_order_id', 'payos_pilot_mutation_order_id')
                       if (value := db.info.get(key)) is not None}

    def require_guarded_order(order_id, *, fulfillment=False):
        if order_id not in pilot_order_ids:
            if fulfillment:
                commercial_cod.require_fulfillment_order(db, order_id)
            else:
                commercial_cod.require_order(db, order_id)

    for row in set(db.new) | set(db.dirty) | set(db.deleted):
        state = inspect(row)
        if state.persistent:
            # Parent identity cannot be changed to move old records into the cohort.
            keys = {'id', 'order_id', 'seller_order_id', 'delivery_id', 'delivery_job_id',
                    'driver_id', 'shop_id', 'seller_id', 'variant_id', 'product_id', 'wallet_id'}
            changed_key = any(state.attrs[k].history.has_changes() for k in keys if k in state.attrs)
            changed_parent = any(state.attrs[r.key].history.has_changes()
                                 for r in state.mapper.relationships
                                 if r.direction.name == 'MANYTOONE')
            if changed_key or changed_parent:
                # Job reassignment is an existing authorized operation. Its Driver
                # changes under parent/job/Driver locks; delivery identity cannot move.
                if not isinstance(row, DeliveryJob) or any(state.attrs[k].history.has_changes()
                    for k in ('id','delivery_id')) or state.attrs['delivery'].history.has_changes():
                    raise HTTPException(409, 'Không được chuyển hồ sơ sang đơn, kiện hoặc nguồn khác.')
        if isinstance(row, WalletTransaction) or isinstance(row, FinancialCase):
            commercial_cod.require_finance_closed()
        if isinstance(row, Wallet):
            if row in db.new:
                if row.balance not in (None, 0):
                    commercial_cod.require_finance_closed()
            elif row in db.deleted or any(state.attrs[f].history.has_changes() for f in ('balance','user_id','currency')):
                commercial_cod.require_finance_closed()
        if isinstance(row, Order):
            if row in db.new:
                if all(db.info.get(key) is not row for key in ('cod_checkout_pending_order', 'payos_pilot_pending_order')):
                    raise HTTPException(409, 'Đơn mới phải được tạo qua checkout đã giới hạn.')
            else:
                require_guarded_order(row.id, fulfillment=state.persistent and row not in db.deleted
                                      and not any(attr.key != 'status' and attr.history.has_changes()
                                                  for attr in state.attrs))
        elif isinstance(row, (Payment, OrderItem)):
            require_guarded_order(row.order_id)
        elif isinstance(row, SellerOrder):
            allowed = {'status', 'seller_confirmed_at', 'seller_confirmed_by', 'prepared_at', 'prepared_by'}
            require_guarded_order(row.order_id, fulfillment=state.persistent and row not in db.deleted
                and not any(attr.key not in allowed and attr.history.has_changes() for attr in state.attrs))
        elif isinstance(row, Delivery):
            allowed = {'status', 'job', 'driver_name', 'driver_phone', 'sla_started_at', 'sla_deadline_at',
                       'sla_delivered_at', 'sla_breached'}
            require_guarded_order(commercial_cod.resource_order(db, 'parcel', row.seller_order_id),
                                  fulfillment=state.persistent and row not in db.deleted
                                  and not any(attr.key not in allowed and attr.history.has_changes() for attr in state.attrs))
        elif isinstance(row, DeliveryEvent):
            require_guarded_order(commercial_cod.resource_order(db, 'job', row.delivery_job_id), fulfillment=row in db.new)
        elif isinstance(row, DeliveryPhoto):
            if row in db.new or row in db.deleted:
                commercial_cod.require_fulfillment_resource(db, 'job', row.delivery_job_id)
            else:
                commercial_cod.require_resource(db, 'job', row.delivery_job_id)
        elif isinstance(row, DriverEarning):
            if row in db.new:
                commercial_cod.require_fulfillment_resource(db, 'job', row.delivery_job_id)
            else:
                commercial_cod.require_resource(db, 'job', row.delivery_job_id)
        elif isinstance(row, DeliveryJob):
            parent = db.scalar(select(Delivery.seller_order_id).where(Delivery.id == row.delivery_id))
            require_guarded_order(commercial_cod.resource_order(db, 'parcel', parent), fulfillment=row not in db.deleted)


@event.listens_for(Session, 'before_commit')
def verify_guarded_order_contract(db):
    from app import commercial_cod
    if not commercial_cod.guarded():
        return
    cod_order_ids = db.info.get('cod_creating_orders', ())
    pilot_order_ids = {value for key in ('payos_pilot_creating_order_id', 'payos_pilot_mutation_order_id')
                       if (value := db.info.get(key)) is not None}
    fulfillment_order_id = db.info.get('payos_pilot_fulfillment_order_id')
    if not cod_order_ids and not pilot_order_ids and fulfillment_order_id is None:
        return
    from fastapi import HTTPException
    from app.services.payos_orders import guarded_pilot_order_id_allowed
    db.flush()
    for order_id in cod_order_ids:
        if not commercial_cod.order_allowed(db, order_id, include_creating=False):
            raise HTTPException(409, 'Đơn COD chưa có đủ provenance hoặc phương thức hợp lệ.')
    for order_id in pilot_order_ids:
        if not guarded_pilot_order_id_allowed(db, order_id):
            raise HTTPException(409, 'Đơn payOS nằm ngoài phạm vi pilot.')
    if fulfillment_order_id is not None:
        commercial_cod.require_fulfillment_order(db, fulfillment_order_id)


@event.listens_for(Session, 'after_transaction_end')
def clear_guarded_order_scope(db, transaction):
    if transaction.parent is None:
        db.info.pop('cod_checkout_pending_order', None)
        db.info.pop('cod_creating_orders', None)
        db.info.pop('payos_pilot_pending_order', None)
        db.info.pop('payos_pilot_creating_order_id', None)
        db.info.pop('payos_pilot_mutation_order_id', None)
        db.info.pop('payos_pilot_cancel_order_id', None)
        db.info.pop('payos_pilot_fulfillment_order_id', None)
