"""Seller tariff versions and retirement history; no order or financial writer."""
from datetime import date,datetime
from sqlalchemy import Boolean,CheckConstraint,Date,DateTime,ForeignKey,Integer,JSON,LargeBinary,String,UniqueConstraint,func
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base
from app.services.shipping_regions import PROVINCES

REGION_SQL = ','.join("'"+code+"'" for code in PROVINCES)

class ExternalShippingTariff(Base):
    __tablename__ = 'external_shipping_tariffs'
    __table_args__ = (
        UniqueConstraint('actor_id','idempotency_key',name='uq_external_tariff_actor_key'),
        CheckConstraint("carrier IN ('SPX','GHTK','GHN','JT')",name='ck_external_tariff_carrier'),
        CheckConstraint("region_version='VN-19-2025'",name='ck_external_tariff_regions'),
        CheckConstraint(f'origin_code IN ({REGION_SQL}) AND destination_code IN ({REGION_SQL})',name='ck_external_tariff_region_codes'),
        CheckConstraint('ends_at>starts_at AND starts_at>=created_at',name='ck_external_tariff_window'),
        CheckConstraint('included_g BETWEEN 1 AND max_billable_g AND max_billable_g<=100000 AND step_g BETWEEN 1 AND 100000 AND divisor BETWEEN 1000 AND 10000',name='ck_external_tariff_mass'),
        CheckConstraint('base_fee_vnd BETWEEN 0 AND 100000000 AND step_fee_vnd BETWEEN 0 AND 100000000',name='ck_external_tariff_fee'),
        CheckConstraint('eta_min_days BETWEEN 1 AND eta_max_days AND eta_max_days<=30',name='ck_external_tariff_eta'),
        CheckConstraint('max_length_mm BETWEEN 1 AND 5000 AND max_width_mm BETWEEN 1 AND 5000 AND max_height_mm BETWEEN 1 AND 5000',name='ck_external_tariff_dimensions'),
        CheckConstraint('length(reason) BETWEEN 5 AND 1000 AND length(service) BETWEEN 2 AND 32',name='ck_external_tariff_text'),
    )
    id: Mapped[str] = mapped_column(String(32),primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey('shops.id'),index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    carrier: Mapped[str] = mapped_column(String(8))
    service: Mapped[str] = mapped_column(String(32))
    region_version: Mapped[str] = mapped_column(String(20))
    origin_code: Mapped[str] = mapped_column(String(2))
    destination_code: Mapped[str] = mapped_column(String(2))
    included_g: Mapped[int] = mapped_column(Integer)
    step_g: Mapped[int] = mapped_column(Integer)
    max_billable_g: Mapped[int] = mapped_column(Integer)
    divisor: Mapped[int] = mapped_column(Integer)
    max_length_mm: Mapped[int] = mapped_column(Integer)
    max_width_mm: Mapped[int] = mapped_column(Integer)
    max_height_mm: Mapped[int] = mapped_column(Integer)
    base_fee_vnd: Mapped[int] = mapped_column(Integer)
    step_fee_vnd: Mapped[int] = mapped_column(Integer)
    eta_min_days: Mapped[int] = mapped_column(Integer)
    eta_max_days: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    starts_immediately: Mapped[bool] = mapped_column(Boolean,default=False,server_default='false')
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(1000))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    request_fingerprint: Mapped[str] = mapped_column(String(64))

class ExternalTariffRetirement(Base):
    __tablename__ = 'external_tariff_retirements'
    __table_args__ = (
        UniqueConstraint('actor_id','idempotency_key',name='uq_external_retirement_actor_key'),
        CheckConstraint('length(reason) BETWEEN 5 AND 1000',name='ck_external_retirement_reason'),
    )
    tariff_id: Mapped[str] = mapped_column(ForeignKey('external_shipping_tariffs.id'),primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    retired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(1000))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    request_fingerprint: Mapped[str] = mapped_column(String(64))

EXTERNAL_SHIPPING_TABLE_NAMES = {ExternalShippingTariff.__tablename__,ExternalTariffRetirement.__tablename__}

class ExternalShipment(Base):
    __tablename__='external_shipments'
    __table_args__=(CheckConstraint('freight_vnd BETWEEN 0 AND 100000000',name='ck_external_shipment_freight'),
        CheckConstraint('arrives_to>=arrives_from AND arrives_from>dispatch_date',name='ck_external_shipment_dates'))
    parcel_id: Mapped[int] = mapped_column(ForeignKey('seller_orders.id'),primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('orders.id'),index=True)
    tariff_id: Mapped[str] = mapped_column(ForeignKey('external_shipping_tariffs.id'))
    quote_id: Mapped[str] = mapped_column(String(32))
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    freight_vnd: Mapped[int] = mapped_column(Integer)
    dispatch_date: Mapped[date] = mapped_column(Date)
    arrives_from: Mapped[date] = mapped_column(Date)
    arrives_to: Mapped[date] = mapped_column(Date)
    payment_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))

EXTERNAL_SHIPPING_TABLE_NAMES.add(ExternalShipment.__tablename__)

class ExternalShipmentEvent(Base):
    """Carrier reports and the buyer's receipt are different, immutable facts."""
    __tablename__='external_shipment_events'
    __table_args__=(UniqueConstraint('parcel_id','revision',name='uq_external_event_revision'),
        UniqueConstraint('actor_id','idempotency_key',name='uq_external_event_actor_key'))
    id: Mapped[int] = mapped_column(primary_key=True)
    parcel_id: Mapped[int] = mapped_column(ForeignKey('external_shipments.parcel_id'),index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    revision: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    state: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    carrier: Mapped[str|None] = mapped_column(String(8),nullable=True)
    tracking_code: Mapped[str|None] = mapped_column(String(60),nullable=True)
    receipt_json: Mapped[dict|None] = mapped_column(JSON(none_as_null=True),nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(80))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())

EXTERNAL_SHIPPING_TABLE_NAMES.add(ExternalShipmentEvent.__tablename__)

class ExternalDocument(Base):
    """Private, encrypted, metadata-stripped evidence; never public media."""
    __tablename__='external_documents'
    __table_args__=(UniqueConstraint('actor_id','idempotency_key',name='uq_external_document_actor_key'),)
    id: Mapped[str] = mapped_column(String(32),primary_key=True)
    parcel_id: Mapped[int] = mapped_column(ForeignKey('external_shipments.parcel_id'),index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    sha256: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(20))
    byte_size: Mapped[int] = mapped_column(Integer)
    encrypted_content: Mapped[bytes] = mapped_column(LargeBinary)
    idempotency_key: Mapped[str] = mapped_column(String(80))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())

class ExternalClaimEvent(Base):
    """Append-only claim, evidence, inspection and Admin decision on a real parcel."""
    __tablename__='external_claim_events'
    __table_args__=(UniqueConstraint('parcel_id','revision',name='uq_external_claim_revision'),
        UniqueConstraint('actor_id','idempotency_key',name='uq_external_claim_actor_key'))
    id: Mapped[int] = mapped_column(primary_key=True)
    parcel_id: Mapped[int] = mapped_column(ForeignKey('external_shipments.parcel_id'),index=True)
    root_id: Mapped[int|None] = mapped_column(ForeignKey('external_claim_events.id'),nullable=True,index=True)
    dispute_event_id: Mapped[int] = mapped_column(ForeignKey('external_shipment_events.id'))
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    revision: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    details: Mapped[dict] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(String(80))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())

EXTERNAL_SHIPPING_TABLE_NAMES.update({ExternalDocument.__tablename__,ExternalClaimEvent.__tablename__})
