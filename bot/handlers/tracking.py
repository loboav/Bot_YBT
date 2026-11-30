from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import ChatJoinRequest, ChatMemberUpdated

from config import settings

logger = logging.getLogger(__name__)
router = Router()

# «restricted» с is_member=True — человек в чате, просто ограничен
JOINED_STATUSES = {"member", "administrator", "creator"}
LEFT_STATUSES = {"left", "kicked"}


@router.chat_member()
async def on_chat_member_updated(event: ChatMemberUpdated, session, **kwargs):
    # Фильтр: только наш целевой канал
    if event.chat.id != settings.target_channel_id:
        return

    old = event.old_chat_member
    new = event.new_chat_member
    old_status = old.status
    new_status = new.status

    # --- Вступление ---
    # Обычный join: left/kicked → member/admin/creator/restricted(с is_member)
    old_absent = old_status in LEFT_STATUSES
    new_present = new_status in JOINED_STATUSES or (
        new_status == "restricted" and getattr(new, "is_member", False)
    )

    if old_absent and new_present:
        invite_link = getattr(event, "invite_link", None)
        if not invite_link:
            logger.info(
                "Вступление без ссылки (прямая ссылка на канал), tg_id=%s",
                new.user.id,
            )
            return

        from bot.services.link_service import process_join

        user = new.user
        await process_join(
            bot=event.bot,
            session=session,
            subscriber_tg_id=user.id,
            subscriber_username=user.username,
            subscriber_full_name=user.full_name,
            invite_url=invite_link.invite_link,
            is_premium=bool(getattr(user, "is_premium", False)),
        )
        return

    # --- Отписка / кик ---
    # Человек был в чате (is_member) → теперь нет
    old_present = old_status in JOINED_STATUSES or (
        old_status == "restricted" and getattr(old, "is_member", False)
    )
    new_absent = new_status in LEFT_STATUSES or (
        new_status == "restricted" and not getattr(new, "is_member", False)
    )

    if old_present and new_absent:
        from database.crud import record_leave

        user = old.user
        await record_leave(session, user.id, settings.target_channel_id)
        logger.info("Пользователь вышел: tg_id=%s, status=%s", user.id, new_status)


# ============================================================
# Запросы на вступление (creates_join_request=True)
# ============================================================
@router.chat_join_request()
async def on_chat_join_request(event: ChatJoinRequest, session, **kwargs):
    """Авто-апрув запросов на вступление и атрибуция воркеру."""
    if event.chat.id != settings.target_channel_id:
        return

    invite_link = getattr(event, "invite_link", None)
    if not invite_link:
        # Запрос без ссылки — просто апрувим, не атрибутируем
        try:
            await event.bot.approve_chat_join_request(
                chat_id=event.chat.id, user_id=event.from_user.id
            )
        except Exception as exc:
            logger.error("Ошибка апрува join_request: %s", exc)
        return

    # Апрувим
    try:
        await event.bot.approve_chat_join_request(
            chat_id=event.chat.id, user_id=event.from_user.id
        )
    except Exception as exc:
        logger.error("Ошибка апрува join_request: %s", exc)
        return

    # Атрибутируем как вступление
    from bot.services.link_service import process_join

    user = event.from_user
    await process_join(
        bot=event.bot,
        session=session,
        subscriber_tg_id=user.id,
        subscriber_username=user.username,
        subscriber_full_name=user.full_name,
        invite_url=invite_link.invite_link,
        is_premium=bool(getattr(user, "is_premium", False)),
    )
    logger.info(
        "join_request апрувлен и атрибутирован: tg_id=%s, link=%s",
        user.id,
        invite_link.invite_link,
    )
