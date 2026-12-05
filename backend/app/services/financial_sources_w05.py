"""Verified source rows and source-specific controls for the isolated W05 wallet."""
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import DeliveryEvent, DeliveryJob, User, WalletTransaction
from app.services import cod_service as cod, driver_wallet, financial_ledger_w03 as ledger
from app.services import financial_reconciliation as recon, payment_policy as policy


def installed(db):
    return (settings.financial_ledger_w03_test_enabled
            and db.scalar(text("SELECT to_regclass('public.w05_driver_fee_debit') IS NOT NULL")))


def require(db):
    if (not settings.finance_sources_w05_test_enabled or not ledger.active(db) or not installed(db)
            or settings.recovery_mode):
        raise HTTPException(503,"W05_TEST_ONLY")


def verify_source_actors(db,item):
    actors={item["maker_id"],item["checker_id"]}
    if (len(actors)!=2 or not actors.issubset(settings.financial_admin_user_ids)
            or set(db.scalars(select(User.id).where(User.id.in_(actors),User.role=="ADMIN",User.status=="ACTIVE")))!=actors):
        raise HTTPException(403,"W05_SOURCE_VERIFIERS_REQUIRED")


def driver_debit(db, source_id):
    require(db)
    source = db.execute(text("""
        SELECT f.*,s.order_id,u.user_id AS beneficiary_id,c.amount AS earned
        FROM public.w05_driver_fee_debit f
        JOIN public.driver_wallet_credits c ON c.earning_id=f.earning_id AND c.driver_id=f.driver_id
        JOIN public.driver_earnings e ON e.id=c.earning_id AND e.delivery_job_id=f.job_id
        JOIN public.delivery_jobs j ON j.id=f.job_id AND j.driver_id=f.driver_id
        JOIN public.deliveries d ON d.id=j.delivery_id AND d.seller_order_id=f.parcel_id
        JOIN public.seller_orders s ON s.id=d.seller_order_id
        JOIN public.driver_profiles u ON u.id=f.driver_id
        WHERE f.id=:id AND f.amount_vnd<=c.amount
    """),{"id":source_id}).mappings().one_or_none()
    if not source:
        raise HTTPException(409,"W05_DRIVER_DEBIT_PROVENANCE_REQUIRED")
    recon.lock_parcel(db,source["parcel_id"])
    # Same Driver lock as withdrawals before taking W02 exposure and posting.
    driver_wallet.lock_driver(db,source["driver_id"])
    return source


def record_driver_debit(db,source_id):
    """Use only after the verifier has persisted the original debit proof."""
    item=driver_debit(db,source_id)
    prior=db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.w03_journal WHERE event='DRIVER_FEE_DEBIT' AND source_ref=:ref)
    """),{"ref":str(source_id)})
    if prior:
        return
    verify_source_actors(db,item)
    policy.lock_exposure(db)
    if driver_wallet.summary(db,item["driver_id"])["available"]<item["amount_vnd"]:
        raise HTTPException(409,"W05_DRIVER_INCOME_INSUFFICIENT")
    ledger.post(db,"DRIVER_FEE_DEBIT",source_id,"DRIVER_PAYABLE","PLATFORM_FEE",
                item["amount_vnd"],subject=item["beneficiary_id"],order_id=item["order_id"],
                parcel_id=item["parcel_id"],actor=item["checker_id"])


def driver_fee_source(db, source_id):
    item=driver_debit(db,source_id)
    matched=db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.w03_journal WHERE event='DRIVER_FEE_DEBIT' AND source_ref=:ref
          AND amount_vnd=:amount AND parcel_id=:parcel AND order_id=:ord AND subject_id=:owner
          AND debit_account='DRIVER_PAYABLE' AND credit_account='PLATFORM_FEE')
    """),{"ref":str(source_id),"amount":item["amount_vnd"],"parcel":item["parcel_id"],
           "ord":item["order_id"],"owner":item["beneficiary_id"]})
    if not matched:
        raise HTTPException(409,"W05_DRIVER_DEBIT_PROVENANCE_REQUIRED")
    return str(source_id),item["beneficiary_id"],item["parcel_id"],item["order_id"],item["amount_vnd"],"PLATFORM_FEE"


def cod_source(db, source_id, *, recorded=True):
    require(db)
    item=db.execute(text("SELECT * FROM public.w05_cod_surplus WHERE id=:id"),{"id":source_id}).mappings().one_or_none()
    if not item:
        raise HTTPException(409,"W05_COD_CUSTODY_PROVENANCE_REQUIRED")
    order,parcel=recon.lock_parcel(db,item["parcel_id"])
    report=db.get(DeliveryEvent,item["report_event_id"])
    scheduled=parcel.delivery.job if parcel.delivery else None
    due=parcel.subtotal+parcel.delivery.delivery_fee if parcel.delivery else None
    if (not order.payment or order.payment.method!="COD" or not scheduled or not report
            or report.delivery_job_id!=scheduled.id or report.event_type!=cod.COLLECTION
            or (report.metadata_json or {}).get("outcome")!="COLLECTED"
            or not any(event.event_type==cod.REVIEW and event.metadata_json.get("approved") is True
                       and str(event.metadata_json.get("report_event_id"))==str(report.id) for event in scheduled.events)
            or due!=item["due_vnd"] or cod.confirmed_collections(db,order.id).get(parcel.id)!=due
            or not db.scalar(text("""
                SELECT EXISTS(SELECT FROM public.seller_settlements WHERE seller_order_id=:parcel AND custody='PLATFORM')
            """),{"parcel":parcel.id})):
        raise HTTPException(409,"W05_COD_CUSTODY_PROVENANCE_REQUIRED")
    amount=item["received_vnd"]-item["due_vnd"]
    if recorded and not db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.w03_journal WHERE event='COD_SURPLUS_RECEIVED' AND source_ref=:ref
                      AND subject_id=:owner AND amount_vnd=:amount AND order_id=:ord AND parcel_id=:parcel)
    """),{"ref":str(source_id),"owner":item["beneficiary_id"],"amount":amount,"ord":order.id,"parcel":parcel.id}):
        raise HTTPException(409,"W05_COD_CUSTODY_PROVENANCE_REQUIRED")
    return item,order,parcel,amount


def record_cod_surplus(db, source_id):
    item,order,parcel,amount=cod_source(db,source_id,recorded=False)
    policy.lock_exposure(db)
    if db.scalar(text("SELECT EXISTS(SELECT FROM public.w03_journal WHERE event='COD_SURPLUS_RECEIVED' AND source_ref=:id)"),
                 {"id":str(source_id)}):
        return
    verify_source_actors(db,item)
    for field,purpose in (("collection_proof","COD_SURPLUS_COLLECTION"),("handoff_proof","COD_SURPLUS_HANDOFF")):
        ledger.claim_external_proof(db,item[field],purpose,source_id)
    ledger.post(db,"COD_SURPLUS_RECEIVED",source_id,"PLATFORM_CASH","COD_SURPLUS_PAYABLE",amount,
                subject=item["beneficiary_id"],order_id=order.id,parcel_id=parcel.id,actor=item["checker_id"])


def consent(db,case_id,owner,key):
    require(db)
    row=db.execute(text("""
        SELECT * FROM public.w04_wallet_refund WHERE id=:id AND source_kind='COD_SURPLUS' AND beneficiary_id=:owner
    """),{"id":case_id,"owner":owner.id}).mappings().one_or_none()
    if not row:
        raise HTTPException(404,"W05_COD_REFUND_NOT_FOUND")
    cod_source(db,int(row["source_id"]))
    existing=db.execute(text("""
        SELECT request_key,accepted_at FROM public.w05_cod_refund_consent WHERE case_id=:id
    """),{"id":case_id}).one_or_none()
    if existing and existing.request_key==key:
        return existing.accepted_at
    status=db.scalar(text("SELECT status FROM public.w04_wallet_refund WHERE id=:id FOR UPDATE"),{"id":case_id})
    if existing or status!="PENDING" or not policy.verification(db,owner):
        raise HTTPException(409,"W05_CONSENT_NOT_AVAILABLE")
    timestamp=db.scalar(text("""
        INSERT INTO public.w05_cod_refund_consent(case_id,beneficiary_id,request_key)
        VALUES (:id,:owner,:key) ON CONFLICT DO NOTHING RETURNING accepted_at
    """),{"id":case_id,"owner":owner.id,"key":key})
    if timestamp is None:
        raise HTTPException(409,"W05_CONSENT_NOT_AVAILABLE")
    return timestamp


def credit_cod_wallet(db,case_id,amount,wallet,owner):
    account=db.get(User,owner)
    if not account or account.role!="CUSTOMER" or not policy.verification(db,account) or not db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.w05_cod_refund_consent WHERE case_id=:id AND beneficiary_id=:owner)
    """),{"id":case_id,"owner":owner}):
        raise HTTPException(409,"W05_BENEFICIARY_CONSENT_REQUIRED")
    reference=f"w05-cod-surplus:{case_id}"
    wallet.balance+=Decimal(amount)
    movement=WalletTransaction(wallet_id=wallet.id,amount=amount,balance_after=wallet.balance,status="COMPLETED",
                               tx_type="REFUND",reference_id=reference,idempotency_key=reference,
                               description="Hoàn tiền COD thu thừa")
    db.add(movement)
    db.flush()
    return movement.id
