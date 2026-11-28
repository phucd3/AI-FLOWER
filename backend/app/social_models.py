"""Database-owned OAuth transactions and explicitly linked sign-in identities."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class OAuthAttempt(Base):
    __tablename__ = 'academic_oauth_attempts'
    __table_args__ = (
        CheckConstraint("provider IN ('google','facebook')", name='ck_academic_oauth_provider'),
        CheckConstraint('(user_id IS NULL) = (session_digest IS NULL)', name='ck_academic_oauth_link_session'),
    )
    state_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    browser_digest: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(10))
    client_id: Mapped[str] = mapped_column(String(200))
    nonce: Mapped[str] = mapped_column(String(64))
    verifier: Mapped[str] = mapped_column(String(96))
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'))
    session_digest: Mapped[str | None] = mapped_column(String(64))
    registration_terms: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class SocialIdentity(Base):
    __tablename__ = 'academic_social_identities'
    __table_args__ = (
        UniqueConstraint('user_id', 'provider', name='uq_academic_social_user_provider'),
        CheckConstraint("provider IN ('google','facebook')", name='ck_academic_social_provider'),
    )
    provider: Mapped[str] = mapped_column(String(10), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(200))
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


SOCIAL_TABLES = (OAuthAttempt.__table__, SocialIdentity.__table__)
