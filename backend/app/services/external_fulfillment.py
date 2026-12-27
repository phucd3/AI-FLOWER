"""Carrier parcels reuse the order/payment/stock engines; TEST-only activation."""
from datetime import datetime,time,timedelta,timezone
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import select
from app.config import settings
from app.external_shipping_models import ExternalShipment,ExternalShippingTariff as Tariff,ExternalTariffRetirement as Retirement
from app.models import CustomerAddress,DeliveryQuoteRedemption
from app.services.admin_accounts_service import fingerprint
from app.services.external_shipping_values import calculate, tariff_clock, tariff_view, utc
from app.services.parcel_pricing import shipping_profiles
from app.services.shipping_regions import province_code
from app.services.inventory_service import business_date,sellable_stock
from app.services.delivery_quote_service import delivery_quote_digest
from app.services import carrier_voucher_stack

VN=timezone(timedelta(hours=7))

def require_test():
    if not settings.commercial_live or settings.commercial_data_mode!='TEST' or settings.academic_demo:
        raise HTTPException(403,'Giao qua hãng vận chuyển chỉ được nghiệm thu trên Commercial TEST.')

def is_external(order):return order.delivery_type=='EXTERNAL'

def dispatch_deadline(day):
    try:return datetime.combine(day+timedelta(days=1),time.min,VN).astimezone(timezone.utc)
    except (OverflowError,TypeError,ValueError):raise HTTPException(422,'Ngày bàn giao nằm ngoài khoảng thời gian được hỗ trợ.') from None

def destination(db,payload,user_id):
    if payload.address_id is None:raise HTTPException(422,'Chọn địa chỉ nhận hàng đã lưu để xác định tỉnh nhận.')
    row=db.scalar(select(CustomerAddress).where(CustomerAddress.id==payload.address_id,CustomerAddress.customer_id==user_id))
    if not row:raise HTTPException(404,'Không tìm thấy địa chỉ của bạn.')
    if province_code(row.city) is None:raise HTTPException(409,'Địa chỉ nhận chưa có tỉnh/thành rõ ràng trong danh mục hỗ trợ.')
    for source,target in [('recipient_name','recipient_name'),('recipient_phone','recipient_phone'),('address','shipping_address'),('city','shipping_city'),('district','shipping_district'),('latitude','latitude'),('longitude','longitude')]:
        setattr(payload,target,getattr(row,source))
    return fingerprint([row.id,row.customer_id,row.recipient_name,row.recipient_phone,row.address,row.city,row.district])

def validate_line_count(items):
    if len(items)>100:raise HTTPException(409,'Kiện ngoài chỉ checkout tối đa 100 dòng giỏ hàng; chọn riêng các sản phẩm cần mua.')

def parcels(db,payload,shops,groups,user_id):
    require_test()
    validate_line_count([ci for rows in groups.values() for ci,*_ in rows])
    if payload.payment_method!='PAYOS':raise HTTPException(403,'Kiện ngoài chỉ dùng payOS được Backend xác minh; chưa hỗ trợ COD hoặc ví.')
    if set(payload.external_tariffs)!=set(shops):raise HTTPException(409,'Chọn đúng một biểu phí cho mỗi shop được checkout.')
    now = tariff_clock(db)
    if payload.external_dispatch_date<business_date(now):raise HTTPException(422,'Ngày bàn giao hãng không được ở quá khứ.')
    profiles=shipping_profiles(db,[ci for rows in groups.values() for ci,*_ in rows]);result={}
    for shop_id,shop in shops.items():
        items=[ci for ci,*_ in groups[shop_id]]
        if any(ci.variant.shipping_method not in {'EXTERNAL','BOTH'} for ci in items):raise HTTPException(409,'Có SKU chưa được Seller cho phép giao qua hãng; chọn riêng các sản phẩm phù hợp.')
        rate=db.scalar(select(Tariff).where(Tariff.id==payload.external_tariffs[shop_id],Tariff.shop_id==shop_id))
        retired=db.get(Retirement,rate.id) if rate else None
        if not rate or not utc(rate.starts_at)<=now<utc(rate.ends_at) or retired and now>=utc(retired.retired_at):raise HTTPException(409,'Biểu phí của shop không còn hiệu lực. Vui lòng lấy lại báo giá.')
        if province_code(shop.city)!=rate.origin_code or province_code(payload.shipping_city)!=rate.destination_code:
            raise HTTPException(409,'Biểu phí không đúng tỉnh đi–đến của địa chỉ shop và người nhận.')
        try:first=payload.external_dispatch_date+timedelta(days=rate.eta_min_days);last=payload.external_dispatch_date+timedelta(days=rate.eta_max_days)
        except OverflowError:raise HTTPException(422,'Ngày giao dự kiến vượt khoảng thời gian được hỗ trợ.') from None
        if not first<=payload.requested_delivery_date<=last:raise HTTPException(409,'Ngày nhận mong muốn nằm ngoài khoảng giao dự kiến của hãng.')
        if any(ci.variant.availability_type in {'IN_STOCK','SAME_DAY'} and sellable_stock(ci.variant,last)<ci.quantity for ci in items):
            raise HTTPException(409,'Lô hàng không đủ số lượng còn hạn tới cuối khoảng giao dự kiến.')
        result[shop_id]={**calculate(rate,items,profiles),'tariff':tariff_view(rate,retired),
            'dispatch_date':payload.external_dispatch_date.isoformat(),'arrives_from':first.isoformat(),'arrives_to':last.isoformat(),
            'destination_revision':destination(db,payload,user_id),
            'source':'SELLER_CONFIGURED','carrier_api_integrated':False}
    return result

def digest(payload,user_id,items,fees,packing,subtotal,voucher,discount,line_amounts,voucher_line_ids,voucher_policy,redemption):
    return delivery_quote_digest(user_id,payload.address_id,(payload.latitude,payload.longitude),'EXTERNAL',payload.requested_delivery_date,'',items,fees,
        subtotal=subtotal,voucher_code=voucher.code if voucher else None,discount=discount,packing=packing,line_amounts=line_amounts,
        voucher_line_ids=voucher_line_ids,voucher_funding_id=voucher_policy['id'] if voucher_policy else None,
        loyalty_policy_id=redemption.policy.id if redemption.policy else None,loyalty_points=redemption.points,loyalty_rate=redemption.rate,
        mixed_shop_id=payload.mixed_shop_id,mixed_voucher_plan_id=payload.mixed_voucher_plan_id)

def snapshot(db,order,parcel,quote_id,packing,*,refund_pricing=None):
    from datetime import date
    db.flush()  # Real OrderItems must exist before the immutable manifest trigger.
    if refund_pricing is not None:
        packing=dict(packing)
        packing['refund_pricing']={'version':1,'commission_vnd':int(parcel.commission_amount),'lines':[
            {**{key:value for key,value in row.items() if key!='item'},'item_id':row['item'].id,'quantity':row['item'].quantity} for row in refund_pricing]}
    dispatch=date.fromisoformat(packing['dispatch_date'])
    deadline=dispatch_deadline(dispatch)
    row=ExternalShipment(parcel_id=parcel.id,order_id=order.id,tariff_id=packing['tariff']['id'],quote_id=quote_id,
        snapshot=packing,snapshot_hash=fingerprint(packing),freight_vnd=packing['fee_vnd'],dispatch_date=dispatch,
        arrives_from=date.fromisoformat(packing['arrives_from']),arrives_to=date.fromisoformat(packing['arrives_to']),payment_deadline=deadline)
    db.add(row);return row

def payment_deadline(db,order):
    require_test()
    parcels=order.seller_orders
    rows=list(db.scalars(select(ExternalShipment).where(ExternalShipment.order_id==order.id)))
    if not rows or {row.parcel_id for row in rows}!={parcel.id for parcel in parcels} or any(parcel.fulfillment_method!='EXTERNAL' or parcel.delivery is not None for parcel in parcels):
        raise HTTPException(409,'Snapshot giao qua hãng chưa đầy đủ hoặc lẫn kiện nội thành.')
    if sum(row.freight_vnd for row in rows)!=order.delivery_fee:raise HTTPException(409,'Tổng phí giao không khớp snapshot.')
    if sum(parcel.subtotal for parcel in parcels)+order.delivery_fee!=order.total_amount:
        raise HTTPException(409,'Tổng tiền hàng và phí giao không khớp đơn.')
    for row in rows:
        try:
            from datetime import date
            parcel=next(parcel for parcel in parcels if parcel.id==row.parcel_id)
            proof=db.get(DeliveryQuoteRedemption,row.quote_id)
            expected_first=row.dispatch_date+timedelta(days=row.snapshot['tariff']['eta_min_days'])
            expected_last=row.dispatch_date+timedelta(days=row.snapshot['tariff']['eta_max_days'])
            from collections import Counter
            rate=db.get(Tariff,row.tariff_id)
            actual=Counter();declared=Counter()
            for item in order.items:
                if item.shop_id==parcel.shop_id:actual[item.variant_id]+=item.quantity
            for item in row.snapshot['items']:
                if type(item['variant_id']) is not int or type(item['quantity']) is not int or item['quantity']<=0:raise ValueError('Invalid packed quantity')
                declared[item['variant_id']]+=item['quantity']
            valid=(fingerprint(row.snapshot)==row.snapshot_hash and row.snapshot['fee_vnd']==row.freight_vnd and row.snapshot['tariff']['id']==row.tariff_id
                and rate is not None and row.snapshot['tariff']==tariff_view(rate,None) and declared==actual
                and sum(item.line_total for item in order.items if item.shop_id==parcel.shop_id)==parcel.subtotal
                and row.snapshot['tariff']['shop_id']==parcel.shop_id and row.dispatch_date==date.fromisoformat(row.snapshot['dispatch_date'])
                and row.arrives_from==date.fromisoformat(row.snapshot['arrives_from'])==expected_first
                and row.arrives_to==date.fromisoformat(row.snapshot['arrives_to'])==expected_last
                and utc(row.payment_deadline)==dispatch_deadline(row.dispatch_date) and proof is not None and proof.order_id==order.id)
        except (KeyError,TypeError,ValueError,OverflowError,StopIteration):valid=False
        if not valid:
            raise HTTPException(409,'Snapshot vận chuyển không khớp chứng nhận checkout.')
        carrier_voucher_stack.verify_saved(db, row)
    return min(utc(row.payment_deadline) for row in rows)
