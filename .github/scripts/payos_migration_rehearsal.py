"""Validate the exact TEST migration's clean reversal and protected financial history."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from test_prepaid_driver_payos_pg import (admin_decision_windows, catalog, checkout, claims, funded_checkout,
    freight, lifecycle, local_target, mixed_voucher_target, prepaid_driver_target, prepaid_voucher_target,
    shipping_order_target, shipping_voucher_target, stock, carrier_finance)
from test_external_finance import confirmed
from test_marketplace_postgres_migrations import script

up = '20261220_local_shipping_payos_test.up.sql'
down = '20261220_local_shipping_payos_test.down.sql'


def prepaid_state(db):
    query = text("""
        SELECT to_regclass('public.local_shipping_payos_accounting')::text,
               to_regprocedure('public.local_shipping_voucher_method(jsonb)')::text,
               EXISTS (SELECT FROM pg_trigger WHERE tgname='local_shipping_payos_accounting_required')
    """)
    return tuple(db.execute(query).one())


def funding_code(db):
    source = db.scalar(text("SELECT pg_get_functiondef('public.post_local_shipping_funding_event()'::regprocedure)"))
    return sha256(source.encode()).hexdigest()


def test_clean_test_database_can_apply_reverse_and_apply_again(prepaid_driver_target):
    _, sessions, _, _ = prepaid_driver_target
    with sessions.begin() as db:
        old_funding_code = funding_code(db)
        assert prepaid_state(db) == (None, None, False)
        script(db, up)
        ready = prepaid_state(db)
        assert ready[0] and ready[1] and ready[2]
        assert funding_code(db) != old_funding_code
        script(db, down)
        assert prepaid_state(db) == (None, None, False)
        assert funding_code(db) == old_funding_code
        script(db, up)
        assert prepaid_state(db) == ready
        script(db, down)


def test_issued_policy_refuses_reverse_and_preserves_installed_accounting(prepaid_voucher_target, funded_checkout):
    _, sessions, actor, _ = prepaid_voucher_target
    actor[0] = 1
    now = datetime.now(timezone.utc)
    issue = {'code':'LOCAL-PAYOS-HISTORY-TEST','fulfillment':['INTERNAL'],'payment_method':'PAYOS',
             'shop_id':1,'funding_source':'PLATFORM_FUNDED','starts_at':(now-timedelta(minutes=1)).isoformat(),
             'ends_at':(now+timedelta(hours=1)).isoformat(),'fixed_vnd':2000,'budget_vnd':2000,
             'usage_limit':1,'per_customer_limit':1}
    result, _, _ = confirmed(funded_checkout, '/api/v1/admin/shipping-vouchers', issue)
    assert result.status_code == 201 and result.json()['version'] == 'shipping-local-prepaid-v1'
    sql = text("SELECT count(*) FROM public.shipping_voucher_preview_policies WHERE version='shipping-local-prepaid-v1'")
    with sessions.begin() as db:
        installed, code, issued = prepaid_state(db), funding_code(db), db.scalar(sql)
        assert issued == 1
        with pytest.raises(DBAPIError, match='Preserve issued local PAYOS vouchers and financial history'):
            with db.begin_nested():
                script(db, down)
        assert prepaid_state(db) == installed and funding_code(db) == code and db.scalar(sql) == issued
