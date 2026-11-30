from __future__ import annotations

import asyncio
import html
import logging
import re
from typing import List, Optional, Tuple

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter

from config import settings
from database.crud import (
    get_active_link_count,
    get_admins_with_notifications,
    get_link_by_url,
    get_max_slots,
    get_next_slot_number,
    get_payout_threshold,
    get_worker_valid_joins,
    has_subscriber_joined_before,
    is_already_joined_this_link,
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
    # FIX #2: Telegram API принимает name не длиннее 32 символов
    name = name[:32]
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
    max_slots = await get_max_slots(session)
    if active_count >= max_slots:
        logger.warning("Достигнут лимит слотов (%s)", max_slots)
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


async def reissue_link_for_worker(
    bot: Bot,
    session,
    old_link: InviteLink,
) -> InviteLink | None:
    """
    Перевыпускает ссылку:
    1. Отзывает старую ссылку в Telegram.
    2. Помечает старую запись в БД как revoked.
    3. Создаёт новую Telegram-ссылку.
    4. Сохраняет новую запись в БД (новый slot_number, т.к. старый уникален).
    """
    # Отзываем старую
    if not old_link.is_revoked:
        await safe_revoke_invite_link(bot, settings.target_channel_id, old_link.invite_url)
    await revoke_link(session, old_link.id)

    # Новый slot_number (старый остаётся у отозванной записи для истории)
    worker = old_link.worker
    new_slot_number = await get_next_slot_number(session)
    invite_name = f"slot_{new_slot_number}_{worker.display_name[:20]}"

    invite_url = await safe_create_invite_link(
        bot, settings.target_channel_id, name=invite_name
    )
    if not invite_url:
        return None

    new_link = await save_invite_link(
        session,
        slot_number=new_slot_number,
        worker_id=worker.id,
        channel_id=settings.target_channel_id,
        invite_url=invite_url,
        invite_name=invite_name,
    )
    return new_link


def parse_worker_input(raw: str) -> Tuple[str, Optional[str], Optional[int], str]:
    """
    Разбирает строку воркера. Поддерживает форматы:
    - '@username' / 'username'
    - '123456789' / 'ID 123456789' / 'ID: 123456789'
    - 'Имя / ID: 123456789'
    Возвращает: (display_name, username, telegram_id, label_for_output).
    """
    text = raw.strip()
    id_match = re.search(r"(?:^|\bID\s*:?\s*)(\d{5,15})\b:?", text, flags=re.IGNORECASE)
    if id_match:
        tg_id = int(id_match.group(1))
        prefix = text[: id_match.start()].strip(" /:-….")
        if prefix:
            display_name = f"{prefix} / ID: {tg_id}"
        else:
            display_name = f"ID {tg_id}"
        return display_name, None, tg_id, display_name

    if text.startswith("@"):
        uname = text.lstrip("@").strip()
        return uname, uname, None, f"@{uname}"

    # Просто имя / юзернейм без @
    clean_uname = text if re.fullmatch(r"[A-Za-z0-9_]{3,32}", text) else None
    label = f"@{clean_uname}" if clean_uname else text
    return text, clean_uname, None, label


async def get_or_create_worker_from_input(
    session, raw_input: str, tag: str = "Марафон"
) -> Tuple[Worker, str]:
    """Находит существующего воркера по tg_id/username или создаёт нового."""
    from database.crud import (
        create_worker,
        get_worker_by_telegram_id,
        get_worker_by_username,
    )

    display_name, username, tg_id, label = parse_worker_input(raw_input)

    worker = None
    if tg_id is not None:
        worker = await get_worker_by_telegram_id(session, tg_id)
    if not worker and username:
        worker = await get_worker_by_username(session, username)

    if not worker:
        worker = await create_worker(
            session,
            display_name=display_name,
            username=username,
            telegram_id=tg_id,
            tag=tag,
        )
    return worker, label


async def batch_create_links(
    bot: Bot,
    session,
    entries_list: List[str],
    tag: str = "Марафон",
) -> List[tuple[str, str | None, str | None]]:
    """
    Массовое создание ссылок по списку воркеров (@username, ID, Имя / ID).
    Возвращает список (label, invite_url, error_msg).
    """
    results = []
    for raw_entry in entries_list:
        entry = raw_entry.strip()
        if not entry:
            continue

        worker, label = await get_or_create_worker_from_input(session, entry, tag=tag)
        link = await create_link_for_worker(bot, session, worker, tag=tag)
        if link:
            results.append((label, link.invite_url, None))
        else:
            results.append((label, None, "Ошибка создания"))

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
    is_premium: bool = False,
) -> None:
    """Обрабатывает событие вступления по ссылке."""
    link = await get_link_by_url(session, invite_url)
    if not link:
        logger.warning("Неизвестная ссылка: %s", invite_url)
        return

    # FIX #4: идемпотентность — не дублируем запись для одного человека по одной ссылке
    already_on_link = await is_already_joined_this_link(session, subscriber_tg_id, link.id)
    if already_on_link:
        logger.info(
            "Дубль join event tg_id=%s link_id=%s, пропускаем",
            subscriber_tg_id,
            link.id,
        )
        return

    # Антифрод: был ли уже в канале через другую ссылку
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

    safe_worker_name = html.escape(worker.display_name)
    safe_sub_user = f"@{html.escape(subscriber_username)}" if subscriber_username else "@нет"
    safe_sub_name = html.escape(subscriber_full_name or "—")
    profile_link = f'<a href="tg://user?id={subscriber_tg_id}">{safe_sub_name}</a>'

    # Проверка профиля (аватарка + Premium + свежий ID)
    has_photo = True
    try:
        photos = await bot.get_user_profile_photos(subscriber_tg_id, limit=1)
        has_photo = bool(getattr(photos, "total_count", 0))
    except Exception:
        pass

    profile_flags = []
    if is_premium:
        profile_flags.append("✨ Premium")
    if not has_photo:
        profile_flags.append("⚠️ без фото")
    if not subscriber_username:
        profile_flags.append("⚠️ без @")
    if subscriber_tg_id >= 7_000_000_000:
        profile_flags.append("🆕 свежий ID")
    flags_line = f"\n🔎 Профиль: {' · '.join(profile_flags)}" if profile_flags else ""

    for admin in admins:
        try:
            text = (
                f"🎉 <b>Новое вступление!</b>\n\n"
                f"🔗 <b>{safe_worker_name}</b>: +1 (Всего активных: <b>{valid_joins}</b>)\n"
                f"👤 {safe_sub_user} · {profile_link} (<code>{subscriber_tg_id}</code>){flags_line}\n\n"
                f"<i>Отключить уведомления можно в «⚙️ Настройки».</i>"
            )
            await bot.send_message(admin.id, text, parse_mode="HTML", disable_web_page_preview=True)

            if threshold_reached:
                threshold = await get_payout_threshold(session)
                await bot.send_message(
                    admin.id,
                    f"💰 Воркер <b>{safe_worker_name}</b> достиг порога "
                    f"в <b>{threshold}</b> активных подписчиков!",
                    parse_mode="HTML",
                )
        except Exception as exc:
            logger.error("Не удалось отправить уведомление admin=%s: %s", admin.id, exc)
