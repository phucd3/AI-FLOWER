"""Prepaid delivery credits and manually reconciled Driver withdrawals."""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services import cod_failed_advance, payment_policy, seller_finance_service as finance


MINIMUM_VND = 50_000


def schema_exists(db):
    return ((settings.commercial_live or (settings.financial_ledger_w03_test_enabled and payment_policy.test_database(db)))
            and db.get_bind().dialect.name == 'postgresql'
            and db.scalar(text("SELECT to_regclass('public.driver_wallet_credits') IS NOT NULL")))


def credit_prepaid_delivery(db, earning_id):
    from app import commercial_cod
    from app.services import limited_payos

    order_id = None
    if commercial_cod.guarded():
        order_id = db.info.get('payos_pilot_fulfillment_order_id')
        if order_id is None or limited_payos.fulfillment_order.get() != order_id:
            return  # Guarded COD never creates a prepaid Driver credit.
        earning = db.execute(text("""
            SELECT s.order_id, e.driver_amount FROM public.driver_earnings e
            JOIN public.delivery_jobs j ON j.id=e.delivery_job_id
            JOIN public.deliveries d ON d.id=j.delivery_id
            JOIN public.seller_orders s ON s.id=d.seller_order_id WHERE e.id=:id
        """), {'id': earning_id}).one_or_none()
        if earning is None or earning.order_id != order_id:
            raise HTTPException(409, 'Bút toán tài xế ngoài đơn payOS đã duyệt.')
        commercial_cod.require_fulfillment_order(db, order_id)
        if earning.driver_amount == 0:
            return  # The verified credit view admits positive amounts only.
    if not schema_exists(db):
        if order_id is not None:
            raise HTTPException(503, 'Chưa có sổ quyền lợi tài xế cho đơn payOS.')
        return
    credit = db.execute(text("""
        INSERT INTO public.driver_wallet_credits (earning_id, driver_id, amount, payment_method, created_at)
        SELECT earning_id, driver_id, amount, payment_method, created_at
        FROM public.verified_driver_wallet_earnings WHERE earning_id = :id
        ON CONFLICT (earning_id) DO NOTHING RETURNING driver_id,amount
    """), {'id': earning_id}).one_or_none()
    if order_id is not None and not db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.driver_wallet_credits c
            JOIN public.verified_driver_wallet_earnings v ON v.earning_id=c.earning_id
                AND v.driver_id=c.driver_id AND v.amount=c.amount AND v.payment_method=c.payment_method
            WHERE c.earning_id=:id AND c.payment_method='PAYOS')
    """), {'id': earning_id}):
        raise HTTPException(409, 'Chưa xác minh được bút toán quyền lợi tài xế của đơn payOS.')
    if credit and settings.financial_ledger_w03_test_enabled:
        from app.services import financial_ledger_w03

        owner = db.scalar(text("SELECT user_id FROM public.driver_profiles WHERE id=:id"), {"id":credit.driver_id})
        financial_ledger_w03.post(db,"DRIVER_EARNING",earning_id,"ORDER_CLEARING","DRIVER_PAYABLE",
                                  credit.amount,subject=owner)


def summary(db, driver_id):
    row = db.execute(text("""
        SELECT credited, reserved, withdrawn, credited - reserved - withdrawn AS available
        FROM (
            SELECT COALESCE((SELECT SUM(amount) FROM public.driver_wallet_credits WHERE driver_id = :id), 0) AS credited,
                   COALESCE(SUM(amount) FILTER (WHERE status IN ('PENDING','APPROVED','PROCESSING')), 0) AS reserved,
                   COALESCE(SUM(amount) FILTER (WHERE status = 'PAID'), 0) AS withdrawn
            FROM public.driver_withdrawals WHERE driver_id = :id
        ) AS amounts
    """), {'id': driver_id}).mappings().one()
    if not settings.financial_ledger_w03_test_enabled:
        return row
    movements = db.execute(text("""
        SELECT coalesce(sum(j.amount_vnd) FILTER (WHERE j.event='DRIVER_FEE_DEBIT'),0) AS fee_debit,
               coalesce(sum(j.amount_vnd) FILTER (WHERE j.event='DRIVER_FEE_REFUND'),0) AS fee_refund
        FROM public.w03_journal j JOIN public.driver_profiles d ON d.user_id=j.subject_id
        WHERE d.id=:id AND j.event IN ('DRIVER_FEE_DEBIT','DRIVER_FEE_REFUND')
    """),{"id":driver_id}).mappings().one()
    return {**row,**movements,"available":row["available"]-movements["fee_debit"]+movements["fee_refund"]}


def cod_custody(db, driver_id):
    # A reported advance and the Seller acknowledgement may describe the same
    # cash. Keep reported exposure separate from verified Driver earnings.
    # Close the advance only on evidence of actual cash recovery for its job.
    row = db.execute(text("""
        WITH evidence AS (
            SELECT e.id, e.delivery_job_id, e.event_type, e.actor_user_id, e.metadata::jsonb AS details
            FROM public.delivery_events e JOIN public.delivery_jobs j ON j.id=e.delivery_job_id
            WHERE j.driver_id=:driver AND e.event_type IN (
                'COD_DRIVER_ADVANCE','COD_SELLER_ADVANCE_RECEIPT','COD_ADVANCE_RETURN_RECEIVED',
                'COD_ADMIN_ADVANCE_REIMBURSED','COD_COLLECTION_REPORTED','COD_COLLECTION_REVIEWED'
            )
        ), parsed AS (
            SELECT *, CASE WHEN details->>'amount' ~ '^[0-9]{1,10}([.][0-9]{1,2})?$'
                           THEN (details->>'amount')::numeric END AS amount
            FROM evidence
        ), collections AS (
            SELECT DISTINCT ON (delivery_job_id) id, delivery_job_id, actor_user_id, amount, details FROM parsed
            WHERE event_type='COD_COLLECTION_REPORTED' AND details->>'kind'='DRIVER_COLLECTION'
            ORDER BY delivery_job_id,id DESC
        ), settled_direct AS (
            SELECT c.delivery_job_id, coalesce((
                SELECT max(e.id) FROM public.delivery_events e
                WHERE e.delivery_job_id=c.delivery_job_id AND e.event_type='DELIVERY_RETRY_STARTED'
            ),0) AS attempt_started_id, c.id AS collection_id, s.goods AS recovered_advance
            FROM collections c JOIN public.delivery_jobs j ON j.id=c.delivery_job_id
            JOIN public.driver_profiles driver ON driver.id=j.driver_id AND driver.user_id=c.actor_user_id
            JOIN public.deliveries delivery ON delivery.id=j.delivery_id
            JOIN public.seller_settlements s ON s.seller_order_id=delivery.seller_order_id
            JOIN public.seller_orders parcel ON parcel.id=delivery.seller_order_id
            JOIN public.payments payment ON payment.order_id=parcel.order_id AND payment.method='COD'
            WHERE s.custody='DIRECT' AND j.status='DELIVERED'
              AND c.details->>'seller_order_id'=delivery.seller_order_id::text
              AND c.details->>'outcome'='COLLECTED' AND c.amount=s.goods+s.shipping_charge
              AND EXISTS (
                  SELECT FROM evidence r WHERE r.delivery_job_id=c.delivery_job_id AND r.id>c.id
                    AND r.event_type='COD_COLLECTION_REVIEWED' AND r.details->'approved'='true'::jsonb
                    AND r.details->>'report_event_id'=c.id::text
              )
        ), advances AS (
            SELECT p.delivery_job_id, max(p.amount) AS amount FROM parsed p
            WHERE p.event_type IN ('COD_DRIVER_ADVANCE','COD_SELLER_ADVANCE_RECEIPT')
              AND p.details->>'outcome'='COLLECTED' AND NOT EXISTS (
                  SELECT FROM evidence r WHERE r.delivery_job_id=p.delivery_job_id
                    AND r.event_type IN ('COD_ADVANCE_RETURN_RECEIVED','COD_ADMIN_ADVANCE_REIMBURSED')
              ) AND NOT EXISTS (
                  SELECT FROM settled_direct s WHERE s.delivery_job_id=p.delivery_job_id
                    AND s.collection_id>s.attempt_started_id AND p.id>s.attempt_started_id
                    AND p.amount=s.recovered_advance
              )
            GROUP BY p.delivery_job_id
        )
        SELECT (SELECT sum(amount) FROM advances) AS reported_advance_vnd,
               (SELECT sum(c.amount) FROM collections c
                WHERE c.details->>'outcome'='COLLECTED' AND c.amount > 0 AND NOT EXISTS (
                   SELECT FROM evidence r WHERE r.delivery_job_id=c.delivery_job_id
                     AND r.event_type='COD_COLLECTION_REVIEWED'
                     AND r.details->>'report_event_id'=c.id::text
               )) AS reported_collection_pending_vnd
    """), {"driver":driver_id}).mappings().one()
    return dict(row)


def lock_driver(db, driver_id):
    status = db.scalar(text("SELECT status FROM public.driver_profiles WHERE id = :id FOR UPDATE"), {'id': driver_id})
    if status is None or status == 'SUSPENDED':
        raise HTTPException(409, "Ví tài xế chưa khả dụng")


def banks(db, driver_id=None, *, pending=False, offset=0):
    return db.execute(text("""
        SELECT id, driver_id, bank_code, last_four, verified_at FROM public.driver_bank_accounts
        WHERE (CAST(:driver AS integer) IS NULL OR driver_id = :driver) AND (NOT :pending OR verified_at IS NULL)
        ORDER BY id DESC LIMIT 100 OFFSET :offset
    """), {'driver': driver_id, 'pending': pending, 'offset': offset}).all()


def bank(db, bank_id, *, lock=False):
    query = "SELECT * FROM public.driver_bank_accounts WHERE id = :id"
    return db.execute(text(query + (" FOR UPDATE" if lock else "")), {'id': bank_id}).one_or_none()


def create_withdrawal(db, driver, bank_id, amount, key, actor_id):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    lock_driver(db, driver.id)
    values = {'driver': driver.id, 'bank': bank_id, 'amount': amount, 'key': key}
    prior = db.execute(text("""
        SELECT * FROM public.driver_withdrawals WHERE driver_id = :driver AND request_key = :key
    """), values).one_or_none()
    if prior:
        if prior.bank_account_id != bank_id or prior.amount != amount:
            raise HTTPException(409, "Khóa yêu cầu đã được dùng với thông tin khác")
        return prior
    payment_policy.require_action(db, "WITHDRAWAL")
    beneficiary = bank(db, bank_id)
    if beneficiary is None or beneficiary.driver_id != driver.id:
        raise HTTPException(404, "Không tìm thấy tài khoản nhận tiền")
    if not beneficiary.verified_at:
        raise HTTPException(409, "Tài khoản nhận tiền đang chờ xác minh")
    if not MINIMUM_VND <= amount <= settings.seller_withdrawal_max_vnd:
        raise HTTPException(422, "Số tiền nằm ngoài hạn mức rút")
    wallet = summary(db, driver.id)
    if wallet['available'] < amount:
        raise HTTPException(409, "Số dư tài xế khả dụng không đủ")
    values['id'] = uuid4().hex
    payment_policy.authorize_internal(db, actor_id, "WITHDRAWAL", values['id'], amount,
                                      balance_after=wallet['available'], held_after=wallet['reserved'] + amount)
    row = db.execute(text("""
        INSERT INTO public.driver_withdrawals (id, driver_id, bank_account_id, amount, request_key, status)
        VALUES (:id, :driver, :bank, :amount, :key, 'PENDING') RETURNING *
    """), values).one()
    finance.event(db, actor_id, 'DRV_PAYOUT', row.id, 'PENDING')
    return row


def withdrawals(db, driver_id=None, *, offset=0):
    return db.execute(text("""
        SELECT * FROM public.driver_withdrawals
        WHERE CAST(:driver AS integer) IS NULL OR driver_id = :driver
        ORDER BY created_at DESC, id DESC LIMIT 100 OFFSET :offset
    """), {'driver': driver_id, 'offset': offset}).all()


def reserve_payout_evidence(db, reference, *, driver: bool):
    driver_wallet_schema = schema_exists(db)
    failed_advance = driver_wallet_schema and cod_failed_advance.enabled(db)
    if (cod_failed_advance.local_freight_references_active(db) or failed_advance
            or driver_wallet_schema and settings.financial_ledger_w03_test_enabled):
        cod_failed_advance.exclude_duplicate_reference(db, reference, payout=True)
    if not driver_wallet_schema or failed_advance:
        return
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:ref, 0))"), {'ref': 'payout:' + reference})
    other_table = 'seller_withdrawals' if driver else 'driver_withdrawals'
    if db.scalar(text(f"SELECT EXISTS (SELECT 1 FROM public.{other_table} WHERE payout_reference = :ref)"),
                 {'ref': reference}):
        raise HTTPException(409, "Mã chứng từ đã được dùng cho một yêu cầu rút tiền khác")


def review(db, withdrawal_id, actor, terms):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    row = db.execute(text("SELECT * FROM public.driver_withdrawals WHERE id = :id FOR UPDATE"),
                     {'id': withdrawal_id}).one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy yêu cầu rút")
    target = terms.status
    beneficiary = bank(db, row.bank_account_id)
    if finance.is_payout_review_replay(db, 'DRV_PAYOUT', row, beneficiary, actor, terms):
        return row
    finance.validate_payout_transition(row, beneficiary, actor, terms)
    if terms.status in {"APPROVED", "PROCESSING"}:
        payment_policy.require_action(db, "WITHDRAWAL")
    if target in ('APPROVED', 'PROCESSING'):
        lock_driver(db, row.driver_id)
    terminal_review = target in ('PAID', 'FAILED')
    if terminal_review:
        reserve_payout_evidence(db, terms.evidence_ref, driver=True)
    change = db.execute(text("""
        UPDATE public.driver_withdrawals SET status = :status,
            processing_by = COALESCE(:processing, processing_by), payout_reference = COALESCE(:evidence, payout_reference)
        WHERE id = :id RETURNING *
    """), {'status': target, 'processing': actor if target == 'PROCESSING' else None,
           'evidence': terms.evidence_ref if terminal_review else None, 'id': row.id}).one()
    finance.event(db, actor, 'DRV_PAYOUT', row.id, target, evidence=terms.evidence_ref, reason=terms.reason)
    return change
