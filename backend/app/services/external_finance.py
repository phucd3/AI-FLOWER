"""Carrier adaptations of existing FinancialCase/settlement engines, Commercial TEST only."""
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import select,text
from app.config import settings
from app.models import FinancialCase,Order,SellerOrder,SellerSettlement,User
from app.external_shipping_models import ExternalShipment,ExternalShipmentEvent,ExternalClaimEvent,ExternalDocument
from app.services import external_fulfillment,external_claims,finance_approval
from app.services.admin_accounts_service import require_writable
from app.services.order_refund_w03 import validate_payos_receipt

ZERO=Decimal(0)

def external(parcel):return getattr(parcel,'fulfillment_method','INTERNAL')=='EXTERNAL'

def schema_ready(db):
    if db.get_bind().dialect.name!='postgresql':return False
    structural=bool(db.scalar(text("""SELECT
        coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_finance()'),'EXECUTE'),false)
        AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.external_claim_root_closed(integer)'),'EXECUTE'),false)
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_shipments') AND tgname='external_refund_pricing_proof' AND tgfoid=to_regprocedure('public.guard_external_refund_pricing()') AND tgtype=5 AND tgqual IS NULL AND tgnargs=0 AND tgdeferrable AND tginitdeferred AND tgenabled IN ('O','A'))
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_refund_verifications') AND tgname='external_refund_verification_guard' AND tgfoid=to_regprocedure('public.protect_external_refund_verification()') AND tgtype=31 AND tgqual IS NULL AND tgnargs=0 AND tgenabled IN ('O','A'))
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_refund_verifications') AND tgname='external_refund_verification_truncate' AND tgfoid=to_regprocedure('public.protect_external_refund_verification()') AND tgtype=34 AND tgqual IS NULL AND tgnargs=0 AND tgenabled IN ('O','A'))
        AND NOT coalesce(has_table_privilege('flower_commercial_api',to_regclass('public.external_refund_verifications'),'UPDATE,DELETE,TRUNCATE'),true)
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.seller_finance_events') AND tgname='external_refund_execution_guard' AND tgfoid=to_regprocedure('public.guard_external_refund_execution_event()') AND tgtype=7 AND tgqual IS NULL AND tgnargs=0 AND tgenabled IN ('O','A'))
        AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.guard_external_refund_pricing()'),'EXECUTE'),false)
        AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.external_receipt_units(integer)'),'EXECUTE'),false)
        AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.check_external_refund_units(integer,character varying,jsonb)'),'EXECUTE'),false)
        AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.guard_external_refund_execution_event()'),'EXECUTE'),false)
        AND coalesce(has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_refund_verification()'),'EXECUTE'),false)
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.financial_cases') AND tgname='protect_external_financial_case' AND tgfoid=to_regprocedure('public.protect_external_finance()') AND tgenabled IN ('O','A'))
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.seller_settlements') AND tgname='protect_external_settlement' AND tgfoid=to_regprocedure('public.protect_external_finance()') AND tgenabled IN ('O','A'))
        AND (SELECT count(*)=4 FROM pg_trigger WHERE tgenabled IN ('O','A') AND (
          tgrelid=to_regclass('public.financial_cases') AND tgname='financial_case_history_guard' AND tgfoid=to_regprocedure('public.protect_financial_case_history()')
          OR tgrelid=to_regclass('public.wallet_transactions') AND tgname='seller_wallet_entries_append_only' AND tgfoid=to_regprocedure('public.reject_seller_finance_ledger_mutation()')
          OR tgrelid=to_regclass('public.seller_finance_events') AND tgname='seller_finance_events_append_only' AND tgfoid=to_regprocedure('public.reject_seller_finance_ledger_mutation()')
          OR tgrelid=to_regclass('public.seller_obligation_entries') AND tgname='seller_obligations_append_only' AND tgfoid=to_regprocedure('public.reject_seller_finance_ledger_mutation()')))
        AND has_table_privilege('flower_commercial_api','public.financial_cases','SELECT')
        AND has_table_privilege('flower_commercial_api','public.financial_cases','INSERT')
        AND has_table_privilege('flower_commercial_api','public.financial_cases','UPDATE')
        AND has_table_privilege('flower_commercial_api','public.seller_settlements','SELECT')
        AND has_table_privilege('flower_commercial_api','public.seller_settlements','INSERT')
        AND NOT has_table_privilege('flower_commercial_api','public.financial_cases','DELETE,TRUNCATE')
        AND NOT has_table_privilege('flower_commercial_api','public.seller_settlements','UPDATE,DELETE,TRUNCATE')
    """)))
    if not structural:return False
    permissions={'external_refund_verifications':('SELECT','INSERT'),'wallets':('SELECT','INSERT','UPDATE'),'wallet_transactions':('SELECT','INSERT'),
        'seller_finance_events':('SELECT','INSERT'),'seller_obligation_entries':('SELECT','INSERT'),
        'commercial_voucher_funding_refunds':('SELECT','INSERT'),'commercial_voucher_item_funding':('SELECT',),
        'commercial_loyalty_item_discount':('SELECT',),'commercial_parcel_subsidy_commission':('SELECT',)}
    for table,privileges in permissions.items():
        if not db.scalar(text('SELECT to_regclass(:table)'),dict(table='public.'+table)):return False
        for privilege in privileges:
            if not db.scalar(text("SELECT has_table_privilege('flower_commercial_api',:table,:privilege)"),dict(table='public.'+table,privilege=privilege)):return False
    return external_claims.schema_state(db)[1]

def require_ready(db):
    if not schema_ready(db):raise HTTPException(503,'Đối soát giao qua hãng chưa đủ điều kiện an toàn; giữ nguyên chứng từ và tiền.')

def operator(db,actor):
    external_fulfillment.require_test();require_writable();require_ready(db)
    if db.scalar(text("SELECT current_setting('transaction_isolation')"))!='read committed':raise HTTPException(503,'Chưa đủ điều kiện quan sát giao dịch mới; giữ nguyên hồ sơ tài chính.')
    if not finance_approval.single_admin() or not settings.seller_finance_enabled or not settings.financial_reconciliation_enabled:
        raise HTTPException(503,'Đối soát giao qua hãng chưa sẵn sàng trên TEST.')
    actor_id=actor.id if isinstance(actor,User) else actor
    expected=(actor.role,actor.status,actor.session_version) if isinstance(actor,User) else None
    user=db.scalar(select(User).where(User.id==actor_id).with_for_update(key_share=True).execution_options(populate_existing=True))
    if not user or user.role!='ADMIN' or user.status!='ACTIVE' or user.id not in settings.financial_admin_user_ids:
        raise HTTPException(403,'Cần Admin tài chính đang hoạt động.')
    if expected is not None and expected!=(user.role,user.status,user.session_version):raise HTTPException(401,'Phiên đã thay đổi. Vui lòng đăng nhập lại.')
    return user

def manifest(db,parcel):
    external_fulfillment.require_test()
    row=db.get(ExternalShipment,parcel.id)
    if not row or row.order_id!=parcel.order_id or parcel.delivery is not None:raise HTTPException(409,'Thiếu snapshot giao qua hãng của đúng kiện.')
    external_fulfillment.payment_deadline(db,parcel.order)
    return row

def refunds(db,parcel_id,statuses=('PENDING','APPLIED'),excluding=None):
    return list(db.scalars(select(FinancialCase).where(FinancialCase.parcel_id==parcel_id,FinancialCase.kind=='REFUND',
        FinancialCase.status.in_(statuses),FinancialCase.id!=excluding if excluding else True)))

def value(rows,key):
    from decimal import InvalidOperation
    try:
        numbers=[Decimal(row.details.get(key,0)) for row in rows]
        if any(not number.is_finite() or number<0 or number!=int(number) for number in numbers):raise ValueError()
        return sum(numbers,ZERO)
    except (InvalidOperation,TypeError,ValueError):raise HTTPException(409,'Giá trị hồ sơ tài chính không hợp lệ; cần đối soát trước khi tiếp tục.') from None

def capture(db,order):
    external_fulfillment.require_test();payment=order.payment
    if (not payment or payment.method!='PAYOS' or payment.amount!=order.total_amount or not payment.paid_at
        or payment.status!=order.payment_status or payment.status not in {'PAID','PARTIALLY_REFUNDED','REFUNDED'}):
        raise HTTPException(409,'Khoản payOS của đơn chưa được xác minh hoặc trạng thái cần đối soát.')
    validate_payos_receipt(db,order)
    applied=list(db.scalars(select(FinancialCase).join(SellerOrder).where(SellerOrder.order_id==order.id,FinancialCase.kind=='REFUND',FinancialCase.status=='APPLIED')))
    if any(row.details.get('channel')!='PAYOS' or row.details.get('funded_by')!='PLATFORM' or (Decimal(row.details['goods'])+Decimal(row.details['freight'])>0 and not row.movement_ref)
        or (row.outcome or {}).get('refund_destination')!='ORIGINAL' for row in applied):
        raise HTTPException(409,'Hồ sơ hoàn trước đó chưa khớp kênh gốc; giữ nguyên để đối soát.')
    refunded=value(applied,'goods')+value(applied,'freight')
    expected='PAID' if refunded==0 else 'PARTIALLY_REFUNDED' if refunded<payment.amount else 'REFUNDED'
    if refunded>payment.amount or refunded<0 or expected!=payment.status:raise HTTPException(409,'Trạng thái thanh toán không khớp tổng chứng từ hoàn đã áp dụng.')
    return refunded

def remaining(db,parcel):
    shipment=manifest(db,parcel);capture(db,parcel.order)
    applied=refunds(db,parcel.id,('APPLIED',))
    goods=parcel.subtotal-value(applied,'goods');freight=Decimal(shipment.freight_vnd)-value(applied,'freight')
    if min(goods,freight)<0:raise HTTPException(409,'Khoản hoàn đã vượt tiền hàng hoặc cước của kiện.')
    return goods,freight

def fulfillment_allowed(db,parcel):
    goods,freight=remaining(db,parcel)
    if parcel.status=='CANCELLED' or refunds(db,parcel.id,('PENDING',)):return False
    if goods+freight>0:return True
    from app.services import external_refund_workflow as workflow
    return any(row['remaining_quantity']>0 for row in workflow.availability(db,parcel))

def handoff(db,parcel):
    return db.scalar(select(ExternalShipmentEvent).where(ExternalShipmentEvent.parcel_id==parcel.id,ExternalShipmentEvent.action=='HANDOFF'))

def receipt(db,parcel):
    return db.scalar(select(ExternalShipmentEvent).where(ExternalShipmentEvent.parcel_id==parcel.id,ExternalShipmentEvent.action.in_(('RECEIVE','RECEIVE_DISPUTED'))))

def settlement_proof(db,parcel):
    if not finance_approval.single_admin() or not settings.seller_finance_enabled or not settings.financial_reconciliation_enabled:raise HTTPException(503,'Đối soát giao qua hãng chưa sẵn sàng trên TEST.')
    require_ready(db)
    manifest(db,parcel);capture(db,parcel.order)
    has_reversal_authorization = db.scalar(select(ExternalClaimEvent.id).where(
        ExternalClaimEvent.parcel_id==parcel.id, ExternalClaimEvent.action=='RESOLVE',
        ExternalClaimEvent.details['platform_freight_reversal_vnd'].as_integer()>0).limit(1))
    if has_reversal_authorization and not freight_reversal_available(db):
        raise HTTPException(503,'Thiếu ràng buộc đảo tài trợ của kiện; giữ nguyên quyết toán.')
    if parcel.status!='DELIVERED' or not receipt(db,parcel) or external_claims.holds(db,parcel.id):
        raise HTTPException(409,'Chưa có nhận hàng hợp lệ hoặc kiện đang giữ tiền do tranh chấp.')
    if db.scalar(select(FinancialCase.id).where(FinancialCase.parcel_id==parcel.id,FinancialCase.status=='PENDING').limit(1)):
        raise HTTPException(409,'Kiện còn hồ sơ tài chính chờ xử lý.')
    # Customer receipt was accepted only with the original exact handoff/stock proof.
    goods,freight=remaining(db,parcel)
    if goods+freight<=0:
        from app.services import commercial_subsidies
        entitlement=parcel.seller_payout-sum((Decimal(case.details['seller_share'])+commercial_subsidies.recovered(case)-commercial_subsidies.commission_relief(case) for case in refunds(db,parcel.id,('APPLIED',))),ZERO)
        if entitlement+retained_freight(db,parcel)<=0:raise HTTPException(409,'Kiện đã hoàn hết quyền lợi, không còn khoản để quyết toán.')

def freight_reversal_available(db):
    return not settings.financial_ledger_w03_test_enabled and db.scalar(text("""
        SELECT to_regprocedure('public.external_shipping_grant_remaining(integer,character varying)') IS NOT NULL
        AND EXISTS(SELECT FROM pg_proc WHERE oid=to_regprocedure('public.external_claim_root_closed(integer)')
          AND strpos(prosrc,'platform_freight_reversal_vnd')>0)
        AND EXISTS(SELECT FROM pg_trigger t JOIN pg_proc f ON f.oid=t.tgfoid
          WHERE t.tgrelid=to_regclass('public.external_claim_events') AND t.tgname='protect_external_claim'
          AND t.tgenabled IN ('O','A') AND strpos(f.prosrc,'external_shipping_grant_remaining')>0)
        AND (SELECT count(*)=2 FROM pg_trigger t JOIN pg_proc f ON f.oid=t.tgfoid
          WHERE ((t.tgrelid=to_regclass('public.financial_cases') AND t.tgname='protect_external_financial_case')
                 OR (t.tgrelid=to_regclass('public.seller_settlements') AND t.tgname='protect_external_settlement'))
          AND t.tgenabled IN ('O','A') AND strpos(f.prosrc,'external_shipping_grant_remaining')>0)
    """))


def freight_reversal_cap(db, parcel_id, excluding=None):
    if not freight_reversal_available(db):
        raise HTTPException(503, 'Đảo tài trợ cước chưa sẵn sàng trên TEST.')
    return db.scalar(text('SELECT public.external_shipping_grant_remaining(:pid,:excluding)'),
                     {'pid':parcel_id,'excluding':excluding})


def freight_grant_reversed(rows):
    return value(rows,'platform_freight_reversal_vnd')


def validate_refund_evidence(db,order,parcel,details,excluding=None):
    shipment=manifest(db,parcel);capture(db,order)
    if details.get('channel')!='PAYOS' or details.get('funded_by')!='PLATFORM':raise HTTPException(409,'Kiện ngoài chỉ hoàn theo kênh payOS gốc đã đối soát; không mở ví hoặc COD.')
    amount={key:Decimal(details.get(key,0)) for key in ('goods','freight','seller_share','seller_freight_share')}
    if any(not number.is_finite() or number<0 or number!=int(number) for number in amount.values()):raise HTTPException(422,'Khoản hoàn phải là VND nguyên không âm, hữu hạn.')
    same=refunds(db,parcel.id,excluding=excluding)
    if (amount['seller_freight_share']>amount['freight'] or value(same,'seller_freight_share')+amount['seller_freight_share']>shipment.freight_vnd):
        raise HTTPException(409,'Thu hồi cước từ Seller vượt cước đã được hoàn hoặc quyền lợi của kiện.')
    reversal = Decimal(details.get('platform_freight_reversal_vnd', 0))
    if details.get('cancel_unfulfilled'):
        if reversal:
            raise HTTPException(409,'Hủy trước bàn giao giải phóng tài trợ theo quy tắc hủy kiện.')
        if handoff(db,parcel) or parcel.status not in {'CONFIRMED','PREPARING','READY'} or db.get(SellerSettlement,parcel.id) or same:
            raise HTTPException(409,'Chỉ hủy kiện trả trước chưa bàn giao, chưa hoàn hoặc quyết toán.')
        if amount!={'goods':parcel.subtotal,'freight':Decimal(shipment.freight_vnd),'seller_share':ZERO,'seller_freight_share':ZERO} or details.get('external_resolution_id'):
            raise HTTPException(409,'Hủy trước bàn giao phải hoàn đủ tiền hàng và toàn bộ cước, không ghi thu hồi Seller đã quyết toán.')
        return
    from app.services import external_refund_workflow as workflow
    allocation=workflow.validate(db,parcel,details,excluding)
    if amount['goods'] and not allocation:raise HTTPException(409,'Cần phân bổ số lượng hàng hoàn đã được duyệt.')
    if not handoff(db,parcel):raise HTTPException(409,'Kiện chưa bàn giao phải dùng hồ sơ hủy hoàn toàn bộ.')
    resolution=db.get(ExternalClaimEvent,details.get('external_resolution_id')) if details.get('external_resolution_id') else None
    if not resolution or resolution.parcel_id!=parcel.id or resolution.action!='RESOLVE' or resolution.details.get('outcome')!='REFUND_AUTHORIZED':
        raise HTTPException(409,'Sau bàn giao cần kết luận hồ sơ có chứng từ của Admin cho đúng kiện.')
    if amount['seller_freight_share']!=amount['freight']:raise HTTPException(409,'Cước đã hoàn phải giảm tương ứng khoản phải trả Seller; chi phí hãng không chuyển cho nền tảng.')
    validate_lines(db,parcel,resolution,details,authorizations=[row for row in same if row.details.get('external_resolution_id')==resolution.id])
    if allocation:
        allowed={row['order_item_id']:row['quantity'] for row in resolution.details.get('refund_units',[])}
        prior=workflow.quantities([case for case in same if case.details.get('external_resolution_id')==resolution.id])
        if any(row['quantity']+prior.get(row['item_id'],0)>allowed.get(row['item_id'],0) for row in allocation):raise HTTPException(409,'Số lượng vượt phần Admin đã duyệt của hồ sơ.')
    for doc in resolution.details['document_ids']:
        owner=db.get(User,resolution.actor_id);external_claims.document(db,owner,parcel.id,doc)
    authorizations=[row for row in same if row.details.get('external_resolution_id')==resolution.id]
    if reversal and (reversal > freight_reversal_cap(db,parcel.id,excluding)
            or reversal+freight_grant_reversed(authorizations)>Decimal(resolution.details.get('platform_freight_reversal_vnd',0))):
        raise HTTPException(409,'Khoản đảo tài trợ vượt kết luận hoặc tài trợ còn lại của kiện.')
    if any(amount[key]+value(authorizations,key)>resolution.details[key+'_vnd'] for key in ('goods','freight')):
        raise HTTPException(409,'Khoản hoàn vượt phần tiền hàng hoặc cước được kết luận trong hồ sơ.')

def retained_freight(db,parcel):
    from app.services import shipping_voucher_orders

    shipment=manifest(db,parcel)
    snapshot=shipping_voucher_orders.order_snapshot(db,parcel.order_id)
    grant=Decimal(snapshot['platform_funded_vnd']) if snapshot else ZERO
    if grant and settings.financial_ledger_w03_test_enabled:
        raise HTTPException(409,'Chưa nghiệm thu nguồn tài trợ cước trong W03.')
    applied = refunds(db,parcel.id,('APPLIED',))
    return Decimal(shipment.freight_vnd)+grant-freight_grant_reversed(applied)-value(applied,'seller_freight_share')

def validate_lines(db,parcel,resolution,details,authorizations):
    """Money cannot move to a different SKU from the Customer's rooted claim."""
    from app.models import OrderItem
    root=db.get(ExternalClaimEvent,resolution.root_id)
    if not root or root.parcel_id!=parcel.id or root.action!='OPEN':raise HTTPException(409,'Thiếu phạm vi dòng hàng của hồ sơ gốc.')
    scope={row['order_item_id']:row['quantity'] for row in root.details['lines']}
    lines=details.get('refund_lines') or []
    if len({row['item_id'] for row in lines})!=len(lines) or sum((row['goods_vnd'] for row in lines),0)!=Decimal(details['goods']):
        raise HTTPException(409,'Phân bổ từng dòng phải khớp đúng tiền hàng hoàn, không lặp SKU.')
    for row in lines:
        item=db.get(OrderItem,row['item_id']);prior=sum((value['goods_vnd'] for case in authorizations for value in case.details.get('refund_lines',[]) if value['item_id']==row['item_id']),0)
        cap=item.line_total if details.get('unit_allocation') and item else item.line_total*scope.get(item.id,0)//item.quantity if item and item.quantity else -1
        if not item or item.id not in scope or item.order_id!=parcel.order_id or item.shop_id!=parcel.shop_id or row['goods_vnd']+prior>cap:
            raise HTTPException(409,'Tiền hàng hoàn vượt dòng hoặc số lượng được khai trong hồ sơ gốc.')

def resolution_complete(db,case):
    from sqlalchemy import text
    return bool(db.scalar(text('SELECT public.external_claim_root_closed(:root)'),dict(root=case['root'].id)))

def carrier_cost_proof(db,parcel,actor,evidence,cost):
    import re
    if not cost.is_finite() or cost<0 or cost!=int(cost):raise HTTPException(422,'Chi phí hãng phải là VND nguyên không âm, hữu hạn.')
    match=re.fullmatch('external-doc:([0-9a-f]{32})',evidence)
    doc=db.get(ExternalDocument,match[1]) if match else None
    if not doc or doc.parcel_id!=parcel.id:raise HTTPException(409,'Cần ảnh chứng từ chi phí hãng đã lưu riêng tư cho đúng kiện.')
    external_claims.document(db,db.get(User,actor),parcel.id,doc.id)
