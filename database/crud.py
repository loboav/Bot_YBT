from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from config import settings
from database.models import (
    Admin,
    InviteLink,
    PayoutCheckpoint,
    PayoutStatus,
    Subscriber,
    SubscriberStatus,
    Worker,
)


# ============================================================
# Admin CRUD
# ============================================================
async def get_admin(session: AsyncSession, telegram_id: int) -> Optional[Admin]:
    result = await session.execute(select(Admin).where(Admin.id == telegram_id))
    return result.scalar_one_or_none()


async def upsert_admin(
    session: AsyncSession,
    telegram_id: int,
    username: str | None,
    full_name: str,
) -> Admin:
    admin = await get_admin(session, telegram_id)
    if not admin:
        admin = Admin(id=telegram_id, username=username, full_name=full_name)
        session.add(admin)
        await session.commit()
        await session.refresh(admin)
    else:
        admin.username = username
        admin.full_name = full_name
        await session.commit()
    return admin


# ============================================================
# Worker CRUD
# ============================================================
async def get_worker_by_telegram_id(session: AsyncSession, telegram_id: int) -> Optional[Worker]:
    result = await session.execute(
        select(Worker).where(Worker.telegram_id == telegram_id, Worker.is_active.is_(True))
    )
    return result.scalar_one_or_none()


async def get_worker_by_username(session: AsyncSession, username: str) -> Optional[Worker]:
    clean = username.lstrip("@").lower()
    result = await session.execute(
        select(Worker).where(func.lower(Worker.username) == clean, Worker.is_active.is_(True))
    )
    return result.scalar_one_or_none()


async def get_all_workers(session: AsyncSession) -> List[Worker]:
    result = await session.execute(
        select(Worker).where(Worker.is_active.is_(True)).order_by(Worker.id)
    )
    return list(result.scalars().all())


async def create_worker(
    session: AsyncSession,
    display_name: str,
    username: str | None = None,
    telegram_id: int | None = None,
    tag: str = "Марафон",
) -> Worker:
    worker = Worker(
        display_name=display_name,
        username=username.lstrip("@") if username else None,
        telegram_id=telegram_id,
        tag=tag,
    )
    session.add(worker)
    await session.commit()
    await session.refresh(worker)
    return worker


async def update_worker_telegram_id(
    session: AsyncSession, worker_id: int, telegram_id: int
) -> None:
    await session.execute(
        update(Worker).where(Worker.id == worker_id).values(telegram_id=telegram_id)
    )
    await session.commit()


# ============================================================
# InviteLink CRUD
# ============================================================
async def get_next_slot_number(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.max(InviteLink.slot_number))
    )
    max_slot = result.scalar_one_or_none()
    return (max_slot or 0) + 1


async def get_active_link_count(session: AsyncSession, channel_id: int) -> int:
    result = await session.execute(
        select(func.count(InviteLink.id)).where(
            InviteLink.channel_id == channel_id,
            InviteLink.is_revoked.is_(False),
        )
    )
    return result.scalar_one() or 0


async def save_invite_link(
    session: AsyncSession,
    slot_number: int,
    worker_id: int,
    channel_id: int,
    invite_url: str,
    invite_name: str,
    creates_join_request: bool = False,
) -> InviteLink:
    link = InviteLink(
        slot_number=slot_number,
        worker_id=worker_id,
        channel_id=channel_id,
        invite_url=invite_url,
        invite_name=invite_name,
        creates_join_request=creates_join_request,
    )
    session.add(link)
    await session.commit()
    await session.refresh(link)
    return link


async def get_link_by_url(session: AsyncSession, invite_url: str) -> Optional[InviteLink]:
    result = await session.execute(
        select(InviteLink)
        .options(selectinload(InviteLink.worker))
        .where(InviteLink.invite_url == invite_url)
    )
    return result.scalar_one_or_none()


async def get_links_paginated(
    session: AsyncSession,
    channel_id: int,
    page: int = 1,
    per_page: int = 10,
) -> tuple[List[InviteLink], int]:
    offset = (page - 1) * per_page
    total_q = await session.execute(
        select(func.count(InviteLink.id)).where(InviteLink.channel_id == channel_id)
    )
    total = total_q.scalar_one() or 0

    result = await session.execute(
        select(InviteLink)
        .options(selectinload(InviteLink.worker))
        .where(InviteLink.channel_id == channel_id)
        .order_by(InviteLink.slot_number)
        .offset(offset)
        .limit(per_page)
    )
    links = list(result.scalars().all())
    return links, total


async def get_link_by_id(session: AsyncSession, link_id: int) -> Optional[InviteLink]:
    result = await session.execute(
        select(InviteLink)
        .options(selectinload(InviteLink.worker))
        .where(InviteLink.id == link_id)
    )
    return result.scalar_one_or_none()


async def revoke_link(session: AsyncSession, link_id: int) -> None:
    await session.execute(
        update(InviteLink).where(InviteLink.id == link_id).values(is_revoked=True)
    )
    await session.commit()


async def delete_link_from_db(session: AsyncSession, link_id: int) -> None:
    """Полностью удаляет ссылку и связанные с ней записи вступлений."""
    await session.execute(delete(Subscriber).where(Subscriber.invite_link_id == link_id))
    await session.execute(delete(InviteLink).where(InviteLink.id == link_id))
    await session.commit()


async def get_worker_links(session: AsyncSession, worker_id: int) -> List[InviteLink]:
    result = await session.execute(
        select(InviteLink)
        .where(InviteLink.worker_id == worker_id, InviteLink.is_revoked.is_(False))
        .order_by(InviteLink.slot_number)
    )
    return list(result.scalars().all())


# ============================================================
# Subscriber CRUD
# ============================================================
async def has_subscriber_joined_before(
    session: AsyncSession, subscriber_tg_id: int, channel_id: int
) -> bool:
    """Проверяет, заходил ли этот пользователь в канал ранее (антифрод)."""
    result = await session.execute(
        select(Subscriber.id)
        .join(InviteLink, Subscriber.invite_link_id == InviteLink.id)
        .where(
            Subscriber.subscriber_tg_id == subscriber_tg_id,
            InviteLink.channel_id == channel_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def record_join(
    session: AsyncSession,
    invite_link_id: int,
    worker_id: int,
    subscriber_tg_id: int,
    subscriber_username: str | None,
    subscriber_full_name: str | None,
    is_unique_global: bool,
) -> Subscriber:
    sub = Subscriber(
        invite_link_id=invite_link_id,
        worker_id=worker_id,
        subscriber_tg_id=subscriber_tg_id,
        subscriber_username=subscriber_username,
        subscriber_full_name=subscriber_full_name,
        status=SubscriberStatus.joined,
        is_unique_global=is_unique_global,
    )
    session.add(sub)
    await session.commit()
    await session.refresh(sub)
    return sub


async def record_leave(
    session: AsyncSession,
    subscriber_tg_id: int,
    channel_id: int,
) -> None:
    """Находит последнюю активную запись и помечает как left."""
    result = await session.execute(
        select(Subscriber)
        .join(InviteLink, Subscriber.invite_link_id == InviteLink.id)
        .where(
            Subscriber.subscriber_tg_id == subscriber_tg_id,
            InviteLink.channel_id == channel_id,
            Subscriber.status == SubscriberStatus.joined,
        )
        .order_by(Subscriber.joined_at.desc())
        .limit(1)
    )
    sub = result.scalar_one_or_none()
    if sub:
        sub.status = SubscriberStatus.left
        sub.left_at = datetime.now(timezone.utc)
        await session.commit()


async def get_link_stats(session: AsyncSession, link_id: int) -> dict:
    """Возвращает статистику по конкретной ссылке."""
    total_q = await session.execute(
        select(func.count(Subscriber.id)).where(
            Subscriber.invite_link_id == link_id,
            Subscriber.is_unique_global.is_(True),
        )
    )
    active_q = await session.execute(
        select(func.count(Subscriber.id)).where(
            Subscriber.invite_link_id == link_id,
            Subscriber.status == SubscriberStatus.joined,
            Subscriber.is_unique_global.is_(True),
        )
    )
    left_q = await session.execute(
        select(func.count(Subscriber.id)).where(
            Subscriber.invite_link_id == link_id,
            Subscriber.status == SubscriberStatus.left,
        )
    )
    return {
        "total": total_q.scalar_one() or 0,
        "active": active_q.scalar_one() or 0,
        "left": left_q.scalar_one() or 0,
    }


async def get_link_valid_joins(session: AsyncSession, link_id: int) -> int:
    """Количество валидных (активных уникальных) вступлений."""
    result = await session.execute(
        select(func.count(Subscriber.id)).where(
            Subscriber.invite_link_id == link_id,
            Subscriber.status == SubscriberStatus.joined,
            Subscriber.is_unique_global.is_(True),
        )
    )
    return result.scalar_one() or 0


async def get_link_subscribers_list(
    session: AsyncSession, link_id: int, limit: int = 50
) -> List[Subscriber]:
    result = await session.execute(
        select(Subscriber)
        .where(Subscriber.invite_link_id == link_id)
        .order_by(Subscriber.joined_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_worker_valid_joins(session: AsyncSession, worker_id: int) -> int:
    """Суммарные валидные вступления воркера по всем ссылкам."""
    result = await session.execute(
        select(func.count(Subscriber.id)).where(
            Subscriber.worker_id == worker_id,
            Subscriber.status == SubscriberStatus.joined,
            Subscriber.is_unique_global.is_(True),
        )
    )
    return result.scalar_one() or 0


# ============================================================
# Payout Checkpoints
# ============================================================
async def get_or_create_checkpoint(
    session: AsyncSession, worker_id: int
) -> PayoutCheckpoint:
    result = await session.execute(
        select(PayoutCheckpoint)
        .where(
            PayoutCheckpoint.worker_id == worker_id,
            PayoutCheckpoint.status == PayoutStatus.in_progress,
        )
        .order_by(PayoutCheckpoint.id.desc())
        .limit(1)
    )
    cp = result.scalar_one_or_none()
    if not cp:
        cp = PayoutCheckpoint(
            worker_id=worker_id,
            target_count=settings.payout_threshold,
            achieved_count=0,
            status=PayoutStatus.in_progress,
        )
        session.add(cp)
        await session.commit()
        await session.refresh(cp)
    return cp


async def update_checkpoint(
    session: AsyncSession, worker_id: int, achieved_count: int
) -> tuple[PayoutCheckpoint, bool]:
    """Обновляет чекпоинт. Возвращает (checkpoint, threshold_reached)."""
    cp = await get_or_create_checkpoint(session, worker_id)
    cp.achieved_count = achieved_count
    threshold_reached = False
    if achieved_count >= cp.target_count and cp.status == PayoutStatus.in_progress:
        cp.status = PayoutStatus.ready_for_payout
        threshold_reached = True
    await session.commit()
    await session.refresh(cp)
    return cp, threshold_reached


# ============================================================
# Admin notifications helpers
# ============================================================
async def get_admins_with_notifications(session: AsyncSession) -> List[Admin]:
    result = await session.execute(
        select(Admin).where(Admin.notifications_enabled.is_(True))
    )
    return list(result.scalars().all())


async def toggle_admin_notifications(session: AsyncSession, admin_id: int) -> bool:
    """Переключает уведомления. Возвращает новое значение."""
    result = await session.execute(select(Admin).where(Admin.id == admin_id))
    admin = result.scalar_one_or_none()
    if admin:
        admin.notifications_enabled = not admin.notifications_enabled
        await session.commit()
        return admin.notifications_enabled
    return True
