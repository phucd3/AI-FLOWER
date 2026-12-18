"""Local freight migrations preserve the prior carrier policy and issued history."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.routes import ShippingVoucherHoldIn, ShippingVoucherIssueIn
from app.config import settings
from app.models import User
from app.services import local_shipping_vouchers, shipping_voucher_orders, shipping_voucher_preview
from test_catalog_verified_sales_search import catalog
from test_external_claims import claims
from test_external_checkout import checkout
from test_external_finance import carrier_finance
from test_external_lifecycle import lifecycle
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_marketplace_postgres_migrations import script
from test_mixed_voucher_reservations_pg import mixed_voucher_target, shipping_order_target, shipping_voucher_target


FUNDING = '20261219_a_local_shipping_funding_test'
ALLOCATION = '20261219_b_local_shipping_vouchers_test'


def test_internal_issuance_and_rollback_preserve_carrier_contract(shipping_order_target, monkeypatch):
    _, sessions, *_ = shipping_order_target
    monkeypatch.setattr(settings, 'financial_admin_user_ids', {1})
    now = datetime.now(timezone.utc)
    offer = ShippingVoucherIssueIn(code='LOCAL-TEST', funding_source='PLATFORM_FUNDED', fulfillment=['INTERNAL'],
                                  starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=1),
                                  fixed_vnd=9_003, usage_limit=1, per_customer_limit=1, budget_vnd=9_003)
    with sessions.begin() as db:
        script(db, FUNDING + '.up.sql')
        script(db, ALLOCATION + '.up.sql')
        assert local_shipping_vouchers.available(db)
        script(db, ALLOCATION + '.down.sql')
        assert not local_shipping_vouchers.available(db)
        assert shipping_voucher_orders.installed(db)
        script(db, ALLOCATION + '.up.sql')

        with db.begin_nested() as history:
            admin = db.get(User, 1)
            result = shipping_voucher_orders.issue(db, admin, offer, expected_source='PLATFORM_FUNDED')
            assert result['budget_vnd'] == 9_003
            assert shipping_voucher_orders.issue(db, admin, offer, expected_source='PLATFORM_FUNDED') == result
            with monkeypatch.context() as rate_policy:
                rate_policy.setattr(settings, 'driver_earning_rate', Decimal('0.8'))
                expires = now + timedelta(minutes=10)
                date = (now + timedelta(days=1)).date()
                cart = [SimpleNamespace(id=11)]
                proof = shipping_voucher_preview.quote_proof(db, 2, 1, 'INTERNAL', 'Hà Nội', [11], date,
                                                             Decimal('300000'), Decimal('9003'), expires)
                hold = ShippingVoucherHoldIn(hold_id=uuid4(), voucher_code=offer.code, proofs=[proof],
                                             expected_discounts_vnd={'1:INTERNAL': 9003})
                _, created = shipping_voucher_preview.create_hold(db, 2, hold, verify_cart=lambda _: None)
                assert created
                quote_terms = dict(hold_id=hold.hold_id, customer_id=2, shop_id=1, lines=cart, gross_goods=300_000,
                                   gross_fee=9_003, city='Hà Nội', service_date=date)
                snapshot = local_shipping_vouchers.allocation(db, **quote_terms)
                assert snapshot['driver_entitlement_vnd'] == 7_202
                assert snapshot['driver_earning_rate'] == '0.8'
                assert snapshot['customer_shipping_vnd'] == 0
                budget = shipping_voucher_orders.financial_summary(db, admin, offer.code)
                assert budget['active_uses'] == 1 and budget['reserved_vnd'] == 9_003
                assert budget['used_vnd'] == budget['local_net_funding_vnd'] == 0
                assert budget['local_platform_reversed_vnd'] == budget['local_seller_reversed_vnd'] == 0
                # Both rates round to 7,202 VND. Eligibility still requires the quoted policy.
                rate_policy.setattr(settings, 'driver_earning_rate', Decimal('0.800001'))
                with pytest.raises(HTTPException, match='Báo giá cước hoặc các dòng hàng đã thay đổi'):
                    local_shipping_vouchers.allocation(db, **quote_terms)
                with pytest.raises(HTTPException, match='Cần báo giá cước còn hiệu lực'):
                    shipping_voucher_preview._verified_groups(2, hold.proofs)
            flags = db.execute(text("""
                SELECT has_table_privilege('flower_commercial_api','public.local_shipping_voucher_allocations','INSERT'),
                       has_table_privilege('flower_commercial_api','public.local_shipping_voucher_allocations','UPDATE'),
                       has_table_privilege('flower_commercial_api','public.local_shipping_voucher_allocations','DELETE')
            """)).one()
            assert tuple(flags) == (True, False, False)
            with pytest.raises(DBAPIError, match='Preserve local shipping voucher history'), db.begin_nested():
                script(db, ALLOCATION + '.down.sql')
            history.rollback()

        script(db, ALLOCATION + '.down.sql')
        script(db, FUNDING + '.down.sql')
        assert not local_shipping_vouchers.installed(db)
        assert shipping_voucher_orders.installed(db)
