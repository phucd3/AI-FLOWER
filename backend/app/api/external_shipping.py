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

def tariff_view(row,retired=None):
    fields=('id','shop_id','carrier','service','region_version','origin_code','destination_code','included_g','step_g',
        'max_billable_g','divisor','max_length_mm','max_width_mm','max_height_mm','base_fee_vnd','step_fee_vnd','eta_min_days','eta_max_days','reason')
    result={key:getattr(row,key) for key in fields}
    result.update({key:utc(getattr(row,key)).isoformat() for key in ('starts_at','ends_at','created_at')})
    result['retired_at']=utc(retired.retired_at).isoformat() if retired else None
    result['revision']=fingerprint(result)
    return result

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
    try:geometry=stacked_geometry(payload.items,profiles)
    except DeliveryTariffError as e:raise HTTPException(409,str(e)) from None
    if any(geometry[key]>getattr(row,'max_'+key) for key in ('length_mm','width_mm','height_mm')):
        raise HTTPException(409,'Kích thước kiện vượt giới hạn đã cấu hình cho hãng/dịch vụ.')
    volumetric=volumetric_grams(geometry,row.divisor);billable=max(geometry['mass_g'],volumetric)
    if billable>row.max_billable_g:raise HTTPException(409,'Khối lượng tính cước vượt giới hạn của biểu phí.')
    steps=(max(0,billable-row.included_g)+row.step_g-1)//row.step_g
    fee=row.base_fee_vnd+steps*row.step_fee_vnd
    if fee>100000000:raise HTTPException(409,'Phí kiện vượt phạm vi báo giá.')
    packing={str(item.variant_id):{key:getattr(profiles[item.variant_id],key) for key in ('mass_g','length_mm','width_mm','height_mm')} for item in payload.items}
    return dict(tariff=tariff_view(row,retired),as_of=now.isoformat(),geometry_version='STACK_V1',geometry=geometry,
        profiles=packing,items=[item.model_dump() for item in payload.items],volumetric_g=volumetric,billable_g=billable,
        extra_steps=steps,fee_vnd=fee,eta_basis='ESTIMATED_CALENDAR_DAYS_AFTER_HANDOFF',source='SELLER_CONFIGURED_ESTIMATE',
        checkout_eligible=False,payment_authorized=False,carrier_api_integrated=False)
