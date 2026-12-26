"""Guarded release must keep refund and settlement evidence independent of delivery."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.models import FinancialCase, Order, SellerFinanceEvent
from app.services import financial_reconciliation
from test_bl312_guarded_payos_pg import create, guarded_payos
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_limited_live_payos_pg import limited_live_payos, payload_for_amount, webhook
from test_minimum_order_payable_pg import minimum_schema


def test_live_payos_finance_requires_applied_receipt_and_blocks_review(limited_live_payos, monkeypatch):
    client_for, sessions, order_request, _, key, calls, _ = limited_live_payos
    buyer = client_for()
    created = create(buyer, payload_for_amount(buyer, order_request))
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    link = buyer.post(f'orders/{order_id}/payments/payos')
    assert link.status_code == 200, link.text
    paid = buyer.post('payments/payos/webhook', json=webhook(key, calls))
    assert paid.status_code == 204, paid.text

    # Classify evidence using LIVE rules on the disposable source. The signed
    # webhook above and the provider transport are synthetic; no merchant call.
    with monkeypatch.context() as live, sessions.begin() as db:
        live.setattr(settings, 'commercial_data_mode', 'LIVE')
        order = db.get(Order, order_id)
        financial_reconciliation.validate_live_payos_collection(db, order)
        case_id = 'fixture-outgoing-reference'
        db.add(SellerFinanceEvent(actor_id=1, subject_type='RECONCILE', subject_id=case_id, action='APPROVED'))
        db.flush()
        proof = {'proof_sha256': 'a' * 64, 'proof_type': 'image/png', 'proof_extension': '.png'}
        verify = financial_reconciliation.require_live_payos_refund_proof
        case = SimpleNamespace(id=case_id, status='PENDING')
        with pytest.raises(HTTPException, match='mã giao dịch tiền vào') as incoming:
            verify(db, order, case, True, Decimal('2000'), 'test-limited-bank', proof)
        assert incoming.value.status_code == 409
        verify(db, order, case, True, Decimal('2000'), 'test-outgoing-transfer', proof)
        db.execute(text("""
            UPDATE public.external_payment_receipts SET amount_vnd=amount_vnd+1
            WHERE disposition='APPLIED'
        """))
        with pytest.raises(HTTPException) as invalid:
            financial_reconciliation.validate_live_payos_collection(db, order)
        assert invalid.value.status_code == 409
        db.execute(text("""
            UPDATE public.external_payment_receipts SET amount_vnd=amount_vnd-1
            WHERE disposition='APPLIED'
        """))
        db.execute(text("""
            INSERT INTO public.external_payment_receipts
                (provider,transaction_id,attempt_id,amount_vnd,disposition)
            SELECT provider,'test-review-only',id,1,'REVIEW'
            FROM public.external_payment_attempts WHERE order_id=:id
        """), {'id': order_id})
        with pytest.raises(HTTPException, match='cần đối soát') as review:
            financial_reconciliation.validate_live_payos_collection(db, order)
        assert review.value.status_code == 409


def test_live_payos_refund_proof_requires_actual_case_approval(checkout, monkeypatch):
    _, sessions, _, _, _ = checkout
    monkeypatch.setattr(settings, 'commercial_data_mode', 'LIVE')
    order = SimpleNamespace(payment=SimpleNamespace(method='PAYOS'))
    case = SimpleNamespace(id='fixture-refund-signed-evidence', status='PENDING')
    proof = {'proof_sha256': 'a' * 64, 'proof_type': 'image/png', 'proof_extension': '.png'}
    amount = Decimal('7200')
    verify = financial_reconciliation.require_live_payos_refund_proof
    with sessions.begin() as db:
        for external, artifact in [(False, proof), (True, None), (True, proof | {'proof_type': 'image/jpeg'})]:
            with pytest.raises(HTTPException, match='ảnh xác nhận') as invalid:
                verify(db, order, case, external, amount, 'test-outgoing-transfer', artifact)
            assert invalid.value.status_code == 409
        with pytest.raises(HTTPException, match='Cần duyệt hồ sơ'):
            verify(db, order, case, True, amount, 'test-outgoing-transfer', proof)
        db.add(SellerFinanceEvent(actor_id=1, subject_type='RECONCILE', subject_id=case.id, action='APPROVED'))
        db.flush()
        verify(db, order, case, True, amount, 'test-outgoing-transfer', proof)
        with pytest.raises(HTTPException, match='Cần duyệt hồ sơ'):
            verify(db, order, SimpleNamespace(id='other-case'), True, amount, 'test-outgoing-transfer', proof)
        db.add(SellerFinanceEvent(actor_id=1, subject_type='RECONCILE', subject_id=case.id, action='FAILED_VERIFIED'))
        db.flush()
        with pytest.raises(HTTPException, match='xác minh chưa chi'):
            verify(db, order, case, True, amount, 'test-outgoing-transfer', proof)


def test_live_payos_refund_cannot_release_unknown_execution(limited_live_payos, monkeypatch):
    client_for, sessions, order_request, _, key, calls, _ = limited_live_payos
    buyer = client_for()
    created = create(buyer, payload_for_amount(buyer, order_request))
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    assert buyer.post(f'orders/{order_id}/payments/payos').status_code == 200
    assert buyer.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 204
    case_id = 'fixture-cash-refund-unknown'
    with monkeypatch.context() as live, sessions.begin() as db:
        live.setattr(settings, 'commercial_data_mode', 'LIVE')
        # The core refund rule can still be reached from an unguarded service
        # profile. The release guard itself stays on in the actual candidate.
        live.setattr(settings, 'commercial_operational_guard_enabled', False)
        parcel_id = db.get(Order, order_id).seller_orders[0].id
        row = FinancialCase(id=case_id, parcel_id=parcel_id, kind='REFUND', status='PENDING',
                            request_key='fixture-request-unknown', reason_code='CUSTOMER_RETURN',
                            submitted_by=1, evidence_ref='test-bank-pending',
                            details={'channel': 'PAYOS', 'goods': '2000', 'freight': '0'})
        db.add(row)
        db.add(SellerFinanceEvent(actor_id=1, subject_type='RECONCILE', subject_id=case_id, action='UNKNOWN'))
        db.flush()
        with pytest.raises(HTTPException, match='chưa xác định kết quả') as hold:
            financial_reconciliation.decide_case(db, case_id, 1, 'REJECTED', 'EVIDENCE_REJECTED', None, None, None)
        assert hold.value.status_code == 409
        assert row.status == 'PENDING' and row.movement_ref is None
        assert db.get(Order, order_id).payment.status == 'PAID'
