import base64
from hashlib import sha256
from io import BytesIO

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app.api import seller_finance
from app.auth import current_user, hash_password
from app.config import settings
from app.models import SellerFinanceEvent, WalletTransaction
from app.services import finance_approval
from test_commercial_ai_mis import _paid_incident_fixture
from test_full_demo_acceptance import demo_db


@pytest.fixture
def single(demo_db, monkeypatch):
    actor = demo_db["users"]["admin"]
    actor.password_hash = hash_password("password-for-fixture-only")
    demo_db["db"].commit()
    for field, value in {"app_env": "commercial_live", "commercial_finance_approval_mode": "SINGLE_ADMIN",
                         "seller_finance_enabled": True, "financial_reconciliation_enabled": True,
                         "financial_admin_user_ids": {actor.id}}.items():
        monkeypatch.setattr(settings, field, value)
    monkeypatch.setattr(finance_approval, "limit_identity", lambda *args: None)
    return demo_db


def test_operation_confirmation_requires_admin_and_binds_request(single):
    actor = single["users"]["admin"]
    app = FastAPI()
    app.include_router(seller_finance.router, prefix="/api/v1")
    chosen = [actor]
    app.dependency_overrides[current_user] = lambda: chosen[0]
    path = "/admin/finance/example"
    body = b'{"amount":100}'
    alternate = path + "-other"

    @app.post("/api/v1" + path, dependencies=[Depends(finance_approval.confirm_sensitive)])
    @app.post("/api/v1" + alternate, dependencies=[Depends(finance_approval.confirm_sensitive)])
    async def action(request: Request):
        return await request.json()

    client = TestClient(app)
    approval_path = "/api/v1/admin/finance/confirmation"
    payload = {"password": "password-for-fixture-only", "path": path, "fingerprint": sha256(body).hexdigest()}
    assert client.post("/api/v1" + path, content=body).status_code == 403
    assert client.post(approval_path, json={**payload, "password": "wrong"}).status_code == 403
    for role in ("customer", "seller", "driver"):
        chosen[0] = single["users"][role]
        assert client.post(approval_path, json=payload).status_code == 403
    chosen[0] = actor
    response = client.post(approval_path, json=payload)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    headers = {"X-Finance-Confirmation": response.json()["confirmation"]}
    assert client.post("/api/v1" + path, content=b'{"amount":101}', headers=headers).status_code == 403
    assert client.post("/api/v1" + alternate, content=body, headers=headers).status_code == 403
    assert client.post("/api/v1" + path, content=body, headers=headers).json() == {"amount": 100}
    assert client.post("/api/v1" + path, content=body,
                       headers={**headers, "Idempotency-Key": "different-operation"}).status_code == 403
    expected_key = "qa07-original-request"
    keyed = client.post(approval_path, json={**payload, "idempotency_key": expected_key})
    assert keyed.status_code == 200
    keyed_headers = {"X-Finance-Confirmation": keyed.json()["confirmation"], "Idempotency-Key": expected_key}
    assert client.post("/api/v1" + path, content=body, headers=keyed_headers).status_code == 200
    changed = client.post("/api/v1" + path, content=body, headers={**keyed_headers, "Idempotency-Key": "other"})
    assert changed.status_code == 403
    actor.session_version = "rotated"
    assert client.post("/api/v1" + path, content=body, headers=headers).status_code == 403


@pytest.mark.parametrize("method", ["WALLET", "PAYOS"])
def test_same_admin_financial_case_is_audited_without_double_refund(single, method, tmp_path, monkeypatch):
    monkeypatch.setattr(seller_finance, "_MEDIA_DIR", tmp_path)
    db = single["db"]
    order, parcel, _, _, _, _, actor = _paid_incident_fixture(single, method=method)
    row = seller_finance.reconciliation.submit_case(db, parcel.id, "REFUND", actor.id, "case-12345",
        "OTHER_VERIFIED", "order-fixture", {"goods": "90", "freight": "10", "seller_share": "0",
         "channel": method, "funded_by": "PLATFORM", "cancel_unfulfilled": True})
    db.commit()
    base = {"evidence_ref": "bank-proof", "verified_amount": "100", "reason": "EVIDENCE_VERIFIED"}
    if method == "PAYOS":
        with pytest.raises(HTTPException, match="Cần duyệt"):
            seller_finance.review_reconciliation(row.id, seller_finance.CaseDecisionIn(status="APPLIED", **base), actor, db)
        db.rollback()
        seller_finance.review_reconciliation(row.id, seller_finance.CaseDecisionIn(status="APPROVED", **base), actor, db)
        assert order.payment_status == "PAID"
        assert db.scalar(select(func.count()).select_from(SellerFinanceEvent).where(
            SellerFinanceEvent.subject_id == row.id, SellerFinanceEvent.action == "APPROVED",
            SellerFinanceEvent.actor_id == actor.id)) == 1
        output = BytesIO()
        Image.new("RGB", (8, 8), "#b3ffcc").save(output, format="PNG")
        base.update(movement_ref="bank-transfer-proof", transfer_image=base64.b64encode(output.getvalue()).decode())
    decision = seller_finance.CaseDecisionIn(status="APPLIED", **base)
    if method == "PAYOS":
        def fail_publish(*args):
            raise OSError("TEST storage failure")
        with monkeypatch.context() as fault:
            fault.setattr(seller_finance.os, "link", fail_publish)
            with pytest.raises(HTTPException) as error:
                seller_finance.review_reconciliation(row.id, decision, actor, db)
            assert error.value.status_code == 503
        db.rollback()
        assert row.status == "PENDING" and order.payment_status == "PAID" and not list(tmp_path.iterdir())
    for _ in range(2):
        result = seller_finance.review_reconciliation(row.id, decision, actor, db)
        assert result["status"] == "APPLIED"
        assert result["reviewed_by"] == result["submitted_by"] == actor.id
    if method == "PAYOS":
        proof_file, = tmp_path.iterdir()
        proof_file.write_bytes(b"damaged TEST file")
        with pytest.raises(HTTPException) as damaged:
            seller_finance.reconciliation_evidence(row.id, actor, db)
        assert damaged.value.status_code == 409
        with pytest.raises(HTTPException) as mismatch:
            seller_finance.review_reconciliation(row.id, decision, actor, db)
        assert mismatch.value.status_code == 409 and proof_file.read_bytes() == b"damaged TEST file"
    assert order.payment_status == "REFUNDED"
    assert db.scalar(select(func.count()).select_from(WalletTransaction).where(
        WalletTransaction.tx_type == "REFUND")) == (1 if method == "WALLET" else 0)
    assert len(list(tmp_path.iterdir())) == (1 if method == "PAYOS" else 0)


def test_approval_limit_and_multi_admin_are_preserved(single, monkeypatch):
    with pytest.raises(HTTPException, match="hạn mức"):
        finance_approval.enforce_limit(settings.commercial_finance_transaction_limit_vnd + 1)
    assert not finance_approval.requires_distinct(1, 1)
    monkeypatch.setattr(settings, "commercial_finance_approval_mode", "MULTI_ADMIN")
    assert finance_approval.requires_distinct(1, 1)
    monkeypatch.setattr(settings, "commercial_finance_approval_mode", "SINGLE_ADMIN")
    monkeypatch.setattr(settings, "app_env", "academic_demo")
    assert finance_approval.requires_distinct(1, 1)
