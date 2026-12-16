"""Independent real-PG refund-period and cohort-report oracles.

All operations use genuine TEST HTTP/step-up/payment fixtures. Only the report
read boundaries are projected into virtual days; no ledger, case, payment,
stock proof or timestamp is rewritten. This proves arithmetic/additivity, not
literal overnight passage or provider execution. MIS remains a current-state
created/paid/settled cohort report, not a transaction-period income statement.
"""
import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import text

from app.services import inventory_costing_report as costing
from test_external_refund_workflow import resolution, intake
from test_external_finance import carrier_finance, apply
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


def _history(sessions):
    tables = (('seller_settlements', 'seller_order_id'),
              ('financial_cases', 'id'), ('wallet_transactions', 'id'),
              ('seller_obligation_entries', 'id'), ('inventory_issues', 'order_item_id,batch_id'),
              ('inventory_movements', 'id'), ('external_return_cost_basis', 'movement_id'),
              ('external_refund_verifications', 'case_id'),
              ('commercial_voucher_funding_refunds', 'case_id,order_item_id'),
              ('payments', 'id'))
    with sessions() as db:
        values = [db.scalar(text(f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY {key}), '[]'::jsonb)::text FROM {table} t"))
                  for table, key in tables]
    return sha256(repr(values).encode()).hexdigest()


def _report(target, first, length=1, *, export=False):
    client, _, _, actor, _ = target
    actor[0] = 3
    result = client.get('/api/v1/seller/inventory-costing/1/report' + ('.csv' if export else ''),
                        params=dict(start=first.isoformat(), end=(first + timedelta(days=length)).isoformat()))
    assert result.status_code == 200, result.text
    return result.text if export else result.json()


def _csv_summary(value):
    return {row[0]: row[1] for row in csv.reader(io.StringIO(value.lstrip('\ufeff')))
            if len(row) == 2}


def test_verified_refund_has_its_own_virtual_period_and_preserves_cohort_report_semantics(carrier_finance, monkeypatch):
    target, _ = carrier_finance
    client, sessions, _, actor, _ = target
    oid, pid, rid, item = resolution(target, quantity=2, authorized=1, settled=True)
    submitted, _, _ = intake(target, pid, rid, item)
    assert submitted.status_code == 201, submitted.text
    cid = submitted.json()['id']
    executed, _, _ = apply(target, cid, 400000)
    assert executed.status_code == 200, executed.text
    with sessions() as db:
        settled = db.scalar(text('SELECT created_at FROM seller_settlements WHERE seller_order_id=:id'), dict(id=pid))
        reviewed = db.scalar(text('SELECT reviewed_at FROM financial_cases WHERE id=:id'), dict(id=cid))
        verified = db.scalar(text('SELECT recorded_at FROM external_refund_verifications WHERE case_id=:id'), dict(id=cid))
        credit = db.execute(text("SELECT amount,created_at FROM wallet_transactions WHERE tx_type='SELLER_SETTLEMENT' AND reference_id=:id"), dict(id=str(pid))).one()
        recovery = db.execute(text("SELECT amount,created_at FROM wallet_transactions WHERE tx_type='SELLER_REFUND_RECOVERY' AND reference_id=:id"), dict(id=cid)).one()
        assert credit.amount == 860000 and recovery.amount == 380000
        assert settled < reviewed and settled < verified and settled < recovery.created_at
        assert db.scalar(text("SELECT coalesce(sum(amount),0) FROM seller_obligation_entries WHERE parcel_id=:id AND kind='REFUND'"), dict(id=pid)) == 0
        assert db.scalar(text('SELECT count(*) FROM inventory_movements')) == 0
        assert db.scalar(text('SELECT sum(quantity*unit_cost) FROM inventory_issues')) == 50000
        before_settlement = db.scalar(text('SELECT to_jsonb(s)::text FROM seller_settlements s WHERE seller_order_id=:id'), dict(id=pid))
    history_before = _history(sessions)

    # A is the original settlement, B is the later refund/verified recovery.
    # The SQL predicates and day bucketing use exactly the same monotonic axis.
    boundary = settled + (min(reviewed, verified, recovery.created_at) - settled) / 2
    assert settled < boundary < min(reviewed, verified, recovery.created_at)
    first = date(2000, 1, 1)
    bounds = {first: min(settled, credit.created_at) - timedelta(microseconds=1),
              first + timedelta(days=1): boundary,
              first + timedelta(days=2): max(reviewed, verified, recovery.created_at) + timedelta(microseconds=2)}
    monkeypatch.setattr(costing, '_bound', lambda value: bounds[value])
    monkeypatch.setattr(costing, '_business_day', lambda stamp: (first if stamp < boundary else first + timedelta(days=1)).isoformat())
    a, b, combined = _report(target, first), _report(target, first + timedelta(days=1)), _report(target, first, 2)
    expected = ((a, 860000, 50000, 810000, 0),
                (b, -380000, 0, -380000, 380000),
                (combined, 480000, 50000, 430000, 380000))
    for actual, income, cogs, gross, refund in expected:
        assert Decimal(str(actual['seller_net_revenue_vnd'])) == income
        assert Decimal(str(actual['cogs_vnd'])) == cogs
        assert Decimal(str(actual['gross_profit_vnd'])) == gross
        assert Decimal(str(actual['seller_refund_vnd'])) == refund
        assert Decimal(str(actual['recorded_waste_cost_vnd'])) == 0
        assert actual['operating_profit_vnd'] is None  # No invented expense declaration.
        assert Decimal(str(actual['returned_cogs_adjustment_vnd'])) == 0  # Money is not physical return.
        assert sum(Decimal(str(day['revenue'])) for day in actual['days']) == income
        assert sum(Decimal(str(day['gross'])) for day in actual['days']) == gross
    for key in ('seller_net_revenue_vnd', 'cogs_vnd', 'gross_profit_vnd', 'seller_refund_vnd', 'recorded_waste_cost_vnd'):
        assert Decimal(str(a[key])) + Decimal(str(b[key])) == Decimal(str(combined[key]))
    for offset, length, income, cogs, gross in ((0, 1, 860000, 50000, 810000),
                                               (1, 1, -380000, 0, -380000),
                                               (0, 2, 480000, 50000, 430000)):
        exported = _csv_summary(_report(target, first + timedelta(days=offset), length, export=True))
        assert Decimal(exported['Doanh thu Seller sau hoàn']) == income
        assert Decimal(exported['Giá vốn hàng bán']) == cogs
        assert Decimal(exported['Lãi gộp']) == gross
        assert exported['Lợi nhuận sau chi phí'] == ''

    # MIS uses the REAL settlement cohort. Do not move its time boundaries or
    # claim the historical cohort chart is the transaction-period B above.
    actual_day = (settled + timedelta(hours=7)).date()
    params = dict(start=(actual_day - timedelta(days=1)).isoformat(),
                  end=(actual_day + timedelta(days=2)).isoformat(), date_basis='settled')
    actor[0] = 1
    response = client.get('/api/v1/admin/mis/finance', params=params)
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data['rows']) == 1
    row = data['rows'][0]
    assert Decimal(row['seller_revenue_after_refunds_vnd']) == 480000
    assert Decimal(row['seller_revenue_vnd']) == 860000  # Original settlement snapshot.
    assert Decimal(row['gross_profit_after_refunds_vnd']) == 20000
    assert Decimal(data['summary']['seller_revenue_after_refunds_vnd']) == 480000
    assert Decimal(data['summary']['gross_profit_after_refunds_vnd']) == 20000
    assert sum(Decimal(day['profit_after_refunds_vnd']) for day in data['trends']) == 20000
    assert sum(Decimal(day['seller_net_vnd']) for day in data['trends']) == 860000
    assert sum(Decimal(day['shipping_revenue_vnd']) for day in data['trends']) == 0
    exported = client.get('/api/v1/admin/mis/finance', params=params | dict(format='csv'))
    assert exported.status_code == 200, exported.text
    mis_row = list(csv.DictReader(io.StringIO(exported.text.lstrip('\ufeff'))))[0]
    assert Decimal(mis_row['Doanh thu nhà bán VND']) == 860000
    assert Decimal(mis_row['Doanh thu nhà bán sau hoàn VND']) == 480000
    assert Decimal(mis_row['Lãi gộp sau hoàn VND']) == 20000
    assert Decimal(mis_row['Hoàn tiền VND']) == 400000
    assert Decimal(mis_row['Hoa hồng VND']) == 40000
    assert Decimal(mis_row['Lãi gộp sau điều chỉnh VND']) == 20000
    assert Decimal(mis_row['Doanh thu phí giao nền tảng VND']) == 0
    # Exact independent reconciliation: one400k Buyer cash refund reverses20k
    # original commission, so Seller obligation falls by380k, not400k.
    assert 860000 - (Decimal(mis_row['Hoàn tiền VND']) -
                     (Decimal(mis_row['Hoa hồng VND']) - Decimal(mis_row['Lãi gộp sau điều chỉnh VND']))) == 480000
    assert _history(sessions) == history_before
    with sessions() as db:
        assert db.scalar(text('SELECT to_jsonb(s)::text FROM seller_settlements s WHERE seller_order_id=:id'), dict(id=pid)) == before_settlement
