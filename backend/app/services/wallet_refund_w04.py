"""TEST wallet reimbursements bound to proven Seller debits or approved COD advances."""
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import DeliveryEvent, DeliveryJob, Seller, SellerOrder, User, Voucher
from app.services import cod_failed_advance, financial_ledger_w03 as ledger, payment_policy as policy
from app.services.seller_capital_w03 import spent_capital, verified_capital
from app.services.wallet_service import get_or_create_wallet


def enabled(db):
    if not settings.finance_ui_w04_test_enabled:
        return False
    if not ledger.active(db) or not db.scalar(text("SELECT to_regclass('public.w04_wallet_refund') IS NOT NULL")):
        raise HTTPException(503, "W04_TEST_DATABASE_REQUIRED")
    return not settings.recovery_mode


def _numeric_source(source_id):
    if not source_id.isascii() or not source_id.isdigit() or len(source_id)>10 or not 0<int(source_id)<=2**31-1:
        raise HTTPException(422,"W04_SOURCE_ID_REQUIRED")
    return int(source_id)


def _source(db, kind, source_id):
    if kind in ("DRIVER_FEE","COD_SURPLUS"):
        from app.services import financial_sources_w05 as w05

        source=_numeric_source(source_id)
        if kind=="DRIVER_FEE":
            return w05.driver_fee_source(db,source)
        item,order,parcel,amount=w05.cod_source(db,source)
        return str(source),item["beneficiary_id"],parcel.id,order.id,amount,"COD_SURPLUS_PAYABLE"
    if kind=="SELLER_COMMISSION_REVENUE":
        if not settings.finance_closure_w041_test_enabled:
            raise HTTPException(503,"W041_TEST_ONLY")
        from app.services import financial_reconciliation as recon

        parcel_id = _numeric_source(source_id)
        order, parcel = recon.lock_parcel(db,parcel_id)
        db.scalar(select(SellerOrder.id).where(SellerOrder.id==parcel.id).with_for_update())
        source = db.execute(text("""
            SELECT s.commission,j.subject_id
            FROM public.seller_settlements s
            JOIN public.w03_journal j ON j.event='SELLER_SETTLEMENT' AND j.source_ref=s.seller_order_id::text
                AND j.wallet_ledger_id=s.ledger_id AND j.amount_vnd=s.credit AND j.credit_account='SELLER_REVENUE'
                AND j.parcel_id=s.seller_order_id AND j.order_id=:order
            JOIN public.wallet_transactions t ON t.id=s.ledger_id AND t.amount=s.credit
                AND t.tx_type='SELLER_SETTLEMENT' AND t.status='COMPLETED'
            JOIN public.wallets w ON w.id=t.wallet_id AND w.user_id=j.subject_id
            JOIN public.sellers merchant ON merchant.id=:seller AND merchant.user_id=w.user_id
            WHERE s.seller_order_id=:parcel AND s.custody='PLATFORM' AND s.commission>0
                AND s.commission=trunc(s.commission) AND s.seller_net>=s.goods-s.commission AND s.credit=s.seller_net
        """),{"parcel":parcel.id,"order":order.id,"seller":parcel.seller_id}).mappings().one_or_none()
        if not source:
            raise HTTPException(409,"W041_COMMISSION_PROVENANCE_REQUIRED")
        return str(parcel.id),source["subject_id"],parcel.id,order.id,source["commission"],"REVENUE_COMMISSION_FEE"

    if kind == "SELLER_CAPITAL_DEBIT":
        try:
            source_id = str(UUID(source_id))
        except ValueError:
            raise HTTPException(422, "W04_ORIGINAL_CAPITAL_CASE_REQUIRED") from None
        source = db.execute(text("""
            SELECT c.seller_id,c.purpose,c.target,j.subject_id,j.parcel_id,j.order_id,j.amount_vnd,j.credit_account
            FROM public.w03_seller_capital_case c JOIN public.w03_journal j
              ON j.source_ref=c.id::text AND j.event='SELLER_' || c.purpose
            WHERE c.id=CAST(:id AS uuid) AND c.status='APPLIED' AND j.debit_account='SELLER_CAPITAL'
              AND j.amount_vnd=c.amount_vnd AND c.purpose IN ('COMMISSION','REFUND_DEBT','PROMOTION_RESERVE')
        """), {"id":source_id}).mappings().one_or_none()
        if source is None or db.get(Seller, source["seller_id"]).user_id != source["subject_id"]:
            raise HTTPException(404, "W04_VERIFIED_SOURCE_NOT_FOUND")
        if source["parcel_id"] is not None:
            from app.services import financial_reconciliation as recon

            # The journal FKs also lock the Order and SellerOrder. Take the
            # canonical locks before wallet/exposure to match Customer refunds.
            order, parcel = recon.lock_parcel(db,source["parcel_id"])
            db.scalar(select(SellerOrder.id).where(SellerOrder.id==parcel.id).with_for_update())
            if parcel.seller_id != source["seller_id"] or order.id != source["order_id"]:
                raise HTTPException(409, "W04_REFUND_SOURCE_CHANGED")
        amount=source["amount_vnd"]
        if source["purpose"] == "PROMOTION_RESERVE":
            voucher = db.scalar(select(Voucher).where(Voucher.id==int(source["target"])).with_for_update())
            # Unlock only wholly unused, inactive campaigns with no usage or reservation
            # history. Determining unused portions of consumed budgets needs allocation proof.
            if settings.finance_sources_w05_test_enabled:
                from app.services import promotion_reserve_w05

                amount=promotion_reserve_w05.unused(db,voucher,source_id,amount)
            elif not voucher or voucher.is_active or voucher.used_count or db.scalar(text("""
                SELECT EXISTS(SELECT FROM public.voucher_redemptions WHERE voucher_id=:id)
                    OR EXISTS(SELECT FROM public.commercial_voucher_item_funding WHERE voucher_id=:id)
            """), {"id":voucher.id}):
                raise HTTPException(409, "W04_PROMOTION_ALLOCATION_REVIEW")
        return (source_id, source["subject_id"], source["parcel_id"], source["order_id"],
                amount, source["credit_account"])

    job_id = _numeric_source(source_id)
    from app.api.routes import _failed_advance_proofs, _get_driver_job

    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    state = cod_failed_advance.summary_for_job(db, job.id)
    proof = _failed_advance_proofs(job, check_files=True)
    if (state["status"] != "APPROVE" or not proof
            or any(state["events"][0]["details"].get(key) != value for key,value in proof.items())):
        raise HTTPException(409, "W04_COD_ADVANCE_REQUIRES_VERIFIED_UNPAID_PROOF")
    parcel = job.delivery.seller_order
    return str(job.id), job.driver.user_id, parcel.id, parcel.order_id, Decimal(state["principal"]), "COD_ADVANCE_RECEIVABLE"


def _previous(db, kind, source_id, *, pending=False, excluding=None):
    return db.scalar(text("""
        SELECT coalesce(sum(amount_vnd),0) FROM public.w04_wallet_refund
        WHERE source_kind=:kind AND source_id=:source AND (status='APPLIED' OR (:pending AND status='PENDING'))
          AND (CAST(:excluded AS uuid) IS NULL OR id <> CAST(:excluded AS uuid))
    """), {"kind":kind,"source":source_id,"pending":pending,"excluded":excluding})


def _lock_source(db, kind, source_id):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:source, 40512026))"),
               {"source":f"{kind}:{source_id}"})


def _replay(row, kind, source_id, amount, reason, evidence):
    if (row["source_kind"],row["source_id"],row["amount_vnd"],row["maker_reason"],row["maker_evidence"]) != (
        kind,source_id,amount,reason,evidence
    ):
        raise HTTPException(409, "W04_IDEMPOTENCY_CONFLICT")
    return row


def open_case(db, kind, source_id, amount, actor, key, reason, evidence):
    # Normalize identifiers before comparing an idempotent replay.
    if kind == "SELLER_CAPITAL_DEBIT":
        try:
            source_id = str(UUID(source_id))
        except ValueError:
            raise HTTPException(422, "W04_ORIGINAL_CAPITAL_CASE_REQUIRED") from None
    elif source_id.isascii() and source_id.isdigit() and len(source_id) <= 10:
        source_id = str(int(source_id))
    values = {"id":uuid4(),"kind":kind,"source":source_id,"amount":amount,"actor":actor,
              "key":key,"reason":reason,"evidence":evidence}
    prior_sql = text("SELECT * FROM public.w04_wallet_refund WHERE maker_id=:actor AND request_key=:key")
    prior = db.execute(prior_sql, values).mappings().one_or_none()
    if prior:
        return _replay(prior, kind, source_id, amount, reason, evidence)
    _, owner, parcel, _, cap, _ = _source(db, kind, source_id)
    _lock_source(db, kind, source_id)
    prior = db.execute(prior_sql, values).mappings().one_or_none()
    if prior:
        return _replay(prior, kind, source_id, amount, reason, evidence)
    if not 0 < amount <= cap - _previous(db, kind, source_id, pending=True):
        raise HTTPException(409, "W04_REFUND_SOURCE_LIMIT")
    row = db.execute(text("""
        INSERT INTO public.w04_wallet_refund(id,source_kind,source_id,beneficiary_id,parcel_id,
                                            amount_vnd,maker_id,request_key,maker_reason,maker_evidence)
        VALUES (:id,:kind,:source,:owner,:parcel,:amount,:actor,:key,:reason,:evidence)
        ON CONFLICT (maker_id,request_key) DO NOTHING RETURNING *
    """), {**values,"owner":owner,"parcel":parcel}).mappings().one_or_none()
    return row or _replay(db.execute(prior_sql, values).mappings().one(),kind,source_id,amount,reason,evidence)


def decide(db, case_id, actor, decision, verified, reason, evidence, movement=None, channel=None):
    params = {"id":case_id,"actor":actor,"reason":reason,"evidence":evidence,
              "status":"APPLIED" if decision=="APPROVE" else "REJECTED"}
    lookup = "SELECT * FROM public.w04_wallet_refund WHERE id=:id"
    row = db.execute(text(lookup), params).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "W04_REFUND_NOT_FOUND")
    if bool(movement)!=bool(channel) or (movement and (row["source_kind"]!="COD_SURPLUS" or decision!="APPROVE")):
        raise HTTPException(422,"W05_EXTERNAL_CHANNEL_INVALID")
    if row["maker_id"] == actor:
        raise HTTPException(403, "W03_DISTINCT_FINANCIAL_CHECKER_REQUIRED")
    if verified != (row["amount_vnd"] if decision=="APPROVE" else None):
        raise HTTPException(409, "W03_CAPITAL_EVIDENCE_MISMATCH")
    kind, source_id = row["source_kind"], row["source_id"]
    if kind in ("DRIVER_FEE","COD_SURPLUS") and decision=="APPROVE" and evidence.casefold()==row["maker_evidence"].casefold():
        raise HTTPException(409,"W05_INDEPENDENT_EVIDENCE_REQUIRED")
    source = _source(db,kind,source_id) if decision=="APPROVE" and row["status"]=="PENDING" else None
    _lock_source(db,kind,source_id)
    row = db.execute(text(lookup+" FOR UPDATE"), params).mappings().one()
    if row["status"] != "PENDING":
        if (row["status"],row["checker_id"],row["checker_reason"],row["checker_evidence"],row.get("movement_ref")) == (
            params["status"],actor,reason,evidence,f'{channel}:{movement.lower()}' if movement else None
        ):
            return row
        raise HTTPException(409, "W04_REFUND_DECISION_CONFLICT")
    if source:
        _, owner, parcel, order, cap, source_account = source
        if owner != row["beneficiary_id"] or parcel != row["parcel_id"]:
            raise HTTPException(409, "W04_REFUND_SOURCE_CHANGED")
        if verified > cap - _previous(db,kind,source_id,excluding=case_id):
            raise HTTPException(409, "W04_REFUND_SOURCE_LIMIT")
        wallet = get_or_create_wallet(db,owner,lock=True) if not movement else None
        beneficiary = db.get(User,owner)
        if wallet and (not wallet.is_active or wallet.currency!="VND" or beneficiary.status!="ACTIVE"):
            raise HTTPException(409,"W04_WALLET_RESTRICTED")
        policy.lock_exposure(db)
        seller = kind in ("SELLER_CAPITAL_DEBIT","SELLER_COMMISSION_REVENUE")
        revenue = kind=="SELLER_COMMISSION_REVENUE"
        if revenue:
            from app.services import seller_finance_service as finance

            balance = finance.available(db,wallet.id)
        elif kind=="DRIVER_FEE":
            from app.services import driver_wallet
            from app.models import DriverProfile

            driver_id=db.scalar(select(DriverProfile.id).where(DriverProfile.user_id==owner))
            balance=driver_wallet.summary(db,driver_id)["available"]
        elif kind=="COD_SURPLUS":
            balance=wallet.balance if wallet else 0
        elif seller:
            balance = verified_capital(db,owner)-spent_capital(db,owner)
        else:
            balance = db.scalar(text("""
                SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal
                WHERE credit_account='DRIVER_REIMBURSEMENT' AND subject_id=:id
            """), {"id":owner})
        # The unused reserve and verified advance are already liabilities.
        # Reclassify them atomically; a refund of a charge adds a new liability.
        delta = verified if kind=="DRIVER_FEE" or (seller and source_account!="PROMOTION_RESERVE") else 0
        report = ledger.custody_report(db)
        if not movement and (report["problems"] or report["custody"]["bank_vnd"] < report["known_net_vnd"]+delta):
            raise HTTPException(409, "W03_BANK_BACKING_REQUIRED")
        from app.services import finance_approval

        finance_approval.enforce_limit(Decimal(verified))
        entry_id=None
        if not movement:
            policy.authorize_internal(db,owner,"REFUND",f"w04-refund:{case_id}",verified,
                                      balance_after=balance+verified,liability_delta=delta)
        else:
            ref=ledger.claim_external_proof(db,movement,"COD_SURPLUS_REFUND",case_id)
            params["movement"]=f"{channel}:{ref}"
        if kind=="COD_SURPLUS":
            from app.services import financial_sources_w05 as w05

            if not movement:
                entry_id=w05.credit_cod_wallet(db,case_id,verified,wallet,owner)
            destination={"BANK":"BANK","CASH":"PLATFORM_CASH"}.get(channel,"CUSTOMER_WALLET")
            event,debit="COD_SURPLUS_REFUND","COD_SURPLUS_PAYABLE"
        elif kind=="DRIVER_FEE":
            event,debit,destination="DRIVER_FEE_REFUND","REFUND_EXPENSE","DRIVER_PAYABLE"
        else:
            entry_id=finance.movement(db,wallet,finance.COMMISSION_REFUND,case_id,verified,balance+verified).id if revenue else None
            destination="SELLER_REVENUE" if revenue else "SELLER_CAPITAL" if seller else "DRIVER_REIMBURSEMENT"
            event="SELLER_WALLET_REFUND" if seller else "DRIVER_COD_WALLET_REFUND"
            debit=source_account if not delta else "REFUND_EXPENSE"
        ledger.post(db,event,case_id,debit,destination,verified,subject=owner,parcel_id=parcel,
                    order_id=order,actor=actor,wallet_ledger_id=entry_id)
        if kind=="DRIVER_COD_ADVANCE" and cap==verified+_previous(db,kind,source_id,excluding=case_id):
            from app.services import cod_service as cod

            job = db.get(DeliveryJob,int(source_id))
            db.add(DeliveryEvent(delivery_id=job.delivery_id,delivery_job_id=job.id,
                event_type=cod.ADMIN_RETURN_VERIFIED,actor_user_id=actor,to_status=job.status,
                metadata_json={"wallet_refund_id":str(case_id),"amount":str(cap)}))
    external=",movement_ref=:movement" if movement else ""
    return db.execute(text(f"""
        UPDATE public.w04_wallet_refund SET status=:status,checker_id=:actor,checker_reason=:reason,
            checker_evidence=:evidence,decided_at=statement_timestamp(){external}
        WHERE id=:id RETURNING *
    """),params).mappings().one()
