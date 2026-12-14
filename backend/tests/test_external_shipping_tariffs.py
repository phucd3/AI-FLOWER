"""Real TEST tariff preparation APIs; no provider, payment, orders or new service."""
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from uuid import uuid4
import pytest
from sqlalchemy import select,func,text
from app.api import external_shipping as api
from app.models import User,Shop,VariantShippingProfile
from app.external_shipping_models import ExternalShippingTariff as Tariff,ExternalTariffRetirement as Retirement
from app.services.parcel_pricing import stacked_geometry,volumetric_grams
from test_catalog_verified_sales_search import catalog

@pytest.fixture
def freight(catalog):
    client,sessions,engine=catalog
    client.app.include_router(api.router)
    from app.auth import current_user
    chosen=[3]
    def actor():
        with sessions() as db:return db.get(User,chosen[0])
    client.app.dependency_overrides[current_user]=actor
    with sessions.begin() as db:
        db.get(Shop,2).city='Hồ Chí Minh'
        for id in (1,3):db.add(VariantShippingProfile(variant_id=id,mass_g=800,length_mm=400,width_mm=300,height_mm=200))
    return client,sessions,engine,chosen

def path(shop=1):return f'/seller/shops/{shop}/external-tariffs'
def body(**patch):
    return dict(carrier='GHTK',service='EXPRESS',region_version='VN-19-2025',origin_code='01',destination_code='79',
        included_g=1000,step_g=500,max_billable_g=20000,divisor=6000,max_length_mm=1000,max_width_mm=1000,max_height_mm=1000,
        base_fee_vnd=30000,step_fee_vnd=5000,eta_min_days=2,eta_max_days=4,starts_at=None,
        ends_at=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat(),reason='Seller cấu hình tuyến TEST',idempotency_key=uuid4().hex)|patch
def preview(client,tariff,shop=1,items=None,**extra):
    return client.post(f'/seller/shops/{shop}/external-tariff-preview',json=dict(tariff_id=tariff['id'],items=items or [dict(variant_id=1 if shop==1 else 3,quantity=1)])|extra)

def test_api_route_fee_is_backend_derived_and_does_not_create_order_or_driver(freight):
    client,sessions,_,_=freight
    from app.models import Order,DeliveryJob,WalletTransaction
    payload=body();created=client.post(path(),json=payload);assert created.status_code==200,created.text
    tariff=created.json();assert client.post(path(),json=payload).json()==tariff
    assert client.post(path(),json=payload|dict(base_fee_vnd=31000)).status_code==409
    quote=preview(client,tariff);assert quote.status_code==200,quote.text
    q=quote.json();assert (q['geometry']['mass_g'],q['volumetric_g'],q['billable_g'],q['extra_steps'],q['fee_vnd'])==(800,4000,4000,6,60000)
    assert q['checkout_eligible'] is False and q['payment_authorized'] is False and q['carrier_api_integrated'] is False
    assert q['profiles']['1']['length_mm']==400 and q['tariff']['id']==tariff['id']
    assert preview(client,tariff,fee_vnd=1).status_code==422
    assert preview(client,tariff,items=[dict(variant_id=3,quantity=1)]).status_code==404
    assert preview(client,tariff,items=[dict(variant_id=1,quantity=1),dict(variant_id=1,quantity=1)]).status_code==422
    with sessions() as db:
        for model in (Order,DeliveryJob,WalletTransaction):assert db.scalar(select(func.count()).select_from(model))==0

@pytest.mark.parametrize('shop,origin,destination,carrier,divisor,expected',[
    (1,'01','79','GHTK',6000,60000),(2,'79','01','GHN',5000,70000),(1,'01','48','SPX',6000,60000),(2,'79','96','JT',5000,70000)])
def test_both_national_directions_and_other_provinces_have_distinct_explicit_rates(freight,shop,origin,destination,carrier,divisor,expected):
    client,_,_,_=freight
    result=client.post(path(shop),json=body(origin_code=origin,destination_code=destination,carrier=carrier,divisor=divisor))
    assert result.status_code==200,result.text
    q=preview(client,result.json(),shop).json();assert q['fee_vnd']==expected and q['tariff']['destination_code']==destination

def test_actual_weight_and_volumetric_round_up_do_not_use_floating_point():
    item=SimpleNamespace(variant_id=1,quantity=1)
    geometry=stacked_geometry([item],{1:SimpleNamespace(mass_g=5000,length_mm=400,width_mm=300,height_mm=200)})
    assert max(geometry['mass_g'],volumetric_grams(geometry,6000))==5000
    assert volumetric_grams(dict(length_mm=301,width_mm=201,height_mm=101),6000)==1019

@pytest.mark.parametrize('patch',[dict(base_fee_vnd=True),dict(step_fee_vnd=1.5),dict(divisor=0),dict(included_g=20001),
    dict(max_billable_g=100001),dict(eta_min_days=5,eta_max_days=2),dict(origin_code='Hà Nội'),dict(destination_code='02'),
    dict(region_version='old'),dict(service='javascript:alert'),dict(carrier='unknown'),dict(reason='ab\x00cd'),
    dict(starts_at='2026-12-15T00:00:00'),dict(base_fee_vnd=100000000,step_fee_vnd=1),dict(actor_id=1)])
def test_strict_api_validation_has_no_tariff_side_effect(freight,patch):
    client,sessions,_,_=freight
    assert client.post(path(),json=body(**patch)).status_code==422
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Tariff))==0

def test_overlap_adjacent_retirement_replay_and_historical_window_preserved(freight):
    client,sessions,_,_=freight
    start=datetime.now(timezone.utc)+timedelta(hours=1);end=start+timedelta(days=2)
    first=client.post(path(),json=body(starts_at=start.isoformat(),ends_at=end.isoformat())).json()
    assert client.post(path(),json=body(starts_at=start.isoformat(),ends_at=end.isoformat())).status_code==409
    adjacent=client.post(path(),json=body(starts_at=end.isoformat(),ends_at=(end+timedelta(days=2)).isoformat()))
    assert adjacent.status_code==200,adjacent.text
    payload=dict(expected_revision=first['revision'],reason='Dừng phiên bản phí TEST',idempotency_key=uuid4().hex)
    stop=client.post(path()+'/'+first['id']+'/retire',json=payload);assert stop.status_code==200,stop.text
    assert client.post(path()+'/'+first['id']+'/retire',json=payload).json()==stop.json()
    assert client.post(path()+'/'+first['id']+'/retire',json=payload|dict(reason='Khác nội dung TEST')).status_code==409
    replacement=client.post(path(),json=body(starts_at=start.isoformat(),ends_at=end.isoformat()))
    assert replacement.status_code==200,replacement.text
    with sessions() as db:
        row=db.get(Tariff,first['id']);event=db.get(Retirement,first['id'])
        assert api.utc(row.starts_at)==start and api.utc(row.ends_at)==end and api.utc(event.retired_at)<start

def test_ownership_guard_profile_city_and_live_mode_are_fail_closed(freight,monkeypatch):
    client,sessions,_,chosen=freight
    for actor in (1,2):
        chosen[0]=actor
        assert client.get(path()).status_code==403 and client.post(path(),json=body()).status_code==403
    chosen[0]=3
    assert client.get(path(9999)).status_code==404
    assert client.post(path(),json=body(origin_code='79')).status_code==409
    assert client.post(path(),json=body(starts_at=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat())).status_code==422
    monkeypatch.setattr(api.settings,'commercial_operational_guard_enabled',True)
    assert client.get(path()).status_code==200 and client.post(path(),json=body()).status_code==403
    monkeypatch.setattr(api.settings,'commercial_data_mode','LIVE')
    assert client.get(path()).status_code==403 and client.get('/seller/external-shipping/regions').status_code==403
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Tariff))==0

def test_preview_boundaries_missing_profile_and_region_change(freight,monkeypatch):
    client,sessions,_,_=freight
    base=datetime.now(timezone.utc)+timedelta(hours=1);end=base+timedelta(days=1)
    tariff=client.post(path(),json=body(starts_at=base.isoformat(),ends_at=end.isoformat())).json()
    monkeypatch.setattr(api,'clock',lambda db:base-timedelta(microseconds=1));assert preview(client,tariff).status_code==409
    monkeypatch.setattr(api,'clock',lambda db:base);assert preview(client,tariff).status_code==200
    monkeypatch.setattr(api,'clock',lambda db:end);assert preview(client,tariff).status_code==409
    monkeypatch.setattr(api,'clock',lambda db:base)
    with sessions.begin() as db:db.get(Shop,1).city='Địa chỉ không xác định'
    assert preview(client,tariff).status_code==409
    with sessions.begin() as db:db.get(Shop,1).city='Hà Nội';db.delete(db.get(VariantShippingProfile,1))
    assert preview(client,tariff).status_code==409

def install_pg(freight):
    _,sessions,engine,_=freight
    if engine.dialect.name!='postgresql':pytest.skip('Actual runtime ACL and concurrent transactions need isolated PostgreSQL')
    from test_marketplace_postgres_migrations import script
    with sessions.begin() as db:
        db.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api; END IF; END $$"))
        # Reproduce normal bootstrap's broad grant first; release migration must undo it.
        db.execute(text('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO flower_commercial_api'))
        script(db,'20261215_external_shipping_tariffs.up.sql');script(db,'20261215_external_shipping_tariffs.up.sql')
    return sessions,engine

def test_pg_actual_migration_runtime_acl_constraints_owner_and_retirement_clock(freight):
    from fastapi import HTTPException
    from test_marketplace_postgres_migrations import script
    sessions,_=install_pg(freight)
    with sessions() as db:
        actor=db.get(User,3);db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        row=api.create(1,api.TariffIn(**body()),actor,db)
    with sessions() as db:
        for table in ('external_shipping_tariffs','external_tariff_retirements'):
            for operation in ('UPDATE','DELETE','TRUNCATE'):
                assert db.scalar(text('SELECT has_table_privilege(:role,:table,:operation)'),dict(role='flower_commercial_api',table=table,operation=operation)) is False
        assert db.scalar(text("SELECT has_function_privilege('public','public.protect_external_tariff()','EXECUTE')")) is False
        with pytest.raises(Exception,match='permission denied'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'));db.execute(text('UPDATE external_shipping_tariffs SET base_fee_vnd=0'))
        db.rollback()
        with pytest.raises(Exception,match='append-only'):db.execute(text('UPDATE external_shipping_tariffs SET base_fee_vnd=0'))
        db.rollback()
        with pytest.raises(Exception,match='retain additive schema'):script(db,'20261215_external_shipping_tariffs.down.sql')
        db.rollback()
        # Even direct SQL as runtime cannot forge Customer ownership/backdated retirement.
        with pytest.raises(Exception,match='Active Shop owner'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text("INSERT INTO external_tariff_retirements VALUES(:id,2,now(),'TEST forged owner',:key,:hash)"),dict(id=row['id'],key=uuid4().hex,hash='a'*64))
        db.rollback()
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        db.execute(text("INSERT INTO external_tariff_retirements VALUES(:id,3,'2000-01-01Z','TEST direct retirement',:key,:hash)"),dict(id=row['id'],key=uuid4().hex,hash='b'*64))
        event=db.get(Retirement,row['id']);assert api.utc(event.retired_at)>api.utc(datetime.fromisoformat(row['created_at']))
        db.commit()

def test_pg_concurrent_create_waits_and_rejects_overlap(freight):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from fastapi import HTTPException
    sessions,engine=install_pg(freight)
    first_payload=api.TariffIn(**body());second_payload=api.TariffIn(**body())
    reached=Event()
    def before(_c,_cu,statement,_p,_ctx,_many):
        if 'FROM shops' in statement and 'FOR UPDATE OF shops' in statement:reached.set()
    def second():
        with sessions() as db:return api.create(1,second_payload,db.get(User,3),db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as first:
            first.scalar(select(Shop).where(Shop.id==1).with_for_update())
            now=api.clock(first)
            row=Tariff(id=uuid4().hex,shop_id=1,actor_id=3,created_at=now,starts_immediately=True,request_fingerprint='a'*64,**(first_payload.model_dump()|dict(starts_at=now)))
            first.add(row);first.flush()
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(second);assert reached.wait(5) and not future.done()
            finally:event.remove(engine,'before_cursor_execute',before)
        with pytest.raises(HTTPException) as conflict:future.result(timeout=5)
        assert conflict.value.status_code==409
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Tariff))==1

def test_pg_retire_then_create_preserves_old_history_without_overlapping_effective_time(freight):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    client,_,_,_=freight;sessions,engine=install_pg(freight)
    initial=client.post(path(),json=body()).json();reached=Event()
    def before(_c,_cu,statement,_p,_ctx,_many):
        if 'FROM shops' in statement and 'FOR UPDATE OF shops' in statement:reached.set()
    def replacement():
        with sessions() as db:return api.create(1,api.TariffIn(**body()),db.get(User,3),db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as first:
            first.scalar(select(Shop).where(Shop.id==1).with_for_update())
            stopped=Retirement(tariff_id=initial['id'],actor_id=3,retired_at=api.clock(first),reason='TEST retirement before replacement',idempotency_key=uuid4().hex,request_fingerprint='a'*64)
            first.add(stopped);first.flush();first.refresh(stopped);cutoff=api.utc(stopped.retired_at)
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(replacement);assert reached.wait(5) and not future.done()
            finally:event.remove(engine,'before_cursor_execute',before)
        current=future.result(timeout=5)
    assert datetime.fromisoformat(current['starts_at'])>=cutoff
    with sessions() as db:
        original=db.get(Tariff,initial['id'])
        assert api.utc(original.ends_at).isoformat()==initial['ends_at']
        assert api.utc(db.get(Retirement,original.id).retired_at)==cutoff

def test_pg_runtime_cannot_backdate_with_old_transaction_clock(freight):
    sessions,_=install_pg(freight)
    with sessions() as db:
        actor=db.get(User,3)
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        old=db.scalar(select(func.transaction_timestamp()))
        # A different DB clock tick is sufficient; no host clock or long sleep.
        assert api.clock(db)>old
        payload=api.TariffIn(**body())
        backdated=Tariff(id=uuid4().hex,shop_id=1,actor_id=actor.id,created_at=old,
            starts_immediately=False,request_fingerprint='a'*64,**(payload.model_dump()|dict(starts_at=old)))
        db.add(backdated)
        with pytest.raises(Exception,match='cannot start before insertion'):db.flush()
        db.rollback()
        assert db.scalar(select(func.count()).select_from(Tariff))==0

@pytest.mark.parametrize('kind',['scheduled-start','immediate-end'])
def test_pg_api_temporal_expiry_at_insert_returns_conflict_without_a_row(freight,monkeypatch,kind):
    from sqlalchemy import event
    client,_,_,_=freight;sessions,engine=install_pg(freight)
    with sessions() as db:baseline=api.clock(db)
    monkeypatch.setattr(api,'clock',lambda db:baseline)
    boundary=baseline+timedelta(milliseconds=50)
    payload=body(starts_at=boundary.isoformat()) if kind=='scheduled-start' else body(ends_at=boundary.isoformat())
    reached=[]
    def delay(conn,_cursor,statement,_params,_ctx,_many):
        if statement.startswith('INSERT INTO external_shipping_tariffs'):
            reached.append(True);conn.exec_driver_sql('SELECT pg_sleep(0.1)')
    event.listen(engine,'before_cursor_execute',delay)
    try:response=client.post(path(),json=payload)
    finally:event.remove(engine,'before_cursor_execute',delay)
    assert reached and response.status_code==409,response.text
    assert 'Thời hạn đã qua' in response.json()['detail']
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Tariff))==0
