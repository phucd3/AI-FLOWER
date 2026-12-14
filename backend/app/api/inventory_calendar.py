"""Seller-owned calendar revisions; financial reservations are never edited."""
from datetime import datetime,timedelta,timezone
from typing import Annotated
from fastapi import APIRouter,Depends,HTTPException,Response,Path
from pydantic import BaseModel,ConfigDict,Field,StrictBool,field_validator
import unicodedata
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.auth import current_user
from app.database import get_db
from app.models import User,Shop,Seller,Product,ProductVariant,AvailabilityCalendar
from app.schemas import InputDate,CART_INTEGER_MAX
from app.services.inventory_service import business_date
from app.services.admin_accounts_service import append_operation_audit,require_writable,fingerprint
from app.admin_operations_models import AdminOperationAudit

router=APIRouter()
SkuId=Annotated[int,Path(gt=0,le=CART_INTEGER_MAX)]
class CalendarIn(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    capacity: Annotated[int,Field(strict=True,ge=0,le=CART_INTEGER_MAX)]
    is_closed: StrictBool=False
    expected_revision: str=Field(pattern='^[0-9a-f]{64}$')
    reason: str=Field(min_length=5,max_length=1000)
    idempotency_key: str=Field(pattern='^[A-Za-z0-9_.:-]{12,80}$')

    @field_validator('reason')
    @classmethod
    def visible_reason(cls,value):
        if any(unicodedata.category(char) in {'Cf','Cs'} or ord(char)<32 and char not in '\n\t' for char in value):
            raise ValueError('Lý do không được chứa ký tự ẩn hoặc điều khiển.')
        return value

def owned(db,user,variant_id,*,lock=False):
    if user.role!='SELLER' or user.status!='ACTIVE':raise HTTPException(403,'Chỉ nhà bán đang hoạt động được quản lý công suất.')
    if lock:
        identity=(user.role,user.status,user.session_version)
        fresh=db.scalar(select(User).where(User.id==user.id).with_for_update(key_share=True).execution_options(populate_existing=True))
        if not fresh or (fresh.role,fresh.status,fresh.session_version)!=identity:
            raise HTTPException(401,'Phiên đã thay đổi. Hãy đăng nhập lại trước khi sửa công suất.')
    query=select(Shop).join(Product,Product.shop_id==Shop.id).join(ProductVariant,ProductVariant.product_id==Product.id).join(Seller,Seller.id==Shop.seller_id).where(ProductVariant.id==variant_id,Seller.user_id==user.id)
    shop=db.scalar(query.with_for_update(of=Shop) if lock else query)
    if not shop:raise HTTPException(404,'Không tìm thấy SKU thuộc shop của bạn.')
    return db.scalar(select(ProductVariant).where(ProductVariant.id==variant_id).with_for_update()) if lock else db.get(ProductVariant,variant_id)

def view(variant_id,day,row,current_sale_mode):
    state=dict(variant_id=variant_id,current_sale_mode=current_sale_mode,date=day.isoformat(),exists=bool(row),capacity=row.capacity if row else None,
        reserved_quantity=row.reserved_quantity if row else 0,is_closed=row.is_closed if row else False,sale_mode=row.sale_mode if row else None)
    return {**state,'revision':fingerprint(state)}

@router.get('/seller/variants/{variant_id}/availability/{day}')
def read(variant_id:SkuId,day:InputDate,response:Response,user:User=Depends(current_user),db:Session=Depends(get_db)):
    variant=owned(db,user,variant_id)
    response.headers['Cache-Control']='no-store'
    row=db.scalar(select(AvailabilityCalendar).where(AvailabilityCalendar.variant_id==variant_id,AvailabilityCalendar.available_date==day))
    return view(variant_id,day,row,variant.availability_type)

@router.put('/seller/variants/{variant_id}/availability/{day}')
def save(variant_id:SkuId,day:InputDate,payload:CalendarIn,user:User=Depends(current_user),db:Session=Depends(get_db)):
    require_writable();variant=owned(db,user,variant_id,lock=True)
    if variant.availability_type not in {'IN_STOCK','PRE_ORDER','MADE_TO_ORDER','SAME_DAY'}:
        raise HTTPException(409,'Chưa xác định hình thức bán của SKU. Hãy kiểm tra hồ sơ sản phẩm.')
    identity=fingerprint(dict(variant_id=variant_id,day=day,payload=payload.model_dump()))
    previous=db.scalar(select(AdminOperationAudit).where(AdminOperationAudit.actor_id==user.id,AdminOperationAudit.idempotency_key==payload.idempotency_key))
    if previous:
        if previous.action!='CAPACITY_UPDATE' or previous.after_json.get('request_fingerprint')!=identity:
            raise HTTPException(409,'Khóa yêu cầu đã được dùng cho nội dung khác.')
        return previous.after_json['calendar']
    recent=db.scalar(select(func.count()).select_from(AdminOperationAudit).where(AdminOperationAudit.actor_id==user.id,
        AdminOperationAudit.action=='CAPACITY_UPDATE',AdminOperationAudit.created_at>=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(minutes=1)))
    if recent>=30:raise HTTPException(429,'Bạn đã cập nhật công suất nhiều lần. Hãy chờ một phút rồi kiểm tra lại.')
    if day<business_date():raise HTTPException(422,'Không sửa công suất của ngày đã qua.')
    row=db.scalar(select(AvailabilityCalendar).where(AvailabilityCalendar.variant_id==variant_id,AvailabilityCalendar.available_date==day).with_for_update().execution_options(populate_existing=True))
    before=view(variant_id,day,row,variant.availability_type)
    if before['revision']!=payload.expected_revision:raise HTTPException(409,'Công suất hoặc số đã giữ vừa thay đổi. Hãy tải lại ngày này.')
    reserved=before['reserved_quantity']
    if reserved and row.sale_mode and row.sale_mode!=variant.availability_type:
        raise HTTPException(409,'Lịch thuộc hình thức bán khác và còn số đã giữ; cần đối soát trước khi cấu hình lại.')
    if payload.capacity<reserved or payload.is_closed and reserved:
        raise HTTPException(409,'Không giảm dưới số đã giữ hoặc đóng ngày còn đơn. Có thể đặt công suất bằng số đã giữ để dừng đơn mới.')
    if not row:
        row=AvailabilityCalendar(variant_id=variant_id,available_date=day,reserved_quantity=0);db.add(row)
    row.capacity=payload.capacity;row.is_closed=payload.is_closed;row.sale_mode=variant.availability_type;db.flush()
    after=view(variant_id,day,row,variant.availability_type)
    append_operation_audit(db,user.id,'CAPACITY_UPDATE','VARIANT_DAY',f'{variant_id}:{day.isoformat()}',payload.reason,before,
        {'calendar':after,'request_fingerprint':identity},payload.idempotency_key)
    db.commit();return after
