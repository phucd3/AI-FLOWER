"""Repository for the external checkout migration, used within the caller's transaction."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.payment_providers import PaymentObservation, PaymentProtocolError, PaymentStatus
from app.staging_payments_migration import PAYOS_SCHEMA_VERSION


def payos_schema_exists(db: Session) -> bool:
    if db.get_bind().dialect.name != 'postgresql':
        return False
    present = db.execute(text('''
        SELECT to_regclass('public.external_checkout_schema_version') IS NOT NULL
           AND to_regclass('public.external_payment_attempts') IS NOT NULL
           AND to_regclass('public.external_payment_receipts') IS NOT NULL
           AND to_regclass('public.external_payos_order_code') IS NOT NULL
    ''')).scalar_one()
    if not present:
        return False
    version = db.execute(text('SELECT version FROM public.external_checkout_schema_version')).scalar_one_or_none()
    return version == PAYOS_SCHEMA_VERSION


def payos_routing_schema_exists(db: Session) -> bool:
    return db.get_bind().dialect.name == 'postgresql' and db.execute(text(
        "SELECT to_regclass('public.payos_routing_quotes') IS NOT NULL"
    )).scalar_one()


def record_payos_routing_quote(db: Session, order_id, quote_id, shop_id, address_id,
                               pickup_revision, destination_revision) -> None:
    db.execute(text("""
        INSERT INTO public.payos_routing_quotes
            (order_id, quote_id, shop_id, address_id, pickup_revision, destination_revision)
        VALUES (:order_id, :quote_id, :shop_id, :address_id, :pickup_revision, :destination_revision)
    """), dict(order_id=order_id, quote_id=quote_id, shop_id=shop_id, address_id=address_id,
               pickup_revision=pickup_revision, destination_revision=destination_revision))


def payos_routing_quote(db: Session, order_id: int):
    if not payos_routing_schema_exists(db):
        return None
    return db.execute(text("""
        SELECT proof.shop_id, proof.address_id, proof.pickup_revision, proof.destination_revision
        FROM public.payos_routing_quotes AS proof
        JOIN public.delivery_quote_redemptions AS redeemed
          ON redeemed.quote_id = proof.quote_id AND redeemed.order_id = proof.order_id
        WHERE proof.order_id = :order_id
    """), {"order_id": order_id}).mappings().one_or_none()


def payos_attempt(db: Session, order_id: int, *, lock: bool = False):
    query = '''SELECT * FROM public.external_payment_attempts WHERE provider = 'PAYOS' AND order_id = :id
               ORDER BY created_at DESC, id DESC LIMIT 1'''
    return db.execute(text(query + (' FOR UPDATE' if lock else '')), {'id': order_id}).mappings().one_or_none()


def _require_payos_order_write(db: Session, order_id) -> None:
    from app.commercial_cod import guarded, require_finance_closed
    from app.services.payos_orders import isolated_pilot_order_id_allowed

    if guarded() and not isolated_pilot_order_id_allowed(db, order_id):
        require_finance_closed()


def create_payos_attempt(db: Session, *, attempt_id, order_id, amount, expires_at):
    _require_payos_order_write(db, order_id)
    return db.execute(text('''
        INSERT INTO public.external_payment_attempts
            (id, order_id, provider, amount_vnd, status, reference, idempotency_key, provider_request_id, expires_at)
        VALUES (:id, :order_id, 'PAYOS', :amount, 'UNKNOWN', nextval('public.external_payos_order_code')::text,
                :request_id, :request_id, :expires_at)
        RETURNING *
    '''), dict(id=attempt_id, order_id=order_id, amount=amount, expires_at=expires_at,
              request_id=str(attempt_id))).mappings().one()


def payos_attempt_by_code(db: Session, code: str, *, lock: bool = False):
    query = "SELECT * FROM public.external_payment_attempts WHERE provider = 'PAYOS' AND reference = :code"
    return db.execute(text(query + (' FOR UPDATE' if lock else '')), {'code': code}).mappings().one_or_none()


def bind_payos_link(db: Session, attempt, link_id: str, checkout_url=None, qr_payload=None) -> None:
    _require_payos_order_write(db, attempt.get('order_id'))
    if attempt['provider_link_id'] not in (None, link_id):
        raise PaymentProtocolError('Conflicting payOS link ID')
    db.execute(text('''
        UPDATE public.external_payment_attempts
        SET provider_link_id = :link, checkout_url = COALESCE(:url, checkout_url),
            qr_payload = COALESCE(:qr, qr_payload), updated_at = CURRENT_TIMESTAMP
        WHERE id = :id
    '''), dict(id=attempt['id'], link=link_id, url=checkout_url, qr=qr_payload))


def payos_review_required(db: Session, attempt_id) -> bool:
    return db.execute(text('''
        SELECT EXISTS (SELECT 1 FROM public.external_payment_receipts
        WHERE attempt_id = :id AND disposition = 'REVIEW')
    '''), {'id': attempt_id}).scalar_one()


def record_payos_receipt(db: Session, attempt, transaction_id: str, disposition: str,
                         *, amount_vnd: int | None = None) -> bool:
    _require_payos_order_write(db, attempt.get('order_id'))
    from app.services import financial_ledger_w03 as ledger

    amount = attempt['amount_vnd'] if amount_vnd is None else amount_vnd
    ledger.validate_callback_binding(db, transaction_id, attempt['reference'], attempt['provider_link_id'], amount)
    values = dict(id=attempt['id'], transaction_id=transaction_id, amount=amount,
                  disposition=disposition)
    inserted = db.execute(text('''
        INSERT INTO public.external_payment_receipts (provider, transaction_id, attempt_id, amount_vnd, disposition)
        VALUES ('PAYOS', :transaction_id, :id, :amount, :disposition)
        ON CONFLICT (provider, transaction_id) DO NOTHING
        RETURNING attempt_id
    '''), values).scalar_one_or_none()
    if inserted is not None:
        if ledger.active(db):
            owner_id = db.scalar(text("SELECT customer_id FROM public.orders WHERE id=:id"),
                                 {"id":attempt["order_id"]})
            ledger.post(db, "ORDER_COLLECTION" if disposition=="APPLIED" else "ORDER_PAYMENT_REVIEW",
                        transaction_id, "PROVIDER_CLEARING",
                        "ORDER_CLEARING" if disposition=="APPLIED" else "REVIEW_PAYABLE", amount,
                        subject=owner_id,order_id=attempt["order_id"])
        return True
    previous = db.execute(text('''
        SELECT attempt_id, amount_vnd FROM public.external_payment_receipts
        WHERE provider = 'PAYOS' AND transaction_id = :transaction_id
    '''), values).one()
    if previous.attempt_id != attempt['id'] or previous.amount_vnd != values['amount']:
        raise PaymentProtocolError('payOS receipt conflicts with a recorded transaction')
    return False


def record_observation(db: Session, attempt_id, observation: PaymentObservation) -> bool:
    """Record a verified result in the caller's transaction. True means a state transition."""
    from app.commercial_cod import guarded
    if guarded():
        order_id = db.scalar(text("""
            SELECT order_id FROM public.external_payment_attempts WHERE id=:id AND provider='PAYOS'
        """), {'id': attempt_id})
        _require_payos_order_write(db, order_id)
    state, trans_id = observation.status, observation.transaction_id
    if state == PaymentStatus.PAID:
        if not isinstance(trans_id, str) or not trans_id.strip() or len(trans_id) > 128:
            raise PaymentProtocolError('Paid observation requires a provider transaction ID')
    elif trans_id is not None:
        raise PaymentProtocolError('Only paid observations can claim a provider transaction ID')

    values = {'id': attempt_id, 'state': state.value, 'transaction_id': trans_id}
    changed = db.execute(text('''
        UPDATE public.external_payment_attempts
        SET status = :state, provider_transaction_id = :transaction_id, updated_at = CURRENT_TIMESTAMP
        WHERE id = :id AND status IN ('PENDING', 'UNKNOWN') AND status <> :state
        RETURNING id
    '''), values).scalar_one_or_none()
    if changed is not None:
        return True

    current = db.execute(text('''
        SELECT status, provider_transaction_id FROM public.external_payment_attempts WHERE id = :id FOR UPDATE
    '''), values).one_or_none()
    if current is None:
        raise PaymentProtocolError('Payment attempt does not exist')
    if current.status == state and current.provider_transaction_id == trans_id:
        return False
    if state in (PaymentStatus.PENDING, PaymentStatus.UNKNOWN):
        return False  # Late nonterminal updates cannot undo a final result.
    raise PaymentProtocolError('Conflicting final payment result requires reconciliation')
