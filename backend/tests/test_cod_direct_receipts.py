"""Cash custody needs matching current-attempt proofs, not approval labels alone."""
from decimal import Decimal
from types import SimpleNamespace as Row
from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from app import commercial_cod
from app.config import settings
from app.services import cod_service as cod, driver_wallet


def job(amount='90',outcome='COLLECTED',approved=True,marker=False):
    events=[]
    for n,kind in enumerate((cod.DRIVER_ADVANCE,cod.SELLER_RECEIPT),1):
        events.append(Row(id=n,event_type=kind,metadata_json={'amount':'90' if n==1 else amount,'outcome':'COLLECTED' if n==1 else outcome}))
        events.append(Row(id=10+n,event_type=cod.REVIEW,metadata_json={'report_event_id':n,'approved':approved}))
    if marker:events.append(Row(id=20,event_type='DELIVERY_RETRY_STARTED',metadata_json={}))
    return Row(events=events)


def test_matched_full_current_proofs():
    assert cod.matched_full_advance(job(),Decimal(90))


@pytest.mark.parametrize('amount,outcome,approved,marker',[
    ('40','COLLECTED',True,False),('0','NOT_COLLECTED',True,False),
    ('91','COLLECTED',True,False),('90','COLLECTED',False,False),
    ('90','COLLECTED',True,True),('NaN','COLLECTED',True,False)])
def test_partial_negative_or_old_attempt_is_not_settlement(amount,outcome,approved,marker):
    assert not cod.matched_full_advance(job(amount,outcome,approved,marker),Decimal(90))


def test_new_report_invalidates_prior_approved_proof():
    row=job();row.events.append(Row(id=30,event_type=cod.SELLER_RECEIPT,metadata_json={'amount':'90','outcome':'COLLECTED'}))
    assert not cod.matched_full_advance(row,Decimal(90))


def test_no_prepaid_credit_sql_when_guarded(monkeypatch):
    monkeypatch.setattr(commercial_cod,'guarded',lambda:True)
    db=Mock();driver_wallet.credit_prepaid_delivery(db,123)
    db.execute.assert_not_called()


def test_each_parcel_positive_not_just_total(monkeypatch):
    monkeypatch.setattr(commercial_cod,'guarded',lambda:True)
    commercial_cod.require_positive_parcels({1:(1,90),2:(2,1)})
    for values in ({1:(1,90),2:(2,0)},{1:(1,0)},{1:(1,-1)}):
        with pytest.raises(HTTPException):commercial_cod.require_positive_parcels(values)
