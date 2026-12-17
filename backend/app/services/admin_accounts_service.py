"""Account lifecycle and in-app communication; never money or role mutation."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, exists, func, or_, select, text

from app.admin_operations_models import AdminOperationAudit, OperationNotification
from app.config import settings
from app.models import (CustomerAddress, Delivery, DeliveryEvent, DeliveryJob, DriverProfile, FinancialCase,
                        Order, Payment, Seller, SellerOrder, SellerWithdrawal, Shop, User, Wallet)
from app.onboarding_models import Onboarding


ROLES = ('CUSTOMER', 'SELLER', 'DRIVER')
TERMINAL_PARCELS = ('DELIVERED', 'CANCELLED')
TERMINAL_JOBS = ('DELIVERED', 'CANCELLED', 'FAILED', 'EXPIRED')


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def require_admin(actor):
    if actor.role != 'ADMIN' or actor.status != 'ACTIVE':
        raise HTTPException(403, 'Chỉ quản trị viên đang hoạt động được thực hiện thao tác này.')


def require_writable():
    if settings.recovery_mode or settings.demo_read_only:
        raise HTTPException(503, 'Hệ thống đang bảo trì hoặc chỉ cho phép xem.')
    if settings.commercial_live and settings.commercial_operational_guard_enabled:
        raise HTTPException(403, 'Thao tác quản trị này chưa được phê duyệt mở trên môi trường đang vận hành.')


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str).encode()).hexdigest()


def account_view(user):
    # Raw session_version is deliberately not exposed to the client.
    revision = fingerprint([user.id, user.full_name, user.email, user.role, user.status, user.session_version])
    return dict(id=user.id, full_name=user.full_name, email=user.email, role=user.role,
                status=user.status, created_at=user.created_at.isoformat() if user.created_at else None,
                revision=revision, manageable=user.role in ROLES)


def append_operation_audit(db, actor_id, action, subject_type, subject_id, reason, before, after, idempotency_key=None):
    """Reuse the journal for location attestation; caller owns the transaction."""
    actor = db.get(User, actor_id)
    if not actor or actor.status != 'ACTIVE': raise HTTPException(403, 'Tài khoản không được ghi nhận thao tác này.')
    if action not in ('LOCATION_CONFIRM', 'LOCATION_REVIEW', 'LOCATION_REVOKE','CAPACITY_UPDATE'):
        raise ValueError('Use the account or notification service for this action')
    if action=='CAPACITY_UPDATE' and subject_type!='VARIANT_DAY': raise ValueError('Capacity audit requires a variant/day subject')
    if subject_type == 'VARIANT_DAY' and action=='CAPACITY_UPDATE':
        from app.models import Product,ProductVariant
        variant_id=int(str(subject_id).split(':',1)[0])
        location=db.scalar(select(ProductVariant).where(ProductVariant.id==variant_id))
        owner=db.scalar(select(Seller.user_id).join(Shop,Shop.seller_id==Seller.id).join(Product,Product.shop_id==Shop.id).where(Product.id==location.product_id)) if location else None
    elif subject_type == 'SHOP':
        location = db.get(Shop, int(subject_id))
        owner = db.get(Seller, location.seller_id).user_id if location else None
    elif subject_type == 'CUSTOMER_ADDRESS':
        location = db.get(CustomerAddress, int(subject_id))
        owner = location.customer_id if location else None
    else: raise ValueError('Unsupported location subject')
    if not location or owner is None: raise HTTPException(404, 'Không tìm thấy địa chỉ.')
    if action in ('LOCATION_CONFIRM','CAPACITY_UPDATE'):
        if actor.id != owner or actor.role not in (('SELLER',) if action=='CAPACITY_UPDATE' else ('CUSTOMER','SELLER')):
            raise HTTPException(403, 'Chỉ chủ sở hữu được xác nhận địa chỉ.')
    else: require_admin(actor)
    if settings.recovery_mode or settings.demo_read_only: raise HTTPException(503, 'Hệ thống đang chỉ xem hoặc bảo trì.')
    key = idempotency_key or 'location:' + uuid4().hex
    digest = fingerprint(dict(action=action, subject_type=subject_type, subject_id=str(subject_id),
                              reason=reason, before=before, after=after))
    prior = _prior(db, actor.id, key, digest)
    if prior: return prior
    row = AdminOperationAudit(actor_id=actor.id, target_user_id=owner, action=action,
        subject_type=subject_type, subject_id=str(subject_id), reason=reason,
        idempotency_key=key, payload_fingerprint=digest, before_json=before, after_json=after)
    db.add(row);db.flush()
    return row


def list_accounts(db, actor, *, query='', role=None, status=None, page=1, page_size=25):
    require_admin(actor)
    clauses = []
    if role: clauses.append(User.role == role)
    if status: clauses.append(User.status == status)
    if query:
        value = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        clauses.append(or_(User.full_name.ilike(value, escape='\\'), User.email.ilike(value, escape='\\')))
    total = db.scalar(select(func.count()).select_from(User).where(*clauses))
    rows = db.scalars(select(User).where(*clauses).order_by(User.id).offset((page - 1) * page_size).limit(page_size)).all()
    return dict(items=[account_view(row) for row in rows], total=total, page=page, page_size=page_size)


def detail(db, actor, user_id):
    require_admin(actor)
    user = db.get(User, user_id)
    if not user: raise HTTPException(404, 'Không tìm thấy tài khoản.')
    history = db.scalars(select(AdminOperationAudit).where(AdminOperationAudit.target_user_id == user.id)
                         .order_by(AdminOperationAudit.id.desc()).limit(50)).all()
    return dict(account_view(user), activity=[dict(id=row.id, actor_id=row.actor_id, action=row.action,
                reason=row.reason, before=row.before_json.get('account'), after=row.after_json.get('account'),
                created_at=row.created_at) for row in history],
                activity_scope='Các thao tác quản trị tài khoản được ghi nhận trong hệ thống này.')


def _lock_actor(db, actor):
    authenticated=(actor.role,actor.status,actor.session_version)
    locked = db.scalar(select(User).where(User.id == actor.id).with_for_update(key_share=True).execution_options(populate_existing=True))
    if not locked: raise HTTPException(403, 'Phiên quản trị không còn hợp lệ.')
    if (locked.role,locked.status,locked.session_version)!=authenticated:
        raise HTTPException(401, 'Phiên quản trị đã thay đổi. Hãy đăng nhập lại trước khi thao tác.')
    require_admin(locked)
    return locked


def _prior(db, actor_id, key, digest):
    row = db.scalar(select(AdminOperationAudit).where(AdminOperationAudit.actor_id == actor_id,
                                                    AdminOperationAudit.idempotency_key == key))
    if row and row.payload_fingerprint != digest:
        raise HTTPException(409, 'Khóa yêu cầu đã được dùng với nội dung khác.')
    return row


def _rate(db, actor_id, *, notifications=False):
    cutoff = now() - timedelta(seconds=60)
    clause = AdminOperationAudit.action == 'NOTIFY' if notifications else AdminOperationAudit.action != 'NOTIFY'
    count = db.scalar(select(func.count()).select_from(AdminOperationAudit).where(
        AdminOperationAudit.actor_id == actor_id, AdminOperationAudit.created_at >= cutoff, clause))
    if count >= (5 if notifications else 20):
        raise HTTPException(429, 'Thao tác quá nhanh. Vui lòng chờ một phút.', headers={'Retry-After': '60'})


def _driver_cash_pending(db, driver_id):
    events = db.scalars(select(DeliveryEvent).join(DeliveryJob, DeliveryJob.id == DeliveryEvent.delivery_job_id)
                        .where(DeliveryJob.driver_id == driver_id).order_by(DeliveryEvent.id)).all()
    jobs = {}
    for event in events: jobs.setdefault(event.delivery_job_id, []).append(event)
    for rows in jobs.values():
        advances = [e for e in rows if e.event_type in ('COD_DRIVER_ADVANCE', 'COD_SELLER_ADVANCE_RECEIPT')
                    and (e.metadata_json or {}).get('outcome') == 'COLLECTED']
        if advances and not any(e.event_type in ('COD_ADVANCE_RETURN_RECEIVED', 'COD_ADMIN_ADVANCE_REIMBURSED') for e in rows):
            return True
        collections = [e for e in rows if e.event_type == 'COD_COLLECTION_REPORTED'
                       and (e.metadata_json or {}).get('kind') == 'DRIVER_COLLECTION']
        if collections:
            latest = collections[-1]
            if not any(e.event_type == 'COD_COLLECTION_REVIEWED'
                       and str((e.metadata_json or {}).get('report_event_id')) == str(latest.id)
                       and (e.metadata_json or {}).get('approved') is True for e in rows):
                return True
    return False


def _active_obligations(db, user):
    if user.role == 'CUSTOMER':
        return db.scalar(select(Order.id).where(Order.customer_id == user.id,
            ~Order.status.in_(('DELIVERED', 'CANCELLED'))).limit(1)) is not None
    if user.role == 'SELLER':
        seller = db.scalar(select(Seller).where(Seller.user_id == user.id).with_for_update(key_share=True))
        if not seller: return True
        if db.scalar(select(SellerOrder.id).where(SellerOrder.seller_id == seller.id,
                ~SellerOrder.status.in_(TERMINAL_PARCELS)).limit(1)) is not None: return True
        if db.scalar(select(SellerWithdrawal.id).join(Wallet, Wallet.id == SellerWithdrawal.wallet_id).where(Wallet.user_id == user.id,
                SellerWithdrawal.status.in_(('PENDING','APPROVED','PROCESSING'))).limit(1)) is not None: return True
        return db.scalar(select(FinancialCase.id).join(SellerOrder, SellerOrder.id == FinancialCase.parcel_id).where(
            SellerOrder.seller_id == seller.id, FinancialCase.status == 'PENDING').limit(1)) is not None
    if user.role == 'DRIVER':
        driver = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id).with_for_update())
        if not driver: return True
        if db.scalar(select(DeliveryJob.id).where(DeliveryJob.driver_id == driver.id,
                ~DeliveryJob.status.in_(TERMINAL_JOBS)).limit(1)) is not None: return True
        if _driver_cash_pending(db, driver.id): return True
        if db.get_bind().dialect.name == 'postgresql':
            table_exists = db.scalar(text("SELECT to_regclass('public.driver_withdrawals') IS NOT NULL"))
            if not table_exists: raise HTTPException(409, 'Chưa đủ dữ liệu để kiểm tra nghĩa vụ tài xế.')
            return bool(db.scalar(text("SELECT EXISTS(SELECT 1 FROM public.driver_withdrawals WHERE driver_id=:id AND status IN ('PENDING','APPROVED','PROCESSING'))"), {'id': driver.id}))
    return False


def _approved_for_unlock(db, user):
    onboarding = db.get(Onboarding, user.id)
    if onboarding and onboarding.status != 'APPROVED': return False
    if user.role == 'SELLER':
        seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
        return bool(seller and seller.verification_status == 'VERIFIED')
    if user.role == 'DRIVER':
        return db.scalar(select(DriverProfile.id).where(DriverProfile.user_id == user.id)) is not None
    return user.role == 'CUSTOMER'


def account_action(db, actor, user_id, payload):
    require_admin(actor);require_writable()
    actor = _lock_actor(db, actor)
    digest = fingerprint(dict(target=user_id, **payload.model_dump()))
    prior = _prior(db, actor.id, payload.idempotency_key, digest)
    if prior: return prior.after_json['account']
    _rate(db, actor.id)
    # Status/session/name are non-key changes. NO KEY UPDATE still serializes
    # lifecycle requests, without blocking an in-flight event's actor-user FK
    # while this transaction waits for the Driver/Shop owned by that event.
    user = db.scalar(select(User).where(User.id == user_id).with_for_update(key_share=True).execution_options(populate_existing=True))
    if not user: raise HTTPException(404, 'Không tìm thấy tài khoản.')
    if user.role not in ROLES: raise HTTPException(403, 'Không được thay đổi tài khoản Admin hoặc phân quyền.')
    before = account_view(user)
    if before['revision'] != payload.expected_revision:
        raise HTTPException(409, 'Tài khoản đã thay đổi. Hãy tải lại hồ sơ trước khi thao tác.')
    action = payload.action
    metadata = {}
    if action == 'UPDATE_PROFILE':
        user.full_name = payload.full_name
        driver = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id).with_for_update()) if user.role == 'DRIVER' else None
        if driver: driver.full_name = payload.full_name
    elif action in ('LOCK','DISABLE'):
        if user.status != 'ACTIVE': raise HTTPException(409, 'Chỉ khóa hoặc vô hiệu hóa tài khoản đang hoạt động.')
        shops=[]
        if user.role == 'SELLER':
            seller = db.scalar(select(Seller).where(Seller.user_id == user.id).with_for_update(key_share=True))
            if not seller: raise HTTPException(409, 'Chưa đủ hồ sơ để kiểm tra nghĩa vụ người bán.')
            # Checkout also locks Shop before validating availability/committing
            # an order. Recheck obligations only after waiting for those locks.
            shops = db.scalars(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id).with_for_update()).all()
        if _active_obligations(db, user):
            raise HTTPException(409, 'Tài khoản còn đơn hoặc nghĩa vụ chưa xử lý. Hoàn tất bàn giao/đối soát trước khi khóa.')
        if user.role == 'SELLER':
            metadata['shop_statuses'] = {str(shop.id): shop.status for shop in shops}
            for shop in shops:
                if shop.status == 'ACTIVE': shop.status = 'INACTIVE'
        if user.role == 'DRIVER':
            driver = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id).with_for_update())
            driver.status = 'SUSPENDED'
        user.status = 'LOCKED' if action == 'LOCK' else 'DISABLED'
        user.session_version = uuid4().hex
    elif action == 'UNLOCK':
        last = db.scalar(select(AdminOperationAudit).where(AdminOperationAudit.target_user_id == user.id,
            AdminOperationAudit.action.in_(('LOCK','DISABLE','UNLOCK'))).order_by(AdminOperationAudit.id.desc()).limit(1))
        if (user.status not in ('LOCKED','DISABLED') or not last or last.action not in ('LOCK','DISABLE')
                or not _approved_for_unlock(db, user)):
            raise HTTPException(409, 'Không thể bỏ qua quy trình xét duyệt hoặc mở lại một khóa không thuộc quy trình quản trị này.')
        if user.role == 'SELLER':
            seller = db.scalar(select(Seller).where(Seller.user_id == user.id).with_for_update())
            shops = db.scalars(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id).with_for_update()).all()
            original = last.before_json.get('operational_state', {}).get('shop_statuses', {})
            for shop in shops:
                if original.get(str(shop.id)) == 'ACTIVE' and shop.status == 'INACTIVE': shop.status = 'ACTIVE'
        if user.role == 'DRIVER':
            driver = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id).with_for_update())
            driver.status = 'OFFLINE'
        user.status = 'ACTIVE';user.session_version = uuid4().hex
    after = account_view(user)
    db.add(AdminOperationAudit(actor_id=actor.id, target_user_id=user.id, action=action, reason=payload.reason,
        subject_type='ACCOUNT', subject_id=str(user.id),
        idempotency_key=payload.idempotency_key, payload_fingerprint=digest,
        before_json=dict(account=before, operational_state=metadata), after_json=dict(account=after)))
    db.commit()
    return after


def send_notifications(db, actor, payload):
    require_admin(actor);require_writable();actor = _lock_actor(db, actor)
    digest = fingerprint(payload.model_dump())
    prior = _prior(db, actor.id, payload.idempotency_key, digest)
    if prior: return prior.after_json
    _rate(db, actor.id, notifications=True)
    query = select(User).where(User.role.in_(ROLES), User.status == 'ACTIVE')
    if payload.role:
        query = query.where(User.role == payload.role)
    else:
        query = query.where(User.id.in_(payload.recipient_ids))
    recipients = db.scalars(query.order_by(User.id).limit(101).with_for_update(read=True)).all()
    if len(recipients) > 100: raise HTTPException(422, 'Nhóm vượt 100 tài khoản. Hãy chọn nhóm nhỏ hơn.')
    if not recipients or not payload.role and {u.id for u in recipients} != set(payload.recipient_ids):
        raise HTTPException(422, 'Nhóm nhận phải gồm tài khoản Customer/Seller/Driver đang hoạt động.')
    row = AdminOperationAudit(actor_id=actor.id, action='NOTIFY', reason=payload.reason,
        subject_type='NOTIFICATION_BATCH', subject_id=payload.idempotency_key,
        idempotency_key=payload.idempotency_key, payload_fingerprint=digest,
        before_json={}, after_json=dict(recipient_ids=[u.id for u in recipients], count=len(recipients), channel='IN_APP'))
    db.add(row);db.flush()
    for recipient in recipients:
        db.add(OperationNotification(audit_id=row.id, recipient_id=recipient.id, title=payload.title, body=payload.body))
    db.commit()
    return row.after_json


def notifications(db, user, *, page=1, page_size=25):
    clause = OperationNotification.recipient_id == user.id
    rows = db.scalars(select(OperationNotification).where(clause).order_by(OperationNotification.id.desc())
        .offset((page-1)*page_size).limit(page_size)).all()
    return dict(items=[dict(id=r.id, title=r.title, body=r.body, created_at=r.created_at, read_at=r.read_at) for r in rows],
        total=db.scalar(select(func.count()).select_from(OperationNotification).where(clause)),
        unread=db.scalar(select(func.count()).select_from(OperationNotification).where(clause, OperationNotification.read_at.is_(None))),
        page=page, page_size=page_size)


def mark_read(db, user, notification_id):
    require_writable()
    row = db.scalar(select(OperationNotification).where(OperationNotification.id == notification_id,
        OperationNotification.recipient_id == user.id).with_for_update().execution_options(populate_existing=True))
    if not row: raise HTTPException(404, 'Không tìm thấy thông báo.')
    if row.read_at is None:
        row.read_at = now();db.commit()
    return dict(id=row.id, read_at=row.read_at)


def _external_operation_state(db):
    """One read-only relation per parcel, using current protected claim closure.

    Old schemas keep their existing internal inbox. An unqualified/missing claim
    closure never suppresses a lifecycle incident. No event history is loaded per
    row and no Seller report is treated as customer receipt or financial proof.
    """
    if db.get_bind().dialect.name!='postgresql':return None
    ready=db.execute(text("SELECT to_regclass('public.external_shipment_events') IS NOT NULL, "
        "to_regclass('public.external_claim_events') IS NOT NULL AND to_regprocedure('public.external_claim_root_closed(integer)') IS NOT NULL")).one()
    if not ready[0]:return None
    from sqlalchemy import Integer,String,Boolean
    unresolved="""EXISTS(SELECT FROM public.external_claim_events r WHERE r.parcel_id=e.parcel_id AND r.action='OPEN'
        AND NOT public.external_claim_root_closed(r.id)) OR EXISTS(SELECT FROM public.external_shipment_events d
        WHERE d.parcel_id=e.parcel_id AND d.action='DISPUTE' AND NOT EXISTS(
            SELECT FROM public.external_claim_events r WHERE r.dispute_event_id=d.id AND r.action='OPEN'))""" if ready[1] else 'true'
    return text("""WITH ranked AS (SELECT parcel_id,state,row_number() OVER(PARTITION BY parcel_id ORDER BY revision DESC,id DESC) AS n
        FROM public.external_shipment_events)
        SELECT e.parcel_id,e.state, (e.state IN ('DELIVERY_FAILED','RETURN_REPORTED') OR
            (e.state='DISPUTED' AND ("""+unresolved+"""))) AS attention FROM ranked e WHERE n=1""").columns(
                parcel_id=Integer,state=String,attention=Boolean).subquery('external_operation_state')


def operations_inbox(db, actor, *, page=1, page_size=25):
    """Include pre-job parcels; missing historical SLA is explicitly unknown."""
    require_admin(actor)
    external_state=_external_operation_state(db)
    external_attention=and_(SellerOrder.fulfillment_method=='EXTERNAL',external_state.c.attention.is_(True)) if external_state is not None else False
    clauses = [or_(external_attention,SellerOrder.status.in_(('PENDING','CONFIRMED','PREPARING','READY','FAILED')),
        Payment.id.is_(None), and_(Payment.status == 'PAID', Order.payment_status != 'PAID'),
        DeliveryJob.status.in_(('FAILED','RETURN_PENDING','SEARCHING_DRIVER')))]
    base = select(SellerOrder, Order, Payment, Shop, Delivery, DeliveryJob).join(Order, Order.id == SellerOrder.order_id)
    base = base.join(Shop, Shop.id == SellerOrder.shop_id).outerjoin(Payment, Payment.order_id == Order.id)
    base = base.outerjoin(Delivery, Delivery.seller_order_id == SellerOrder.id).outerjoin(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
    if external_state is not None:
        base=base.outerjoin(external_state,external_state.c.parcel_id==SellerOrder.id).add_columns(external_state.c.state,external_state.c.attention)
    total = db.scalar(select(func.count()).select_from(base.where(*clauses).subquery()))
    rows = db.execute(base.where(*clauses).order_by(Order.created_at, SellerOrder.id).offset((page-1)*page_size).limit(page_size)).all()
    items = []
    for row in rows:
        parcel,order,payment,shop,delivery,job=row[:6]
        state,attention=row[6:] if external_state is not None else (None,False)
        from app.services.merchant_sla import projection
        deadline_state = projection(parcel,now())
        flags = []
        if attention and parcel.fulfillment_method=='EXTERNAL':
            flags.append({'DELIVERY_FAILED':'EXTERNAL_DELIVERY_FAILED','RETURN_REPORTED':'EXTERNAL_RETURN_REPORTED','DISPUTED':'EXTERNAL_DISPUTED'}[state])
        if deadline_state['deadline_kind']=='CONFIRMATION' or (parcel.status == 'PENDING' and deadline_state['due_status']!='AWAITING_PAYMENT'): flags.append('CONFIRMATION_PENDING')
        elif parcel.status in ('CONFIRMED','PREPARING'): flags.append('PREPARATION_PENDING')
        if payment is None or payment.status == 'PAID' and order.payment_status != 'PAID': flags.append('PAYMENT_REVIEW')
        if job and job.status == 'SEARCHING_DRIVER': flags.append('NO_DRIVER')
        if job and job.status in ('FAILED','RETURN_PENDING') or parcel.status == 'FAILED': flags.append('DELIVERY_FAILED')
        items.append(dict(parcel_id=parcel.id, order_id=order.id, order_code=order.order_code or f'#{order.id}',
            shop=shop.name, customer_id=order.customer_id, parcel_status=parcel.status,
            job_id=job.id if job else None, job_status=job.status if job else None,
            flags=flags, **deadline_state, has_job=bool(job),
            external_state=state if parcel.fulfillment_method=='EXTERNAL' else None,
            available_action='EXTERNAL_CLAIM_WORKSPACE' if attention and parcel.fulfillment_method=='EXTERNAL' else 'EXISTING_INCIDENT_WORKSPACE' if job else 'VIEW_AND_NOTIFY',
            operations_policy=parcel.operations_policy))
    return dict(items=items, total=total, page=page, page_size=page_size)
