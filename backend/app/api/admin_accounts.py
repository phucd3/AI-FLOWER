"""Explicit, audited account management. No role, balance or financial edit API."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.contact_validation import person_name
from app.database import get_db
from app.models import User
from app.services import admin_accounts_service as service, finance_approval

router = APIRouter()
Name = Annotated[str, BeforeValidator(person_name)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]
Key = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_.:-]{12,80}$')]
Role = Literal['CUSTOMER', 'SELLER', 'DRIVER']
Status = Literal['ACTIVE', 'LOCKED', 'DISABLED', 'PENDING_REVIEW']


class ActionIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    action: Literal['LOCK', 'UNLOCK', 'DISABLE', 'UPDATE_PROFILE']
    reason: Reason
    expected_revision: str = Field(pattern=r'^[0-9a-f]{64}$')
    idempotency_key: Key
    full_name: Name | None = None

    @model_validator(mode='after')
    def fields_for_action(self):
        if (self.action == 'UPDATE_PROFILE') != (self.full_name is not None):
            raise ValueError('Chỉ cập nhật hồ sơ mới nhận trường họ tên và phải có họ tên hợp lệ.')
        return self


class NotificationIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    recipient_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(default_factory=list, max_length=100)
    role: Role | None = None
    title: str = Field(min_length=2, max_length=160)
    body: str = Field(min_length=5, max_length=1000)
    reason: Reason
    idempotency_key: Key

    @model_validator(mode='after')
    def audience(self):
        if bool(self.recipient_ids) == bool(self.role):
            raise ValueError('Chọn một nhóm vai trò hoặc danh sách tài khoản nhận.')
        if len(set(self.recipient_ids)) != len(self.recipient_ids):
            raise ValueError('Danh sách tài khoản nhận không được trùng.')
        if any(ord(c) < 32 and c not in '\n\t' for c in self.title + self.body + self.reason):
            raise ValueError('Nội dung không được chứa ký tự điều khiển.')
        return self


def admin(user: User = Depends(current_user)):
    service.require_admin(user)
    if settings.academic_demo:
        raise HTTPException(404, 'Môi trường này chưa hỗ trợ quản trị tài khoản mở rộng.')
    return user


@router.get('/admin/accounts')
def accounts(response: Response, q: Annotated[str, Query(max_length=120)] = '',
             role: Role | None = None, status: Status | None = None,
             page: Annotated[int, Query(ge=1, le=100000)] = 1,
             page_size: Annotated[int, Query(ge=1, le=100)] = 25,
             user: User = Depends(admin), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return service.list_accounts(db, user, query=q.strip(), role=role, status=status, page=page, page_size=page_size)


@router.get('/admin/accounts/{user_id}')
def account_detail(user_id: int, response: Response, user: User = Depends(admin), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return service.detail(db, user, user_id)


@router.post('/admin/accounts/{user_id}/actions', dependencies=[Depends(finance_approval.confirm_sensitive)])
def account_action(user_id: int, payload: ActionIn, user: User = Depends(admin), db: Session = Depends(get_db)):
    return service.account_action(db, user, user_id, payload)


@router.post('/admin/notifications', dependencies=[Depends(finance_approval.confirm_sensitive)])
def notify(payload: NotificationIn, user: User = Depends(admin), db: Session = Depends(get_db)):
    return service.send_notifications(db, user, payload)


@router.get('/notifications/inbox')
def inbox(response: Response, page: Annotated[int, Query(ge=1, le=100000)] = 1,
          page_size: Annotated[int, Query(ge=1, le=100)] = 25,
          user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    if settings.academic_demo:
        return dict(items=[], total=0, unread=0, page=page, page_size=page_size, available=False)
    return service.notifications(db, user, page=page, page_size=page_size)


@router.post('/notifications/inbox/{notification_id}/read')
def read_notification(notification_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if settings.academic_demo: raise HTTPException(404, 'Không tìm thấy thông báo.')
    return service.mark_read(db, user, notification_id)


@router.get('/admin/operations/inbox')
def operation_inbox(response: Response, page: Annotated[int, Query(ge=1, le=100000)] = 1,
                    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
                    user: User = Depends(admin), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return service.operations_inbox(db, user, page=page, page_size=page_size)
