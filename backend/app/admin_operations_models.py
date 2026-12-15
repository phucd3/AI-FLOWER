"""Append-only account actions and durable, recipient-scoped in-app notices."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, String, Text, UniqueConstraint, event, func, inspect
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.external_shipping_models import ExternalShipmentEvent  # Register notification FK for isolated metadata creation.


class AdminOperationAudit(Base):
    __tablename__ = 'admin_operation_audits'
    __table_args__ = (
        UniqueConstraint('actor_id', 'idempotency_key', name='uq_admin_operation_actor_key'),
        CheckConstraint("action IN ('LOCK','UNLOCK','DISABLE','UPDATE_PROFILE','NOTIFY','LOCATION_CONFIRM','LOCATION_REVIEW','LOCATION_REVOKE','CAPACITY_UPDATE')", name='ck_admin_operation_action'),
        CheckConstraint('length(reason) BETWEEN 5 AND 1000', name='ck_admin_operation_reason'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'), index=True)
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(24))
    subject_type: Mapped[str] = mapped_column(String(32), default='ACCOUNT', server_default='ACCOUNT')
    subject_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reason: Mapped[str] = mapped_column(String(1000))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    payload_fingerprint: Mapped[str] = mapped_column(String(64))
    before_json: Mapped[dict] = mapped_column(JSON)
    after_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class OperationNotification(Base):
    __tablename__ = 'operation_notifications'
    __table_args__ = (
        UniqueConstraint('audit_id', 'recipient_id', name='uq_operation_notification_recipient'),
        UniqueConstraint('external_event_id', 'recipient_id', name='uq_operation_notification_external'),
        UniqueConstraint('external_claim_event_id', 'recipient_id', name='uq_operation_notification_claim'),
        CheckConstraint('length(title) BETWEEN 2 AND 160', name='ck_operation_notification_title'),
        CheckConstraint('length(body) BETWEEN 5 AND 1000', name='ck_operation_notification_body'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int|None] = mapped_column(ForeignKey('admin_operation_audits.id', ondelete='RESTRICT'), nullable=True,index=True)
    external_event_id: Mapped[int|None] = mapped_column(ForeignKey('external_shipment_events.id', ondelete='RESTRICT'),nullable=True)
    external_claim_event_id: Mapped[int|None] = mapped_column(ForeignKey('external_claim_events.id', ondelete='RESTRICT'),nullable=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'), index=True)
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


def _immutable(*_args):
    raise ValueError('Operation audit/history is append-only')


event.listen(AdminOperationAudit, 'before_update', _immutable)
event.listen(AdminOperationAudit, 'before_delete', _immutable)
event.listen(OperationNotification, 'before_delete', _immutable)


@event.listens_for(OperationNotification, 'before_update')
def _notification_read_only(_mapper, _connection, row):
    state = inspect(row)
    if any(attribute.history.has_changes() for attribute in state.attrs if attribute.key != 'read_at'):
        _immutable()
    history = state.attrs.read_at.history
    if history.has_changes() and (row.read_at is None or any(value is not None for value in history.deleted)):
        _immutable()


ADMIN_OPERATIONS_TABLES = (AdminOperationAudit.__table__, OperationNotification.__table__)
ADMIN_OPERATIONS_TABLE_NAMES = {table.name for table in ADMIN_OPERATIONS_TABLES}
