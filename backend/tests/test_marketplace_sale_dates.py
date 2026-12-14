"""M2 synthetic product/lot qualification, no carrier/provider or shared data."""
from datetime import date,datetime,timedelta,timezone
from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select,text,func
from app.models import Product,ProductVariant,InventoryBatch,User,Cart,AvailabilityCalendar
from app.schemas import ProductCreateIn,ProductUpdateIn,InventoryBatchIn,DirectStockIn
from app.api import routes
from app.services import inventory_service as stock
from test_catalog_verified_sales_search import catalog

DAY=date(2026,12,15)
@pytest.fixture
def dated(catalog,monkeypatch):
    client,sessions,engine=catalog
    monkeypatch.setattr(stock,'business_date',lambda instant=None:DAY)
    monkeypatch.setattr(routes,'_business_today',lambda:DAY)
    from app.auth import current_user
    chosen=[3]
    def actor():
        with sessions() as db:return db.get(User,chosen[0])
    client.app.dependency_overrides[current_user]=actor
    with sessions.begin() as db:
        db.add(Cart(user_id=2))
        p=db.get(Product,1);p.material_type='FRESH'
        v=db.get(ProductVariant,1);v.availability_type='SAME_DAY';v.stock_quantity=0
        if engine.dialect.name=='postgresql':
            for table in ('products','product_variants'):
                db.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}','id'),(SELECT max(id) FROM {table}),true)"))
    return client,sessions,engine,chosen

def lot(db,day,units=2):
    row=InventoryBatch(variant_id=1,batch_code='TEST-'+day.isoformat(),sale_date=day,expires_at=DAY+timedelta(days=5),
        received_at=datetime(2026,12,14),quantity=units,available_quantity=units,wasted_quantity=0,status='ACTIVE')
    db.add(row);db.flush();return row

@pytest.mark.parametrize('shift,expected',[(-1,0),(0,2),(1,0)])
def test_public_seller_ai_and_sql_suggestions_agree_on_sale_day(dated,shift,expected):
    client,sessions,_,_=dated
    with sessions.begin() as db:
        lot(db,DAY+timedelta(days=shift))
        # Only SKU1 of Product1 remains active for this deterministic projection.
        db.get(ProductVariant,2).is_active=False
    public=client.get('/products/1');assert public.status_code==200,public.text
    assert public.json()['variants'][0]['stock_quantity']==expected
    suggested=client.get('/catalog/suggestions',params={'q':'Hồng Đỏ Tình Yêu'}).json()['items']
    assert any(row.get('product_id')==1 for row in suggested)==bool(expected)
    with sessions() as db:
        v=db.get(ProductVariant,1)
        assert stock.sellable_stock(v,DAY)==expected
        available=routes.availability_for_variant(v,DAY,db,strict=True)
        assert available[0]==bool(expected)
        snapshot={'batches':{1:list(v.inventory_batches)},'calendars':{}}
        assert routes.availability_for_variant(v,DAY,db,strict=True,snapshot=snapshot)[0]==bool(expected)


def test_undated_or_missing_lots_never_enable_same_day_direct_stock(dated):
    client,sessions,_,_=dated
    with sessions.begin() as db:db.get(ProductVariant,1).stock_quantity=99
    with sessions() as db:
        v=db.get(ProductVariant,1)
        assert stock.sellable_stock(v,DAY)==0
        assert not routes.availability_for_variant(v,DAY,db,strict=True)[0]
        with pytest.raises(stock.InventoryReservationError):stock.reserve_variant_stock(db,1,1,DAY)
        db.rollback()
    with sessions.begin() as db:
        x=lot(db,DAY);x.sale_date=None
    with sessions() as db:
        assert stock.sellable_stock(db.get(ProductVariant,1),DAY)==0
        with pytest.raises(stock.InventoryReservationError):stock.reserve_variant_stock(db,1,1,DAY)
        db.rollback()


def test_same_day_sale_and_delivery_freshness_are_independent(dated):
    _,sessions,_,_=dated
    with sessions.begin() as db:lot(db,DAY)
    with sessions() as db:
        v=db.get(ProductVariant,1)
        assert routes.availability_for_variant(v,DAY+timedelta(days=2),db,strict=True)[0]
        assert not routes.availability_for_variant(v,DAY+timedelta(days=6),db,strict=True)[0]


def test_release_after_sale_closure_preserves_physical_stock_without_relisting_or_waste(dated,monkeypatch):
    _,sessions,_,_=dated
    with sessions.begin() as db:bid=lot(db,DAY,1).id
    with sessions() as db:
        allocation={};stock.reserve_variant_stock(db,1,1,DAY,allocation=allocation);db.commit()
        assert allocation['lots'][0]['sale_date']==DAY.isoformat()
        monkeypatch.setattr(stock,'business_date',lambda instant=None:DAY+timedelta(days=1))
        stock.release_variant_stock(db,1,1,allocation);db.commit()
        b=db.get(InventoryBatch,bid)
        assert b.available_quantity==1 and b.wasted_quantity==0 and b.status=='SALE_CLOSED'
        assert stock.sellable_stock(db.get(ProductVariant,1),DAY+timedelta(days=1))==0
        with pytest.raises(stock.InventoryReservationError):stock.reserve_variant_stock(db,1,1,DAY+timedelta(days=1))
        db.rollback()

@pytest.mark.parametrize('sale_shift,expiry_shift,status',[(0,3,201),(1,3,201),(-1,3,422),(3,1,422)])
def test_real_batch_api_requires_valid_sale_window(dated,sale_shift,expiry_shift,status):
    client,_,_,_=dated
    response=client.post('/seller/variants/1/batches',json={'batch_code':'TEST-API','sale_date':str(DAY+timedelta(days=sale_shift)),
        'expires_at':str(DAY+timedelta(days=expiry_shift)),'quantity':2})
    assert response.status_code==status,response.text
    if status==201:assert response.json()['sale_date']==str(DAY+timedelta(days=sale_shift))


def test_same_day_api_ownership_material_and_direct_stock_contract(dated):
    client,sessions,_,chosen=dated
    payload={'name':'Hoa TEST mới','material_type':'FRESH','base_price':200000,'variants':[{'name':'Trong ngày','availability_type':'SAME_DAY','price':200000,'stock_quantity':0}]}
    response=client.post('/seller/products',json=payload)
    assert response.status_code==201,response.text
    assert response.json()['material_type']=='FRESH'
    assert client.post('/seller/products',json={**payload,'material_type':'WAX'}).status_code==422
    assert client.post('/seller/products',json={**payload,'material_type':'FRESH_PREORDER'}).status_code==422
    chosen[0]=2
    assert client.post('/seller/products',json=payload).status_code==403
    assert client.post('/seller/variants/1/batches',json={'batch_code':'TEST-OTHER','sale_date':str(DAY),'expires_at':str(DAY),'quantity':1}).status_code==403
    chosen[0]=3
    direct=client.put('/seller/variants/1/direct-stock',json={'quantity':5,'expected_quantity':0})
    assert direct.status_code==409,direct.text
    with sessions() as db:assert db.get(ProductVariant,1).stock_quantity==0


def test_legacy_material_unknown_and_undated_stock_are_preserved(catalog):
    client,sessions,_=catalog
    old=client.get('/products/1').json()
    assert old['material_type'] is None and old['variants'][0]['stock_quantity']==20


def test_ict_midnight_sale_boundary_is_not_utc_midnight():
    assert stock.business_date(datetime(2026,12,14,16,59,59,tzinfo=timezone.utc))==date(2026,12,14)
    assert stock.business_date(datetime(2026,12,14,17,0,0,tzinfo=timezone.utc))==DAY


def test_actual_additive_material_sale_sql_preserves_history_and_denies_invalid_dates(dated):
    _,sessions,engine,_=dated
    if engine.dialect.name!='postgresql':pytest.skip('Requires verified isolated PostgreSQL')
    from test_marketplace_postgres_migrations import script
    with sessions.begin() as db:
        db.execute(text('ALTER TABLE inventory_batches DROP CONSTRAINT ck_inventory_batch_sale_date'))
        db.execute(text('ALTER TABLE inventory_batches DROP COLUMN sale_date'))
        db.execute(text('ALTER TABLE products DROP COLUMN material_type'))
        script(db,'20261215_catalog_sale_dates.up.sql');script(db,'20261215_catalog_sale_dates.up.sql')
        assert db.get(Product,1,populate_existing=True).material_type is None
        x=lot(db,DAY);bid=x.id
    with sessions() as db:
        with pytest.raises(Exception,match='ck_inventory_batch_sale_date'):
            db.execute(text('UPDATE inventory_batches SET sale_date=expires_at+1 WHERE id=:id'),{'id':bid})
        db.rollback()
        with pytest.raises(Exception,match='keep additive schema'):
            script(db,'20261215_catalog_sale_dates.down.sql')
        db.rollback()
        assert db.get(InventoryBatch,bid).sale_date==DAY


def test_two_separate_cancellations_after_sale_closure_do_not_turn_fresh_units_into_waste(dated,monkeypatch):
    _,sessions,_,_=dated
    with sessions.begin() as db:bid=lot(db,DAY,2).id
    allocations=[]
    with sessions() as db:
        for _ in range(2):
            allocation={};stock.reserve_variant_stock(db,1,1,DAY,allocation=allocation);allocations.append(allocation)
        db.commit()
        monkeypatch.setattr(stock,'business_date',lambda instant=None:DAY+timedelta(days=1))
        for allocation in allocations:
            stock.release_variant_stock(db,1,1,allocation);db.commit()
        b=db.get(InventoryBatch,bid)
        assert b.available_quantity==2 and b.wasted_quantity==0 and b.status=='SALE_CLOSED'
        assert stock.sellable_stock(db.get(ProductVariant,1),DAY+timedelta(days=1))==0


@pytest.mark.parametrize('use_lot',[False,True])
def test_legacy_made_to_order_without_allocation_still_returns_physical_stock(dated,use_lot):
    _,sessions,_,_=dated
    with sessions.begin() as db:
        v=db.get(ProductVariant,1);v.availability_type='MADE_TO_ORDER'
        if use_lot:
            b=lot(db,DAY,2);b.sale_date=None;b.available_quantity=1
        else:v.stock_quantity=1
    with sessions() as db:
        stock.release_variant_stock(db,1,1,None);db.commit()
        v=db.get(ProductVariant,1)
        assert (v.inventory_batches[0].available_quantity if use_lot else v.stock_quantity)==2


def test_new_made_to_order_explicit_snapshot_never_consumes_physical_stock(dated):
    _,sessions,_,_=dated
    with sessions.begin() as db:
        v=db.get(ProductVariant,1);v.availability_type='MADE_TO_ORDER';v.stock_quantity=7
    with sessions() as db:
        allocation={};stock.reserve_variant_stock(db,1,2,DAY,allocation=allocation);db.commit()
        assert allocation['source']=='PRE_ORDER' and allocation['stock_quantity']==0
        stock.release_variant_stock(db,1,2,allocation);db.commit()
        assert db.get(ProductVariant,1).stock_quantity==7


def test_real_cart_rejects_quantity_beyond_dated_stock(dated):
    client,sessions,_,chosen=dated
    with sessions.begin() as db:lot(db,DAY,1)
    chosen[0]=2
    assert client.post('/cart/items',json={'product_id':1,'variant_id':1,'quantity':2}).status_code==409
    good=client.post('/cart/items',json={'product_id':1,'variant_id':1,'quantity':1})
    assert good.status_code==200,good.text


@pytest.mark.parametrize('mode',['SAME_DAY','MADE_TO_ORDER'])
def test_actual_ai_quantity_projection_accepts_available_new_sale_modes(dated,mode):
    _,sessions,_,_=dated
    with sessions.begin() as db:
        v=db.get(ProductVariant,1);v.availability_type=mode;v.name='Bó 10 bông'
        if mode=='SAME_DAY':lot(db,DAY,2)
        else:db.add(AvailabilityCalendar(variant_id=1,available_date=DAY,sale_mode='MADE_TO_ORDER',capacity=3,reserved_quantity=0,is_closed=False))
        db.get(ProductVariant,2).is_active=False
    with sessions() as db:
        requirement=routes._parse_ai_context('Tôi cần 1 bó hoa, mỗi bó 10 bông',[])['quantity_requirement']
        decision=routes._quantity_eligibility(db.get(Product,1),requirement,db,DAY)
        assert decision['eligible_to_order'] is True
        assert decision['eligibility_status']==mode


@pytest.mark.parametrize('required_date',[None,DAY])
def test_pg_midnight_is_checked_after_waiting_for_variant_lock(dated,monkeypatch,required_date):
    _,sessions,engine,_=dated
    if engine.dialect.name!='postgresql':pytest.skip('Actual lock wait needs isolated PostgreSQL')
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    current=[DAY];monkeypatch.setattr(stock,'business_date',lambda instant=None:current[0])
    with sessions.begin() as db:bid=lot(db,DAY,1).id
    reached=Event()
    def before(_c,_cu,statement,_p,_ctx,_many):
        if 'FROM product_variants' in statement and 'FOR UPDATE' in statement:reached.set()
    def reserve():
        with sessions() as db:
            try:stock.reserve_variant_stock(db,1,1,required_date);db.commit();return 'UNEXPECTED_SUCCESS'
            except stock.InventoryReservationError as exc:db.rollback();return exc.code
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as prior:
            prior.scalar(select(ProductVariant).where(ProductVariant.id==1).with_for_update())
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(reserve)
                assert reached.wait(5) and not future.done()
                current[0]=DAY+timedelta(days=1)
            finally:event.remove(engine,'before_cursor_execute',before)
        assert future.result(timeout=5) in {'OUT_OF_STOCK','DELIVERY_DATE_CHANGED'}
    with sessions() as db:assert db.get(InventoryBatch,bid).available_quantity==1


def test_pg_costed_receipt_and_good_return_keep_closed_sale_stock_and_financial_history(dated,monkeypatch):
    _,sessions,engine,_=dated
    if engine.dialect.name!='postgresql':pytest.skip('Actual costing SQL requires isolated PostgreSQL')
    from app.api import inventory_costing as costing
    from app.models import OrderItem,FinancialCase,DeliveryEvent,WalletTransaction,SellerOrder
    from test_catalog_verified_sales_search import sale
    from test_marketplace_postgres_migrations import script
    monkeypatch.setattr(costing,'business_date',lambda:DAY)
    raw_tables=['commercial_loyalty_item_discount','commercial_loyalty_parcel_discount','commercial_loyalty_checkout','crm_loyalty_order_policy','commercial_voucher_item_funding','commercial_voucher_funding_drafts','inventory_issues','inventory_pickup_confirmations','inventory_movements','inventory_lot_details','inventory_suppliers','inventory_period_expenses','cod_failed_advance_events']
    try:
        with sessions.begin() as db:
            db.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api; END IF; END $$"))
            db.get(ProductVariant,1).sku='TEST-DAY-COST-1'
            for migration in ['20261130_inventory_costing_test.up.sql','20261130_cod_failed_advance.up.sql','20261130_inventory_verified_issue.up.sql']:script(db,migration)
            # The report also consumes existing voucher/loyalty read-side schemas.
            # Reuse their exact release DDL, without claiming to rehearse the
            # unrelated CRM-ledger ALTER migration on metadata-created tables.
            script(db,'20261204_commercial_voucher_funding.up.sql')
            source=(__import__('pathlib').Path(__file__).resolve().parents[1]/'migrations/20261204_commercial_loyalty_lots.up.sql').read_text(encoding='utf-8')
            ddl='CREATE TABLE public.crm_loyalty_order_policy ('+source.split('CREATE TABLE public.crm_loyalty_order_policy (',1)[1].split(');',1)[0]+');'
            db.execute(text(ddl))
            script(db,'20261205_commercial_loyalty_checkout.up.sql')
            supplier=db.scalar(text("INSERT INTO inventory_suppliers(shop_id,code,name) VALUES(1,'TEST','Nhà cung cấp TEST') RETURNING id"))
        receipt=costing.ReceiptIn(variant_id=1,supplier_id=supplier,code='TEST-DATED-COST',quantity=3,unit_cost='1000',received_on=DAY,expires_on=DAY+timedelta(days=5),sale_date=DAY,policy='FEFO',evidence='TEST-RECEIPT')
        key=uuid4().hex
        with sessions() as db:
            actor=db.get(User,3)
            result=costing.receive(1,receipt,key,actor,db)
            assert costing.receive(1,receipt,key,actor,db)==result
            batch=db.scalar(select(InventoryBatch));bid=batch.id
            assert batch.sale_date==DAY
            invalid=receipt.model_copy(update={'code':'TEST-NO-DATE','sale_date':None})
            with pytest.raises(HTTPException) as rejected:costing.receive(1,invalid,uuid4().hex,actor,db)
            assert rejected.value.status_code==422;db.rollback()
        with sessions.begin() as db:
            order,_,parcels=sale(db,((1,1,2),));parcel,delivery,job,_=parcels[0]
            order.requested_delivery_date=delivery.delivery_date=DAY
            item=db.scalar(select(OrderItem).where(OrderItem.order_id==order.id));iid=item.id
            event_id=db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.delivery_job_id==job.id).order_by(DeliveryEvent.id))
            db.execute(text("INSERT INTO inventory_pickup_confirmations(parcel_id,actor_id,evidence_ref,allocation) VALUES(:parcel,3,'TEST-PICKUP','[]')"),{'parcel':parcel.id})
            db.execute(text('INSERT INTO inventory_issues(order_item_id,batch_id,parcel_id,pickup_event_id,quantity,unit_cost) VALUES(:item,:batch,:parcel,:event,2,1000)'),{'item':iid,'batch':bid,'parcel':parcel.id,'event':event_id})
            case_id=uuid4().hex
            db.add(FinancialCase(id=case_id,parcel_id=parcel.id,kind='REFUND',status='APPLIED',request_key='TEST-REFUND',submitted_by=1,
                reason_code='TEST',evidence_ref='TEST-REFUND-PROOF',reviewed_by=1,reviewed_at=datetime.now(timezone.utc).replace(tzinfo=None),details={'goods':'800000','freight':'30000','seller_share':str(parcel.seller_payout)}))
            batch=db.get(InventoryBatch,bid);batch.available_quantity=1;batch.status='SALE_CLOSED'
            money_before=(order.total_amount,order.subtotal,parcel.subtotal,parcel.seller_payout)
        monkeypatch.setattr(costing,'business_date',lambda:DAY+timedelta(days=1))
        with sessions() as db:
            actor=db.get(User,3)
            for i in range(2):
                body=costing.ReturnIn(batch_id=bid,quantity=1,refund_case_id=case_id,condition='GOOD',evidence='TEST-GOOD-'+str(i))
                key=uuid4().hex
                saved=costing.return_item(1,iid,body,key,actor,db)
                assert costing.return_item(1,iid,body,key,actor,db)==saved
            batch=db.get(InventoryBatch,bid)
            assert batch.available_quantity==3 and batch.wasted_quantity==0 and batch.status=='SALE_CLOSED'
            costing.adjust(1,bid,costing.AdjustmentIn(action='COUNT_IN',quantity=1,evidence='TEST-COUNT-IN'),uuid4().hex,actor,db)
            assert batch.available_quantity==4 and batch.status=='SALE_CLOSED' and batch.wasted_quantity==0
            upcoming=costing.ReceiptIn(variant_id=1,supplier_id=supplier,code='TEST-FUTURE-COST',quantity=2,unit_cost='1500',received_on=DAY,expires_on=DAY+timedelta(days=5),sale_date=DAY+timedelta(days=2),policy='FEFO',evidence='TEST-FUTURE')
            costing.receive(1,upcoming,uuid4().hex,actor,db)
            monkeypatch.setattr(stock,'business_date',lambda instant=None:DAY+timedelta(days=1))
            from app.services import inventory_costing_report
            monkeypatch.setattr(inventory_costing_report,'business_date',lambda:DAY+timedelta(days=1))
            report=inventory_costing_report.build(db,1,DAY,DAY+timedelta(days=3))
            assert report['closed_sale_units']==4 and report['closed_sale_costed_units']==4
            assert report['closed_sale_value_vnd']==4000
            assert report['upcoming_sale_units']==2 and report['upcoming_sale_value_vnd']==3000
            assert report['inventory_as_of_date']==str(DAY+timedelta(days=1))
            assert report['seller_net_revenue_vnd']==0 and report['cogs_vnd']==0 and report['gross_profit_vnd']==0
            # Unknown historical costing remains unknown, even beside known lots.
            db.add(InventoryBatch(variant_id=1,batch_code='TEST-UNCOSTED-FUTURE',received_at=datetime(2026,12,14),
                sale_date=DAY+timedelta(days=2),expires_at=DAY+timedelta(days=5),quantity=1,available_quantity=1,status='ACTIVE'))
            db.commit()
            mixed=inventory_costing_report.build(db,1,DAY,DAY+timedelta(days=3))
            assert mixed['upcoming_sale_units']==3 and mixed['upcoming_sale_costed_units']==2 and mixed['upcoming_sale_value_vnd'] is None
            assert db.scalar(text("SELECT count(*) FROM inventory_movements WHERE action='RETURN'"))==2
            assert db.scalar(text("SELECT count(*) FROM inventory_movements WHERE action='RETURN_WASTE'"))==0
            item=db.get(OrderItem,iid);parcel=db.get(SellerOrder,item.order.seller_orders[0].id)
            assert (item.order.total_amount,item.order.subtotal,parcel.subtotal,parcel.seller_payout)==money_before
            assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
    finally:
        with sessions.begin() as db:
            for table in raw_tables:db.execute(text('DROP TABLE IF EXISTS '+table))
