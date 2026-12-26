"""Order-bound payOS pilot. Inventory and vouchers are reserved by checkout only."""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app import commercial_runtime
from app.models import Order, OrderItem, Payment, SellerOrder
from app.railway_staging import verify_environment
from app.services.delivery_job_status import ROUTING_REVIEW
from app.services import dispatch_cutoff, limited_payos, loyalty_checkout, minimum_order_payable
from app.services.delivery_service import delivery_sla_window
from app.services.driver_service import ensure_delivery_job
from app.services.payment_attempts import (
    bind_payos_link, create_payos_attempt, payos_attempt, payos_review_required, payos_routing_quote, payos_routing_schema_exists,
    payos_schema_exists, record_observation, record_payos_receipt,
)
from app.services.payment_providers import PaymentIntent, PaymentObservation, PaymentProtocolError, PaymentStatus
from app.services.payos import PayOSCheckout, PayOSUnavailable, valid_frontend_origin
from app.services.payos_description import ORDER_PREFIX, payment_description, payment_lookup_fields
from app.services.routing_location_service import verified_payos_route


LINK_LIFETIME = timedelta(minutes=10)
BUSINESS_TZ = timezone(timedelta(hours=7))


def reconciliation_available() -> bool:
    # The isolated pilot requires the fixture simulator. Runtime credentials
    # cannot turn the default provider transport into a TEST adapter.
    if settings.payos_isolated_pilot_test_enabled:
        return False
    if ((not settings.commercial_live and settings.app_env != 'production') or not settings.payos_reconciliation_enabled
            or not all(secret.get_secret_value().strip() for secret in
                       (settings.payos_client_id, settings.payos_api_key, settings.payos_checksum_key))):
        return False
    try:
        if settings.commercial_live:
            if settings.commercial_runtime_platform == "SELF_HOSTED":
                commercial_runtime.verify_deployment(settings)
            else:
                commercial_runtime.verify_environment(reuse_staging=settings.commercial_railway_reuse_staging)
        else:
            verify_environment()
    except RuntimeError:
        return False
    return True


def isolated_pilot_enabled() -> bool:
    return bool(
        settings.commercial_live and settings.commercial_data_mode == 'TEST'
        and settings.payos_isolated_pilot_test_enabled
        and settings.commercial_operational_guard_enabled
        and settings.commercial_checkout_enabled
        and settings.payos_enabled and settings.payos_reconciliation_enabled
        and not settings.commercial_public_payos_enabled and not settings.payos_payout_enabled
        and not settings.commercial_payos_wallet_funding_enabled
        and not settings.commercial_payos_seller_funding_enabled
        and not settings.financial_ledger_w03_test_enabled and not settings.payment_policy_test_enabled
        and settings.payos_verified_min_order_vnd == settings.commercial_payos_max_order_vnd == 2000
        and settings.commercial_cod_after_order_id is not None
        and bool(settings.payos_pilot_customer_ids) and bool(settings.payos_pilot_sku_ids)
        and not settings.recovery_mode and not settings.demo_read_only
    )


def isolated_pilot_database(db: Session) -> bool:
    if not isolated_pilot_enabled() or db.get_bind().dialect.name != 'postgresql':
        return False
    if db.scalar(text("SELECT to_regclass('public.commercial_provenance')")) is None:
        return False
    return bool(db.scalar(text(
        "SELECT count(*)=1 AND bool_and(data_mode='TEST') FROM public.commercial_provenance"
    )))


def isolated_pilot_checkout_allowed(db: Session, customer_id: int, method: str) -> bool:
    return (
        method == 'PAYOS'
        and customer_id in settings.payos_pilot_customer_ids
        and settings.commercial_checkout_available_for(customer_id)
        and isolated_pilot_database(db)
    )


def lock_pilot_slot(db: Session) -> None:
    # The fresh slot check following this lock must see the winner's committed row.
    if db.scalar(text('SHOW transaction_isolation')) != 'read committed':
        from fastapi import HTTPException
        raise HTTPException(503, 'PAYOS_PILOT_REQUIRES_READ_COMMITTED')
    # Keep the existing singleton lock identity across pricing revisions.
    db.execute(text('SELECT pg_advisory_xact_lock(414914059, 2000)'))


def pilot_slot_used(db: Session) -> bool:
    if not isolated_pilot_enabled() or db.get_bind().dialect.name != 'postgresql':
        return False
    floor = settings.commercial_cod_after_order_id
    if floor is None:
        return True
    from sqlalchemy import text
    return bool(db.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM public.orders o
            JOIN public.payments p ON p.order_id = o.id
            JOIN public.commercial_order_origin x ON x.order_id = o.id
            WHERE o.id > :floor
              AND p.method = 'PAYOS'
              AND x.data_mode = 'TEST'
              AND x.source = 'TEST'
              AND x.money_version = 1
        )
    """), {'floor': floor}))


def isolated_pilot_order_allowed(db: Session, order) -> bool:
    return order is not None and isolated_pilot_order_id_allowed(db, order.id)


def isolated_pilot_order_id_allowed(db: Session, order_id: int) -> bool:
    if order_id is None or not isolated_pilot_database(db) or order_id <= settings.commercial_cod_after_order_id:
        return False
    origin = text("""EXISTS (
        SELECT 1 FROM public.commercial_order_origin x
        WHERE x.order_id = orders.id AND x.data_mode='TEST' AND x.source='TEST' AND x.money_version=1
    )""")
    items = select(OrderItem.id).where(OrderItem.order_id == order_id)
    unauthorized_item = items.where(
        (OrderItem.variant_id.is_(None)) | (OrderItem.variant_id.not_in(settings.payos_pilot_sku_ids))
    )
    parcels = select(func.count()).select_from(SellerOrder).where(SellerOrder.order_id == order_id).scalar_subquery()
    customer_id = db.scalar(select(Order.customer_id).join(Payment).where(
        Order.id == order_id, Order.total_amount == 2000, Payment.method == 'PAYOS', Payment.amount == 2000,
        Order.customer_id.in_(settings.payos_pilot_customer_ids), origin, items.exists(),
        ~unauthorized_item.exists(), parcels == 1,
    ))
    return customer_id is not None and settings.commercial_checkout_available_for(customer_id)


def guarded_pilot_order_id_allowed(db: Session, order_id: int) -> bool:
    if limited_payos.configured():
        return limited_payos.order_allowed(db, order_id)
    return isolated_pilot_order_id_allowed(db, order_id)


def guarded_pilot_order_allowed(db: Session, order) -> bool:
    return order is not None and guarded_pilot_order_id_allowed(db, order.id)


def checkout_available(db: Session, user_id: int) -> bool:
    if limited_payos.configured():
        return (limited_payos.can_issue() and limited_payos.checkout_customer(db, user_id)
                and not limited_payos.slot_used(db) and limited_payos.merchant_ready()
                and payos_schema_exists(db) and payos_routing_schema_exists(db))
    from app.production_policy import operational_guard
    if operational_guard() and not isolated_pilot_checkout_allowed(db, user_id, 'PAYOS'):
        return False
    public_payos = settings.commercial_live and settings.commercial_public_payos_enabled
    return (settings.payos_enabled and reconciliation_available() and not settings.recovery_mode
            and (not settings.commercial_live or settings.commercial_checkout_available_for(user_id))
            and (public_payos or user_id in settings.payos_pilot_customer_ids)
            and valid_frontend_origin(settings.payos_frontend_origin) and payos_schema_exists(db)
            and payos_routing_schema_exists(db))


def checkout_amount_allowed(amount: Decimal) -> bool:
    cap = settings.commercial_payos_max_order_vnd
    return not settings.commercial_live or (cap is not None and 0 < amount <= cap)


def pilot_sku_allowed(variant_ids) -> bool:
    allowlist = settings.payos_pilot_sku_ids
    if not allowlist:
        return True
    ids = list(variant_ids)
    return bool(ids) and all(vid in allowlist for vid in ids)


def require_pilot_skus(variant_ids) -> None:
    if not pilot_sku_allowed(variant_ids):
        from fastapi import HTTPException
        raise HTTPException(409, "PAYOS_PILOT_SKU_NOT_ALLOWED")


def gateway(order_id: int | None = None) -> PayOSCheckout:
    if settings.payos_isolated_pilot_test_enabled:
        raise PayOSUnavailable('The isolated payOS pilot requires the TEST fixture provider')
    if settings.payos_limited_live_pilot_enabled and not limited_payos.merchant_ready():
        raise PayOSUnavailable('Limited LIVE payOS provider transport is unavailable')
    url = f'{settings.payos_frontend_origin}/orders/{order_id}/payment' if order_id is not None else ''
    return PayOSCheckout(settings.payos_client_id.get_secret_value(), settings.payos_api_key.get_secret_value(),
                         settings.payos_checksum_key.get_secret_value(), url)


def lock_order(db: Session, order_id: int, customer_id: int | None = None):
    query = select(Order).where(Order.id == order_id)
    if customer_id is not None:
        query = query.where(Order.customer_id == customer_id)
    return db.scalar(query.with_for_update())


def slot_start(delivery_date, slot: str) -> datetime:
    try:
        start = time.fromisoformat((slot or '').split('-', 1)[0])
        return datetime.combine(delivery_date, start, BUSINESS_TZ)
    except (TypeError, ValueError, AttributeError):
        raise PaymentProtocolError('Order has no valid delivery slot') from None


def whole_vnd(total: Decimal) -> int:
    if total <= 0 or total != total.to_integral_value():
        raise PaymentProtocolError('payOS requires a positive whole-VND order total')
    return int(total)


def reserve_attempt(db: Session, order):
    minimum = minimum_order_payable.minimum_for("PAYOS")
    if minimum is not None and order.total_amount < minimum:
        raise PaymentProtocolError('Order is below the minimum for a new payOS link')
    now = datetime.now(timezone.utc)
    expires_at = now + LINK_LIFETIME
    if getattr(order,'delivery_type',None)=='EXTERNAL':
        from app.services.external_fulfillment import payment_deadline
        if (order.status!='PENDING_PAYMENT' or not order.payment or order.payment.method!='PAYOS' or order.payment.status!='PENDING'
                or order.payment.amount!=order.total_amount or any(p.status!='PENDING' for p in order.seller_orders)
                or expires_at>=payment_deadline(db,order)):
            raise PaymentProtocolError('Kiện ngoài chưa đủ điều kiện tạo link thanh toán.')
        attempt=create_payos_attempt(db,attempt_id=uuid4(),order_id=order.id,amount=whole_vnd(order.total_amount),expires_at=expires_at)
        payment_description(attempt['reference'],ORDER_PREFIX)
        return attempt
    if (order.status != 'PENDING_PAYMENT' or order.payment.status != 'PENDING'
            or len(order.seller_orders) != 1 or order.payment.amount != order.total_amount
            or expires_at >= slot_start(order.requested_delivery_date, order.requested_time_slot)):
        raise PaymentProtocolError('Order is not eligible for a payOS link')
    delivery = order.seller_orders[0].delivery
    if not delivery or dispatch_cutoff.dispatch_closed(delivery) or not verified_payos_route(db, delivery, payos_routing_quote(db, order.id)):
        raise PaymentProtocolError('Order requires verified routing before payOS link creation')
    attempt = create_payos_attempt(db, attempt_id=uuid4(), order_id=order.id,
                                   amount=whole_vnd(order.total_amount), expires_at=expires_at)
    payment_description(attempt['reference'], ORDER_PREFIX)
    return attempt


def intent_of(attempt) -> PaymentIntent:
    return PaymentIntent(attempt['reference'], attempt['provider_request_id'], attempt['amount_vnd'],
                         attempt['provider_link_id'], int(attempt['expires_at'].timestamp()))


def payment_view(db: Session, order, attempt, *, can_create: bool, can_view_link: bool | None = None) -> dict:
    if can_view_link is None:
        can_view_link = can_create
    has_review = bool(attempt and payos_review_required(db, attempt['id']))
    external=getattr(order,'delivery_type',None)=='EXTERNAL'
    now = datetime.now(timezone.utc)
    external_deadline=None
    if external:
        from app.services.external_fulfillment import payment_deadline
        from fastapi import HTTPException
        try:external_deadline=payment_deadline(db,order)
        except HTTPException:external_deadline=now;has_review=True
    pending_order = order.status == 'PENDING_PAYMENT' and order.payment.status == 'PENDING'
    payable = False
    payable_until = None
    status = order.payment_status
    eligible_window = False
    if pending_order:
        deadline = external_deadline if external else slot_start(order.requested_delivery_date, order.requested_time_slot)
        eligible_window = now + LINK_LIFETIME < deadline
        if attempt:
            status = attempt['status']
            if status == 'PENDING':
                payable_until = min(attempt['expires_at'], deadline)
                payable = not has_review and now < payable_until
                if not payable and not has_review:
                    status = 'EXPIRED'
        elif not eligible_window:
            status = 'EXPIRED'
    routing_review = False if external else any(parcel.delivery and parcel.delivery.status == ROUTING_REVIEW for parcel in order.seller_orders)
    dispatch_review = False if external else any(dispatch_cutoff.dispatch_closed(parcel.delivery, now) for parcel in order.seller_orders)
    if dispatch_review:
        payable = False
    minimum = minimum_order_payable.minimum_for("PAYOS")
    exact_amount = minimum_order_payable.exact_payos_pilot_amount()
    pilot_amount_conflict = pending_order and exact_amount is not None and order.total_amount != exact_amount
    can_create_link = (can_create and attempt is None and pending_order and eligible_window and not dispatch_review
                       and not pilot_amount_conflict and (limited_payos.configured() or checkout_amount_allowed(order.total_amount))
                       and pilot_sku_allowed(item.variant_id for item in order.items)
                       and (minimum is None or order.total_amount >= minimum))
    payable = payable and not pilot_amount_conflict
    if can_create_link and not external and len(order.seller_orders) == 1:
        delivery = order.seller_orders[0].delivery
        routing_review = not delivery or not verified_payos_route(
            db, delivery, payos_routing_quote(db, order.id), lock=False
        )
    return {
        'status': 'UNKNOWN' if has_review else status,
        'can_create': can_create_link and (external or len(order.seller_orders) == 1) and not routing_review,
        'checkout_url': attempt['checkout_url'] if payable and can_view_link else None,
        'qr_payload': attempt['qr_payload'] if payable and can_view_link else None,
        **({'expires_at': payable_until} if payable and can_view_link else {}),
        'requires_review': (has_review or routing_review or dispatch_review or (pending_order and status == 'UNKNOWN')
                            or (pilot_amount_conflict and attempt is not None)),
        'routing_review': routing_review,
        **({'pilot_amount_required_vnd': exact_amount} if can_create and pilot_amount_conflict else {}),
        **(payment_lookup_fields(attempt['reference'], ORDER_PREFIX, attempt.get('qr_payload')) if attempt else {}),
    }


def store_hosted_link(db: Session, order, hosted):
    attempt = payos_attempt(db, order.id, lock=True)
    bind_payos_link(db, attempt, hosted.provider_link_id, hosted.url, hosted.qr_payload)
    if attempt['status'] == 'UNKNOWN' and order.status == 'PENDING_PAYMENT':
        record_observation(db, attempt['id'], PaymentObservation(PaymentStatus.PENDING))
    return payos_attempt(db, order.id)


def apply_observation(db: Session, order, attempt, observation):
    from app.commercial_cod import require_finance_closed
    if guarded_pilot_order_allowed(db, order):
        db.info['payos_pilot_mutation_order_id'] = order.id
    else:
        require_finance_closed()
    if observation.provider_link_id:
        bind_payos_link(db, attempt, observation.provider_link_id)
    if observation.status != PaymentStatus.PAID:
        if attempt['status'] in ('PENDING', 'UNKNOWN'):
            terminal_unpaid = observation.status in {PaymentStatus.CANCELLED, PaymentStatus.EXPIRED, PaymentStatus.FAILED}
            if terminal_unpaid and payos_review_required(db, attempt['id']):
                return
            changed = record_observation(db, attempt['id'], observation)
            if (changed and terminal_unpaid and order.status == 'PENDING_PAYMENT'
                    and order.payment and order.payment.method == 'PAYOS' and order.payment.status == 'PENDING'):
                # The provider query verifies zero captured funds. Use the same
                # reservation release as a cancellation, under the locked parent order.
                from app.api.routes import _cancel_locked_order

                status = "FAILED" if observation.status == PaymentStatus.FAILED else "CANCELLED"
                _cancel_locked_order(db, order, None, payment_status=status)
        return

    # The caller has locked the parent order, then the attempt. The receipt and all
    # state changes commit together. Late or conflicting captures stay out of fulfillment.
    payment = order.payment
    parcels = order.seller_orders
    now = datetime.now(timezone.utc)
    external=getattr(order,'delivery_type',None)=='EXTERNAL'
    external_ok=False
    if external:
        from app.services.external_fulfillment import payment_deadline
        from fastapi import HTTPException
        try:external_ok=bool(parcels and all(p.status=='PENDING' for p in parcels) and now<payment_deadline(db,order))
        except HTTPException:pass
    on_time = (order.status == 'PENDING_PAYMENT' and now < attempt['expires_at']
               and (external_ok if external else now < slot_start(order.requested_delivery_date, order.requested_time_slot)))
    applicable = bool(payment and payment.method == 'PAYOS' and payment.status == 'PENDING'
                      and attempt['status'] in ('PENDING', 'UNKNOWN') and on_time
                      and payment.amount == order.total_amount == attempt['amount_vnd']
                      and (external_ok if external else len(parcels)==1 and parcels[0].status=='PENDING' and parcels[0].delivery
                           and not dispatch_cutoff.dispatch_closed(parcels[0].delivery,now))
                      and not payos_review_required(db, attempt['id']))
    if not record_payos_receipt(db, attempt, observation.transaction_id, 'APPLIED' if applicable else 'REVIEW'):
        return
    if not applicable:
        return

    record_observation(db, attempt['id'], observation)
    confirmed_at = now.replace(tzinfo=None)
    payment.status = order.payment_status = 'PAID'
    if external:
        from app.services import merchant_sla
        payment.paid_at=order.confirmed_at=confirmed_at;payment.transaction_code=f'PAYOS-{attempt["reference"]}';order.status='CONFIRMED'
        for parcel in parcels:
            loyalty_checkout.close_parcel(db,order,parcel.id,capture=True)
            parcel.status='CONFIRMED';merchant_sla.activate(parcel,None,confirmed_at)
        return
    loyalty_checkout.close_parcel(db, order, parcels[0].id, capture=True)
    payment.paid_at = order.confirmed_at = confirmed_at
    payment.transaction_code = f'PAYOS-{attempt["reference"]}'
    order.status = parcels[0].status = 'CONFIRMED'
    delivery = parcels[0].delivery
    from app.services import merchant_sla
    merchant_sla.activate(parcels[0],delivery,confirmed_at)
    delivery.sla_started_at, delivery.sla_deadline_at = delivery_sla_window(
        confirmed_at, delivery.delivery_type, commercial_live=settings.commercial_live,
        delivery_date=order.requested_delivery_date, time_slot=order.requested_time_slot,
    )
    proof = payos_routing_quote(db, order.id)
    if not verified_payos_route(db, delivery, proof):
        delivery.status = ROUTING_REVIEW
        ensure_delivery_job(db, delivery, order.customer_id, enroll_cutoff=dispatch_cutoff.enrolled(order))
        return
    delivery.status = 'WAITING_FOR_DRIVER' if delivery.delivery_type in ('FAST', 'EXPRESS') else 'SCHEDULED'
    ensure_delivery_job(db, delivery, order.customer_id, pickup_revision=proof['pickup_revision'],
                        destination_revision=proof['destination_revision'], routing_address_id=proof['address_id'],
                        enroll_cutoff=dispatch_cutoff.enrolled(order))
