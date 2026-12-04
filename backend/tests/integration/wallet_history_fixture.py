"""Seed an already-reconciled synthetic Customer funding for legacy-schema tests."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import text

from app.config import settings
from app.services import wallet_funding
from app.services.wallet_service import record_payos_funding_credit


def legacy_customer_credit(db, user_id, amount, reference):
    allowed = (
        settings.commercial_live and settings.commercial_data_mode == "TEST"
        and db.scalar(text("SELECT data_mode='TEST' FROM public.commercial_provenance"))
    )
    if not allowed:
        raise RuntimeError("Historical fixture requires Commercial TEST provenance")
    funding_id, link = uuid4(), uuid4().hex
    row = db.execute(text("""
        INSERT INTO public.customer_wallet_fundings
            (id,customer_id,idempotency_key,provider,reference,amount_vnd,status,expires_at,provider_link_id)
        VALUES (:id,:owner,:key,'PAYOS',nextval('public.external_payos_order_code'),:amount,'PENDING',:expires,:link)
        RETURNING *
    """), {"id":funding_id,"owner":user_id,"key":uuid4(),"amount":amount,"link":link,
           "expires":datetime.now(timezone.utc)+timedelta(minutes=10)}).mappings().one()
    wallet_funding.record_receipt(db, row, reference, amount, "APPLIED")
    entry = record_payos_funding_credit(db, user_id, Decimal(amount), str(funding_id))
    db.execute(text("""
        UPDATE public.customer_wallet_fundings SET status='PAID',ledger_id=:ledger WHERE id=:id
    """), {"ledger":entry.id,"id":funding_id})
