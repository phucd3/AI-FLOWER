"""Synthetic pre-activation liabilities for the isolated operational contract."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import runpy
import shutil
from uuid import uuid4

from PIL import Image
from sqlalchemy import select, text

from app.commercial_runtime import verify_provenance
from app.config import settings
from app.database import SessionLocal, engine
from app.models import Cart, Delivery, DeliveryJob, FinancialCase, Order, Payment, SellerOrder, Shop, User


def seed():
    if not settings.commercial_live or settings.commercial_data_mode != 'TEST' or settings.commercial_operational_guard_enabled:
        raise RuntimeError('Only inactive operational disposable TEST fixture may be initialized')
    verify_provenance(engine, 'TEST')
    # Public synthetic media on the newly allocated disposable volume only.
    settings.media_root.mkdir(parents=True, exist_ok=True)
    Image.new('RGB',(8,8),'red').save(settings.media_root/'fixture-cover.png')
    shutil.copyfile('/fixture-product.webm',settings.media_root/'fixture-product.webm')
    now = datetime.now(timezone.utc)
    credit = runpy.run_path(str(Path(__file__).with_name('wallet_history_fixture.py')))['legacy_customer_credit']
    with SessionLocal.begin() as db:
        if db.scalar(select(Order.id).where(Order.order_code == 'OPS-SYNTHETIC-HISTORY')):
            raise RuntimeError('Refuse to reseed an existing operational fixture')
        customer = db.scalar(select(User).where(User.email == 'customer@example.org'))
        seller = db.scalar(select(User).where(User.email == 'seller@example.org'))
        admin = db.scalar(select(User).where(User.email == 'admin@example.org'))
        shop = db.scalar(select(Shop).where(Shop.seller.has(user_id=seller.id)))
        if db.scalar(select(Cart.id).where(Cart.user_id == customer.id)) is None:
            db.add(Cart(user_id=customer.id))
        credit(db, customer.id, Decimal(42000), 'TEST-ONLY-OPS-FUNDING')
        order = Order(order_code='OPS-SYNTHETIC-HISTORY', customer_id=customer.id, total_amount=189000,
                      subtotal=180000, delivery_fee=9000, shipping_address='Synthetic historical TEST address',
                      recipient_name='Người Nhận Thử', recipient_phone='0900000001',
                      requested_delivery_date=(now + timedelta(days=2)).date(), status='CONFIRMED', payment_status='PAID')
        order.payment = Payment(method='PAYOS', amount=189000, status='PAID', transaction_code='TEST-ONLY-OPS-HISTORY')
        parcel = SellerOrder(order=order, seller_id=shop.seller_id, shop_id=shop.id,
                             subtotal=180000, commission_amount=9000, seller_payout=171000, status='READY')
        db.add_all([order, parcel]); db.flush()
        db.execute(text("INSERT INTO commercial_order_origin(order_id,data_mode,source) VALUES (:id,'TEST','TEST')"), {'id': order.id})
        delivery = Delivery(seller_order=parcel, shop_id=shop.id, recipient_name='Người Nhận Thử',
                            recipient_phone='0900000001', address='Synthetic historical TEST address',
                            delivery_date=order.requested_delivery_date, delivery_type='STANDARD',
                            time_slot='17:00-18:00', delivery_fee=9000, status='SCHEDULED')
        db.add(delivery); db.flush()
        db.add(DeliveryJob(delivery_id=delivery.id, status='SEARCHING_DRIVER'))
        db.add(FinancialCase(id='f'*32, parcel_id=parcel.id, kind='REFUND', status='PENDING',
                            request_key='OPS-SYNTHETIC-REFUND', submitted_by=admin.id,
                            reason_code='OTHER_VERIFIED', evidence_ref='TEST-ONLY-NOT-BANK-EVIDENCE',
                            details={'cancel_unfulfilled': True, 'fixture_only': True}))
        for owner in (customer, seller):
            db.execute(text("""INSERT INTO customer_wallet_fundings
                (id,customer_id,idempotency_key,provider,reference,amount_vnd,status,expires_at,provider_link_id,qr_payload)
                VALUES (:id,:owner,:key,'PAYOS',nextval('external_payos_order_code'),12000,'PENDING',:expires,:link,:qr)"""),
                {'id': uuid4(), 'owner': owner.id, 'key': uuid4(), 'expires': now+timedelta(hours=1),
                 'link': uuid4().hex, 'qr': 'SYNTHETIC-NONPAYABLE-TEST-QR'})
    print('PASS disposable operational fixture: positive wallet, recorded receipt, pending refund and hosted-link placeholders', flush=True)


if __name__ == '__main__':
    seed()
