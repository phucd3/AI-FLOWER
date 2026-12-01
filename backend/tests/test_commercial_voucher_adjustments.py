from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import commercial_vouchers as vouchers


def refund_line(item, cash, seller, platform, *, prior=0, reversed=False, rule="PRORATE_VERIFIED_LINES"):
    return {"id": item, "cash": Decimal(cash), "seller_vnd": seller, "platform_vnd": platform,
            "prior": Decimal(prior), "policy": rule, "funding_reversed": reversed}


def plan(monkeypatch, lines, goods, **proof):
    # The persisted funding rows and authorized case evidence are inputs.
    # Exercise the same allocation code called by intake and by verified payout.
    monkeypatch.setattr(vouchers, "refund_lines", lambda db, parcel, excluding: lines)
    db = SimpleNamespace(scalar=lambda query: None)
    return vouchers._refund_plan(db, SimpleNamespace(id=7), {"goods": goods, **proof}, "test-case")


@pytest.mark.parametrize("evidence", [{"failed_return": True, "return_check_id": 42}, {"cancel_unfulfilled": True}])
def test_full_parcel_proof_reverses_free_line_without_refunding_cash(monkeypatch, evidence):
    free = refund_line(1, 0, 60, 40)
    assert plan(monkeypatch, [free], 0, **evidence) == [
        {"item": 1, "goods": 0, "seller": 60, "platform": 40}]


def test_delivered_customer_can_keep_free_item_when_refund_covers_other_goods(monkeypatch):
    lines = [refund_line(1, 0, 60, 40), refund_line(2, 20, 0, 0, rule=None)]
    assert plan(monkeypatch, lines, 20) == [{"item": 2, "goods": 20, "seller": 0, "platform": 0}]
    assert plan(monkeypatch, lines, 0, refund_lines=[{"item_id": 1, "goods_vnd": 0}]) == [
        {"item": 1, "goods": 0, "seller": 60, "platform": 40}]


def test_duplicate_and_out_of_scope_free_line_evidence_rejected(monkeypatch):
    with pytest.raises(HTTPException):
        plan(monkeypatch, [refund_line(1, 0, 60, 40, reversed=True)], 0,
             refund_lines=[{"item_id": 1, "goods_vnd": 0}])
    with pytest.raises(HTTPException):
        plan(monkeypatch, [refund_line(1, 0, 60, 40)], 0,
             refund_lines=[{"item_id": 99, "goods_vnd": 0}])
    assert plan(monkeypatch, [refund_line(1, 0, 60, 40, reversed=True)], 0, cancel_unfulfilled=True) == []


def test_partial_failed_refund_keeps_free_line_until_final_goods_refund(monkeypatch):
    lines = [refund_line(1, 0, 60, 40), refund_line(2, 20, 0, 0, rule=None)]
    assert plan(monkeypatch, lines, 5, failed_return=True, return_check_id=42) == [
        {"item": 2, "goods": 5, "seller": 0, "platform": 0}]
    assert plan(monkeypatch, lines, 20, failed_return=True) == [
        {"item": 2, "goods": 20, "seller": 0, "platform": 0}]
