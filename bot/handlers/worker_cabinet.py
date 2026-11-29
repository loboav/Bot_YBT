from __future__ import annotations

from aiogram import Router
from aiogram.types import Message

from config import settings
from database.crud import (
    get_link_stats,
    get_worker_links,
    get_worker_valid_joins,
    update_worker_telegram_id,
)
from database.models import Worker

router = Router()


async def show_worker_cabinet(message: Message, session, worker: Worker) -> None:
    # Привязываем telegram_id если ещё не привязан
    if not worker.telegram_id and message.from_user:
        await update_worker_telegram_id(session, worker.id, message.from_user.id)

    links = await get_worker_links(session, worker.id)
    total_valid = await get_worker_valid_joins(session, worker.id)
    threshold = settings.payout_threshold
    missing = max(0, threshold - total_valid)

    text_parts = [
        f"👤 <b>Личный кабинет</b>\n",
        f"Привет, <b>{worker.display_name}</b>!",
        f"",
        f"📊 <b>Твоя статистика:</b>",
        f"  • Всего активных: <b>{total_valid}</b>",
        f"  • До выплаты: <b>{missing}</b> чел.",
        f"",
    ]

    if links:
        text_parts.append("🔗 <b>Твои ссылки:</b>")
        for link in links:
            stats = await get_link_stats(session, link.id)
            status = "⛔" if link.is_revoked else "✅"
            text_parts.append(
                f"  {status} Слот #{link.slot_number}: "
                f"<code>{link.invite_url}</code>\n"
                f"     Активных: {stats['active']}, Вышли: {stats['left']}"
            )
    else:
        text_parts.append("У тебя пока нет активных ссылок.")

    if total_valid >= threshold:
        text_parts.append(f"\n💰 <b>Порог выплаты достигнут!</b> Обратись к администратору.")
    else:
        text_parts.append(f"\n🎯 Осталось набрать: <b>{missing}</b> чел. до выплаты.")

    await message.answer("\n".join(text_parts), parse_mode="HTML")
