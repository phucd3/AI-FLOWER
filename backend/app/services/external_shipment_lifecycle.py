"""TEST carrier lifecycle. No carrier API, Driver event, refund or settlement writer."""
from fastapi import HTTPException
from sqlalchemy import select,text
from sqlalchemy.exc import IntegrityError,DBAPIError
from app.models import Order,OrderItem,Payment,Seller,SellerOrder,User,FinancialCase
from app.external_shipping_models import ExternalShipment,ExternalShipmentEvent as Event
from app.admin_operations_models import OperationNotification
from app.services import external_fulfillment as external,merchant_sla
from app.services.admin_accounts_service import fingerprint,require_writable
from app.services.order_refund_w03 import validate_payos_receipt
from app.services.order_state_service import aggregate_order_status
from app.config import settings

SELLER_STEPS={
    'CONFIRM':({'AWAITING_CONFIRMATION'},'CONFIRMED'),
    'PREPARE':({'CONFIRMED'},'PREPARING'),
    'PACK':({'PREPARING'},'PACKED'),
    'HANDOFF':({'PACKED'},'IN_TRANSIT'),
    'REPORT_DELIVERED':({'IN_TRANSIT','DELIVERY_FAILED'},'DELIVERY_REPORTED'),
    'REPORT_FAILED':({'IN_TRANSIT','DELIVERY_REPORTED'},'DELIVERY_FAILED'),
    'REPORT_RETURNED':({'IN_TRANSIT','DELIVERY_FAILED','DELIVERY_REPORTED'},'RETURN_REPORTED'),
}
TRANSIT={'IN_TRANSIT','DELIVERY_REPORTED','DELIVERY_FAILED'}
LABELS={'AWAITING_PAYMENT':'Chờ thanh toán được xác minh','AWAITING_CONFIRMATION':'Chờ Shop xác nhận',
    'CONFIRMED':'Shop đã xác nhận','PREPARING':'Shop đang chuẩn bị','PACKED':'Đã đóng gói',
    'IN_TRANSIT':'Shop báo đã bàn giao hãng','DELIVERY_REPORTED':'Shop báo đã giao · chờ bạn xác nhận',
    'DELIVERY_FAILED':'Shop báo giao không thành công','RETURN_REPORTED':'Shop báo hàng đã hoàn về · chờ đối soát',
    'RECEIVED':'Khách đã xác nhận nhận hàng','DISPUTED':'Có tranh chấp · chờ xử lý','CANCELLED':'Đã hủy'}

def scope(db,user,parcel_id,*,lock=False):
    external.require_test()
    identity=(user.role,user.status,user.session_version)
    if lock:
        require_writable()
        actor=db.scalar(select(User).where(User.id==user.id).with_for_update(key_share=True).execution_options(populate_existing=True))
        if not actor or (actor.role,actor.status,actor.session_version)!=identity:raise HTTPException(401,'Phiên đã thay đổi. Vui lòng đăng nhập lại.')
        user=actor
    if user.status!='ACTIVE' or user.role not in {'SELLER','CUSTOMER'}:raise HTTPException(403,'Chỉ bên mua hoặc nhà bán của kiện được thao tác.')
    order_id=db.scalar(select(SellerOrder.order_id).where(SellerOrder.id==parcel_id))
    query=select(Order).where(Order.id==order_id)
    order=db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    parcel=db.get(SellerOrder,parcel_id,populate_existing=lock)
    shipment=db.get(ExternalShipment,parcel_id)
    seller=db.get(Seller,parcel.seller_id) if parcel else None
    owner=seller and user.id==seller.user_id and user.role=='SELLER'
    buyer=order and user.id==order.customer_id and user.role=='CUSTOMER'
    if not order or not parcel or not shipment or parcel.fulfillment_method!='EXTERNAL' or order.delivery_type!='EXTERNAL' or not (owner or buyer):
        raise HTTPException(404,'Không tìm thấy kiện giao qua hãng thuộc tài khoản của bạn.')
    return order,parcel,shipment,seller

def events(db,parcel_id):
    return list(db.scalars(select(Event).where(Event.parcel_id==parcel_id).order_by(Event.revision)))

def paid(db,order,parcel=None):
    from app.services import external_finance
    if parcel is None:external_finance.capture(db,order)
    elif not external_finance.fulfillment_allowed(db,parcel):raise HTTPException(409,'Kiện không còn đủ phần thanh toán hoặc đang có hồ sơ hoàn chờ xử lý.')


def view(db,user,parcel_id):
    order,parcel,shipment,_=scope(db,user,parcel_id)
    history=events(db,parcel_id);last=history[-1] if history else None
    lines=list(db.scalars(select(OrderItem).where(OrderItem.order_id==order.id,OrderItem.shop_id==parcel.shop_id).order_by(OrderItem.id)))
    receipt_lines=[dict(row) for row in db.execute(text('SELECT * FROM public.external_receipt_units(:pid)'),dict(pid=parcel_id)).mappings()]
    returned_units=sum(line.quantity for line in lines)-sum(line['quantity'] for line in receipt_lines)
    state=last.state if last else 'AWAITING_CONFIRMATION' if order.payment_status in {'PAID','PARTIALLY_REFUNDED'} else 'AWAITING_PAYMENT'
    if parcel.status=='CANCELLED' or order.status=='CANCELLED':state='CANCELLED'
    pending_case=db.scalar(select(FinancialCase.id).where(FinancialCase.parcel_id==parcel_id,FinancialCase.status=='PENDING').limit(1))
    writable=not (settings.recovery_mode or settings.demo_read_only or settings.commercial_operational_guard_enabled)
    from app.services import external_finance
    funding_ready=False;payment_blocked_reason=None
    if order.payment_status in {'PAID','PARTIALLY_REFUNDED','REFUNDED'}:
        try:funding_ready=external_finance.fulfillment_allowed(db,parcel)
        except HTTPException as error:payment_blocked_reason=error.detail
    if not funding_ready and order.payment_status=='PARTIALLY_REFUNDED' and payment_blocked_reason is None:
        payment_blocked_reason='Phần tiền của kiện chưa đủ điều kiện tiếp tục giao nhận hoặc có hồ sơ hoàn chờ xử lý.'
    actions=[]
    if writable and not pending_case and funding_ready and state not in {'CANCELLED','DISPUTED'}:
        if user.role=='SELLER':actions=[action for action,(allowed,_) in SELLER_STEPS.items() if state in allowed]
        else:
            if state in TRANSIT:actions.append('RECEIVE')
            if state in TRANSIT|{'RETURN_REPORTED','RECEIVED'}:actions.append('DISPUTE')
    if writable and not pending_case and funding_ready and state=='DISPUTED' and user.role=='CUSTOMER' and not any(row.action in {'RECEIVE','RECEIVE_DISPUTED'} for row in history):
        actions.append('RECEIVE_DISPUTED')
    if not receipt_lines:actions[:]=[name for name in actions if name not in {'RECEIVE','RECEIVE_DISPUTED'}]
    tracking=next((row for row in history if row.action=='HANDOFF'),None)
    handoff_blocked_reason=None
    if 'HANDOFF' in actions and any(isinstance(line.inventory_reservation,dict) and line.inventory_reservation.get('source')=='BATCH' for line in lines):
        from app.services.inventory_costing_service import external_issue_schema_ready
        if not external_issue_schema_ready(db):
            actions.remove('HANDOFF')
            handoff_blocked_reason='Chưa đủ schema và quyền bất biến cho chứng từ xuất kho; chưa thể bàn giao hãng.'
    receipt_blocked_reason=None
    if any(action in actions for action in ('RECEIVE','RECEIVE_DISPUTED')) and any(isinstance(line.inventory_reservation,dict) and line.inventory_reservation.get('source')=='BATCH' for line in lines):
        from app.services.inventory_costing_service import external_issue_schema_ready
        if (not external_issue_schema_ready(db) or not db.scalar(text('SELECT public.external_stock_issue_complete(:pid,:hid)'),dict(pid=parcel_id,hid=tracking.id if tracking else None))):
            actions[:]=[action for action in actions if action not in {'RECEIVE','RECEIVE_DISPUTED'}]
            receipt_blocked_reason='Chứng từ xuất kho của lần bàn giao chưa đầy đủ; cần đối soát, chưa thể xác nhận đã nhận đủ hàng.'
    return dict(business_write_allowed=writable,actor_role=user.role,parcel_id=parcel_id,revision=last.revision if last else 0,state=state,label=LABELS[state],
        carrier=shipment.snapshot['tariff']['carrier'],service=shipment.snapshot['tariff']['service'],
        tracking_code=tracking.tracking_code if tracking else None,carrier_api_integrated=False,
        handoff_event_id=tracking.id if tracking else None,
        receipt_lines=receipt_lines,physical_returned_units=returned_units,receipt_scope='REMAINING_AFTER_VERIFIED_PHYSICAL_RETURN',
        handoff_blocked_reason=handoff_blocked_reason,
        receipt_blocked_reason=receipt_blocked_reason,
        tracking_source='SELLER_REPORTED',freight_vnd=shipment.freight_vnd,dispatch_date=shipment.dispatch_date,
        arrives_from=shipment.arrives_from,arrives_to=shipment.arrives_to,actions=actions,
        financial_case_pending=bool(pending_case),payment_blocked_reason=payment_blocked_reason,
        events=[dict(id=row.id,revision=row.revision,action=row.action,state=row.state,label=LABELS[row.state],
            reason=row.reason,created_at=row.created_at) for row in history])

def act(db,user,parcel_id,payload):
    order,parcel,shipment,seller=scope(db,user,parcel_id,lock=True)
    identity=fingerprint(dict(parcel_id=parcel_id,payload=payload.model_dump()))
    prior=db.scalar(select(Event).where(Event.actor_id==user.id,Event.idempotency_key==payload.idempotency_key))
    if prior:
        if prior.parcel_id!=parcel_id or prior.request_fingerprint!=identity:raise HTTPException(409,'Khóa yêu cầu đã được dùng cho nội dung khác.')
        return dict(event_id=prior.id,replayed=True,shipment=view(db,user,parcel_id))
    paid(db,order,parcel)
    current=view(db,user,parcel_id)
    if current['revision']!=payload.expected_revision:raise HTTPException(409,'Kiện đã thay đổi. Tải lại trước khi thao tác.')
    if payload.action=='HANDOFF' and current['handoff_blocked_reason']:
        raise HTTPException(503,current['handoff_blocked_reason'])
    if payload.action in {'RECEIVE','RECEIVE_DISPUTED'} and current['receipt_blocked_reason']:
        raise HTTPException(409,current['receipt_blocked_reason'])
    if payload.action not in current['actions']:raise HTTPException(409,'Không thể thực hiện thao tác ở trạng thái hoặc vai trò hiện tại.')
    if payload.action=='HANDOFF' and payload.carrier!=shipment.snapshot['tariff']['carrier']:
        raise HTTPException(409,'Hãng bàn giao phải khớp biểu phí đã chốt; thay đổi hãng cần đối soát riêng.')
    receipt=None
    if payload.action in {'RECEIVE','RECEIVE_DISPUTED'}:
        supplied={line.order_item_id:line.quantity for line in payload.receipt_lines}
        expected={line['order_item_id']:line['quantity'] for line in current['receipt_lines']}
        if supplied!=expected or payload.handoff_event_id!=current['handoff_event_id']:
            raise HTTPException(409,'Xác nhận phải khớp đủ dòng hàng, số lượng và lần bàn giao. Nếu thiếu hoặc sai hàng, mở tranh chấp.')
        receipt=dict(handoff_event_id=payload.handoff_event_id,lines=[line.model_dump() for line in payload.receipt_lines])
    target=SELLER_STEPS[payload.action][1] if payload.action in SELLER_STEPS else 'RECEIVED' if payload.action=='RECEIVE' else 'DISPUTED'
    row=Event(parcel_id=parcel_id,actor_id=user.id,revision=current['revision']+1,action=payload.action,state=target,
        reason=payload.reason,carrier=payload.carrier,tracking_code=payload.tracking_code,receipt_json=receipt,
        idempotency_key=payload.idempotency_key,request_fingerprint=identity)
    db.add(row)
    try:db.flush()
    except IntegrityError as error:
        db.rollback()
        if getattr(getattr(error.orig,'diag',None),'constraint_name',None)=='uq_external_tracking':
            raise HTTPException(409,'Mã vận đơn của hãng đã dùng cho kiện khác.') from None
        raise
    now=merchant_sla.utc_naive(row.created_at)
    if payload.action in {'CONFIRM','PREPARE','PACK'}:
        parcel.status={'CONFIRM':'CONFIRMED','PREPARE':'PREPARING','PACK':'READY'}[payload.action]
        merchant_sla.acknowledge(parcel,parcel.status,now,user.id)
    elif payload.action=='HANDOFF':
        from app.services.inventory_costing_service import record_external_handoff
        record_external_handoff(db,parcel,row)
        parcel.status='DELIVERING'
    elif payload.action in {'RECEIVE','RECEIVE_DISPUTED'}:parcel.status='DELIVERED'
    # A Seller report, failed delivery, return or dispute never fabricates customer receipt.
    db.flush()
    all_parcels=list(db.scalars(select(SellerOrder).where(SellerOrder.order_id==order.id).execution_options(populate_existing=True)))
    order.status=aggregate_order_status([p.status for p in all_parcels]) or order.status
    recipient=order.customer_id if user.role=='SELLER' else seller.user_id
    db.add(OperationNotification(external_event_id=row.id,recipient_id=recipient,title=f'Cập nhật kiện #{parcel_id}',
        body=f'{LABELS[target]}. Mở chi tiết đơn để xem lịch sử và mã vận đơn.'))
    db.flush();result=dict(event_id=row.id,replayed=False,shipment=view(db,user,parcel_id))
    try:db.commit()
    except DBAPIError as error:
        db.rollback()
        if getattr(error.orig,'sqlstate',None)=='PST01':raise HTTPException(409,'Chứng từ xuất kho chưa đầy đủ; chưa ghi nhận bàn giao hoặc nhận hàng.') from None
        raise
    return result
