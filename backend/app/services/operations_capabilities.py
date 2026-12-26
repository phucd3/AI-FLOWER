"""Read-only workflow hints from the same cohort fence as mutation handlers.

These fields never authorize a write. RBAC, ownership, financial confirmation,
maker/checker, exact evidence and state are rechecked by the existing endpoints.
"""
from app import commercial_cod
from app.config import settings
from app.services import cod_service as cod, dispatch_cutoff, financial_reconciliation
from app.services.delivery_job_status import ROUTING_REVIEW


FLAGS = ('can_dispatch', 'can_prepare', 'can_report_cod', 'can_finance_review', 'can_reconcile_payos',
         'can_request_incident', 'can_review_incident', 'can_schedule_incident', 'can_decide_prepaid_case')
LEGACY_REASON = 'Hồ sơ ngoài phạm vi COD đang vận hành; chỉ xem để bảo toàn dữ liệu và đối soát.'
INCIDENT_REASON = ('Tạo, xét duyệt yêu cầu sự cố, đổi lịch và xử lý hoàn tiền chưa được mở. '
                   'Chỉ tra cứu các hồ sơ này; thao tác COD được xác minh riêng.')


def eligible_orders(db, orders):
    ids = {order.id for order in orders if order is not None}
    if not commercial_cod.guarded():
        return ids
    eligible = commercial_cod.allowed_orders(db, ids)
    if ids and settings.payos_limited_live_fulfillment_enabled:
        from sqlalchemy import text
        from app.services import limited_payos

        if limited_payos.verified_database(db):
            order_id = db.scalar(text("SELECT order_id FROM public.limited_live_payos_pilot"))
            if order_id in ids and limited_payos.paid_fulfillment_allowed(db, order_id):
                eligible.add(order_id)
    return eligible


def for_parcel(parcel, user, eligible):
    result = {flag: False for flag in FLAGS}
    result.update(business_write_allowed=False, locked_reason=None, incident_locked_reason=None)
    order = parcel.order if parcel else None
    if user.status != 'ACTIVE' or user.role not in {'SELLER', 'ADMIN'}:
        result['locked_reason'] = 'Tài khoản không có quyền thao tác nghiệp vụ này.'
    elif settings.recovery_mode or settings.demo_read_only:
        result['locked_reason'] = 'Hệ thống đang ở chế độ chỉ xem hoặc bảo trì.'
    elif order is None or order.id not in eligible:
        result['locked_reason'] = LEGACY_REASON
    elif not order.payment:
        result['locked_reason'] = 'Chưa xác minh được phương thức thanh toán của đơn.'
    else:
        result['business_write_allowed'] = True
    if not result['business_write_allowed']:
        return result
    payment = order.payment
    delivery = parcel.delivery
    job = delivery.job if delivery else None
    # These routes are deliberately absent from ProductionWritePolicy's
    # guarded allowlists. Preserve separate COD evidence/settlement rights.
    incident_open = not commercial_cod.guarded()
    result['incident_locked_reason'] = None if incident_open else INCIDENT_REASON
    result['can_request_incident'] = bool(incident_open and job)
    result['can_review_incident'] = bool(incident_open and job and user.role == 'ADMIN')
    result['can_schedule_incident'] = bool(incident_open and job and user.role == 'ADMIN')
    result['can_decide_prepaid_case'] = bool(incident_open and financial_reconciliation.enabled()
                                              and financial_reconciliation.can_review(user))
    routable = bool(delivery and delivery.provider != 'GRABEXPRESS'
                    and delivery.status != ROUTING_REVIEW
                    and not dispatch_cutoff.dispatch_closed(delivery))
    open_parcel = parcel.status in {'PENDING', 'CONFIRMED', 'PREPARING', 'READY'}
    paid_ready = payment.status != 'CANCELLED' and (
        payment.method not in {'PAYOS', 'DEMO'} or payment.status == 'PAID')
    result['can_dispatch'] = bool(user.role == 'ADMIN' and job and routable and open_parcel
                                  and paid_ready and job.status in {'CREATED', 'SEARCHING_DRIVER'})
    result['can_prepare'] = bool(user.role == 'SELLER' and routable and paid_ready
                                 and parcel.status in {'PENDING', 'CONFIRMED', 'PREPARING'})
    result['can_report_cod'] = bool(user.role == 'SELLER' and payment.method == 'COD'
                                    and payment.status != 'CANCELLED' and job and job.status in {
                                        'ARRIVED_AT_SHOP', 'PICKED_UP', 'DRIVER_TO_CUSTOMER',
                                        'ARRIVED_AT_CUSTOMER', 'DELIVERED', 'RETURN_PENDING', 'FAILED'}
                                    and not any(event.event_type == cod.RETURN_PAID for event in job.events))
    result['can_finance_review'] = bool((incident_open or payment.method == 'COD') and financial_reconciliation.enabled()
                                        and financial_reconciliation.can_review(user))
    result['can_reconcile_payos'] = bool(not commercial_cod.guarded() and payment.method == 'PAYOS'
                                          and financial_reconciliation.enabled()
                                          and financial_reconciliation.can_review(user))
    return result


def for_order(order, user, eligible):
    parcels = [for_parcel(parcel, user, eligible) for parcel in order.seller_orders]
    if not parcels:
        return {**{flag: False for flag in FLAGS}, 'business_write_allowed': False,
                'locked_reason': 'Đơn chưa có kiện hàng đủ điều kiện thao tác.'}
    return {**{flag: any(parcel[flag] for parcel in parcels) for flag in (*FLAGS, 'business_write_allowed')},
            'locked_reason': next((parcel['locked_reason'] for parcel in parcels if parcel['locked_reason']), None)}


def mask_locked_incident(payload, operations):
    """Retain evidence and project the same per-action locks as ingress policy."""
    payload['operations'] = operations
    payload['can_request_incident'] = operations['can_request_incident']
    if not operations['business_write_allowed']:
        for key in payload:
            if key.startswith('can_'):
                payload[key] = False
    else:
        if not operations['can_schedule_incident']:
            payload['can_schedule'] = False
            payload['can_prepare_redelivery'] = False
        if not operations['can_decide_prepaid_case']:
            # can_finance_review here controls incident refunds, not the separate
            # COD evidence/settlement capability carried in operations.
            payload['can_finance_review'] = False
            payload['can_prepare_prepaid_cancel'] = False
            payload['can_prepare_failed_refund'] = False
    for request in payload.get('requests', ()):
        if not operations['can_review_incident']:
            for key in request:
                if key.startswith('can_'):
                    request[key] = False
    if not operations['can_decide_prepaid_case']:
        for case in payload.get('prepaid_cases', ()):
            case['can_decide'] = False
    if (not operations['business_write_allowed'] or operations['incident_locked_reason']) and payload.get('refund'):
        payload['refund']['eligible'] = False
    return payload
