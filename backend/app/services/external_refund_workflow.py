"""Existing FinancialCase reservations and original-channel TEST execution proof.

No new money account, provider transport or calculator. Pending case details
reserve units; append-only audit describes one manual TEST execution attempt.
"""
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import select,text
from app.models import FinancialCase,SellerFinanceEvent,OrderItem
from app.services.external_refund_allocation import checkout_facts,allocate


def facts(db,parcel):
    for table in ('commercial_voucher_item_funding','commercial_parcel_subsidy_commission','commercial_loyalty_item_discount'):
        if not db.scalar(text('SELECT to_regclass(:table)'),dict(table='public.'+table)):raise HTTPException(503,'Chưa đủ chứng từ giá và ưu đãi để duyệt số lượng hoàn; giữ nguyên hồ sơ.')
    try:return checkout_facts(db,parcel)
    except (ValueError,KeyError,TypeError,ArithmeticError):raise HTTPException(409,'Snapshot giá hoặc ưu đãi chưa đủ căn cứ hoàn theo số lượng; giữ hồ sơ để đối soát.') from None


def quantities(cases):
    result={}
    for case in cases:
        if case.details.get('cancel_unfulfilled'):
            from sqlalchemy.orm import object_session
            from app.models import SellerOrder
            db=object_session(case);parcel=db.get(SellerOrder,case.parcel_id)
            for item in parcel.order.items:
                if item.shop_id==parcel.shop_id:result[item.id]=result.get(item.id,0)+item.quantity
            continue
        if Decimal(case.details.get('goods',0)) and not case.details.get('cancel_unfulfilled') and not case.details.get('unit_allocation'):
            raise HTTPException(409,'Hồ sơ cũ chưa có phân bổ số lượng; cần đối soát trước khi hoàn thêm.')
        for row in case.details.get('unit_allocation',[]):result[row['item_id']]=result.get(row['item_id'],0)+row['quantity']
    return result


def cases(db,parcel,excluding=None,statuses=('PENDING','APPLIED')):
    return list(db.scalars(select(FinancialCase).where(FinancialCase.parcel_id==parcel.id,FinancialCase.kind=='REFUND',FinancialCase.status.in_(statuses),FinancialCase.id!=excluding if excluding else True)))


def plan(db,parcel,lines,excluding=None):
    if not lines:return []
    original,commission=facts(db,parcel)
    other=cases(db,parcel,excluding)
    # One open quantity allocation per parcel. An uncertain transfer cannot be
    # reordered, reallocated or retried through another pending case.
    if any(case.status=='PENDING' for case in other):raise HTTPException(409,'Kiện còn hồ sơ giữ chỗ chưa xác định kết quả; xử lý hồ sơ đó trước.')
    requested={row['item_id']:row.get('quantity') for row in lines}
    if len(requested)!=len(lines) or any(type(n) is not int or n<=0 for n in requested.values()):raise HTTPException(422,'Chọn số lượng nguyên dương cho từng dòng hoàn, không lặp dòng.')
    try:result=allocate(original,commission,quantities(other),requested)
    except ValueError:raise HTTPException(409,'Số lượng hoàn vượt phần đã mua còn được phép hoàn.') from None
    expected={row['item_id']:row['cash_vnd'] for row in result}
    if any(row.get('goods_vnd')!=expected.get(row['item_id']) for row in lines):raise HTTPException(409,'Tiền hoàn từng dòng phải khớp số lượng và số thực trả tại checkout.')
    return result


def prepare(db,parcel,details):
    if details.get('cancel_unfulfilled'):return
    rows=plan(db,parcel,details.get('refund_lines') or [])
    details['unit_allocation']=rows
    share=sum(row['cash_vnd']-row['cash_commission_vnd'] for row in rows)
    if Decimal(details['seller_share'])!=share:raise HTTPException(409,'Phần thu hồi Seller phải khớp phân bổ tiền hàng và hoa hồng gốc.')


def validate(db,parcel,details,excluding=None):
    rows=plan(db,parcel,details.get('refund_lines') or [],excluding)
    if rows!=details.get('unit_allocation',[]) or sum(row['cash_vnd'] for row in rows)!=Decimal(details['goods']):raise HTTPException(409,'Phân bổ giữ chỗ không còn khớp chứng từ checkout.')
    if sum(row['cash_vnd']-row['cash_commission_vnd'] for row in rows)!=Decimal(details['seller_share']):raise HTTPException(409,'Thu hồi Seller không khớp phân bổ gốc.')
    return rows


def availability(db,parcel):
    lines,_=facts(db,parcel);current=cases(db,parcel);pending=quantities([case for case in current if case.status=='PENDING']);applied=quantities([case for case in current if case.status=='APPLIED'])
    names={i.id:i for i in parcel.order.items if i.shop_id==parcel.shop_id}
    return [dict(id=line.item_id,name=names[line.item_id].product_name,variant=names[line.item_id].variant_name,purchased_quantity=line.quantity,reserved_quantity=pending.get(line.item_id,0),refunded_quantity=applied.get(line.item_id,0),remaining_quantity=line.quantity-pending.get(line.item_id,0)-applied.get(line.item_id,0),original_cash_vnd=line.cash_vnd) for line in lines]


def economic(details):
    return 'unit_allocation' in details and not details.get('cancel_unfulfilled')


def sums(details):
    rows=details.get('unit_allocation',[])
    return {key:Decimal(sum(row[key] for row in rows)) for key in ('platform_voucher_vnd','loyalty_vnd','funding_commission_vnd')}


def budget(db,case):
    rows=case.details.get('unit_allocation',[])
    if rows:db.execute(text("""INSERT INTO public.commercial_voucher_funding_refunds(case_id,order_item_id,goods_vnd,seller_vnd,platform_vnd)
        VALUES(:case,:item_id,:cash_vnd,:budget_seller_vnd,:budget_platform_vnd) ON CONFLICT(case_id,order_item_id) DO NOTHING"""),[dict(row,case=case.id) for row in rows])


def execution_state(db,case):
    if case.status=='APPLIED':return 'VERIFIED_SUCCEEDED'
    if case.status=='REJECTED':return 'REJECTED_UNEXECUTED'
    history=list(db.scalars(select(SellerFinanceEvent).where(SellerFinanceEvent.subject_type=='RECONCILE',SellerFinanceEvent.subject_id==case.id).order_by(SellerFinanceEvent.id)))
    for event in reversed(history):
        if event.action in {'APPROVED','PROCESSING','UNKNOWN','FAILED_VERIFIED'}:return event.action
    return 'REQUESTED'


def reject_allowed(db,case):
    history=list(db.scalars(select(SellerFinanceEvent).where(SellerFinanceEvent.subject_type=='RECONCILE',SellerFinanceEvent.subject_id==case.id)))
    if any(e.action in {'PROCESSING','UNKNOWN'} for e in history) and not any(e.action=='FAILED_VERIFIED' for e in history):raise HTTPException(409,'Giao dịch chưa xác định kết quả; không giải phóng giữ chỗ khi chưa xác minh chưa chi.')


def verify_transfer(db,order,case,actor,reference,amount,proof):
    if amount is None or amount!=Decimal(case.details['goods'])+Decimal(case.details['freight']):raise HTTPException(409,'Số tiền xác minh không khớp nghĩa vụ hoàn của hồ sơ.')
    if execution_state(db,case)=='FAILED_VERIFIED':raise HTTPException(409,'Giao dịch đã xác minh chưa chi; đóng hồ sơ trước khi lập yêu cầu mới.')
    if amount<=0:return
    if not reference or reference!=reference.strip().lower() or reference==order.payment.transaction_code.lower():raise HTTPException(409,'Cần mã giao dịch hoàn riêng đã chuẩn hóa.')
    existing=db.execute(text('SELECT * FROM public.external_refund_verifications WHERE case_id=:id'),dict(id=case.id)).mappings().one_or_none()
    expected=dict(case_id=case.id,payment_id=order.payment.id,amount_vnd=int(amount),movement_ref=reference,proof_sha256=proof['proof_sha256'],case_details=case.details,verified_by=actor)
    if existing:
        if any(existing[key]!=value for key,value in expected.items()):raise HTTPException(409,'Chứng từ hoàn đã khóa với nội dung khác.')
        return
    if case.status!='PENDING':raise HTTPException(409,'Hồ sơ không còn chờ xác minh.')
    import json
    db.execute(text("""INSERT INTO public.external_refund_verifications(case_id,payment_id,amount_vnd,movement_ref,proof_sha256,case_details,verified_by)
      VALUES(:case_id,:payment_id,:amount_vnd,:movement_ref,:proof_sha256,CAST(:case_details AS jsonb),:verified_by)"""),dict(expected,case_details=json.dumps(case.details)))


def preview(db,parcel,requested):
    original,commission=facts(db,parcel)
    other=cases(db,parcel)
    if any(case.status=='PENDING' for case in other):raise HTTPException(409,'Kiện còn hồ sơ giữ chỗ chưa xác định kết quả.')
    selected={row['item_id']:row['quantity'] for row in requested}
    if len(selected)!=len(requested):raise HTTPException(422,'Không chọn lặp dòng hàng.')
    try:rows=allocate(original,commission,quantities(other),selected)
    except ValueError:raise HTTPException(409,'Số lượng vượt phần đã mua còn được phép hoàn.') from None
    return dict(goods_vnd=sum(row['cash_vnd'] for row in rows),seller_share_vnd=sum(row['cash_vnd']-row['cash_commission_vnd'] for row in rows),refund_lines=[dict(item_id=row['item_id'],quantity=row['quantity'],goods_vnd=row['cash_vnd']) for row in rows],unit_allocation=rows)


def cash_recovery_cap(db,parcel):
    original,commission=facts(db,parcel)
    rows=allocate(original,commission,{}, {row.item_id:row.quantity for row in original})
    return Decimal(sum(row['cash_vnd']-row['cash_commission_vnd'] for row in rows))
