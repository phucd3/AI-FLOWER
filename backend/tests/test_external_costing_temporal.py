"""Independent real-PG cost-basis oracles; no financial history/time rewrites.

Virtual periods compress committed timestamps only at report read boundaries.
They qualify arithmetic/additivity, not actual passage across ICT midnight.
Pre-return -> later settlement remains outside this suite until a genuine
partial-refund/claim-closure path can satisfy every existing settlement guard.
"""
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.services import inventory_costing_report as costing
from app.services.external_claims import return_cost_basis_ready
from test_external_finance import carrier_finance, delivered, settle
from test_external_claims import claims, verified_return, append, upload
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle, action, path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


def test_unmodified_reporting_helpers_use_exact_ict_midnight_boundaries():
    """Calendar oracle is independent of the virtual-period adapter below."""
    day = date(2026, 12, 15)
    assert costing._bound(day) == datetime(2026, 12, 14, 17)
    assert costing._business_day(datetime(2026, 12, 14, 16, 59, 59, 999999)) == '2026-12-14'
    assert costing._business_day(datetime(2026, 12, 14, 17)) == '2026-12-15'


def _history(sessions):
    """Hash real timestamps and facts before/after report-only projection."""
    with sessions() as db:
        values = [db.scalar(text(f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY {key}), '[]'::jsonb)::text FROM {table} t"))
                  for table, key in (("seller_settlements", "seller_order_id"),
                                     ("inventory_issues", "order_item_id,batch_id"),
                                     ("inventory_movements", "id"),
                                     ("external_return_cost_basis", "movement_id"))]
    return sha256(repr(values).encode()).hexdigest()


def _return_request(target, bid, item, proof, condition, *, key=None):
    client, _, _, actor, _ = target
    actor[0] = 3
    return client.post(f'/api/v1/seller/inventory-costing/1/returns/{item}',
                       json=dict(batch_id=bid, quantity=1, external_inspection_event_id=proof,
                                 condition=condition, evidence=f'TEMPORAL-INSPECTION-{proof}'),
                       headers={'Idempotency-Key': key or uuid4().hex})


def _post_settlement_inspection(target, bid, condition):
    """All setup uses HTTP + actual request-bound Single Admin confirmations."""
    client, _, _, actor, _ = target
    _, pid = delivered(target)
    response, _, _ = settle(target, pid)
    assert response.status_code == 200, response.text
    actor[0] = 2
    assert action(client, pid, 'DISPUTE')[0].status_code == 200
    lines = client.get(path(pid)).json()['receipt_lines']
    opened = append(target, pid, 'OPEN', dict(claim_type='DAMAGED', lines=lines, document_ids=[]))[0]
    assert opened.status_code == 200, opened.text
    root = opened.json()['event_id']
    actor[0] = 3
    doc, _ = upload(target, pid)
    actor[0] = 1
    authorized = append(target, pid, 'AUTHORIZE_RETURN', dict(document_ids=[doc['id']], lines=lines), root=root, admin=True)[0]
    assert authorized.status_code == 200, authorized.text
    rows = [dict(**lines[0], batch_id=bid, condition=condition)]
    actor[0] = 3
    report = append(target, pid, 'REPORT_RETURN', dict(document_ids=[doc['id']], return_lines=rows), root=root)[0]
    assert report.status_code == 200, report.text
    actor[0] = 1
    verified = append(target, pid, 'VERIFY_RETURN', dict(document_ids=[doc['id']], return_lines=rows,
                      report_event_id=report.json()['event_id']), root=root, admin=True)[0]
    assert verified.status_code == 200, verified.text
    return pid, lines[0]['order_item_id'], verified.json()['event_id']


def _virtual_periods(monkeypatch, sessions, *, settled):
    """Map unmodified PG facts into A/B; SQL predicates and buckets share axes."""
    with sessions() as db:
        movement = db.execute(text('SELECT m.created_at,c.recorded_at FROM inventory_movements m JOIN external_return_cost_basis c ON c.movement_id=m.id')).one()
        stamp = db.scalar(text('SELECT created_at FROM seller_settlements'))
    first = min(value for value in (*movement, stamp) if value is not None)
    last = max(value for value in (*movement, stamp) if value is not None)
    boundary = stamp + (min(movement) - stamp) / 2 if settled else last + timedelta(microseconds=1)
    if settled:
        assert stamp < boundary < min(movement), 'Committed event order must be strict for this projection'
    start = date(2000, 1, 1)
    bounds = {start: first - timedelta(microseconds=1),
              start + timedelta(days=1): boundary,
              start + timedelta(days=2): last + timedelta(microseconds=2)}
    monkeypatch.setattr(costing, '_bound', lambda day: bounds[day])
    monkeypatch.setattr(costing, '_business_day', lambda value: (start if value < boundary else start + timedelta(days=1)).isoformat())
    return start


def _read(target, start, days=1, *, csv_output=False):
    client, _, _, actor, _ = target
    actor[0] = 3
    result = client.get('/api/v1/seller/inventory-costing/1/report' + ('.csv' if csv_output else ''),
                        params=dict(start=start.isoformat(), end=(start + timedelta(days=days)).isoformat()))
    assert result.status_code == 200, result.text
    return result.text if csv_output else result.json()


@pytest.mark.parametrize('condition', ['GOOD', 'DAMAGED'])
@pytest.mark.parametrize('settled', [False, True], ids=['before-settlement', 'after-settlement'])
def test_real_basis_and_virtual_periods_conserve_revenue_cogs_and_waste(carrier_finance, monkeypatch, condition, settled):
    target, bid = carrier_finance
    sessions = target[1]
    pid, item, proof = (_post_settlement_inspection(target, bid, condition) if settled
                        else verified_return(target, bid, condition))
    key = uuid4().hex
    moved = _return_request(target, bid, item, proof, condition, key=key)
    assert moved.status_code == 200, moved.text
    assert _return_request(target, bid, item, proof, condition, key=key).json() == moved.json()
    with sessions() as db:
        basis = db.execute(text('SELECT * FROM external_return_cost_basis')).mappings().one()
        assert basis['movement_id'] == moved.json()['id'] and basis['parcel_id'] == pid
        assert basis['observed_settlement_id'] == (pid if settled else None)
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis')) == 1
    before = _history(sessions)
    day = _virtual_periods(monkeypatch, sessions, settled=settled)
    a, b, combined = _read(target, day), _read(target, day + timedelta(days=1)), _read(target, day, 2)
    number = lambda row, key: int(row[key])
    expected_cogs = 25000 if settled and condition == 'DAMAGED' else 0
    expected_waste = 25000 if not settled and condition == 'DAMAGED' else 0
    assert number(combined, 'seller_net_revenue_vnd') == (440000 if settled else 0)
    assert number(combined, 'cogs_vnd') == expected_cogs
    assert number(combined, 'recorded_waste_cost_vnd') == expected_waste
    assert number(combined, 'gross_profit_vnd') == (440000 if settled else 0) - expected_cogs
    for key in ('seller_net_revenue_vnd', 'cogs_vnd', 'gross_profit_vnd', 'recorded_waste_cost_vnd'):
        assert number(a, key) + number(b, key) == number(combined, key)
    if settled:
        assert number(a, 'cogs_vnd') == 25000
        assert number(b, 'cogs_vnd') == (-25000 if condition == 'GOOD' else 0)
    assert _history(sessions) == before


def test_unavailable_historical_proof_blanks_details_and_csv_without_deleting_basis(carrier_finance, monkeypatch):
    """Proof-unavailable reader path, NOT a claim of old-schema upgrade proof."""
    target, bid = carrier_finance
    sessions = target[1]
    _, item, proof = _post_settlement_inspection(target, bid, 'GOOD')
    result = _return_request(target, bid, item, proof, 'GOOD')
    assert result.status_code == 200, result.text
    before = _history(sessions)
    day = _virtual_periods(monkeypatch, sessions, settled=True)
    with sessions.begin() as db:
        db.execute(text('REVOKE SELECT ON external_return_cost_basis FROM flower_commercial_api'))
    try:
        for offset in (0, 1):
            current = day + timedelta(days=offset)
            data = _read(target, current)
            assert data['return_timing_review_required'] is True
            assert data['cogs_vnd'] is None and data['gross_profit_vnd'] is None
            assert data['skus'] and all(row['known'] is False for row in data['skus'])
            assert data['suppliers'] and all(row['known'] is False for row in data['suppliers'])
            rows = list(csv.reader(io.StringIO(_read(target, current, csv_output=True).lstrip('\ufeff'))))
            detail = [row for row in rows if len(row) > 8 and row[2] in ('SKU', 'Nhà cung cấp')]
            assert detail and all(row[8] == '' for row in detail)
    finally:
        with sessions.begin() as db:
            db.execute(text('GRANT SELECT ON external_return_cost_basis TO flower_commercial_api'))
    assert _history(sessions) == before


def _runtime_movement(db, bid, item, proof):
    db.execute(text("""INSERT INTO inventory_movements(batch_id,actor_id,order_item_id,action,quantity,evidence_ref,request_key,disposition,external_inspection_event_id)
        VALUES(:batch,3,:item,'RETURN',1,'TEMPORAL-RUNTIME',:key,'GOOD',:proof)"""),
               dict(batch=bid, item=item, proof=proof, key=uuid4().hex))


def test_repeatable_read_writer_is_rejected_without_new_stock_or_basis(carrier_finance):
    target, bid = carrier_finance
    sessions = target[1]
    _, item, proof = verified_return(target, bid)
    before = _history(sessions)
    with sessions() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        with pytest.raises(Exception, match='Fresh READ COMMITTED return proof required'):
            _runtime_movement(db, bid, item, proof)
        db.rollback()
    assert _history(sessions) == before
    with sessions() as db:
        assert db.scalar(text('SELECT available_quantity FROM inventory_batches WHERE id=:bid'), dict(bid=bid)) == 19


def test_cost_basis_runtime_is_read_only_and_cannot_invoke_capture(carrier_finance):
    target, _ = carrier_finance
    with target[1]() as db:
        assert return_cost_basis_ready(db)
        for query in ("INSERT INTO external_return_cost_basis VALUES(1,1,NULL,clock_timestamp())",
                      'UPDATE external_return_cost_basis SET parcel_id=parcel_id',
                      'DELETE FROM external_return_cost_basis', 'TRUNCATE external_return_cost_basis',
                      'SELECT public.capture_external_return_cost_basis()'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            with pytest.raises(Exception, match='permission denied'):
                db.execute(text(query))
            db.rollback()
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis')) == 0


def test_capture_failure_rolls_back_real_stock_movement_and_proof(carrier_finance):
    target, bid = carrier_finance
    sessions = target[1]
    _, item, proof = verified_return(target, bid)
    before = _history(sessions)
    with sessions.begin() as db:
        db.execute(text("CREATE FUNCTION fixture_temporal_capture_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Injected cost basis capture failure'; END $$"))
        db.execute(text('CREATE TRIGGER fixture_temporal_capture_failure BEFORE INSERT ON external_return_cost_basis FOR EACH ROW EXECUTE FUNCTION fixture_temporal_capture_failure()'))
    try:
        with pytest.raises(Exception, match='Injected cost basis capture failure'):
            _return_request(target, bid, item, proof, 'GOOD')
        assert _history(sessions) == before
        with sessions() as db:
            assert db.scalar(text('SELECT available_quantity FROM inventory_batches WHERE id=:bid'), dict(bid=bid)) == 19
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP TRIGGER fixture_temporal_capture_failure ON external_return_cost_basis'))
            db.execute(text('DROP FUNCTION fixture_temporal_capture_failure()'))


def test_competing_real_returns_create_one_movement_and_one_basis(carrier_finance):
    target, bid = carrier_finance
    _, item, proof = verified_return(target, bid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: _return_request(target, bid, item, proof, 'GOOD'), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    with target[1]() as db:
        assert db.scalar(text('SELECT count(*) FROM inventory_movements')) == 1
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis')) == 1
        assert db.scalar(text('SELECT available_quantity FROM inventory_batches WHERE id=:bid'), dict(bid=bid)) == 20


@pytest.mark.parametrize('drift',[
    ('capture_external_return_cost_basis','inventory_movements',
     "AFTER INSERT ON inventory_movements FOR EACH ROW WHEN(false) EXECUTE FUNCTION public.capture_external_return_cost_basis()"),
    ('capture_external_return_cost_basis','inventory_movements',
     "BEFORE INSERT ON inventory_movements FOR EACH ROW WHEN(NEW.action IN ('RETURN','RETURN_WASTE')) EXECUTE FUNCTION public.capture_external_return_cost_basis()"),
    ('guard_external_return_cost_basis','external_return_cost_basis',
     "BEFORE INSERT ON external_return_cost_basis FOR EACH ROW EXECUTE FUNCTION public.guard_external_return_cost_basis()"),
    ('external_return_cost_truncate','external_return_cost_basis',
     "AFTER TRUNCATE ON external_return_cost_basis FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_return_cost_truncate()")
],ids=['capture-false-condition','capture-before','guard-missing-update-delete','truncate-after'])
def test_trigger_shape_drift_fails_closed_before_stock_movement(carrier_finance,drift):
    target,bid=carrier_finance;sessions=target[1]
    _,item,proof=verified_return(target,bid);before=_history(sessions)
    name,table,shape=drift
    with sessions.begin() as db:
        original=db.scalar(text('SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname=:name AND tgrelid=to_regclass(:table)'),dict(name=name,table='public.'+table))
        db.execute(text('DROP TRIGGER '+name+' ON '+table))
        db.execute(text('CREATE TRIGGER '+name+' '+shape))
    try:
        with sessions() as db:assert return_cost_basis_ready(db) is False
        response=_return_request(target,bid,item,proof,'GOOD')
        assert response.status_code==503,response.text
        assert _history(sessions)==before
        with sessions() as db:
            assert db.scalar(text('SELECT available_quantity FROM inventory_batches WHERE id=:bid'),dict(bid=bid))==19
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP TRIGGER '+name+' ON '+table));db.execute(text(original))


def test_genuine_legacy_runtime_return_survives_additive_upgrade_without_backfill(carrier_finance):
    """A valid old-schema SQL writer, not a claim of old HTTP qualification.

    Remove the new EMPTY observation table before the legacy write. Existing
    issue/inspection/return guards stay active. Upgrade never invents proof.
    """
    target,bid=carrier_finance;sessions=target[1]
    _,item,proof=verified_return(target,bid)
    with sessions.begin() as db:
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis'))==0
        db.execute(text('DROP TRIGGER capture_external_return_cost_basis ON inventory_movements'))
        db.execute(text('DROP TABLE external_return_cost_basis'))
    from test_marketplace_postgres_migrations import script
    try:
        with sessions.begin() as db:
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text('SELECT id FROM orders FOR UPDATE'))
            db.execute(text('UPDATE inventory_batches SET available_quantity=available_quantity+1 WHERE id=:bid'),dict(bid=bid))
            _runtime_movement(db,bid,item,proof)
        with sessions() as db:
            legacy=db.scalar(text("SELECT jsonb_agg(to_jsonb(m) ORDER BY id)::text FROM inventory_movements m"))
            assert db.scalar(text('SELECT available_quantity FROM inventory_batches WHERE id=:bid'),dict(bid=bid))==20
    finally:
        with sessions.begin() as db:script(db,'20261215_external_return_cost_basis.up.sql')
    with sessions() as db:
        assert return_cost_basis_ready(db)
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis'))==0
        assert db.scalar(text("SELECT jsonb_agg(to_jsonb(m) ORDER BY id)::text FROM inventory_movements m"))==legacy
    from test_external_costing import report
    actual=report(target)
    assert actual['return_timing_review_required'] is True
    assert actual['cogs_vnd'] is None and actual['gross_profit_vnd'] is None
    assert actual['skus'] and all(row['known'] is False for row in actual['skus'])


def test_runtime_genuine_return_captures_basis_without_direct_write_privilege(carrier_finance):
    target,bid=carrier_finance;sessions=target[1]
    pid,item,proof=verified_return(target,bid)
    with sessions.begin() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        db.execute(text('SELECT id FROM orders FOR UPDATE'))
        db.execute(text('UPDATE inventory_batches SET available_quantity=available_quantity+1 WHERE id=:bid'),dict(bid=bid))
        _runtime_movement(db,bid,item,proof)
        result=db.execute(text('SELECT parcel_id,observed_settlement_id FROM external_return_cost_basis')).one()
        assert result==(pid,None)
        assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==1


@pytest.mark.parametrize('first',['settlement','dispute'])
def test_real_order_lock_serializes_settlement_dispute_and_later_return_basis(carrier_finance,first):
    """Two genuine domain writers/PG transactions; not HTTP step-up proof.

    Block the queued writer on the actual Order lock, then perform the first
    operation. No fake settled row, rate-limit bypass, or clock edits.
    """
    import time
    from threading import Event
    from decimal import Decimal
    from fastapi import HTTPException
    from app.models import User,SellerSettlement
    from app.services import external_shipment_lifecycle as lifecycle_service,seller_finance_service as finance
    from app.api.external_shipping import ShipmentActionIn
    target,bid=carrier_finance;client,sessions,_,actor,_=target
    oid,pid=delivered(target);actor[0]=3;doc,_=upload(target,pid)
    actor[0]=2;revision=client.get(path(pid)).json()['revision']
    payload=ShipmentActionIn(action='DISPUTE',expected_revision=revision,reason='Tranh chấp TEST đồng thời với quyết toán',idempotency_key=uuid4().hex)
    waiting=Event();queued_pid=[]
    def operation(db,name):
        if name=='settlement':
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            row=finance.reconcile_parcel(db,pid,1,'PLATFORM','external-doc:'+doc['id'],Decimal(55000),Decimal(460000))
            db.commit();return row.seller_order_id
        lifecycle_service.act(db,db.get(User,2),pid,payload);return 'DISPUTED'
    def queued():
        with sessions() as db:
            queued_pid.append(db.scalar(text('SELECT pg_backend_pid()')));waiting.set()
            try:return operation(db,'dispute' if first=='settlement' else 'settlement')
            except HTTPException as exc:
                db.rollback();assert exc.status_code==409;return 'HELD'
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions() as holder:
            holder.execute(text('SELECT id FROM orders WHERE id=:id FOR UPDATE'),dict(id=oid))
            task=pool.submit(queued);assert waiting.wait(5)
            deadline=time.monotonic()+5
            while True:
                with sessions() as observer:
                    locked=observer.scalar(text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"),dict(pid=queued_pid[0]))
                if locked:break
                assert time.monotonic()<deadline,'Queued writer did not wait on genuine Order lock'
                time.sleep(.01)
            operation(holder,first)
        assert task.result(timeout=10)==('DISPUTED' if first=='settlement' else 'HELD')
    with sessions() as db:
        settlement=db.get(SellerSettlement,pid)
        assert (settlement is not None)==(first=='settlement')
        if settlement:assert settlement.credit==440000
    actor[0]=2;lines=client.get(path(pid)).json()['receipt_lines']
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=lines,document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    root=opened.json()['event_id'];actor[0]=1
    authorized=append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=lines),root=root,admin=True)[0]
    assert authorized.status_code==200,authorized.text
    rows=[dict(**lines[0],batch_id=bid,condition='GOOD')];actor[0]=3
    reported=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=rows),root=root)[0]
    assert reported.status_code==200,reported.text
    actor[0]=1
    verified=append(target,pid,'VERIFY_RETURN',dict(document_ids=[doc['id']],return_lines=rows,report_event_id=reported.json()['event_id']),root=root,admin=True)[0]
    assert verified.status_code==200,verified.text
    moved=_return_request(target,bid,lines[0]['order_item_id'],verified.json()['event_id'],'GOOD')
    assert moved.status_code==200,moved.text
    with sessions() as db:
        observed=db.scalar(text('SELECT observed_settlement_id FROM external_return_cost_basis'))
        assert observed==(pid if first=='settlement' else None)
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis'))==1
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==(1 if first=='settlement' else 0)
