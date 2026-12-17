"""Refund allocation reads original PG checkout facts, not mutable catalog prices."""
from sqlalchemy import select
from app.models import SellerOrder,ProductVariant,Seller,CartItem
from app.services.external_refund_allocation import checkout_facts,allocate
from test_external_finance import carrier_finance
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,setup_order
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


def test_real_checkout_refund_ignores_later_sku_price_and_seller_commission(carrier_finance):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid=setup_order(target)
    with sessions() as db:
        before=checkout_facts(db,db.get(SellerOrder,pid))
    with sessions.begin() as db:
        db.get(ProductVariant,1).price=900000;db.get(Seller,1).commission_rate=99
    with sessions() as db:
        lines,commission=checkout_facts(db,db.get(SellerOrder,pid))
        assert (lines,commission)==before
        result=allocate(lines,commission,{}, {lines[0].item_id:1})[0]
        assert (result['cash_vnd'],result['commission_vnd'],result['seller_recovery_vnd'])==(400000,20000,380000)


def test_pg_original_quantity_can_be_refunded_repeatedly_without_changing_snapshot(carrier_finance):
    target,_=carrier_finance;_,sessions,_,_,_=target
    with sessions.begin() as db:db.scalar(select(CartItem)).quantity=3
    _,pid=setup_order(target)
    with sessions() as db:
        lines,commission=checkout_facts(db,db.get(SellerOrder,pid));item=lines[0].item_id
        rows=[allocate(lines,commission,{item:q},{item:1})[0] for q in range(3)]
        assert sum(row['cash_vnd'] for row in rows)==1200000
        assert sum(row['commission_vnd'] for row in rows)==60000
        assert sum(row['seller_recovery_vnd'] for row in rows)==1140000


import json
from pathlib import Path
from datetime import datetime,timedelta,timezone
import pytest
from sqlalchemy import text
from app.models import Voucher,VariantShippingProfile
from app.crm_models import CRMPolicyVersion
from test_external_checkout import quote_and_checkout


@pytest.fixture
def funded_checkout(carrier_finance):
    """Real checkout policy/ledger fixtures, no mocked pricing or refund API."""
    target,_=carrier_finance;_,sessions,_,_,base=target
    migrations=Path(__file__).resolve().parents[1]/'migrations'
    with sessions.begin() as db:
        # The disposable Base fixture's empty legacy ledger is replaced with
        # exact production DDL, then genuine additive loyalty migrations.
        assert db.scalar(text('SELECT count(*) FROM crm_loyalty_ledger'))==0
        db.execute(text('DROP TABLE crm_loyalty_ledger'))
        raw=(migrations/'20261201_crm_core.up.sql').read_text(encoding='utf-8')
        db.execute(text('CREATE TABLE public.crm_loyalty_ledger ('+raw.split('CREATE TABLE public.crm_loyalty_ledger (',1)[1].split(');',1)[0]+');'))
        raw=(migrations/'20261204_commercial_loyalty_lots.up.sql').read_text(encoding='utf-8')
        db.execute(text(raw.split('CREATE TABLE public.crm_loyalty_order_policy',1)[0].replace('BEGIN;','')))
        from test_marketplace_postgres_migrations import script
        script(db,'20261205_commercial_loyalty_refunds.up.sql')
        db.execute(text('GRANT SELECT,INSERT ON crm_loyalty_ledger TO flower_commercial_api'))
        db.execute(text('GRANT USAGE,SELECT ON SEQUENCE crm_loyalty_ledger_id_seq TO flower_commercial_api'))
        script(db,'20261203_commercial_voucher_terms.up.sql')
        db.execute(text('ALTER TABLE commercial_voucher_terms ADD COLUMN policy_enabled boolean'))
        db.execute(text('ALTER TABLE commercial_voucher_terms DROP CONSTRAINT commercial_voucher_terms_funded_by_check'))
        db.execute(text("ALTER TABLE commercial_voucher_terms ADD CONSTRAINT commercial_voucher_terms_funded_by_check CHECK(funded_by IN ('SELLER','PLATFORM','CO_FUNDED'))"))
        raw=(migrations/'20261205_commercial_voucher_approvals.up.sql').read_text(encoding='utf-8')
        db.execute(text('CREATE TABLE public.commercial_voucher_funding_approvals ('+raw.split('CREATE TABLE public.commercial_voucher_funding_approvals (',1)[1].split(');',1)[0]+');'))
        voucher=Voucher(code='TEST-M2-FUND',name='Voucher tổng hợp TEST',scope='SHOP',shop_id=1,discount_type='FIXED',discount_value=1,min_subtotal=0,is_active=True,usage_limit=100,per_customer_limit=10)
        db.add(voucher);db.flush()
        db.execute(text("INSERT INTO commercial_voucher_terms VALUES(:id,1000000,false,'PLATFORM','[1]','[]',NULL,true)"),dict(id=voucher.id))
        draft=db.scalar(text("INSERT INTO commercial_voucher_funding_drafts(voucher_id,funded_by,platform_bps,commission_basis,refund_budget,created_by) VALUES(:id,'PLATFORM',10000,'SELLER_GOODS_BEFORE_COMMISSION','PRORATE_VERIFIED_LINES',1) RETURNING id"),dict(id=voucher.id))
        db.execute(text('INSERT INTO commercial_voucher_funding_approvals(draft_id,approved_by) VALUES(:id,1)'),dict(id=draft))
        now=datetime.now(timezone.utc).replace(tzinfo=None)
        policy=CRMPolicyVersion(policy_type='LOYALTY',version=1,status='APPROVED',policy_json=dict(redeem_vnd=1,max_redeem_percent=10,earn_vnd=100000,earn_points=1,expiry_days=365),created_by=1,approved_by=1,approved_at=now)
        db.add(policy);db.flush()
        db.execute(text("INSERT INTO crm_loyalty_ledger(customer_id,entry_type,points_delta,points_balance_after,source_ref,expires_at) VALUES(2,'ADJUSTMENT',100,100,'SYNTHETIC-PRIOR-POINTS',:expires)"),dict(expires=now+timedelta(days=30)))
        db.get(ProductVariant,2).shipping_method='EXTERNAL';db.get(ProductVariant,2).price=400000
        db.add(VariantShippingProfile(variant_id=2,mass_g=800,length_mm=400,width_mm=300,height_mm=200))
        db.add(CartItem(cart_id=db.scalar(select(CartItem.cart_id)),product_id=1,variant_id=2,quantity=1))
    base.update(voucher_code='TEST-M2-FUND',loyalty_points=2)
    try:yield target
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP TABLE commercial_voucher_funding_approvals'))
            db.execute(text('DROP TABLE commercial_voucher_terms'))
            db.execute(text('DROP TABLE crm_loyalty_ledger'))
            # Policy FK rows are removed by the enclosing owned fixture;
            # do not modify or forge any committed checkout evidence.


def test_actual_voucher_loyalty_checkout_preserves_taxable_points_on_zero_voucher_share(funded_checkout):
    target=funded_checkout
    data,_,_,_=quote_and_checkout(target);pid=data['seller_orders'][0]['id']
    with target[1]() as db:
        lines,commission=checkout_facts(db,db.get(SellerOrder,pid))
        assert commission==40000
        assert sorted(line.platform_voucher_vnd for line in lines)==[0,1]
        assert [line.loyalty_vnd for line in lines]==[1,1]
        assert [line.taxable_loyalty_vnd for line in lines]==[1,1]
        assert sum(line.cash_vnd for line in lines)==799997
        rows=allocate(lines,commission,{}, {line.item_id:line.quantity for line in lines})
        assert sum(row['seller_recovery_vnd'] for row in rows)==760000


def test_mixed_platform_voucher_preview_allocates_once_without_reserving(funded_checkout, monkeypatch):
    from app.config import settings
    from app.models import Order, VoucherRedemption

    client, sessions, _, actor, _ = funded_checkout
    with sessions.begin() as db:
        voucher = db.scalar(select(Voucher).where(Voucher.code == 'TEST-M2-FUND'))
        voucher.scope, voucher.shop_id, voucher.discount_value = 'PLATFORM', None, 3
        variant = db.get(ProductVariant, 2)
        variant.shipping_method = 'INTERNAL'
        items = dict(db.execute(select(CartItem.variant_id, CartItem.id)).all())

    actor[0] = 2
    groups = [dict(shop_id=1, fulfillment='EXTERNAL', cart_item_ids=[items[1]]),
              dict(shop_id=1, fulfillment='INTERNAL', cart_item_ids=[items[2]])]
    payload = dict(voucher_code='TEST-M2-FUND', groups=groups)
    path = '/orders/mixed/voucher-preview'
    assert client.post(path, json=payload).status_code == 403
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    denial = client.post(path, json=payload | {'groups': [groups[0], groups[1] | {'cart_item_ids': [items[1]]}]})
    assert denial.status_code == 422
    assert client.post(path, json=payload | {'groups': [groups[0], groups[1] | {'shop_id': 2}]}).status_code == 409
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    assert response.headers['Cache-Control'] == 'no-store'
    actual = response.json()
    assert actual['status'] == 'PREVIEW_ONLY' and actual['discount_vnd'] == 3
    assert actual['group_discounts_vnd'] == {'1:EXTERNAL': 2, '1:INTERNAL': 1}
    assert [share['platform_vnd'] for share in actual['lines']] == [2, 1]
    assert [share['seller_vnd'] for share in actual['lines']] == [0, 0]
    assert client.post(path, json=payload | {'groups': list(reversed(groups))}).json() == actual
    actor[0] = 1
    assert client.post(path, json=payload).status_code == 403
    with sessions() as db:
        assert db.scalar(select(Voucher.used_count).where(Voucher.code == 'TEST-M2-FUND')) == 0
        assert db.scalar(select(VoucherRedemption.id)) is None
        assert db.scalar(select(Order.id)) is None


@pytest.mark.parametrize('corruption',['version-bool','duplicate','foreign','quantity','cash','budget','budget-zero-share','missing-subsidy','missing-lines','boolean-funding','missing-quantity-replacement','missing-seller-discount-replacement'])
def test_economically_contradictory_new_manifest_is_refused_at_postgres_checkout_commit(funded_checkout,monkeypatch,corruption):
    """Malicious input is inserted once at real checkout; no history rewrite.

    This now qualifies the deferred checkout SQL invariant, not hash authority.
    Hashing is performed by the genuine snapshot constructor after mutation.
    """
    from app.services import external_fulfillment as fulfillment
    from app.services.admin_accounts_service import fingerprint
    target=funded_checkout;original=fulfillment.snapshot
    def altered(db,order,parcel,quote_id,packing,**kwargs):
        row=original(db,order,parcel,quote_id,packing,**kwargs)
        data=json.loads(json.dumps(row.snapshot));pricing=data['refund_pricing']
        if corruption=='version-bool':pricing['version']=True
        elif corruption=='duplicate':pricing['lines'].append(pricing['lines'][0].copy())
        elif corruption=='foreign':pricing['lines'][0]['item_id']=2147483647
        elif corruption=='quantity':pricing['lines'][0]['quantity']+=1
        elif corruption=='cash':pricing['lines'][0]['cash_vnd']+=1
        elif corruption=='budget':pricing['lines'][0]['refund_budget']='RETAIN'
        elif corruption=='budget-zero-share':pricing['lines'][1]['refund_budget']='RETAIN'
        elif corruption=='boolean-funding':pricing['lines'][1]['taxable_loyalty_vnd']=True
        elif corruption=='missing-subsidy':
            db.execute(text('DELETE FROM commercial_parcel_subsidy_commission WHERE parcel_id=:id'),dict(id=parcel.id))
        elif corruption=='missing-lines':pricing['lines']=[]
        elif corruption=='missing-quantity-replacement':pricing['lines'][0].pop('quantity');pricing['lines'][0]['unexpected']=0
        elif corruption=='missing-seller-discount-replacement':pricing['lines'][0].pop('seller_discount_vnd');pricing['lines'][0]['unexpected']=0
        row.snapshot=data;row.snapshot_hash=fingerprint(data)
        return row
    monkeypatch.setattr(fulfillment,'snapshot',altered)
    with pytest.raises(Exception,match='External refund pricing disagrees'):
        quote_and_checkout(target)
    with target[1]() as db:
        assert db.scalar(text('SELECT count(*) FROM external_shipments'))==0
