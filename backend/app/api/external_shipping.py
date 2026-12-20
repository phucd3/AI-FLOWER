"""TEST-only Seller tariff preparation. No payable quote, order or carrier call."""
from datetime import datetime,timezone
from typing import Annotated,Literal
from uuid import uuid4
import unicodedata
from fastapi import APIRouter,Depends,HTTPException,Path,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import func,select
from sqlalchemy.exc import DBAPIError
from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import User,Shop,Seller,Product,ProductVariant
from app.external_shipping_models import ExternalShippingTariff as Tariff,ExternalTariffRetirement as Retirement
from app.services.admin_accounts_service import fingerprint,require_writable
from app.services.parcel_pricing import shipping_profiles,stacked_geometry,volumetric_grams
from app.services.delivery_tariff_service import DeliveryTariffError
from app.services.shipping_regions import REGION_VERSION,PROVINCES,province_code
from app.services.external_shipping_values import tariff_view,calculate

router=APIRouter()
PositiveId=Annotated[int,Path(gt=0,le=2147483647)]
Carrier=Literal['SPX','GHTK','GHN','JT']
Reason=Annotated[str,Field(min_length=5,max_length=1000)]
Key=Annotated[str,Field(pattern='^[A-Za-z0-9_.:-]{12,80}$')]
Grams=Annotated[int,Field(strict=True,ge=1,le=100000)]
Millimetres=Annotated[int,Field(strict=True,ge=1,le=5000)]
Vnd=Annotated[int,Field(strict=True,ge=0,le=100000000)]

def instant():return datetime.now(timezone.utc)
def clock(db):return utc(db.scalar(select(func.clock_timestamp()))) if db.bind.dialect.name=='postgresql' else instant()
def utc(value):return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

def test_only(*,write=False):
    if not settings.commercial_live or settings.commercial_data_mode!='TEST':
        raise HTTPException(403,'Chuẩn bị vận chuyển ngoài chỉ được nghiệm thu trên Commercial TEST.')
    if write:require_writable()

def owner(db,user,shop_id,*,lock=False):
    test_only()
    if user.role!='SELLER' or user.status!='ACTIVE':raise HTTPException(403,'Chỉ nhà bán đang hoạt động được xem/cấu hình biểu phí của shop.')
    if lock:
        identity=(user.role,user.status,user.session_version)
        actor=db.scalar(select(User).where(User.id==user.id).with_for_update(key_share=True).execution_options(populate_existing=True))
        if not actor or (actor.role,actor.status,actor.session_version)!=identity:raise HTTPException(401,'Phiên đã thay đổi. Vui lòng đăng nhập lại.')
    query=select(Shop).join(Seller,Seller.id==Shop.seller_id).where(Shop.id==shop_id,Seller.user_id==user.id)
    shop=db.scalar(query.with_for_update(of=Shop).execution_options(populate_existing=True) if lock else query)
    if not shop:raise HTTPException(404,'Không tìm thấy shop của bạn.')
    if shop.status!='ACTIVE':raise HTTPException(409,'Shop chưa hoạt động, không thể báo phí giao.')
    return shop

class RequestBase(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    @field_validator('reason',check_fields=False)
    @classmethod
    def visible_reason(cls,value):
        if any(unicodedata.category(c) in {'Cf','Cs'} or ord(c)<32 and c not in '\n\t' for c in value):
            raise ValueError('Lý do chứa ký tự ẩn hoặc điều khiển.')
        return value

class TariffIn(RequestBase):
    carrier: Carrier
    service: Annotated[str,Field(pattern='^[A-Z][A-Z0-9_]{1,31}$')]
    region_version: Literal['VN-19-2025']
    origin_code: str
    destination_code: str
    included_g: Grams
    step_g: Grams
    max_billable_g: Grams
    divisor: Annotated[int,Field(strict=True,ge=1000,le=10000)]
    max_length_mm: Millimetres
    max_width_mm: Millimetres
    max_height_mm: Millimetres
    base_fee_vnd: Vnd
    step_fee_vnd: Vnd
    eta_min_days: Annotated[int,Field(strict=True,ge=1,le=30)]
    eta_max_days: Annotated[int,Field(strict=True,ge=1,le=30)]
    starts_at: datetime|None=None
    ends_at: datetime
    reason: Reason
    idempotency_key: Key

    @field_validator('origin_code','destination_code')
    @classmethod
    def region(cls,value):
        if value not in PROVINCES:raise ValueError('Chọn đúng mã tỉnh/thành trong danh mục hiện hành.')
        return value
    @field_validator('starts_at','ends_at')
    @classmethod
    def aware(cls,value):
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:raise ValueError('Thời hạn phải có múi giờ.')
            return value.astimezone(timezone.utc)
        return value
    @model_validator(mode='after')
    def related(self):
        if self.included_g>self.max_billable_g or self.eta_min_days>self.eta_max_days or self.starts_at and self.ends_at<=self.starts_at:
            raise ValueError('Kiểm tra khoảng thời gian, khối lượng và thời gian giao dự kiến.')
        steps=(self.max_billable_g-self.included_g+self.step_g-1)//self.step_g
        if self.base_fee_vnd+steps*self.step_fee_vnd>100000000:raise ValueError('Cước tối đa vượt phạm vi VND cho phép.')
        return self

@router.get('/seller/external-shipping/regions')
def regions(user:User=Depends(current_user)):
    test_only()
    if user.role!='SELLER' or user.status!='ACTIVE':raise HTTPException(403,'Chỉ nhà bán được cấu hình vận chuyển ngoài.')
    return dict(version=REGION_VERSION,checksum=fingerprint(PROVINCES),items=[dict(code=code,name=name) for code,name in PROVINCES.items()],
        source='Quyết định 19/2025/QĐ-TTg',checkout_enabled=False)

@router.get('/seller/shops/{shop_id}/external-tariffs')
def listing(shop_id:PositiveId,response:Response,page:Annotated[int,Query(ge=1,le=100000)]=1,
            user:User=Depends(current_user),db=Depends(get_db)):
    owner(db,user,shop_id);response.headers['Cache-Control']='no-store'
    count=db.scalar(select(func.count()).select_from(Tariff).where(Tariff.shop_id==shop_id))
    rows=db.execute(select(Tariff,Retirement).outerjoin(Retirement).where(Tariff.shop_id==shop_id)
        .order_by(Tariff.created_at.desc(),Tariff.id).offset((page-1)*25).limit(25)).all()
    return dict(items=[tariff_view(row,retired) for row,retired in rows],total=count,page=page,page_size=25,checkout_enabled=False)

@router.post('/seller/shops/{shop_id}/external-tariffs')
def create(shop_id:PositiveId,payload:TariffIn,user:User=Depends(current_user),db=Depends(get_db)):
    test_only(write=True);shop=owner(db,user,shop_id,lock=True)
    identity=fingerprint(dict(shop=shop_id,payload=payload.model_dump()))
    old=db.scalar(select(Tariff).where(Tariff.actor_id==user.id,Tariff.idempotency_key==payload.idempotency_key))
    if old:
        if old.request_fingerprint!=identity:raise HTTPException(409,'Khóa yêu cầu đã được dùng cho nội dung khác.')
        return tariff_view(old,db.get(Retirement,old.id))
    now=clock(db);start=payload.starts_at or now
    if start<now or payload.ends_at<=start:raise HTTPException(422,'Không áp dụng hồi tố; chọn thời hạn trong tương lai hoặc bắt đầu ngay.')
    if province_code(shop.city)!=payload.origin_code:raise HTTPException(409,'Tỉnh xuất phát không khớp địa chỉ shop hiện hành; không tự suy đoán địa chỉ cũ.')
    rows=db.execute(select(Tariff,Retirement).outerjoin(Retirement).where(Tariff.shop_id==shop_id,
        Tariff.carrier==payload.carrier,Tariff.service==payload.service,Tariff.origin_code==payload.origin_code,
        Tariff.destination_code==payload.destination_code)).all()
    for row,retired in rows:
        end=min(utc(row.ends_at),utc(retired.retired_at)) if retired else utc(row.ends_at)
        if max(start,utc(row.starts_at))<min(payload.ends_at,end):raise HTTPException(409,'Biểu phí cùng tuyến/hãng/dịch vụ bị trùng thời hạn.')
    recent=db.scalar(select(func.count()).select_from(Tariff).where(Tariff.actor_id==user.id,Tariff.created_at>=now.replace(second=0,microsecond=0)))
    if recent>=30:raise HTTPException(429,'Bạn đã cấu hình nhiều biểu phí. Chờ một phút rồi thử lại.')
    row=Tariff(id=uuid4().hex,shop_id=shop_id,actor_id=user.id,created_at=now,starts_immediately=payload.starts_at is None,request_fingerprint=identity,
        **{**payload.model_dump(),'starts_at':start})
    db.add(row)
    try:
        db.flush();db.refresh(row)
    except DBAPIError as error:
        code=getattr(error.orig,'sqlstate',None)
        constraint=getattr(getattr(error.orig,'diag',None),'constraint_name',None)
        db.rollback()
        if code=='PFT01' or code=='23514' and constraint=='ck_external_tariff_window':
            raise HTTPException(409,'Thời hạn đã qua trong lúc lưu biểu phí. Chọn lại giờ bắt đầu/kết thúc và gửi yêu cầu mới.') from None
        raise
    result=tariff_view(row);db.commit();return result

class RetireIn(RequestBase):
    expected_revision: Annotated[str,Field(pattern='^[0-9a-f]{64}$')]
    reason: Reason
    idempotency_key: Key

@router.post('/seller/shops/{shop_id}/external-tariffs/{tariff_id}/retire')
def retire(shop_id:PositiveId,tariff_id:Annotated[str,Path(pattern='^[0-9a-f]{32}$')],payload:RetireIn,user:User=Depends(current_user),db=Depends(get_db)):
    test_only(write=True);owner(db,user,shop_id,lock=True)
    row=db.scalar(select(Tariff).where(Tariff.id==tariff_id,Tariff.shop_id==shop_id))
    if not row:raise HTTPException(404,'Không tìm thấy biểu phí của shop.')
    identity=fingerprint(dict(tariff=tariff_id,payload=payload.model_dump()))
    old=db.scalar(select(Retirement).where(Retirement.actor_id==user.id,Retirement.idempotency_key==payload.idempotency_key))
    if old:
        if old.request_fingerprint!=identity:raise HTTPException(409,'Khóa yêu cầu đã được dùng cho nội dung khác.')
        return tariff_view(row,old)
    previous=db.get(Retirement,tariff_id)
    if previous or tariff_view(row)['revision']!=payload.expected_revision:raise HTTPException(409,'Biểu phí đã thay đổi hoặc đã dừng. Tải lại danh sách.')
    event=Retirement(tariff_id=tariff_id,actor_id=user.id,retired_at=clock(db),reason=payload.reason,
        idempotency_key=payload.idempotency_key,request_fingerprint=identity)
    db.add(event);db.flush();db.refresh(event);result=tariff_view(row,event);db.commit();return result

class QuoteItem(RequestBase):
    variant_id: Annotated[int,Field(strict=True,gt=0,le=2147483647)]
    quantity: Annotated[int,Field(strict=True,gt=0,le=1000)]
class PreviewIn(RequestBase):
    tariff_id: Annotated[str,Field(pattern='^[0-9a-f]{32}$')]
    items: Annotated[list[QuoteItem],Field(min_length=1,max_length=100)]
    @model_validator(mode='after')
    def unique(self):
        if len({item.variant_id for item in self.items})!=len(self.items):raise ValueError('Mỗi SKU chỉ xuất hiện một lần trong kiện.')
        return self

@router.post('/seller/shops/{shop_id}/external-tariff-preview')
def preview(shop_id:PositiveId,payload:PreviewIn,response:Response,user:User=Depends(current_user),db=Depends(get_db)):
    shop=owner(db,user,shop_id);response.headers['Cache-Control']='no-store';now=clock(db)
    row=db.scalar(select(Tariff).where(Tariff.id==payload.tariff_id,Tariff.shop_id==shop_id))
    retired=db.get(Retirement,row.id) if row else None
    if not row or now<utc(row.starts_at) or now>=utc(row.ends_at) or retired and now>=utc(retired.retired_at):
        raise HTTPException(409,'Không có biểu phí đang hiệu lực cho kiện này.')
    if province_code(shop.city)!=row.origin_code:raise HTTPException(409,'Địa chỉ shop đã đổi hoặc chưa có mã vùng rõ ràng; cần lập biểu phí phù hợp.')
    ids={item.variant_id for item in payload.items}
    valid=set(db.scalars(select(ProductVariant.id).join(Product,Product.id==ProductVariant.product_id).where(
        ProductVariant.id.in_(ids),ProductVariant.is_active.is_(True),Product.shop_id==shop_id,Product.status=='ACTIVE')))
    if valid!=ids:raise HTTPException(404,'Không tìm thấy SKU đang bán thuộc shop trong kiện.')
    profiles=shipping_profiles(db,payload.items)
    return dict(tariff=tariff_view(row,retired),as_of=now.isoformat(),**calculate(row,payload.items,profiles),
        eta_basis='ESTIMATED_CALENDAR_DAYS_AFTER_HANDOFF',source='SELLER_CONFIGURED_ESTIMATE',
        checkout_eligible=False,payment_authorized=False,carrier_api_integrated=False)

from app.schemas import CheckoutIn

@router.get('/orders/external/capabilities')
def customer_capabilities(response:Response,user:User=Depends(current_user),db=Depends(get_db)):
    from app.api import routes
    test_only()
    if user.role!='CUSTOMER' or user.status!='ACTIVE':raise HTTPException(403,'Chỉ Customer được kiểm tra phương thức giao đơn mua.')
    response.headers['Cache-Control']='no-store'
    return dict(available=routes.payos_checkout_available(db,user.id),payment_method='PAYOS',cod=False,wallet=False)

@router.get('/orders/external/options')
def customer_options(address_id:Annotated[int,Query(gt=0,le=2147483647)],response:Response,cart_item_ids:str|None=None,user:User=Depends(current_user),db=Depends(get_db)):
    from app.api import routes
    from app.models import CustomerAddress
    from app.services import external_fulfillment as external, payos_orders
    test_only()
    if user.role!='CUSTOMER' or user.status!='ACTIVE':raise HTTPException(403,'Chỉ Customer được chọn tuyến cho đơn mua.')
    address=db.scalar(select(CustomerAddress).where(CustomerAddress.id==address_id,CustomerAddress.customer_id==user.id))
    if not address:raise HTTPException(404,'Không tìm thấy địa chỉ của bạn.')
    wanted=None
    if cart_item_ids is not None:
        if not cart_item_ids or len(cart_item_ids)>2200 or any(not value.isascii() or not value.isdigit() or not 0<int(value)<=2147483647 for value in cart_item_ids.split(',')):
            raise HTTPException(422,'Danh sách sản phẩm được chọn không hợp lệ.')
        wanted=list(map(int,cart_item_ids.split(',')))
        if len(wanted)>100 or len(set(wanted))!=len(wanted):raise HTTPException(422,'Chọn tối đa 100 dòng giỏ hàng, không trùng lặp.')
    items,shops=routes._quote_cart(db,user.id,wanted,strict_selection=True)
    external.validate_line_count(items)
    destination=province_code(address.city)
    if not destination:raise HTTPException(409,'Địa chỉ nhận chưa có tỉnh/thành rõ ràng trong danh mục hỗ trợ.')
    now=clock(db);groups=[]
    for shop_id,shop in shops.items():
        lines=[item for item in items if item.product.shop_id==shop_id]
        rates=db.scalars(select(Tariff).outerjoin(Retirement).where(Tariff.shop_id==shop_id,Tariff.origin_code==province_code(shop.city),
            Tariff.destination_code==destination,Tariff.starts_at<=now,Tariff.ends_at>now,Retirement.tariff_id.is_(None))
            .order_by(Tariff.carrier,Tariff.service,Tariff.id).limit(100)).all()
        groups.append(dict(shop_id=shop_id,shop_name=shop.name,eligible=all(item.variant.shipping_method in {'EXTERNAL','BOTH'} for item in lines),
            lines=[dict(cart_id=item.id,name=item.product.name,variant_name=item.variant.name,quantity=item.quantity) for item in lines],
            tariffs=[dict(id=rate.id,carrier=rate.carrier,service=rate.service,eta_min_days=rate.eta_min_days,eta_max_days=rate.eta_max_days) for rate in rates]))
    response.headers['Cache-Control']='no-store'
    payment_available = routes.payos_checkout_available(db, user.id)
    pilot_allowed = (payment_available and payos_orders.isolated_pilot_checkout_allowed(db, user.id, 'PAYOS')
                     and len(shops) == 1 and payos_orders.pilot_sku_allowed(item.variant_id for item in items))
    return dict(shops=groups,payment_available=payment_available,payment_method='PAYOS',
                isolated_payos_pilot=pilot_allowed,carrier_api_integrated=False,
                stacked_goods_vouchers=routes.carrier_voucher_stack.available(db))

@router.post('/orders/external/quote')
def order_quote(payload:CheckoutIn,response:Response,user:User=Depends(current_user),db=Depends(get_db)):
    from app.api import routes
    from app.services import external_fulfillment as external
    from app.services.delivery_quote_service import issue_delivery_quote, QUOTE_TTL
    from app.services import commercial_vouchers
    from decimal import Decimal
    from collections import defaultdict
    external.require_test()
    if user.role!='CUSTOMER' or user.status!='ACTIVE':raise HTTPException(403,'Chỉ Customer đang hoạt động được lấy báo giá đơn mua.')
    routes._require_mixed_checkout(payload.mixed_shop_id,user.id,payload.cart_item_ids)
    if payload.delivery_type!='EXTERNAL':raise HTTPException(422,'Chọn giao qua hãng để lấy báo giá kiện ngoài.')
    if not routes.payos_checkout_available(db,user.id):raise HTTPException(503,'PAYMENT_PROVIDER_UNAVAILABLE')
    external.destination(db,payload,user.id)
    items,shops=routes._quote_cart(db,user.id,payload.cart_item_ids,strict_selection=True)
    routes._require_mixed_shop(payload.mixed_shop_id,shops)
    if not items:raise HTTPException(400,'Chưa có sản phẩm được chọn trong giỏ.')
    groups=defaultdict(list);subtotals=defaultdict(Decimal)
    for item in items:
        try:routes.validate_commerce_status(item.product.shop,item.product,item.variant)
        except routes.DeliveryValidationError as error:raise HTTPException(409,error.message) from None
        ok,*_=routes.availability_for_variant(item.variant,payload.external_dispatch_date,db,item.quantity)
        if not ok:raise HTTPException(409,'SKU chưa đủ tồn kho hoặc công suất cho ngày bàn giao.')
        row=routes._checkout_line(db,item);groups[item.product.shop_id].append(row);subtotals[item.product.shop_id]+=row[2]
    packing=external.parcels(db,payload,shops,groups,user.id)
    fees={shop:Decimal(value['fee_vnd']) for shop,value in packing.items()}
    subtotal=sum(subtotals.values(),Decimal(0))
    shipping_voucher = None
    if payload.shipping_voucher_hold_id:
        shop_id = payload.mixed_shop_id
        shipping_voucher = routes.shipping_voucher_orders.allocation(db,payload,user.id,items,subtotal,fees[shop_id])
        fees[shop_id] = Decimal(shipping_voucher['customer_shipping_vnd'])
        packing[shop_id] = packing[shop_id] | {'fee_vnd': shipping_voucher['customer_shipping_vnd'], 'shipping_voucher': shipping_voucher}
    net_freight=sum(fees.values(),Decimal(0))
    lines=[(item,gross) for rows in groups.values() for item,_,gross,_ in rows]
    stack=None
    if payload.platform_voucher_code:
        stack=routes.carrier_voucher_stack.price(db,payload,user.id,subtotals,lines,net_freight,routes._price_checkout_voucher)
        voucher,primary_discount,_,line_ids,_=stack.primary
        mixed_voucher,adjusted=None,stack.adjusted
        packing[payload.mixed_shop_id] |= {'stacked_shop_voucher':stack.quote_binding()}
    else:
        voucher,primary_discount,line_ids,mixed_voucher,adjusted=routes._checkout_group_voucher(
            db,user.id,payload.voucher_code,subtotals,lines=lines,mixed_shop_id=payload.mixed_shop_id,
            mixed_voucher_plan_id=payload.mixed_voucher_plan_id,fulfillment='EXTERNAL',
            net_freight=net_freight,payment_method='PAYOS')
    amounts={item.id:gross for item,gross in lines}
    post_shop={item.id:gross-(stack.shop_lines.get(item.id,0) if stack else 0) for item,gross in lines}
    discount=primary_discount+(stack.shop_discount if stack else 0)
    _,redemption=routes._checkout_discounts(db,user.id,payload.loyalty_points,items,post_shop,line_ids,primary_discount,
        mixed_voucher=mixed_voucher)
    policy=commercial_vouchers.funding_policy(db,voucher)
    initial_quote = not (payload.voucher_code or payload.mixed_voucher_plan_id
                         or payload.shipping_voucher_hold_id or payload.loyalty_points)
    total = routes._checkout_total(subtotal, net_freight, discount + redemption.discount,
                                  payment_method='PAYOS', initial_quote=initial_quote)
    from app.services import payos_orders
    if payos_orders.isolated_pilot_enabled():
        payos_orders.require_pilot_skus(item.variant_id for item in items)
        if payos_orders.pilot_slot_used(db):
            raise HTTPException(409, 'PAYOS_PILOT_SLOT_USED')
    pilot_amount = routes.minimum_order_payable.exact_payos_pilot_amount()
    pilot_amount_conflict = pilot_amount is not None and total != pilot_amount
    if not pilot_amount_conflict and not routes.checkout_amount_allowed(total):
        raise HTTPException(409, 'PAYOS_PILOT_AMOUNT_LIMIT')
    if datetime.now(timezone.utc)+routes.LINK_LIFETIME>=external.dispatch_deadline(payload.external_dispatch_date):
        raise HTTPException(409,'Không còn đủ thời gian thanh toán trước ngày bàn giao; chọn ngày khác.')
    digest=external.digest(payload,user.id,items,fees,packing,subtotal,voucher,discount,amounts,line_ids,policy,redemption)
    response.headers['Cache-Control']='no-store'
    expires_at=datetime.now(timezone.utc).replace(microsecond=0)+QUOTE_TTL
    mixed_voucher_proof = (routes._mixed_quote_proof(db,user.id,payload.mixed_shop_id,'EXTERNAL',
        payload.external_dispatch_date,((item,amounts[item.id]) for item in items),expires_at,
        net_freight=net_freight,payment_method='PAYOS')
        if not voucher and not payload.loyalty_points else None)
    shipping_voucher_proof = None if shipping_voucher else routes.shipping_voucher_preview.quote_proof(db,user.id,
        payload.mixed_shop_id,'EXTERNAL',payload.shipping_city,(item.id for item in items),payload.external_dispatch_date,
        subtotal,sum(fees.values(),Decimal(0)),expires_at)
    token = None if pilot_amount_conflict else issue_delivery_quote(
        digest, settings.jwt_secret.get_secret_value(), expires_at=expires_at)
    return dict(eligible=True,delivery_quote_token=token,
        quote_expires_at=expires_at,
        total_amount=total,subtotal=subtotal,discount_amount=discount+redemption.discount,delivery_fee=sum(fees.values(),Decimal(0)),
        parcels={shop:{**value,'tariff':{key:item for key,item in value['tariff'].items() if key!='reason'}} for shop,value in packing.items()},
        payment_method='PAYOS',payment_status='NOT_VERIFIED',carrier_api_integrated=False,
        **routes.minimum_order_payable.quote_fields('PAYOS', adjusted=adjusted),
        **({'pilot_amount_required_vnd': pilot_amount} if pilot_amount_conflict else {}),
        **({'goods_vouchers': stack.quote_vouchers()} if stack else
           {'goods_voucher': {'code': voucher.code, 'scope': voucher.scope, 'discount_vnd': discount}} if voucher else {}),
        **({'mixed_voucher_proof': mixed_voucher_proof} if mixed_voucher_proof else {}),
        **({'shipping_voucher': shipping_voucher} if shipping_voucher else {}),
        **({'shipping_voucher_proof': shipping_voucher_proof} if shipping_voucher_proof else {}))

class ReceiptLine(RequestBase):
    order_item_id: Annotated[int,Field(strict=True,gt=0,le=2147483647)]
    quantity: Annotated[int,Field(strict=True,gt=0,le=2147483647)]

class ShipmentActionIn(RequestBase):
    action: Literal['CONFIRM','PREPARE','PACK','HANDOFF','REPORT_DELIVERED','REPORT_FAILED','REPORT_RETURNED','RECEIVE','RECEIVE_DISPUTED','DISPUTE']
    expected_revision: Annotated[int,Field(strict=True,ge=0,le=2147483646)]
    idempotency_key: Key
    reason: Reason
    carrier: Carrier|None=None
    tracking_code: Annotated[str,Field(pattern='^[A-Z0-9][A-Z0-9-]{4,59}$')]|None=None
    handoff_event_id: Annotated[int,Field(strict=True,gt=0,le=2147483647)]|None=None
    receipt_lines: Annotated[list[ReceiptLine],Field(max_length=100)]=Field(default_factory=list)

    @model_validator(mode='after')
    def action_fields(self):
        if (self.action=='HANDOFF')!=(self.carrier is not None and self.tracking_code is not None):
            raise ValueError('Chỉ bàn giao hãng mới nhận hãng và mã vận đơn, cần nhập đủ hai trường.')
        if self.action!='HANDOFF' and (self.carrier is not None or self.tracking_code is not None):
            raise ValueError('Không sửa hãng hoặc mã vận đơn ngoài lần bàn giao.')
        if self.action in {'RECEIVE','RECEIVE_DISPUTED'}:
            if self.handoff_event_id is None or not self.receipt_lines or len({line.order_item_id for line in self.receipt_lines})!=len(self.receipt_lines):
                raise ValueError('Xác nhận nhận hàng cần lần bàn giao và các dòng hàng không trùng.')
        elif self.handoff_event_id is not None or self.receipt_lines:raise ValueError('Chỉ xác nhận nhận hàng mới nhận danh sách hàng đã nhận.')
        return self

@router.get('/orders/external/parcels/{parcel_id}')
def shipment_detail(parcel_id:PositiveId,response:Response,user:User=Depends(current_user),db=Depends(get_db)):
    from app.services.external_shipment_lifecycle import view
    response.headers['Cache-Control']='no-store'
    return view(db,user,parcel_id)

@router.post('/orders/external/parcels/{parcel_id}/events')
def shipment_action(parcel_id:PositiveId,payload:ShipmentActionIn,user:User=Depends(current_user),db=Depends(get_db)):
    from app.services.external_shipment_lifecycle import act
    return act(db,user,parcel_id,payload)
