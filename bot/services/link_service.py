from __future__ import annotations

import asyncio
import logging
from typing import List

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter

from config import settings
from database.crud import (
    get_active_link_count,
    get_admins_with_notifications,
    get_link_by_url,
    get_next_slot_number,
    get_worker_valid_joins,
    has_subscriber_joined_before,
    record_join,
    revoke_link,
    save_invite_link,
    update_checkpoint,
)
from database.models import InviteLink, Worker

logger = logging.getLogger(__name__)


# ============================================================
# Telegram API helpers (FloodWait-safe)
# ============================================================
async def safe_create_invite_link(
    bot: Bot,
    channel_id: int,
    name: str,
    creates_join_request: bool = False,
) -> str | None:
    """Создаёт пригласительную ссылку. Возвращает URL или None при ошибке."""
    try:
        link = await bot.create_chat_invite_link(
            chat_id=channel_id,
            name=name,
            creates_join_request=creates_join_request,
        )
        return link.invite_link
    except TelegramRetryAfter as e:
        logger.warning("FloodWait %s сек при создании ссылки", e.retry_after)
        await asyncio.sleep(e.retry_after)
        return await safe_create_invite_link(bot, channel_id, name, creates_join_request)
    except Exception as exc:
        logger.error("Ошибка создания ссылки: %s", exc)
        return None


async def safe_revoke_invite_link(bot: Bot, channel_id: int, invite_url: str) -> bool:
    """Отзывает ссылку. Возвращает True при успехе."""
    try:
        await bot.revoke_chat_invite_link(chat_id=channel_id, invite_link=invite_url)
        return True
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after)
        return await safe_revoke_invite_link(bot, channel_id, invite_url)
    except Exception as exc:
        logger.error("Ошибка отзыва ссылки: %s", exc)
        return False


# ============================================================
# Link management service
# ============================================================
async def create_link_for_worker(
    bot: Bot,
    session,
    worker: Worker,
    tag: str | None = None,
) -> InviteLink | None:
    """
    Полный пайплайн создания ссылки:
    1. Проверяет лимит слотов.
    2. Создаёт ссылку через Telegram API.
    3. Сохраняет в БД.
    """
    active_count = await get_active_link_count(session, settings.target_channel_id)
    if active_count >= settings.max_slots:
        logger.warning("Достигнут лимит слотов (%s)", settings.max_slots)
        return None

    slot_number = await get_next_slot_number(session)
    invite_name = f"slot_{slot_number}_{worker.display_name[:20]}"

    invite_url = await safe_create_invite_link(
        bot, settings.target_channel_id, name=invite_name
    )
    if not invite_url:
        return None

    if tag:
        worker.tag = tag
        await session.commit()

    link = await save_invite_link(
        session,
        slot_number=slot_number,
        worker_id=worker.id,
        channel_id=settings.target_channel_id,
        invite_url=invite_url,
        invite_name=invite_name,
    )
    return link


async def batch_create_links(
    bot: Bot,
    session,
    username_list: List[str],
    tag: str = "Марафон",
) -> List[tuple[str, str | None, str | None]]:
    """
    Массовое создание ссылок по списку юзернеймов.
    Возвращает список (username, invite_url, error_msg).
    """
    from database.crud import (
        create_worker,
        get_worker_by_username,
    )

    results = []
    for raw_username in username_list:
        username = raw_username.strip().lstrip("@")
        if not username:
            continue

        worker = await get_worker_by_username(session, username)
        if not worker:
            worker = await create_worker(
                session,
                display_name=username,
                username=username,
                tag=tag,
            )

        link = await create_link_for_worker(bot, session, worker, tag=tag)
        if link:
            results.append((f"@{username}", link.invite_url, None))
        else:
            results.append((f"@{username}", None, "Ошибка создания"))

        await asyncio.sleep(0.3)  # Защита от FloodWait

    return results


# ============================================================
# Join/Leave processing
# ============================================================
async def process_join(
    bot: Bot,
    session,
    subscriber_tg_id: int,
    subscriber_username: str | None,
    subscriber_full_name: str | None,
    invite_url: str,
) -> None:
    """Обрабатывает событие вступления по ссылке."""
    link = await get_link_by_url(session, invite_url)
    if not link:
        logger.warning("Неизвестная ссылка: %s", invite_url)
        return

    # Антифрод: был ли уже в канале
    already_joined = await has_subscriber_joined_before(
        session, subscriber_tg_id, link.channel_id
    )
    is_unique = not already_joined

    sub = await record_join(
        session,
        invite_link_id=link.id,
        worker_id=link.worker_id,
        subscriber_tg_id=subscriber_tg_id,
        subscriber_username=subscriber_username,
        subscriber_full_name=subscriber_full_name,
        is_unique_global=is_unique,
    )

    if not is_unique:
        logger.info("Не уникальный вход: tg_id=%s", subscriber_tg_id)
        return

    # Обновить чекпоинт
    valid_joins = await get_worker_valid_joins(session, link.worker_id)
    _, threshold_reached = await update_checkpoint(session, link.worker_id, valid_joins)

    # Уведомления администраторам
    admins = await get_admins_with_notifications(session)
    worker = link.worker

    for admin in admins:
        try:
            text = (
                f"🎉 <b>Новое вступление!</b>\n\n"
                f"🔗 <b>{worker.display_name}</b>: +1 (Всего активных: <b>{valid_joins}</b>)\n"
                f"👤 @{subscriber_username or 'нет'} · {subscriber_full_name or '—'}\n\n"
                f"<i>Отключить уведомления можно в «⚙️ Настройки».</i>"
            )
            await bot.send_message(admin.id, text, parse_mode="HTML")

            if threshold_reached:
                await bot.send_message(
                    admin.id,
                    f"💰 Воркер <b>{worker.display_name}</b> достиг порога "
                    f"в <b>{settings.payout_threshold}</b> активных подписчиков!",
                    parse_mode="HTML",
                )
        except Exception as exc:
            logger.error("Не удалось отправить уведомление admin=%s: %s", admin.id, exc)
