"""TEST financial control views and balanced posting pairs for W03."""
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services import payment_policy
from app.services.payment_providers import PaymentProtocolError


def active(db):
    if not settings.financial_ledger_w03_test_enabled:
        return False
    if not payment_policy.test_database(db) or not db.scalar(text(
        "SELECT to_regclass('public.w03_journal') IS NOT NULL"
    )):
        raise HTTPException(503, "W03_TEST_DATABASE_REQUIRED")
    return True


def post(db, event, source, debit, credit, amount, *, subject=None, order_id=None,
         parcel_id=None, payment_id=None, refund_case_id=None, wallet_ledger_id=None, actor=None):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    if not active(db):
        return
    if isinstance(amount, float) or amount <= 0 or Decimal(amount) != int(amount):
        raise HTTPException(422, "W03_WHOLE_VND_REQUIRED")
    db.execute(text("""
        INSERT INTO public.w03_journal(event,source_ref,debit_account,credit_account,amount_vnd,subject_id,
                   order_id,parcel_id,payment_id,refund_case_id,wallet_ledger_id,actor_id)
        VALUES (:event,:source,:debit,:credit,:amount,:subject,:order_id,:parcel_id,:payment_id,:case_id,:ledger,:actor)
    """), {"event":event, "source":str(source), "debit":debit, "credit":credit, "amount":int(amount),
           "subject":subject, "order_id":order_id, "parcel_id":parcel_id, "payment_id":payment_id,
           "case_id":refund_case_id, "ledger":wallet_ledger_id, "actor":actor})


def unresolved_review(db, funding_id):
    return db.scalar(text("""
        SELECT EXISTS (
            SELECT FROM public.external_payment_receipts r
            WHERE r.wallet_funding_id=:id AND r.disposition='REVIEW' AND NOT EXISTS (
                SELECT FROM public.w03_funding_resolution d
                WHERE d.provider=r.provider AND d.transaction_id=r.transaction_id
                  AND d.status IN ('RELEASED','RETURNED')
            )
        )
    """), {"id":funding_id})


def custody_report(db):
    if not active(db):
        raise HTTPException(503, "W03_TEST_DATABASE_REQUIRED")
    # Account views start from operational rows; the sidecar journal is not
    # summed into those balances a second time.
    balances = db.execute(text("""
        WITH seller_wallet AS (
            SELECT w.id FROM public.wallets w JOIN public.users u ON u.id=w.user_id WHERE u.role='SELLER'
        ), seller_ledger AS (
            SELECT coalesce(sum(t.amount) FILTER (WHERE tx_type='SELLER_PAYOS_TOPUP'),0) AS capital,
                   coalesce(sum(CASE WHEN tx_type IN ('SELLER_SETTLEMENT','SELLER_WITHDRAWAL_RELEASE','SELLER_COMMISSION_REFUND') THEN t.amount
                                 WHEN tx_type IN ('SELLER_WITHDRAWAL_HOLD','SELLER_REFUND_RECOVERY') THEN -t.amount
                                 ELSE 0 END),0) AS revenue
            FROM seller_wallet w JOIN public.wallet_transactions t ON t.wallet_id=w.id
            WHERE t.status='COMPLETED'
        ), verified_capital AS (
            SELECT coalesce(sum(t.amount),0) amount
            FROM public.customer_wallet_fundings f JOIN public.wallet_transactions t ON t.id=f.ledger_id
            JOIN seller_wallet w ON w.id=t.wallet_id
            JOIN public.wallets owner_wallet ON owner_wallet.id=w.id AND owner_wallet.user_id=f.customer_id
            WHERE f.policy_owner_role='SELLER' AND f.status='PAID' AND t.status='COMPLETED'
              AND t.tx_type='SELLER_PAYOS_TOPUP' AND t.amount=f.amount_vnd AND EXISTS (
                SELECT FROM public.external_payment_receipts r WHERE r.wallet_funding_id=f.id AND r.amount_vnd=f.amount_vnd
                  AND (r.disposition='APPLIED' OR EXISTS (
                    SELECT FROM public.w03_funding_resolution d WHERE d.provider=r.provider
                    AND d.transaction_id=r.transaction_id AND d.status='RELEASED' AND d.ledger_id=f.ledger_id)))
        ), refunds AS (
            SELECT o.id order_id,
                coalesce(sum((c.details->>'goods')::numeric + (c.details->>'freight')::numeric)
                    FILTER (WHERE c.status='PENDING'),0) pending,
                coalesce(sum((c.details->>'goods')::numeric + (c.details->>'freight')::numeric)
                    FILTER (WHERE c.status='APPLIED' AND c.outcome->>'buyer_ledger_id' IS NULL),0) external_refunded
            FROM public.orders o JOIN public.seller_orders p ON p.order_id=o.id
            JOIN public.financial_cases c ON c.parcel_id=p.id AND c.kind='REFUND'
            GROUP BY o.id
        ), wallet_refunds AS (
            SELECT substring(t.reference_id from '^(?:order:)?([0-9]+)')::bigint order_id, sum(t.amount) amount
            FROM public.wallet_transactions t WHERE t.tx_type='REFUND' AND t.status='COMPLETED'
              AND t.reference_id ~ '^(order:)?[0-9]{1,10}(:|$)' GROUP BY 1
        ), seller_paid AS (
            SELECT p.order_id,sum(s.credit) credit FROM public.seller_settlements s
            JOIN public.seller_orders p ON p.id=s.seller_order_id GROUP BY p.order_id
        ), driver_paid AS (
            SELECT p.order_id,sum(c.amount) credit FROM public.driver_wallet_credits c
            JOIN public.driver_earnings e ON e.id=c.earning_id JOIN public.delivery_jobs j ON j.id=e.delivery_job_id
            JOIN public.deliveries d ON d.id=j.delivery_id JOIN public.seller_orders p ON p.id=d.seller_order_id
            GROUP BY p.order_id
        ), clearing AS (
            SELECT p.order_id, p.amount-coalesce(w.amount,0)-coalesce(f.external_refunded,0)
                   -coalesce(s.credit,0)-coalesce(d.credit,0) residual
            FROM public.payments p LEFT JOIN wallet_refunds w ON w.order_id=p.order_id
            LEFT JOIN refunds f ON f.order_id=p.order_id LEFT JOIN seller_paid s ON s.order_id=p.order_id
            LEFT JOIN driver_paid d ON d.order_id=p.order_id
            WHERE p.method IN ('PAYOS','WALLET') AND p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')
        ), driver AS (
            SELECT (SELECT coalesce(sum(amount),0) FROM public.driver_wallet_credits) earned,
              coalesce(sum(amount) FILTER (WHERE status='PAID'),0) paid,
              coalesce(sum(amount) FILTER (WHERE status IN ('PENDING','APPROVED','PROCESSING')),0) held
            FROM public.driver_withdrawals
        ), capital AS (
            SELECT coalesce(sum(amount_vnd) FILTER (WHERE debit_account='SELLER_CAPITAL'),0)
                     - coalesce(sum(amount_vnd) FILTER (WHERE event='SELLER_WALLET_REFUND' AND credit_account='SELLER_CAPITAL'),0) used,
                   coalesce(sum(amount_vnd) FILTER (WHERE credit_account='PROMOTION_RESERVE'),0)
                     - coalesce(sum(amount_vnd) FILTER (WHERE debit_account='PROMOTION_RESERVE'),0) promo
            FROM public.w03_journal
        )
        SELECT
            (SELECT coalesce(sum(w.balance),0) FROM public.wallets w JOIN public.users u ON u.id=w.user_id
             WHERE u.role='CUSTOMER') AS customer_available,
            verified_capital.amount-capital.used AS seller_capital,
            seller_ledger.capital-verified_capital.amount AS seller_capital_unclassified,
            capital.promo AS seller_promotion_reserved,
            seller_ledger.revenue AS seller_revenue,
            (SELECT coalesce(sum(amount),0) FROM public.seller_withdrawals
              WHERE status IN ('PENDING','APPROVED','PROCESSING')) AS seller_held,
            driver.earned-driver.paid-driver.held
                + (SELECT coalesce(sum(CASE WHEN event='DRIVER_FEE_REFUND' THEN amount_vnd ELSE -amount_vnd END),0)
                   FROM public.w03_journal WHERE event IN ('DRIVER_FEE_REFUND','DRIVER_FEE_DEBIT')) AS driver_available,
            driver.held AS driver_held,
            (SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal
             WHERE credit_account='DRIVER_REIMBURSEMENT') AS driver_reimbursement,
            (SELECT coalesce(sum(r.amount_vnd),0) FROM public.external_payment_receipts r
             WHERE r.disposition='REVIEW' AND NOT EXISTS (
                 SELECT FROM public.w03_funding_resolution d WHERE d.provider=r.provider
                 AND d.transaction_id=r.transaction_id AND d.status IN ('RELEASED','RETURNED'))
            ) AS review_payable,
            (SELECT coalesce(sum(i.amount_vnd),0) FROM public.w03_callback_inbox i WHERE NOT EXISTS (
                SELECT FROM public.external_payment_receipts r WHERE r.provider=i.provider AND r.transaction_id=i.transaction_id
                    AND r.amount_vnd=i.amount_vnd
            )) AS unmatched_callback_payable,
            (SELECT coalesce(sum(greatest(0, c.residual - coalesce(f.pending,0))),0)
             FROM clearing c LEFT JOIN refunds f ON f.order_id=c.order_id) AS order_clearing,
            (SELECT coalesce(sum(pending),0) FROM refunds) AS order_refunds_pending
        FROM seller_ledger CROSS JOIN verified_capital CROSS JOIN driver CROSS JOIN capital
    """)).mappings().one()
    balances = dict(balances)
    bad_refund_links = 0
    if db.scalar(text("SELECT to_regclass('public.w04_wallet_refund') IS NOT NULL")):
        bad_refund_links = db.scalar(text("""
            SELECT count(*) FROM public.w04_wallet_refund c
            LEFT JOIN public.w03_journal j ON j.source_ref=c.id::text
              AND j.event IN ('SELLER_WALLET_REFUND','DRIVER_COD_WALLET_REFUND','DRIVER_FEE_REFUND','COD_SURPLUS_REFUND')
            WHERE (c.status='APPLIED') IS DISTINCT FROM (j.event IS NOT NULL)
               OR (j.event IS NOT NULL AND (j.amount_vnd<>c.amount_vnd OR j.subject_id IS DISTINCT FROM c.beneficiary_id
                   OR j.actor_id IS DISTINCT FROM c.checker_id OR j.parcel_id IS DISTINCT FROM c.parcel_id))
        """))
        if db.scalar(text("SELECT to_regclass('public.cod_failed_advance_events') IS NOT NULL")):
            balances["driver_cod_refund_pending"] = db.scalar(text("""
                WITH request AS (
                    SELECT DISTINCT ON (job_id) job_id,id,(details->>'principal')::numeric AS principal
                    FROM public.cod_failed_advance_events WHERE action='REQUEST' ORDER BY job_id,id DESC
                )
                SELECT coalesce(sum(greatest(0,r.principal-coalesce(w.paid,0))),0)
                FROM request r
                JOIN LATERAL (
                    SELECT action FROM public.cod_failed_advance_events e WHERE e.job_id=r.job_id AND e.id>r.id
                    ORDER BY e.id DESC LIMIT 1
                ) state ON state.action IN ('APPROVE','PAYMENT_REPORT','PAYMENT_REJECT')
                LEFT JOIN LATERAL (
                    SELECT sum(c.amount_vnd) AS paid FROM public.w04_wallet_refund c
                    WHERE c.source_kind='DRIVER_COD_ADVANCE' AND c.source_id=r.job_id::text AND c.status='APPLIED'
                ) w ON true
            """))
    if db.scalar(text("SELECT to_regclass('public.w041_order_receipt_proof') IS NOT NULL")):
        bad_refund_links += db.scalar(text("""
            SELECT count(*) FROM public.w041_order_receipt_proof p
            JOIN public.w03_funding_resolution d ON d.id=p.case_id
            JOIN public.external_payment_receipts r ON r.provider=p.provider AND r.transaction_id=p.transaction_id
            LEFT JOIN public.w03_journal j ON j.source_ref=p.transaction_id AND j.event='REVIEW_RELEASE'
            LEFT JOIN public.wallet_transactions t ON t.id=d.ledger_id
            LEFT JOIN public.wallets w ON w.id=t.wallet_id
            WHERE d.status='RELEASED' AND (j.wallet_ledger_id IS DISTINCT FROM d.ledger_id
               OR j.amount_vnd IS DISTINCT FROM r.amount_vnd OR j.order_id IS DISTINCT FROM p.order_id
               OR j.subject_id IS DISTINCT FROM p.beneficiary_id OR w.user_id IS DISTINCT FROM p.beneficiary_id
               OR NOT EXISTS (SELECT FROM public.w041_order_receipt_consent c WHERE c.case_id=d.id))
        """))
    if db.scalar(text("SELECT to_regclass('public.w05_cod_surplus') IS NOT NULL")):
        balances["cod_surplus_pending"] = db.scalar(text("""
            SELECT coalesce(sum(CASE WHEN event='COD_SURPLUS_RECEIVED' THEN amount_vnd ELSE -amount_vnd END),0)
            FROM public.w03_journal WHERE event IN ('COD_SURPLUS_RECEIVED','COD_SURPLUS_REFUND')
        """))
    checkpoint = db.execute(text("""
        SELECT * FROM (SELECT * FROM public.w03_custody_checkpoint ORDER BY observed_at DESC LIMIT 1) latest
        WHERE valid_until > statement_timestamp()
    """)).mappings().one_or_none()
    assets = None
    if checkpoint:
        debits = db.scalar(text("""
            SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal
            WHERE credit_account='BANK' AND created_at >= :cutoff
        """), {"cutoff":checkpoint["observed_at"]})
        assets = {name:checkpoint[name] for name in ("bank_vnd","provider_vnd","transit_vnd","driver_cash_vnd")}
        assets["bank_vnd"] -= debits
    total = sum(balances.values())
    # In-transit funds and Driver cash are informative only until they are
    # reconciled to a bank/provider asset. No assertion of full legal custody.
    gap = Decimal(assets["bank_vnd"] + assets["provider_vnd"]) - total if assets else None
    invariants = db.execute(text("""
        SELECT
            (SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal) AS journal_total,
            (SELECT count(*) FROM public.w03_journal j JOIN public.wallet_transactions t ON t.id=j.wallet_ledger_id
             WHERE t.amount <> j.amount_vnd OR t.status <> 'COMPLETED') AS wrong_wallet_links,
            (SELECT count(*) FROM public.wallets WHERE balance < 0) AS negative_wallets
    """)).mappings().one()
    problems = []
    if checkpoint is None:
        problems.append("CUSTODY_UNVERIFIED")
    elif gap < 0 or assets["bank_vnd"] < 0:
        problems.append("CUSTODY_SHORTFALL")
    if balances["unmatched_callback_payable"] > 0:
        problems.append("UNBOUND_PROVIDER_RECEIPTS")
    if balances["seller_capital_unclassified"] > 0:
        problems.append("LEGACY_CAPITAL_REVIEW")
    if any(value < 0 for value in balances.values()) or bad_refund_links or invariants["wrong_wallet_links"] or invariants["negative_wallets"]:
        problems.append("LEDGER_MISMATCH")
    return {"liabilities":dict(balances), "known_net_vnd":total, "custody":assets,
            "gap_vnd":gap, "problems":problems, "journal_debit_vnd":invariants["journal_total"],
            "journal_credit_vnd":invariants["journal_total"], "scope":"TEST_OPERATIONAL_PROJECTION"}


def require_expansion(db):
    if active(db) and custody_report(db)["problems"]:
        raise HTTPException(409, "W03_RECONCILIATION_REQUIRED")


def require_wallet_backing(db):
    report = custody_report(db)
    if report["problems"] or report["custody"]["bank_vnd"] < report["known_net_vnd"]:
        raise HTTPException(409, "W03_BANK_BACKING_REQUIRED")


def claim_external_proof(db, reference, purpose, subject):
    ref = reference.strip().lower()
    if len(ref) < 8:
        raise HTTPException(422, "W03_EXTERNAL_PROOF_REQUIRED")
    # Match the legacy failed-advance/refund proof serialization.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:ref,734895))"), {"ref":ref})
    used = db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.external_payment_receipts WHERE lower(transaction_id)=:ref)
            OR EXISTS(SELECT FROM public.financial_cases WHERE lower(movement_ref)=:ref)
            OR EXISTS(SELECT FROM public.seller_withdrawals WHERE lower(payout_reference)=:ref)
            OR EXISTS(SELECT FROM public.driver_withdrawals WHERE lower(payout_reference)=:ref)
    """), {"ref":ref})
    if db.scalar(text("SELECT to_regclass('public.cod_failed_advance_events') IS NOT NULL")):
        used = used or db.scalar(text("""
            SELECT EXISTS(SELECT FROM public.cod_failed_advance_events WHERE lower(reference)=:ref)
        """), {"ref":ref})
    inserted = None if used else db.scalar(text("""
        INSERT INTO public.w03_external_proof(movement_ref,purpose,subject_ref)
        VALUES (:ref,:purpose,:subject) ON CONFLICT DO NOTHING RETURNING movement_ref
    """), {"ref":ref,"purpose":purpose,"subject":str(subject)})
    if not inserted:
        raise HTTPException(409, "W03_EXTERNAL_PROOF_ALREADY_USED")
    return inserted


def retain_callback(db, transaction_id, code, link, amount):
    values = {"tx":transaction_id,"code":code,"link":link,"amount":amount}
    inserted = db.execute(text("""
        INSERT INTO public.w03_callback_inbox(provider,transaction_id,order_code,link_id,amount_vnd)
        VALUES ('PAYOS',:tx,:code,:link,:amount)
        ON CONFLICT (provider,transaction_id) DO NOTHING RETURNING transaction_id
    """), values).scalar_one_or_none()
    if inserted:
        return
    original = db.execute(text("""
        SELECT order_code, link_id, amount_vnd FROM public.w03_callback_inbox
        WHERE provider='PAYOS' AND transaction_id=:tx
    """), values).one()
    if tuple(original) != (code,link,amount):
        raise PaymentProtocolError("W03 conflicting previously observed receipt")


def validate_callback_binding(db, transaction_id, code, link, amount):
    if not active(db):
        return
    original = db.execute(text("""
        SELECT order_code, link_id, amount_vnd FROM public.w03_callback_inbox
        WHERE provider='PAYOS' AND transaction_id=:tx
    """), {"tx":transaction_id}).one_or_none()
    if original and tuple(original) != (int(code),link,amount):
        raise PaymentProtocolError("W03 receipt disagrees with the retained provider observation")
