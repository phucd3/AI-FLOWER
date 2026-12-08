"""Synthetic pre-launch COD history; never copies LIVE data or bank evidence."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from uuid import uuid4
import hashlib,json,runpy
from pathlib import Path
from sqlalchemy import select,text
from app.commercial_runtime import verify_provenance
from app.config import settings
from app.database import SessionLocal,engine
from app.models import Delivery,DeliveryJob,Order,OrderItem,Payment,SellerOrder,Shop,User


def require_test():
    if not __debug__:
        raise RuntimeError('COD acceptance requires active test assertions')
    if not settings.commercial_live or settings.commercial_data_mode!='TEST':
        raise RuntimeError('Synthetic COD fixture requires Commercial TEST')
    verify_provenance(engine,'TEST')


def snapshot():
    require_test()
    queries={
      'orders': 'SELECT to_jsonb(t)::text FROM orders t WHERE id IN(4,5,6) ORDER BY id',
      'parcels': 'SELECT to_jsonb(t)::text FROM seller_orders t WHERE id IN(4,5,6) ORDER BY id',
      'items': 'SELECT to_jsonb(t)::text FROM order_items t WHERE order_id IN(4,5,6) ORDER BY id',
      'payments': 'SELECT to_jsonb(t)::text FROM payments t WHERE order_id IN(4,5,6) ORDER BY id',
      'deliveries': 'SELECT to_jsonb(t)::text FROM deliveries t WHERE seller_order_id IN(4,5,6) ORDER BY id',
      'jobs': 'SELECT to_jsonb(t)::text FROM delivery_jobs t WHERE delivery_id IN(4,5,6) ORDER BY id',
      'events': 'SELECT to_jsonb(t)::text FROM delivery_events t WHERE delivery_job_id IN(4,5,6) ORDER BY id',
      'cases': 'SELECT to_jsonb(t)::text FROM financial_cases t WHERE parcel_id IN(4,5,6) ORDER BY id',
      'receipts': 'SELECT to_jsonb(t)::text FROM external_payment_receipts t WHERE attempt_id IN(SELECT id FROM external_payment_attempts WHERE order_id IN(4,5,6)) ORDER BY transaction_id',
      'wallets': 'SELECT to_jsonb(t)::text FROM wallets t WHERE balance>0 ORDER BY id',
      'wallet_ledger': 'SELECT to_jsonb(t)::text FROM wallet_transactions t ORDER BY id',
      'origin': 'SELECT to_jsonb(t)::text FROM commercial_order_origin t WHERE order_id IN(4,5,6) ORDER BY order_id',
      'attempts': 'SELECT to_jsonb(t)::text FROM external_payment_attempts t WHERE order_id IN(4,5,6) ORDER BY id',
      'photos': 'SELECT to_jsonb(t)::text FROM delivery_photos t WHERE delivery_job_id IN(4,5,6) ORDER BY id',
      'issues': 'SELECT to_jsonb(t)::text FROM inventory_issues t WHERE parcel_id IN(4,5,6) ORDER BY order_item_id,batch_id',
      'movements': 'SELECT to_jsonb(t)::text FROM inventory_movements t WHERE order_item_id IN(SELECT id FROM order_items WHERE order_id IN(4,5,6)) ORDER BY id',
      'driver_credits': 'SELECT to_jsonb(t)::text FROM driver_wallet_credits t ORDER BY earning_id',
      'driver_earnings': 'SELECT to_jsonb(t)::text FROM driver_earnings t WHERE delivery_job_id IN(4,5,6) ORDER BY id',
      'settlements': 'SELECT to_jsonb(t)::text FROM seller_settlements t WHERE seller_order_id IN(4,5,6) ORDER BY seller_order_id',
      'obligations': 'SELECT to_jsonb(t)::text FROM seller_obligation_entries t WHERE parcel_id IN(4,5,6) ORDER BY id',
    }
    with SessionLocal() as db:
      result={key:hashlib.sha256(json.dumps(db.scalars(text(sql)).all()).encode()).hexdigest() for key,sql in queries.items()}
      receipt=db.scalar(text('SELECT amount_vnd FROM external_payment_receipts WHERE attempt_id IN(SELECT id FROM external_payment_attempts WHERE order_id=6)'))
      assert receipt==292000
      assert db.scalar(text("SELECT count(*) FROM financial_cases WHERE parcel_id=6 AND status='PENDING' AND details->>'cancel_unfulfilled'='true'"))==1
      # Public files present at seed time are protected; fresh delivery proofs may be added.
      result['public_media']={name:hashlib.sha256((settings.media_root/name).read_bytes()).hexdigest()
                              for name in ('fixture-cover.png','fixture-product.webm')}
    return result


def stock():
    require_test()
    with SessionLocal() as db:
        return {str(row.id):dict(available=row.available_quantity,wasted=row.wasted_quantity,status=row.status)
                for row in db.execute(text('SELECT id,available_quantity,wasted_quantity,status FROM inventory_batches ORDER BY id'))}


def verify_new_stock(before, failed):
    """Read committed quantities after HTTP write+retry, not response claims."""
    require_test()
    after=stock()
    with SessionLocal() as db:
        issues=db.execute(text('SELECT i.order_item_id,i.batch_id,i.quantity FROM inventory_issues i JOIN order_items o ON o.id=i.order_item_id WHERE o.order_id>6')).all()
        assert issues
        expected={key:dict(value) for key,value in before.items()}
        for issue in issues:
            rows=db.execute(text("SELECT action,quantity FROM inventory_movements WHERE order_item_id=:item AND batch_id=:batch AND action IN('RETURN','RETURN_WASTE')"),{'item':issue.order_item_id,'batch':issue.batch_id}).all()
            if failed:
                assert len(rows)==1 and rows[0].action=='RETURN' and rows[0].quantity==issue.quantity
            else:
                assert not rows
                expected[str(issue.batch_id)]['available']-=issue.quantity
        assert after==expected
        assert not db.scalar(text('SELECT count(*) FROM driver_wallet_credits'))
    return {'status':'PASS','failed_return':failed,'issued_lines':len(issues),'before':before,'after':after,'no_driver_wallet_credit':True}


def seed():
    require_test()
    if settings.commercial_operational_guard_enabled:
        raise RuntimeError('Seed only before activation on newly allocated TEST fixture')
    from app.services.payment_attempts import create_payos_attempt,bind_payos_link,record_payos_receipt
    with SessionLocal.begin() as db:
      if db.scalar(select(Order.id).limit(1)):
        raise RuntimeError('Refuse reseeding existing data')
      shop=db.scalar(select(Shop).order_by(Shop.id));customer=db.scalar(select(User).where(User.role=='CUSTOMER'))
      for paid in (True,False):
        order=Order(customer_id=customer.id,total_amount=189000,subtotal=180000,delivery_fee=9000,
                    shipping_address='SYNTHETIC LEGACY TEST',recipient_name='Người Nhận Thử',recipient_phone='0900000001',
                    created_at=(datetime.now(timezone.utc)-timedelta(days=2)).replace(tzinfo=None),requested_delivery_date=datetime.now(timezone.utc).date(),status='DELIVERED',payment_status='PAID' if paid else 'PENDING')
        order.payment=Payment(method='COD',amount=189000,status='PAID' if paid else 'PENDING')
        db.add(order);db.flush()
        parcel=SellerOrder(order_id=order.id,shop_id=shop.id,seller_id=shop.seller_id,subtotal=180000,status='DELIVERED')
        db.add(parcel);db.flush()
        delivery=Delivery(seller_order_id=parcel.id,shop_id=shop.id,address='SYNTHETIC TEST',recipient_name='Người Nhận Thử',recipient_phone='0900000001',delivery_date=order.requested_delivery_date,time_slot='17:00-18:00',delivery_fee=9000,status='DELIVERED')
        db.add(delivery);db.flush();db.add(DeliveryJob(delivery_id=delivery.id,status='DELIVERED'))
        db.execute(text("INSERT INTO commercial_order_origin(order_id,data_mode,source) VALUES (:id,'TEST','TEST')"),{'id':order.id})
    runpy.run_path(str(Path(__file__).with_name('operational_launch_fixture.py')))['seed']()
    with SessionLocal.begin() as db:
      order=db.get(Order,6)
      if order is None or db.get(SellerOrder,6) is None:
        raise RuntimeError('Expected isolated synthetic historical IDs')
      order.created_at=(datetime.now(timezone.utc)-timedelta(days=2)).replace(tzinfo=None)
      order.total_amount=order.payment.amount=292000;order.subtotal=283000
      order.seller_orders[0].subtotal=283000
      attempt=create_payos_attempt(db,attempt_id=uuid4(),order_id=6,amount=292000,expires_at=datetime.now(timezone.utc)+timedelta(hours=1))
      bind_payos_link(db,attempt,uuid4().hex)
      record_payos_receipt(db,attempt,'SYNTHETIC-COD-HISTORY-NOT-BANK','APPLIED')
      db.execute(text("UPDATE external_payment_attempts SET status='PAID',provider_transaction_id='SYNTHETIC-COD-HISTORY-NOT-BANK' WHERE id=:id"),{'id':attempt['id']})
      product=db.scalar(text('SELECT product_id FROM product_variants ORDER BY id LIMIT 1'))
      variant=db.scalar(text('SELECT id FROM product_variants ORDER BY id LIMIT 1'))
      batch=db.scalar(text('SELECT id FROM inventory_batches WHERE variant_id=:id ORDER BY id LIMIT 1'),{'id':variant})
      for parcel_id in (4,5,6):
        parcel=db.get(SellerOrder,parcel_id)
        db.add(OrderItem(order_id=parcel.order_id,shop_id=parcel.shop_id,seller_id=parcel.seller_id,
                         product_id=product,variant_id=variant,product_name='Synthetic historical flowers',quantity=1,
                         unit_price=parcel.subtotal,line_total=parcel.subtotal,
                         inventory_reservation={'source':'BATCH','stock_quantity':1,'released':False,'lots':[{'batch_id':batch,'quantity':1}]}))
      db.execute(text('UPDATE inventory_batches SET available_quantity=available_quantity-3 WHERE id=:id'),{'id':batch})
      db.execute(text('UPDATE product_variants SET stock_quantity=stock_quantity-3 WHERE id=:id'),{'id':variant})
    value={'floor':6,'start':(datetime.now(timezone.utc)+timedelta(seconds=5)).isoformat(),'history':snapshot(),'stock':stock()}
    print(json.dumps(value),flush=True)
    return value
