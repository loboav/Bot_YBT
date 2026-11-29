from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import ChatMemberUpdated

from config import settings

logger = logging.getLogger(__name__)
router = Router()

JOINED_STATUSES = {"member", "administrator", "creator"}
LEFT_STATUSES = {"left", "kicked"}


@router.chat_member()
async def on_chat_member_updated(event: ChatMemberUpdated, session, **kwargs):
    # Фильтр: только наш целевой канал
    if event.chat.id != settings.target_channel_id:
        return

    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status

    # --- Вступление ---
    if old_status in LEFT_STATUSES and new_status in JOINED_STATUSES:
        invite_link = getattr(event, "invite_link", None)
        if not invite_link:
            logger.info("Вступление без ссылки (прямая ссылка на канал), tg_id=%s", event.new_chat_member.user.id)
            return

        from bot.services.link_service import process_join

        user = event.new_chat_member.user
        await process_join(
            bot=event.bot,
            session=session,
            subscriber_tg_id=user.id,
            subscriber_username=user.username,
            subscriber_full_name=user.full_name,
            invite_url=invite_link.invite_link,
        )

    # --- Отписка / кик ---
    elif old_status in JOINED_STATUSES and new_status in LEFT_STATUSES:
        from database.crud import record_leave

        user = event.old_chat_member.user
        await record_leave(session, user.id, settings.target_channel_id)
        logger.info("Пользователь вышел: tg_id=%s, status=%s", user.id, new_status)
