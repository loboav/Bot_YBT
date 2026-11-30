from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


# ---------------------------------------------------------------------------
# Admins
# ---------------------------------------------------------------------------
class Admin(Base):
    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # Telegram user_id
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    full_name: Mapped[str] = mapped_column(String(256))
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------
class Worker(Base):
    __tablename__ = "workers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    tag: Mapped[str] = mapped_column(String(64), default="Марафон")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    invite_links: Mapped[list[InviteLink]] = relationship("InviteLink", back_populates="worker")
    subscribers: Mapped[list[Subscriber]] = relationship("Subscriber", back_populates="worker")
    payout_checkpoints: Mapped[list[PayoutCheckpoint]] = relationship("PayoutCheckpoint", back_populates="worker")


# ---------------------------------------------------------------------------
# InviteLinks
# ---------------------------------------------------------------------------
class InviteLink(Base):
    __tablename__ = "invite_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slot_number: Mapped[int] = mapped_column(Integer, unique=True)
    worker_id: Mapped[int] = mapped_column(Integer, ForeignKey("workers.id"), index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    invite_url: Mapped[str] = mapped_column(String(256), unique=True)
    invite_name: Mapped[str] = mapped_column(String(128))
    creates_join_request: Mapped[bool] = mapped_column(Boolean, default=False)
    is_revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    worker: Mapped[Worker] = relationship("Worker", back_populates="invite_links")
    subscribers: Mapped[list[Subscriber]] = relationship("Subscriber", back_populates="invite_link")


# ---------------------------------------------------------------------------
# Subscribers
# ---------------------------------------------------------------------------
class SubscriberStatus(str, enum.Enum):
    joined = "joined"
    left = "left"
    kicked = "kicked"
    pending_request = "pending_request"


class Subscriber(Base):
    __tablename__ = "subscribers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invite_link_id: Mapped[int] = mapped_column(Integer, ForeignKey("invite_links.id"), index=True)
    worker_id: Mapped[int] = mapped_column(Integer, ForeignKey("workers.id"), index=True)
    subscriber_tg_id: Mapped[int] = mapped_column(BigInteger, index=True)
    subscriber_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    subscriber_full_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[SubscriberStatus] = mapped_column(
        Enum(SubscriberStatus), default=SubscriberStatus.joined
    )
    is_unique_global: Mapped[bool] = mapped_column(Boolean, default=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    invite_link: Mapped[InviteLink] = relationship("InviteLink", back_populates="subscribers")
    worker: Mapped[Worker] = relationship("Worker", back_populates="subscribers")


# ---------------------------------------------------------------------------
# PayoutCheckpoints
# ---------------------------------------------------------------------------
class PayoutStatus(str, enum.Enum):
    in_progress = "in_progress"
    ready_for_payout = "ready_for_payout"
    paid = "paid"


class PayoutCheckpoint(Base):
    __tablename__ = "payout_checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    worker_id: Mapped[int] = mapped_column(Integer, ForeignKey("workers.id"), index=True)
    target_count: Mapped[int] = mapped_column(Integer)
    achieved_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[PayoutStatus] = mapped_column(
        Enum(PayoutStatus), default=PayoutStatus.in_progress
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    worker: Mapped[Worker] = relationship("Worker", back_populates="payout_checkpoints")


# ---------------------------------------------------------------------------
# BotSettings — динамические настройки (хранятся в БД, переопределяют .env)
# ---------------------------------------------------------------------------
class BotSettings(Base):
    __tablename__ = "bot_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    value: Mapped[str] = mapped_column(String(256))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
