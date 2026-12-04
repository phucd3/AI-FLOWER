"""Minimized, read-only Admin lookup against recorded payOS intents and receipts."""
import re

from sqlalchemy import text

from app.contact_validation import person_name
from app.services.payos_description import (
    payment_lookup_fields, qr_fields, reference_from_code,
)


MATCHES = {
    "code": "source.reference = :reference AND source.kind = :prefix",
    "order": "source.kind = 'AFD' AND (source.order_code = :key OR source.order_id::text = :key)",
    "bank": """EXISTS (SELECT FROM public.external_payment_receipts r
        WHERE r.provider='PAYOS' AND r.transaction_id=:key AND
        (r.attempt_id=source.attempt_id OR r.wallet_funding_id=source.funding_id))""",
    "account": "strpos(source.qr_payload,:key) > 0",
}

LEGACY_PURPOSES = {"AIFLOWER", "AI FLOWER"}


def lookup(db, kind: str, value: str, *, include_funding: bool) -> dict:
    key = value.strip()
    args = {"key": key, "bank_key": key if kind == "bank" else None}
    match = MATCHES[kind]
    if kind == "code":
        key = key.upper()
        reference = reference_from_code(key)
        if reference is None:
            raise ValueError("Mã giao dịch không hợp lệ.")
        args.update(reference=str(reference), prefix=key[:3])
    elif kind == "order":
        key = key.removeprefix("#")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", key):
            raise ValueError("Mã đơn không hợp lệ.")
        args["key"] = key
    elif kind == "bank" and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
        raise ValueError("Mã tham chiếu ngân hàng không hợp lệ.")
    elif kind == "account" and not re.fullmatch(r"[0-9]{4}", key):
        raise ValueError("Nhập 4 số cuối tài khoản nhận trong QR.")

    wallet_rows = """
        UNION ALL
        SELECT f.id, NULL::uuid, f.id, f.reference::text,
               CASE WHEN l.tx_type='SELLER_PAYOS_TOPUP' THEN 'AFS'
                    WHEN l.tx_type='PAYOS_TOPUP' THEN 'AFV'
                    WHEN u.role='SELLER' THEN 'AFS' ELSE 'AFV' END,
               NULL, NULL, f.customer_id, f.status, f.amount_vnd, f.created_at, f.qr_payload
        FROM public.customer_wallet_fundings f
        JOIN public.users u ON u.id=f.customer_id
        LEFT JOIN public.wallet_transactions l ON l.id=f.ledger_id
        WHERE f.provider='PAYOS'
    """ if include_funding else ""
    statement = text(f"""
        WITH source(id,attempt_id,funding_id,reference,kind,order_id,order_code,owner_id,status,amount_vnd,created_at,qr_payload) AS (
            SELECT a.id,a.id,NULL::uuid,a.reference,'AFD',o.id,o.order_code,o.customer_id,
                   a.status,a.amount_vnd,a.created_at,a.qr_payload
            FROM public.external_payment_attempts a JOIN public.orders o ON o.id=a.order_id
            WHERE a.provider='PAYOS'
            {wallet_rows}
        ), matched AS (
            SELECT * FROM source WHERE {match}
            ORDER BY created_at DESC, kind, id LIMIT 101
        )
        SELECT m.*,owner.full_name AS owner_name,owner.role AS owner_role,
               coalesce(receipt.verified,false) AS verified,coalesce(receipt.review,false) AS review,
               receipt.reference_tail
        FROM matched m
        JOIN public.users owner ON owner.id=m.owner_id
        LEFT JOIN LATERAL (
            SELECT bool_or(r.disposition='APPLIED') AS verified,bool_or(r.disposition='REVIEW') AS review,
                max(right(r.transaction_id,6)) FILTER (WHERE CASE WHEN CAST(:bank_key AS text) IS NULL
                    THEN r.disposition='APPLIED' ELSE r.transaction_id=:bank_key END) AS reference_tail
            FROM public.external_payment_receipts r WHERE r.provider='PAYOS'
              AND (r.attempt_id=m.attempt_id OR r.wallet_funding_id=m.funding_id)
        ) receipt ON true
        ORDER BY m.created_at DESC,m.kind,m.id
    """)
    candidates = db.execute(statement, args).mappings().all()
    result = []
    for row in candidates:
        purpose, account = qr_fields(row["qr_payload"])
        if kind == "account" and (not account or account[-4:] != key):
            continue
        code = payment_lookup_fields(row["reference"], row["kind"], None)["transaction_code"]
        # Older accounts and provider remarks may contain free-form data.
        # Only release a display name and VietQR purposes issued by AI FLOWER.
        try:
            display_name = person_name(row["owner_name"])
        except ValueError:
            display_name = None
        disclosed_purpose = purpose if purpose in LEGACY_PURPOSES or purpose == code else None
        result.append({
            "transaction_code":code,
            "transfer_description":disclosed_purpose,
            "transfer_description_withheld":purpose is not None and disclosed_purpose is None,
            "flower_account":{"id":row["owner_id"], "display_name":display_name, "role":row["owner_role"]},
            "funding_id":row["funding_id"],
            "kind":row["kind"], "order_id":row["order_id"], "order_code":row["order_code"],
            "amount_vnd":row["amount_vnd"], "status":row["status"], "created_at":row["created_at"],
            "verified":row["verified"], "requires_review":(row["review"] or row["status"] in ("UNKNOWN", "REVIEW")
                                                         or (row["status"] == "PAID" and not row["verified"])),
            "bank_reference_tail":row["reference_tail"], "account_tail":account[-4:] if account else None,
        })
    return {"rows":result[:50], "truncated":len(result)>50 or len(candidates)>100}
