"""Customer marketing relationships; never a payment or voucher redemption."""
from datetime import datetime
from sqlalchemy import ForeignKey, DateTime, Boolean, func
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class ShopFollow(Base):
    __tablename__ = 'marketplace_shop_follows'
    customer_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey('shops.id'), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class VoucherPublication(Base):
    __tablename__ = 'marketplace_voucher_publications'
    voucher_id: Mapped[int] = mapped_column(ForeignKey('vouchers.id'), primary_key=True)
    followers_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    published_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CustomerVoucher(Base):
    __tablename__ = 'marketplace_customer_vouchers'
    customer_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    voucher_id: Mapped[int] = mapped_column(ForeignKey('marketplace_voucher_publications.voucher_id'), primary_key=True)
    saved_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


COMMUNITY_TABLE_NAMES = {'marketplace_shop_follows','marketplace_voucher_publications','marketplace_customer_vouchers'}
