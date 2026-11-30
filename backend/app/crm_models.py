"""Supplemental CRM records. Core identity, commerce, chat, reviews and vouchers
remain in their existing tables; these models hold CRM-only preferences/audits.
"""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class CRMCustomerProfile(Base):
    __tablename__ = "crm_customer_profiles"
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    preferred_flowers: Mapped[list] = mapped_column(JSON, default=list)
    preferred_colors: Mapped[list] = mapped_column(JSON, default=list)
    budget_min_vnd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    budget_max_vnd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    special_occasions: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CRMMarketingConsentEvent(Base):
    __tablename__ = "crm_marketing_consent_events"
    __table_args__ = (
        UniqueConstraint("customer_id", "channel", "idempotency_key", name="uq_crm_consent_idempotency"),
        CheckConstraint("channel IN ('EMAIL','SMS','PUSH')", name="ck_crm_consent_channel"),
        CheckConstraint("decision IN ('GRANTED','REVOKED')", name="ck_crm_consent_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(10))
    decision: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(40))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class CRMPolicyVersion(Base):
    __tablename__ = "crm_policy_versions"
    __table_args__ = (
        UniqueConstraint("policy_type", "version", name="uq_crm_policy_version"),
        CheckConstraint("policy_type IN ('RFM','LOYALTY','SUPPORT')", name="ck_crm_policy_type"),
        CheckConstraint("status IN ('DRAFT','APPROVED','RETIRED')", name="ck_crm_policy_status"),
        CheckConstraint(
            "(status = 'DRAFT' AND approved_by IS NULL AND approved_at IS NULL) "
            "OR (status IN ('APPROVED', 'RETIRED') AND approved_by IS NOT NULL AND approved_at IS NOT NULL) "
            "OR (status = 'RETIRED' AND approved_by IS NULL AND approved_at IS NULL)",
            name="ck_crm_policy_approval",
        ),
        Index("uq_crm_policy_one_active", "policy_type", unique=True,
              postgresql_where=text("status = 'APPROVED'"), sqlite_where=text("status = 'APPROVED'")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    policy_type: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="DRAFT", index=True)
    policy_json: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CRMLoyaltyLedger(Base):
    __tablename__ = "crm_loyalty_ledger"
    __table_args__ = (
        UniqueConstraint("source_ref", name="uq_crm_loyalty_source"),
        CheckConstraint("entry_type IN ('EARN','REDEEM','EXPIRE','REVERSAL','ADJUSTMENT')", name="ck_crm_loyalty_type"),
        CheckConstraint("points_delta <> 0", name="ck_crm_loyalty_nonzero"),
        CheckConstraint("points_balance_after >= 0", name="ck_crm_loyalty_nonnegative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    entry_type: Mapped[str] = mapped_column(String(12))
    points_delta: Mapped[int] = mapped_column(Integer)
    points_balance_after: Mapped[int] = mapped_column(Integer)
    source_ref: Mapped[str] = mapped_column(String(120))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    reverses_entry_id: Mapped[int | None] = mapped_column(ForeignKey("crm_loyalty_ledger.id"), nullable=True, unique=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class CRMSupportTicket(Base):
    __tablename__ = "crm_support_tickets"
    __table_args__ = (
        CheckConstraint("priority IN ('LOW','NORMAL','HIGH','URGENT')", name="ck_crm_ticket_priority"),
        CheckConstraint("status IN ('OPEN','IN_PROGRESS','WAITING_CUSTOMER','RESOLVED','CLOSED')", name="ck_crm_ticket_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    parcel_id: Mapped[int | None] = mapped_column(ForeignKey("seller_orders.id"), nullable=True, index=True)
    category: Mapped[str] = mapped_column(String(40))
    priority: Mapped[str] = mapped_column(String(10), default="NORMAL")
    status: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)
    subject: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text())
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CRMSupportTicketEvent(Base):
    __tablename__ = "crm_support_ticket_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("crm_support_tickets.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text())
    evidence_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class CRMCampaign(Base):
    __tablename__ = "crm_campaigns"
    __table_args__ = (
        CheckConstraint("scope IN ('PLATFORM','SHOP')", name="ck_crm_campaign_scope"),
        CheckConstraint("status IN ('DRAFT','APPROVED','PAUSED','CANCELLED')", name="ck_crm_campaign_status"),
        CheckConstraint("budget_vnd >= 0", name="ck_crm_campaign_budget"),
        CheckConstraint(
            "(status = 'DRAFT' AND approved_by IS NULL AND approved_at IS NULL) "
            "OR (status IN ('APPROVED', 'PAUSED') AND approved_by IS NOT NULL AND approved_at IS NOT NULL) "
            "OR (status = 'CANCELLED' AND ((approved_by IS NULL) = (approved_at IS NULL)))",
            name="ck_crm_campaign_approval",
        ),
        CheckConstraint("(status = 'PAUSED') = (paused_at IS NOT NULL)", name="ck_crm_campaign_pause"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    scope: Mapped[str] = mapped_column(String(12))
    shop_id: Mapped[int | None] = mapped_column(ForeignKey("shops.id"), nullable=True, index=True)
    voucher_id: Mapped[int | None] = mapped_column(ForeignKey("vouchers.id"), nullable=True, index=True)
    target_segment: Mapped[str] = mapped_column(String(20))
    budget_vnd: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    funded_by: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(12), default="DRAFT", index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
