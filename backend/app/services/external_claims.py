from decimal import Decimal
"""TEST claims/evidence/inspection. FinancialCase remains the only refund writer."""
import base64
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from fastapi import HTTPException
from PIL import Image,ImageOps
from sqlalchemy import func,select,text
from app.config import settings
from app.models import Order,OrderItem,Payment,Seller,SellerOrder,User
from app.external_shipping_models import ExternalShipment,ExternalShipmentEvent as ShipmentEvent,ExternalDocument as Document,ExternalClaimEvent as Event
from app.services import external_fulfillment as fulfillment,external_shipment_lifecycle as lifecycle
from app.services.admin_accounts_service import fingerprint,require_writable
from app.services.order_refund_w03 import validate_payos_receipt
from app.admin_operations_models import OperationNotification

LABELS={'OPEN':'Khách mở hồ sơ','EVIDENCE':'Bổ sung chứng từ','AUTHORIZE_RETURN':'Admin yêu cầu hoàn hàng',
    'REPORT_RETURN':'Shop báo đã kiểm hàng hoàn','VERIFY_RETURN':'Admin xác minh kiểm hàng hoàn','RESOLVE':'Admin kết luận hồ sơ'}
ADMIN_ACTIONS={'AUTHORIZE_RETURN','VERIFY_RETURN','RESOLVE'}

def schema_state(db):
    present=bool(db.scalar(text("""SELECT to_regclass('public.external_documents') IS NOT NULL
      AND to_regclass('public.external_claim_events') IS NOT NULL
      AND EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.operation_notifications') AND attname='external_claim_event_id' AND NOT attisdropped)""")))
    if not present:return False,False
    ready=bool(db.scalar(text("""
      SELECT (SELECT count(*)=4 FROM pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A')
        AND (tgrelid=to_regclass('public.external_documents') AND tgname IN ('protect_external_claim_document','external_document_truncate')
          OR tgrelid=to_regclass('public.external_claim_events') AND tgname IN ('protect_external_claim','external_claim_truncate')))
      AND EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.operation_notifications') AND conname='ck_operation_one_source' AND convalidated)
      AND EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.operation_notifications') AND conname='fk_operation_claim_event' AND convalidated)
      AND has_table_privilege('flower_commercial_api','public.external_documents','SELECT')
      AND has_table_privilege('flower_commercial_api','public.external_documents','INSERT')
      AND has_table_privilege('flower_commercial_api','public.external_claim_events','SELECT')
      AND has_table_privilege('flower_commercial_api','public.external_claim_events','INSERT')
      AND NOT has_table_privilege('flower_commercial_api','public.external_documents','UPDATE,DELETE,TRUNCATE')
      AND NOT has_table_privilege('flower_commercial_api','public.external_claim_events','UPDATE,DELETE,TRUNCATE')
      AND has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_claim()'),'EXECUTE')
      AND has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_claim_document()'),'EXECUTE')
      AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.external_claim_root_closed(integer)'),'EXECUTE'),false)
      AND has_sequence_privilege('flower_commercial_api',to_regclass('public.external_claim_events_id_seq'),'USAGE')
    """)))
    return present,ready

def scope(db,user,parcel_id,*,write=False,admin=False):
    fulfillment.require_test()
    if db.bind.dialect.name!='postgresql':raise HTTPException(503,'Hồ sơ giao qua hãng cần môi trường TEST đã được xác minh.')
    if write:
        require_writable();identity=(user.role,user.status,user.session_version)
        current=db.scalar(select(User).where(User.id==user.id).with_for_update(key_share=True).execution_options(populate_existing=True))
        if not current or identity!=(current.role,current.status,current.session_version):raise HTTPException(401,'Phiên đã thay đổi. Vui lòng đăng nhập lại.')
        user=current
    if user.status!='ACTIVE' or user.role not in {'CUSTOMER','SELLER','ADMIN'}:raise HTTPException(403,'Tài khoản không được xem hồ sơ này.')
    oid=db.scalar(select(SellerOrder.order_id).where(SellerOrder.id==parcel_id))
    query=select(Order).where(Order.id==oid)
    order=db.scalar(query.with_for_update().execution_options(populate_existing=True) if write else query)
    parcel=db.get(SellerOrder,parcel_id,populate_existing=write);shipment=db.get(ExternalShipment,parcel_id)
    owner=db.get(Seller,parcel.seller_id) if parcel else None
    authorized=(order and user.role=='CUSTOMER' and order.customer_id==user.id or owner and user.role=='SELLER' and owner.user_id==user.id)
    if user.role=='ADMIN':
        authorized=admin and user.id in settings.financial_admin_user_ids
        if write:
            from app.services.finance_approval import single_admin
            if not single_admin() or not settings.seller_finance_enabled or not settings.financial_reconciliation_enabled:
                raise HTTPException(503,'Quy trình Admin tài chính chưa sẵn sàng trên TEST.')
    if not authorized or not order or not parcel or not shipment or order.delivery_type!='EXTERNAL' or parcel.fulfillment_method!='EXTERNAL':
        raise HTTPException(404,'Không tìm thấy hồ sơ giao qua hãng thuộc phạm vi của bạn.')
    present,ready=schema_state(db)
    if not present or write and not ready:raise HTTPException(503,'Hồ sơ chứng từ chưa sẵn sàng; giữ nguyên kiện để đối soát.')
    if write:
        payment=order.payment
        if (not payment or payment.method!='PAYOS' or payment.status not in {'PAID','PARTIALLY_REFUNDED','REFUNDED'}
                or order.payment_status!=payment.status or not payment.paid_at or payment.amount!=order.total_amount):
            raise HTTPException(409,'Chưa có khoản thanh toán trả trước được xác minh cho hồ sơ.')
        validate_payos_receipt(db,order);fulfillment.payment_deadline(db,order)
    return order,parcel

def history(db,parcel_id):return list(db.scalars(select(Event).where(Event.parcel_id==parcel_id).order_by(Event.revision)))

def roots(rows):
    result={}
    for row in rows:
        if row.action=='OPEN':result[row.id]=dict(root=row,events=[row],resolution=None,return_authorization=None,verified_return=None,verified_returns=[])
        elif row.root_id in result:
            case=result[row.root_id];case['events'].append(row)
            if row.action=='RESOLVE':case['resolution']=row
            if row.action=='AUTHORIZE_RETURN':case['return_authorization']=row
            if row.action=='VERIFY_RETURN':case['verified_return']=row;case['verified_returns'].append(row)
    return result

def holds(db,parcel_id):
    rows=history(db,parcel_id);cases=roots(rows)
    legacy=list(db.scalars(select(ShipmentEvent).where(ShipmentEvent.parcel_id==parcel_id,ShipmentEvent.action=='DISPUTE')))
    if any(not any(case['root'].dispute_event_id==event.id for case in cases.values()) for event in legacy):return True
    from app.services.external_finance import resolution_complete
    return any(not case['resolution'] or (case['resolution'].details.get('outcome')!='RELEASE' and not resolution_complete(db,case)) for case in cases.values())

def view(db,user,parcel_id,*,admin=False):
    order,parcel=scope(db,user,parcel_id,admin=admin);rows=history(db,parcel_id)
    lines=list(db.scalars(select(OrderItem).where(OrderItem.order_id==order.id,OrderItem.shop_id==parcel.shop_id).order_by(OrderItem.id)))
    documents=list(db.scalars(select(Document).where(Document.parcel_id==parcel_id).order_by(Document.created_at,Document.id)))
    writable=schema_state(db)[1] and not(settings.recovery_mode or settings.demo_read_only or settings.commercial_operational_guard_enabled)
    if user.role=='ADMIN':
        from app.services.finance_approval import single_admin
        writable=writable and single_admin() and settings.seller_finance_enabled and settings.financial_reconciliation_enabled
    cases=roots(rows)
    from app.services.external_finance import resolution_complete
    openable=all(resolution_complete(db,case) for case in cases.values())
    def actions(case):
        if not writable or resolution_complete(db,case):return []
        result=['EVIDENCE'];verified={event.details['report_event_id'] for event in case['verified_returns']}
        if user.role=='SELLER' and case['return_authorization']:
            allowed={line['order_item_id']:line['quantity'] for line in case['return_authorization'].details['lines']}
            counted={}
            for verified_event in case['verified_returns']:
                for line in verified_event.details['return_lines']:counted[line['order_item_id']]=counted.get(line['order_item_id'],0)+line['quantity']
            if any(counted.get(item,0)<quantity for item,quantity in allowed.items()):result.append('REPORT_RETURN')
        if user.role=='ADMIN':
            if not case['return_authorization']:result.append('AUTHORIZE_RETURN')
            report=next((event for event in reversed(case['events']) if event.action=='REPORT_RETURN'),None)
            if report and report.id not in verified:result.append('VERIFY_RETURN')
            if not case['resolution']:result.append('RESOLVE')
        return result
    lots=[]
    nonbatch=nonbatch_ready(db)
    if user.role in {'SELLER','ADMIN'} and db.scalar(text("SELECT to_regclass('public.inventory_issues') IS NOT NULL")):
        lots=[dict(row) for row in db.execute(text('SELECT i.order_item_id,i.batch_id,i.quantity,b.batch_code FROM inventory_issues i JOIN inventory_batches b ON b.id=i.batch_id WHERE i.parcel_id=:parcel ORDER BY i.order_item_id,i.batch_id'),dict(parcel=parcel_id)).mappings()]
    if user.role in {'SELLER','ADMIN'} and nonbatch and any(row.action=='HANDOFF' for row in lifecycle.events(db,parcel_id)):
        lots.extend(dict(order_item_id=line.id,batch_id=None,quantity=line.quantity,batch_code='Không theo lô') for line in lines if isinstance(line.inventory_reservation,dict) and line.inventory_reservation.get('source') in {'VARIANT','PRE_ORDER'})
    physical=[]
    return_ready=external_return_ready(db)
    if user.role in {'SELLER','ADMIN'} and return_ready:
        for event in rows:
            if event.action!='VERIFY_RETURN':continue
            for line in event.details['return_lines']:
                if line.get('batch_id') is None:
                    proof=db.execute(text('SELECT quantity FROM external_nonbatch_returns WHERE inspection_event_id=:event AND order_item_id=:item'),dict(event=event.id,item=line['order_item_id'])).scalar_one_or_none() if nonbatch else None
                    physical.append(dict(line,batch_id=None,record_condition=line['condition'],inspection_event_id=event.id,remaining=line['quantity']-(proof or 0)))
                    continue
                recorded=db.scalar(text("SELECT coalesce(sum(quantity),0) FROM inventory_movements WHERE external_inspection_event_id=:event AND order_item_id=:item AND batch_id=:batch AND action IN ('RETURN','RETURN_WASTE')"),dict(event=event.id,item=line['order_item_id'],batch=line['batch_id']))
                from app.models import InventoryBatch
                from app.services.inventory_service import business_date
                batch=db.get(InventoryBatch,line['batch_id'])
                disposition='EXPIRED' if line['condition']=='GOOD' and batch and batch.expires_at<business_date() else line['condition']
                physical.append(dict(**line,record_condition=disposition,inspection_event_id=event.id,remaining=line['quantity']-recorded))
    from app.services.external_finance import freight_reversal_available, freight_reversal_cap

    projection = {}
    if user.role=='ADMIN' and admin and freight_reversal_available(db):
        projection['platform_freight_reversal_cap_vnd'] = int(freight_reversal_cap(db,parcel_id))
    return dict(parcel_id=parcel_id,revision=rows[-1].revision if rows else 0,actor_role=user.role,
        shop_id=parcel.shop_id,physical_returns=physical,can_record_return=writable and return_ready and user.role=='SELLER',
        current_user_id=user.id,business_write_allowed=writable,can_open=writable and user.role=='CUSTOMER' and openable,
        goods_cap_vnd=int(parcel.subtotal),freight_cap_vnd=db.get(ExternalShipment,parcel_id).freight_vnd,returnable_lots=lots,
        hold=holds(db,parcel_id),
        lines=[dict(order_item_id=line.id,name=line.product_name,variant=line.variant_name,quantity=line.quantity) for line in lines],
        documents=[dict(id=doc.id,sha256=doc.sha256,media_type=doc.media_type,byte_size=doc.byte_size,created_at=doc.created_at,uploaded_by=doc.actor_id) for doc in documents],
        cases=[dict(id=case['root'].id,claim=case['root'].details,resolution=case['resolution'].details if case['resolution'] else None,
            actions=actions(case),
            events=[dict(id=event.id,action=event.action,label=LABELS[event.action],reason=event.reason,details=event.details,created_at=event.created_at) for event in case['events']]) for case in cases.values()], **projection)

def upload(db,user,parcel_id,payload):
    scope(db,user,parcel_id,write=True,admin=True)
    try:
        raw=base64.b64decode(payload.image,validate=True)
        if not 0<len(raw)<=1048576:raise ValueError()
        from app.api.routes import _validated_photo
        media,_=_validated_photo(raw,'','')
        if media not in {'image/png','image/jpeg'}:raise ValueError()
        with Image.open(BytesIO(raw)) as image:
            if image.width>2048 or image.height>2048 or image.width*image.height>4194304:raise ValueError()
            pixels=ImageOps.exif_transpose(image).convert('RGB')
            clean=Image.frombytes('RGB',pixels.size,pixels.tobytes())
            normalized=BytesIO();clean.save(normalized,format='PNG')
        data=normalized.getvalue()
        if len(data)>1048576:raise ValueError()
    except (ValueError,OSError,Image.DecompressionBombError):raise HTTPException(422,'Chọn ảnh PNG/JPEG tối đa 1 MB, cạnh không quá 2.048 px.') from None
    digest=sha256(data).hexdigest();identity=fingerprint([parcel_id,digest])
    prior=db.scalar(select(Document).where(Document.actor_id==user.id,Document.idempotency_key==payload.idempotency_key))
    if prior:
        if prior.request_fingerprint!=identity:raise HTTPException(409,'Khóa yêu cầu đã dùng cho chứng từ khác.')
        return dict(id=prior.id,sha256=prior.sha256,replayed=True)
    if db.scalar(select(func.count()).select_from(Document).where(Document.parcel_id==parcel_id))>=20:
        raise HTTPException(409,'Hồ sơ đã đạt giới hạn 20 ảnh chứng từ.')
    from app.api.seller_finance import bank_cipher
    doc_id=uuid4().hex;bound=f'{doc_id}:{parcel_id}:{user.id}\n'.encode()+data
    doc=Document(id=doc_id,parcel_id=parcel_id,actor_id=user.id,sha256=digest,media_type='image/png',byte_size=len(data),
        encrypted_content=bank_cipher().encrypt(bound),idempotency_key=payload.idempotency_key,request_fingerprint=identity)
    db.add(doc);db.flush();result=dict(id=doc.id,sha256=digest,replayed=False);db.commit();return result

def document(db,user,parcel_id,document_id):
    scope(db,user,parcel_id,admin=True)
    doc=db.scalar(select(Document).where(Document.id==document_id,Document.parcel_id==parcel_id))
    if not doc:raise HTTPException(404,'Không tìm thấy chứng từ trong hồ sơ.')
    from app.api.seller_finance import bank_cipher
    from cryptography.fernet import InvalidToken
    try:
        bound=bank_cipher().decrypt(bytes(doc.encrypted_content));context,data=bound.split(b'\n',1)
        if context!=f'{doc.id}:{doc.parcel_id}:{doc.actor_id}'.encode():raise InvalidToken()
    except (InvalidToken,ValueError):raise HTTPException(503,'Chưa đọc được chứng từ; cần đối soát khóa lưu trữ.') from None
    if sha256(data).hexdigest()!=doc.sha256 or len(data)!=doc.byte_size:raise HTTPException(503,'Checksum chứng từ không khớp; dừng đối soát.')
    return data

def validate_stock_return(db,parcel,item_id,payload):
    fulfillment.require_test();require_writable()
    if not external_return_ready(db):raise HTTPException(503,'Chứng từ nhập hàng hoàn chưa sẵn sàng; chưa điều chỉnh kho.')
    if payload.refund_case_id is not None or payload.incident_event_id is not None or payload.external_inspection_event_id is None:
        raise HTTPException(409,'Hoàn vật lý qua hãng cần đúng biên bản kiểm hàng đã được Admin xác minh.')
    proof=db.get(Event,payload.external_inspection_event_id)
    if not proof or proof.parcel_id!=parcel.id or proof.action!='VERIFY_RETURN':raise HTTPException(409,'Chưa có xác minh kiểm hàng của đúng kiện.')
    row=next((line for line in proof.details['return_lines'] if line['order_item_id']==item_id and line['batch_id']==payload.batch_id),None)
    if not row or row['condition']!=payload.condition:raise HTTPException(409,'Dòng hàng, lô hoặc phân loại không khớp biên bản đã xác minh.')
    actor=db.get(User,db.get(Seller,parcel.seller_id).user_id)
    for doc_id in proof.details['document_ids']:document(db,actor,parcel.id,doc_id)
    if not db.scalar(text("SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.inventory_movements') AND attname='external_inspection_event_id' AND NOT attisdropped)")):
        raise HTTPException(503,'Chứng từ nhập hàng hoàn chưa sẵn sàng; chưa điều chỉnh kho.')
    already=db.scalar(text("SELECT coalesce(sum(quantity),0) FROM inventory_movements WHERE external_inspection_event_id=:proof AND order_item_id=:item AND batch_id=:batch AND action IN ('RETURN','RETURN_WASTE')"),dict(proof=proof.id,item=item_id,batch=payload.batch_id))
    if already+payload.quantity>row['quantity']:raise HTTPException(409,'Số hoàn vượt phần đã xác minh còn chưa ghi nhận.')

def return_cost_basis_ready(db):
    return bool(db.scalar(text("""SELECT
      to_regclass('public.external_return_cost_basis') IS NOT NULL
      AND (SELECT count(*)=3 FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attname IN ('movement_id','parcel_id','observed_settlement_id') AND c.conkey=ARRAY[a.attnum]::smallint[]
        JOIN pg_attribute b ON b.attrelid=c.confrelid AND c.confkey=ARRAY[b.attnum]::smallint[]
        WHERE c.conrelid=to_regclass('public.external_return_cost_basis') AND c.contype='f' AND c.convalidated
        AND (a.attname='movement_id' AND c.confrelid=to_regclass('public.inventory_movements') AND b.attname='id'
          OR a.attname='parcel_id' AND c.confrelid=to_regclass('public.seller_orders') AND b.attname='id'
          OR a.attname='observed_settlement_id' AND c.confrelid=to_regclass('public.seller_settlements') AND b.attname='seller_order_id'))
      AND EXISTS(SELECT FROM pg_constraint c JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attname='movement_id'
        WHERE c.conrelid=to_regclass('public.external_return_cost_basis') AND c.contype='p' AND c.convalidated AND c.conkey=ARRAY[a.attnum]::smallint[])
      AND EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.external_return_cost_basis') AND conname='ck_external_return_cost_parcel' AND convalidated)
      AND EXISTS(SELECT FROM pg_proc WHERE oid=to_regprocedure('public.capture_external_return_cost_basis()')
         AND proowner<>(SELECT oid FROM pg_roles WHERE rolname='flower_commercial_api') AND prosecdef AND provolatile='v' AND proowner<>(SELECT oid FROM pg_roles WHERE rolname='flower_commercial_api') AND proconfig=ARRAY['search_path=pg_catalog'])
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.inventory_movements') AND tgname='capture_external_return_cost_basis' AND tgtype=5 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND tgfoid=to_regprocedure('public.capture_external_return_cost_basis()') AND tgenabled IN ('O','A'))
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_return_cost_basis') AND tgname='guard_external_return_cost_basis' AND tgtype=31 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND tgfoid=to_regprocedure('public.guard_external_return_cost_basis()') AND tgenabled IN ('O','A'))
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_return_cost_basis') AND tgname='external_return_cost_truncate' AND tgtype=34 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND tgfoid=to_regprocedure('public.reject_external_return_cost_truncate()') AND tgenabled IN ('O','A'))
      AND coalesce(has_table_privilege('flower_commercial_api',to_regclass('public.external_return_cost_basis'),'SELECT'),false)
      AND NOT coalesce(has_table_privilege('flower_commercial_api',to_regclass('public.external_return_cost_basis'),'INSERT,UPDATE,DELETE,TRUNCATE'),true)
      AND NOT coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.capture_external_return_cost_basis()'),'EXECUTE'),true)
      AND NOT has_schema_privilege('flower_commercial_api','public','CREATE')
    """)))

def external_return_ready(db):
    if not return_cost_basis_ready(db):return False
    if not db.scalar(text("SELECT to_regclass('public.inventory_movements') IS NOT NULL")):return False
    return bool(db.scalar(text("""SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.inventory_movements') AND attname='external_inspection_event_id' AND NOT attisdropped)
      AND EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.inventory_movements') AND conname='fk_inventory_external_inspection' AND convalidated AND confrelid=to_regclass('public.external_claim_events'))
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.inventory_movements') AND tgname='protect_external_return_movement' AND tgenabled IN ('O','A'))
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.inventory_movements') AND tgname='external_inventory_movement_truncate' AND tgenabled IN ('O','A'))
      AND has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_return_movement()'),'EXECUTE')
      AND has_table_privilege('flower_commercial_api','public.inventory_movements','SELECT')
      AND has_table_privilege('flower_commercial_api','public.inventory_movements','INSERT')
      AND NOT has_table_privilege('flower_commercial_api','public.inventory_movements','UPDATE,DELETE,TRUNCATE')
      AND has_sequence_privilege('flower_commercial_api',to_regclass('public.inventory_movements_id_seq'),'USAGE')""")))

def event(db,user,parcel_id,payload,*,admin=False):
    order,parcel=scope(db,user,parcel_id,write=True,admin=admin)
    if payload.action in ADMIN_ACTIONS and (not admin or user.role!='ADMIN'):raise HTTPException(403,'Cần Admin tài chính đã xác thực cho đúng quyết định.')
    if user.role=='ADMIN' and payload.action not in ADMIN_ACTIONS|{'EVIDENCE'}:raise HTTPException(403,'Admin không được khai thay cho người mua hoặc Shop.')
    intent = payload.model_dump()
    if intent['details'].get('platform_freight_reversal_vnd') is None:
        intent['details'].pop('platform_freight_reversal_vnd', None)
    identity=fingerprint([parcel_id,intent])
    prior=db.scalar(select(Event).where(Event.actor_id==user.id,Event.idempotency_key==payload.idempotency_key))
    if prior:
        if prior.request_fingerprint!=identity:raise HTTPException(409,'Khóa yêu cầu đã dùng cho nội dung khác.')
        return dict(event_id=prior.id,replayed=True,case=view(db,user,parcel_id,admin=admin))
    rows=history(db,parcel_id);revision=rows[-1].revision if rows else 0
    if revision!=payload.expected_revision:raise HTTPException(409,'Hồ sơ đã thay đổi. Tải lại trước khi ghi nhận.')
    cases=roots(rows);details=payload.details.model_dump(exclude_none=True)
    if payload.action=='OPEN':
        from app.services.external_finance import resolution_complete
        if user.role!='CUSTOMER' or any(not resolution_complete(db,case) for case in cases.values()):
            raise HTTPException(409,'Chỉ người mua được mở hồ sơ mới khi không còn hồ sơ đang xử lý.')
        current=lifecycle.events(db,parcel_id);dispute=next((row for row in reversed(current) if row.action=='DISPUTE'),None)
        if not dispute or dispute.actor_id!=user.id:raise HTTPException(409,'Mở tranh chấp của kiện trước khi bổ sung nội dung hồ sơ.')
        root_id=None;dispute_id=dispute.id
    else:
        case=cases.get(payload.root_id)
        from app.services.external_finance import resolution_complete
        if not case or resolution_complete(db,case) or case['resolution'] and payload.action=='RESOLVE':
            raise HTTPException(409,'Không tìm thấy hồ sơ mở của đúng kiện.')
        root_id=case['root'].id;dispute_id=case['root'].dispute_event_id
        if payload.action=='REPORT_RETURN' and user.role!='SELLER':raise HTTPException(403,'Chỉ Shop được báo kiểm hàng hoàn.')
        if payload.action=='AUTHORIZE_RETURN' and case['return_authorization']:raise HTTPException(409,'Đã có yêu cầu hoàn hàng được ghi nhận.')
        if payload.action=='REPORT_RETURN' and not case['return_authorization']:raise HTTPException(409,'Cần yêu cầu hoàn hàng của Admin trước khi kiểm hàng.')
        if payload.action=='VERIFY_RETURN':
            report=next((row for row in case['events'] if row.id==details['report_event_id'] and row.action=='REPORT_RETURN'),None)
            latest=next((row for row in reversed(case['events']) if row.action=='REPORT_RETURN'),None)
            if not report or report!=latest or any(event.details['report_event_id']==report.id for event in case['verified_returns']) or details['return_lines']!=report.details['return_lines'] or not set(report.details['document_ids']).issubset(details['document_ids']):
                raise HTTPException(409,'Xác minh phải khớp đúng biên bản, số lượng và phân loại hàng hoàn của Shop.')
    line_map={line.id:line for line in order.items if line.shop_id==parcel.shop_id}
    for line in details.get('lines',[]):
        if line['order_item_id'] not in line_map or line['quantity']>line_map[line['order_item_id']].quantity:
            raise HTTPException(409,'Dòng hàng hoặc số lượng yêu cầu vượt phạm vi của kiện.')
    verified_global=[event for event in rows if event.action=='VERIFY_RETURN']
    for line in details.get('return_lines',[]):
        if line['order_item_id'] not in line_map:raise HTTPException(409,'Hàng hoàn không thuộc kiện.')
        batch=line.get('batch_id')
        if batch is None:
            if not nonbatch_ready(db):raise HTTPException(503,'Chứng từ hàng hoàn không theo lô chưa sẵn sàng.')
            item=line_map[line['order_item_id']];allocation=item.inventory_reservation or {}
            if allocation.get('source') not in {'VARIANT','PRE_ORDER'} or not any(row.action=='HANDOFF' for row in lifecycle.events(db,parcel_id)):
                raise HTTPException(409,'Chưa có chứng từ bàn giao hàng không theo lô.')
            issued=item.quantity
        else:
            issued=db.scalar(text('SELECT quantity FROM inventory_issues WHERE order_item_id=:item AND batch_id=:batch AND parcel_id=:parcel'),
                dict(item=line['order_item_id'],batch=batch,parcel=parcel_id))
        prior=sum(value['quantity'] for event in verified_global for value in event.details['return_lines']
            if value['order_item_id']==line['order_item_id'] and value.get('batch_id')==batch)
        if issued is None or line['quantity']+prior>issued:raise HTTPException(409,'Hàng hoàn vượt phần lô thực xuất còn có thể xác minh của kiện.')
    if payload.action in {'REPORT_RETURN','VERIFY_RETURN'}:
        authorization=case['return_authorization']
        if not authorization:raise HTTPException(409,'Chưa có phạm vi hoàn hàng được Admin chấp thuận.')
        allowed={line['order_item_id']:line['quantity'] for line in authorization.details['lines']};quantities={}
        for line in details['return_lines']:quantities[line['order_item_id']]=quantities.get(line['order_item_id'],0)+line['quantity']
        prior={}
        for event in case['verified_returns']:
            for value in event.details['return_lines']:prior[value['order_item_id']]=prior.get(value['order_item_id'],0)+value['quantity']
        if any(item not in allowed or quantity+prior.get(item,0)>allowed[item] for item,quantity in quantities.items()):raise HTTPException(409,'Hàng hoàn vượt phạm vi còn lại được Admin chấp thuận.')
    evidence=details.get('document_ids',[])
    for doc_id in evidence:
        doc=db.get(Document,doc_id)
        if not doc or doc.parcel_id!=parcel_id or user.role!='ADMIN' and doc.actor_id!=user.id:
            raise HTTPException(404,'Không tìm thấy chứng từ hợp lệ của người cung cấp và kiện.')
        document(db,user,parcel_id,doc_id)  # Verify decrypt/checksum before citing an immutable proof.
    if payload.action=='RESOLVE' and details['outcome']=='RELEASE':
        received=next((row for row in lifecycle.events(db,parcel_id) if row.action in {'RECEIVE','RECEIVE_DISPUTED'}),None)
        if not received or case['return_authorization']:raise HTTPException(409,'Cần xác nhận nhận đủ hàng và không còn nghĩa vụ hoàn hàng/hoàn tiền trước khi giải phóng tiền.')
    if payload.action=='RESOLVE':
        shipment=db.get(ExternalShipment,parcel_id)
        units=details.get('refund_units',[])
        if not units:details.pop('refund_units',None)
        if details['outcome']=='REFUND_AUTHORIZED' and (details['goods_vnd'] or units):
            from app.services import external_refund_workflow as workflow
            original,commission=workflow.facts(db,parcel)
            approved={row['order_item_id']:row['quantity'] for row in units}
            approved_scope={row['order_item_id']:row['quantity'] for row in case['root'].details['lines']}
            if not approved or any(count>approved_scope.get(item,0) for item,count in approved.items()):raise HTTPException(409,'Cần duyệt rõ từng dòng và số lượng trong phạm vi hồ sơ gốc.')
            from app.services.external_refund_allocation import allocate
            try:allocation=allocate(original,commission,workflow.quantities(workflow.cases(db,parcel)),approved)
            except ValueError:raise HTTPException(409,'Số lượng duyệt vượt phần đã mua còn được hoàn.') from None
            if sum(row['cash_vnd'] for row in allocation)!=details['goods_vnd']:raise HTTPException(409,'Khoản duyệt phải bằng tiền thực trả của số lượng được hoàn.')
            # Entire parcel loss or Seller-fault full reversal includes all freight.
        if details['outcome']=='REFUND_AUTHORIZED':
            from app.services import external_refund_workflow as workflow
            original,_=workflow.facts(db,parcel)
            approved={row['order_item_id']:row['quantity'] for row in units}
            already=workflow.quantities(workflow.cases(db,parcel))
            whole=all(approved.get(line.item_id,0)+already.get(line.item_id,0)>=line.quantity for line in original)
            retained_freight=shipment.freight_vnd-sum((int(Decimal(row.details['freight'])) for row in workflow.cases(db,parcel,statuses=('APPLIED',))),0)
            if whole and (details['responsibility']=='SELLER' or case['root'].details['claim_type']=='NOT_RECEIVED') and details['freight_vnd']!=retained_freight:raise HTTPException(409,'Hoàn toàn bộ kiện do mất hàng hoặc lỗi Shop phải hoàn đủ cước thực thu.')
        if details['responsibility']=='UNDETERMINED':raise HTTPException(409,'Chưa đủ căn cứ trách nhiệm; giữ hồ sơ mở và bổ sung chứng từ.')
        shipment=db.get(ExternalShipment,parcel_id)
        if details['outcome']=='REFUND_AUTHORIZED' and (details['goods_vnd']>parcel.subtotal or details['freight_vnd']>shipment.freight_vnd):
            raise HTTPException(409,'Khoản đề nghị hoàn vượt tiền hàng hoặc phí giao đã thu cho kiện.')
        if details['outcome']=='REFUND_AUTHORIZED':
            from app.services.finance_approval import enforce_limit
            reversal = details.get('platform_freight_reversal_vnd', 0)
            if reversal:
                from app.services.external_finance import freight_reversal_cap
                if reversal > freight_reversal_cap(db, parcel.id):
                    raise HTTPException(409, 'Khoản đảo tài trợ cước vượt tài trợ còn lại của kiện.')
            enforce_limit(details['goods_vnd']+details['freight_vnd']+reversal)
    row=Event(parcel_id=parcel_id,root_id=root_id,dispute_event_id=dispute_id,actor_id=user.id,revision=revision+1,
        action=payload.action,reason=payload.reason,details=details,idempotency_key=payload.idempotency_key,request_fingerprint=identity)
    db.add(row);db.flush()
    seller=db.get(Seller,parcel.seller_id)
    recipients={order.customer_id,seller.user_id} if user.role=='ADMIN' else {seller.user_id if user.role=='CUSTOMER' else order.customer_id}
    for recipient in recipients:
        db.add(OperationNotification(external_claim_event_id=row.id,recipient_id=recipient,title=f'Hồ sơ kiện #{parcel_id}',body=f'{LABELS[row.action]}. Mở hồ sơ để xem chứng từ và kết luận.'))
    db.flush();result=dict(event_id=row.id,replayed=False,case=view(db,user,parcel_id,admin=admin));db.commit();return result


def nonbatch_ready(db):
    return bool(db.scalar(text("""SELECT to_regclass('public.external_nonbatch_returns') IS NOT NULL
      AND EXISTS(SELECT FROM pg_proc WHERE oid=to_regprocedure('public.capture_external_nonbatch_return()') AND proowner<>(SELECT oid FROM pg_roles WHERE rolname='flower_commercial_api') AND prosecdef AND provolatile='v' AND proconfig=ARRAY['search_path=pg_catalog'])
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_claim_events') AND tgname='protect_external_claim' AND tgtype=31 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND NOT tgdeferrable AND NOT tginitdeferred AND tgfoid=to_regprocedure('public.protect_external_claim()') AND tgenabled IN ('O','A'))
      AND EXISTS(SELECT FROM pg_constraint c WHERE conrelid=to_regclass('public.external_nonbatch_returns') AND contype='p' AND convalidated AND (SELECT array_agg(a.attname::text ORDER BY ord) FROM unnest(c.conkey) WITH ORDINALITY x(attnum,ord) JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=x.attnum)=ARRAY['inspection_event_id','order_item_id'])
      AND (SELECT count(*)=3 FROM pg_constraint c WHERE conrelid=to_regclass('public.external_nonbatch_returns') AND contype='f' AND convalidated AND cardinality(conkey)=1 AND cardinality(confkey)=1
        AND (SELECT a.attname FROM pg_attribute a WHERE a.attrelid=c.confrelid AND a.attnum=c.confkey[1])='id'
        AND ((confrelid=to_regclass('public.external_claim_events') AND (SELECT a.attname FROM pg_attribute a WHERE a.attrelid=c.conrelid AND a.attnum=c.conkey[1])='inspection_event_id')
          OR (confrelid=to_regclass('public.order_items') AND (SELECT a.attname FROM pg_attribute a WHERE a.attrelid=c.conrelid AND a.attnum=c.conkey[1])='order_item_id')
          OR (confrelid=to_regclass('public.product_variants') AND (SELECT a.attname FROM pg_attribute a WHERE a.attrelid=c.conrelid AND a.attnum=c.conkey[1])='variant_id')))

      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_claim_events') AND tgname='capture_external_nonbatch_return' AND tgtype=5 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND NOT tgdeferrable AND NOT tginitdeferred AND tgfoid=to_regprocedure('public.capture_external_nonbatch_return()') AND tgenabled IN ('O','A'))
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_nonbatch_returns') AND tgname='protect_external_nonbatch_return' AND tgtype=31 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND NOT tgdeferrable AND NOT tginitdeferred AND tgfoid=to_regprocedure('public.protect_external_nonbatch_return()') AND tgenabled IN ('O','A'))
      AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_nonbatch_returns') AND tgname='nonbatch_return_truncate' AND tgtype=34 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND NOT tgdeferrable AND NOT tginitdeferred AND tgfoid=to_regprocedure('public.reject_external_nonbatch_truncate()') AND tgenabled IN ('O','A'))
      AND coalesce(has_table_privilege('flower_commercial_api',to_regclass('public.external_nonbatch_returns'),'SELECT'),false)
      AND NOT coalesce(has_table_privilege('flower_commercial_api',to_regclass('public.external_nonbatch_returns'),'INSERT,UPDATE,DELETE,TRUNCATE'),true)
      AND NOT coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.capture_external_nonbatch_return()'),'EXECUTE'),true)
      AND NOT coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_nonbatch_return()'),'EXECUTE'),true)
      AND NOT coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.reject_external_nonbatch_truncate()'),'EXECUTE'),true)
      AND NOT has_schema_privilege('flower_commercial_api','public','CREATE')""")))
