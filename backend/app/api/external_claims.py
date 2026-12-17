"""Private Commercial TEST claim workspace, with existing Admin request-bound confirmation."""
from typing import Annotated,Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from sqlalchemy import func,select
from pydantic import Field,model_validator
from app.auth import current_user
from app.database import get_db
from app.models import Order,SellerOrder,Shop,User
from app.external_shipping_models import ExternalShipmentEvent
from app.api.external_shipping import RequestBase,ReceiptLine,Reason,Key,PositiveId
from app.services import external_claims as service,finance_approval

router=APIRouter()
DocumentId=Annotated[str,Field(pattern='^[0-9a-f]{32}$')]
Documents=Annotated[list[DocumentId],Field(min_length=1,max_length=5)]

class OpenDetails(RequestBase):
    claim_type: Literal['NOT_RECEIVED','DAMAGED','WRONG_ITEM','MISSING_ITEMS']
    lines: Annotated[list[ReceiptLine],Field(min_length=1,max_length=100)]
    document_ids: Annotated[list[DocumentId],Field(max_length=5)]=Field(default_factory=list)

class EvidenceDetails(RequestBase):
    document_ids: Documents

class ReturnAuthorization(EvidenceDetails):
    lines: Annotated[list[ReceiptLine],Field(min_length=1,max_length=100)]

class ReturnLine(ReceiptLine):
    batch_id: Annotated[int,Field(strict=True,gt=0,le=2147483647)]|None=None
    condition: Literal['GOOD','DAMAGED','EXPIRED','UNSALEABLE']

class ReturnReport(EvidenceDetails):
    return_lines: Annotated[list[ReturnLine],Field(min_length=1,max_length=100)]

class ReturnVerification(ReturnReport):
    report_event_id: Annotated[int,Field(strict=True,gt=0,le=2147483647)]

class Resolution(EvidenceDetails):
    outcome: Literal['RELEASE','REFUND_AUTHORIZED']
    responsibility: Literal['SELLER','CARRIER','CUSTOMER','UNDETERMINED']
    goods_vnd: Annotated[int,Field(strict=True,ge=0,le=100000000)]|None=None
    freight_vnd: Annotated[int,Field(strict=True,ge=0,le=100000000)]|None=None
    platform_freight_reversal_vnd: Annotated[int,Field(strict=True,gt=0,le=100000000)]|None=None
    refund_units: Annotated[list[ReceiptLine],Field(max_length=100)] = Field(default_factory=list)
    @model_validator(mode='after')
    def money(self):
        if self.outcome=='REFUND_AUTHORIZED':
            if self.goods_vnd is None or self.freight_vnd is None or self.goods_vnd+self.freight_vnd<=0 and not (self.refund_units or self.platform_freight_reversal_vnd):raise ValueError('Kết luận hoàn cần ghi rõ tiền hàng và cước được đề nghị hoàn.')
        elif self.goods_vnd is not None or self.freight_vnd is not None or self.refund_units or self.platform_freight_reversal_vnd:raise ValueError('Kết luận giải phóng tiền không ghi khoản hoàn.')
        return self

class ClaimEventIn(RequestBase):
    action: Literal['OPEN','EVIDENCE','AUTHORIZE_RETURN','REPORT_RETURN','VERIFY_RETURN','RESOLVE']
    root_id: Annotated[int,Field(strict=True,gt=0,le=2147483647)]|None=None
    expected_revision: Annotated[int,Field(strict=True,ge=0,le=2147483646)]
    reason: Reason
    idempotency_key: Key
    details: OpenDetails|EvidenceDetails|ReturnAuthorization|ReturnReport|ReturnVerification|Resolution
    @model_validator(mode='after')
    def shape(self):
        expected={'OPEN':OpenDetails,'EVIDENCE':EvidenceDetails,'AUTHORIZE_RETURN':ReturnAuthorization,
            'REPORT_RETURN':ReturnReport,'VERIFY_RETURN':ReturnVerification,'RESOLVE':Resolution}[self.action]
        if type(self.details) is not expected or (self.action=='OPEN')!=(self.root_id is None):raise ValueError('Nội dung hoặc mã hồ sơ không đúng thao tác.')
        for name,keys in [('lines',('order_item_id',)),('refund_units',('order_item_id',)),('return_lines',('order_item_id','batch_id'))]:
            lines=getattr(self.details,name,[])
            if len({tuple(getattr(line,key) for key in keys) for line in lines})!=len(lines):raise ValueError('Không lặp dòng hàng hoặc lô trong một biên bản.')
        ids=getattr(self.details,'document_ids',[])
        if len(set(ids))!=len(ids):raise ValueError('Mỗi chứng từ chỉ được dẫn một lần.')
        return self

class DocumentIn(RequestBase):
    image: Annotated[str,Field(min_length=4,max_length=1400000)]
    idempotency_key: Key

@router.get('/admin/external-claims')
def queue(response:Response,page:Annotated[int,Query(ge=1,le=100000)]=1,user:User=Depends(current_user),db=Depends(get_db)):
    from app.services.external_fulfillment import require_test
    from app.config import settings
    require_test()
    if user.role!='ADMIN' or user.status!='ACTIVE' or user.id not in settings.financial_admin_user_ids:raise HTTPException(403,'Cần quyền Admin tài chính.')
    if not service.schema_state(db)[0]:raise HTTPException(503,'Hồ sơ giao nhận chưa sẵn sàng.')
    clause=select(ExternalShipmentEvent.id).where(ExternalShipmentEvent.parcel_id==SellerOrder.id,ExternalShipmentEvent.action=='DISPUTE').exists()
    count=db.scalar(select(func.count()).select_from(SellerOrder).where(clause))
    rows=db.execute(select(SellerOrder,Order.order_code,Shop.name).join(Order,Order.id==SellerOrder.order_id).join(Shop,Shop.id==SellerOrder.shop_id)
        .where(clause).order_by(SellerOrder.id.desc()).offset((page-1)*20).limit(20)).all()
    response.headers['Cache-Control']='no-store'
    return dict(items=[dict(parcel_id=parcel.id,order_id=parcel.order_id,order_code=code,shop_name=shop,hold=service.holds(db,parcel.id)) for parcel,code,shop in rows],total=count,page=page,page_size=20)

@router.get('/orders/external/parcels/{parcel_id}/claims')
def detail(parcel_id:PositiveId,response:Response,user:User=Depends(current_user),db=Depends(get_db)):
    response.headers['Cache-Control']='no-store';return service.view(db,user,parcel_id)

@router.post('/orders/external/parcels/{parcel_id}/claims/events')
def append(parcel_id:PositiveId,payload:ClaimEventIn,user:User=Depends(current_user),db=Depends(get_db)):
    return service.event(db,user,parcel_id,payload)

@router.post('/orders/external/parcels/{parcel_id}/claims/documents')
def upload(parcel_id:PositiveId,payload:DocumentIn,user:User=Depends(current_user),db=Depends(get_db)):
    return service.upload(db,user,parcel_id,payload)

@router.get('/orders/external/parcels/{parcel_id}/claims/documents/{document_id}')
def document(parcel_id:PositiveId,document_id:DocumentId,user:User=Depends(current_user),db=Depends(get_db)):
    data=service.document(db,user,parcel_id,document_id)
    return Response(data,media_type='image/png',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
        'Content-Disposition':f'attachment; filename="chung-tu-{document_id}.png"','Content-Security-Policy':"default-src 'none'"})

@router.get('/admin/external-parcels/{parcel_id}/claims')
def admin_detail(parcel_id:PositiveId,response:Response,user:User=Depends(current_user),db=Depends(get_db)):
    if user.role!='ADMIN':raise HTTPException(403,'Cần quyền Admin tài chính.')
    response.headers['Cache-Control']='no-store';return service.view(db,user,parcel_id,admin=True)

@router.post('/admin/external-parcels/{parcel_id}/claims/events',dependencies=[Depends(finance_approval.confirm_sensitive)])
def admin_append(parcel_id:PositiveId,payload:ClaimEventIn,user:User=Depends(current_user),db=Depends(get_db)):
    if user.role!='ADMIN':raise HTTPException(403,'Cần quyền Admin tài chính.')
    return service.event(db,user,parcel_id,payload,admin=True)
