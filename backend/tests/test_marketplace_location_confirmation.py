"""Owner attestation is explicit, exact, scoped and blocked by Admin risk flags."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app.api.address_search import OwnerConfirmationIn, confirm_owner_location
from app.config import settings
from app.models import CustomerAddress, RoutingLocationApproval
from app.services.location_proof_service import issue_location_proof, _decode, _proof_key
from app.services.routing_location_service import approval_revision, revoke_location_approval, review_location
from app.admin_operations_models import AdminOperationAudit
from test_catalog_verified_sales_search import catalog


def point():
    return SimpleNamespace(address='48 Ngọc Trục, phường Đại Mỗ', city='Hà Nội',
        district='Nam Từ Liêm', latitude=21.0001, longitude=105.8001)


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setattr(settings, 'jwt_secret', SecretStr('owner-location-unit-test-key-long-enough'))


@pytest.mark.parametrize('role,kind', [('CUSTOMER', 'customer-address'), ('SELLER', 'shop')])
def test_owner_proof_requires_explicit_confirmation_and_binds_full_address(role, kind, monkeypatch):
    monkeypatch.setattr(settings, 'recovery_mode', False)
    user = SimpleNamespace(id=42, role=role)
    payload = OwnerConfirmationIn(**vars(point()), confirmed=True)
    with patch('app.api.address_search.limit_address_lookup'), \
         patch('app.api.address_search.vietmap_lookup', side_effect=AssertionError('No provider')):
        result = confirm_owner_location(payload, user)
    assert result['verification_source'] == 'OWNER_CONFIRMED'
    claims = _decode(result['location_verification_token'], user, kind, point())
    assert claims['scope'] == 'exact-address-v1'
    assert claims['exp'] - claims['iat'] <= 600
    for changed in [dict(address='50 Ngọc Trục, phường Đại Mỗ'), dict(latitude=21.0002), dict(city='Hồ Chí Minh')]:
        other = SimpleNamespace(**{**vars(point()), **changed})
        with pytest.raises(HTTPException, match='LOCATION_VERIFICATION_MISMATCH'):
            _decode(result['location_verification_token'], user, kind, other)
    with pytest.raises(HTTPException, match='LOCATION_VERIFICATION_MISMATCH'):
        _decode(result['location_verification_token'], SimpleNamespace(id=43, role=role), kind, point())


@pytest.mark.parametrize('role', ['ADMIN', 'DRIVER'])
def test_other_roles_cannot_mint_owner_proofs(role):
    with pytest.raises(HTTPException) as denied:
        confirm_owner_location(OwnerConfirmationIn(**vars(point()), confirmed=True), SimpleNamespace(id=1, role=role))
    assert denied.value.status_code == 403


def test_owner_proof_allows_absent_district_without_relaxing_pin_binding(monkeypatch):
    monkeypatch.setattr(settings, 'recovery_mode', False)
    user = SimpleNamespace(id=42, role='CUSTOMER')
    location = {**vars(point()), 'district': ''}
    with patch('app.api.address_search.limit_address_lookup'):
        result = confirm_owner_location(OwnerConfirmationIn(**location, confirmed=True), user)
    claims = _decode(result['location_verification_token'], user, 'customer-address', SimpleNamespace(**location))
    assert claims['source'] == 'OWNER_CONFIRMED'
    with pytest.raises(ValidationError):
        OwnerConfirmationIn(**{**location, 'district': 'A'}, confirmed=True)
    with pytest.raises(HTTPException, match='LOCATION_VERIFICATION_MISMATCH'):
        _decode(result['location_verification_token'], user, 'customer-address', point())


def test_false_confirmation_recovery_and_malformed_values_are_denied(monkeypatch):
    user = SimpleNamespace(id=42, role='CUSTOMER')
    monkeypatch.setattr(settings, 'recovery_mode', False)
    with pytest.raises(HTTPException) as refused:
        confirm_owner_location(OwnerConfirmationIn(**vars(point()), confirmed=False), user)
    assert refused.value.status_code == 422
    monkeypatch.setattr(settings, 'recovery_mode', True)
    with pytest.raises(HTTPException) as refused:
        confirm_owner_location(OwnerConfirmationIn(**vars(point()), confirmed=True), user)
    assert refused.value.status_code == 503
    for changes in [dict(latitude=float('nan')), dict(longitude=181), dict(confirmed='true'),
                    dict(address=' \x00 '), dict(address='abc'), dict(extra='forged')]:
        with pytest.raises(ValidationError):
            OwnerConfirmationIn(**{**vars(point()), 'confirmed': True, **changes})


def test_owner_source_cannot_use_provider_pin_scope():
    with pytest.raises(ValueError):
        issue_location_proof(SimpleNamespace(id=2, role='CUSTOMER'), 'customer-address', point(),
                             'OWNER_CONFIRMED', 'self declaration', provider_pin=True)


def test_admin_review_flag_survives_address_edits_and_requires_admin_review(catalog):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        from app.models import User
        address = CustomerAddress(customer_id=2, recipient_name='Khách Thử', recipient_phone='0901234567', **vars(point()))
        db.add(address); db.flush(); address_id = address.id
    with sessions() as db:
        admin = db.get(User, 1)
        assert review_location(db, admin, 'customer-address', address_id, revoke=True) == dict(verified=False, review_required=True)
    with sessions.begin() as db:
        address = db.get(CustomerAddress, address_id)
        address.address = '50 Ngọc Trục, phường Đại Mỗ'
        revoke_location_approval(db, 'customer-address', address_id)
        assert db.get(RoutingLocationApproval, ('customer-address', address_id)).review_required
        assert approval_revision(db, 'customer-address', address) is None
    with sessions() as db:
        from app.services.routing_location_service import location_fingerprint
        address = db.get(CustomerAddress, address_id)
        result = review_location(db, db.get(User, 1), 'customer-address', address_id,
            confirmation=(location_fingerprint('customer-address', address), 'Đã kiểm tra vị trí được báo cáo'))
        assert result['verified'] and not result['review_required']
        assert db.scalar(select(AdminOperationAudit).where(AdminOperationAudit.action == 'LOCATION_REVOKE'))
        assert db.scalar(select(AdminOperationAudit).where(AdminOperationAudit.action == 'LOCATION_REVIEW'))
