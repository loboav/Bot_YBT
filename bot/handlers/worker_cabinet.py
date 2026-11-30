from __future__ import annotations

import html

from aiogram import Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import settings
from database.crud import (
    get_link_stats,
    get_payout_threshold,
    get_worker_links,
    get_worker_valid_joins,
    update_worker_telegram_id,
)
from database.models import Worker

router = Router()


def _worker_cabinet_kb():
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔄 Обновить статистику", callback_data="worker_refresh"))
    return builder.as_markup()


async def _build_worker_text(session, worker: Worker) -> str:
    links = await get_worker_links(session, worker.id)
    total_valid = await get_worker_valid_joins(session, worker.id)
    threshold = await get_payout_threshold(session)
    missing = max(0, threshold - total_valid)

    text_parts = [
        "👤 <b>Личный кабинет</b>\n",
        f"Привет, <b>{html.escape(worker.display_name)}</b>!",
        "",
        "📊 <b>Твоя статистика:</b>",
        f"  • Всего активных: <b>{total_valid}</b>",
        f"  • До выплаты: <b>{missing}</b> чел.",
        "",
    ]

    if links:
        text_parts.append("🔗 <b>Твои ссылки:</b>")
        for link in links:
            stats = await get_link_stats(session, link.id)
            status = "⛔" if link.is_revoked else "✅"
            text_parts.append(
                f"  {status} Слот #{link.slot_number}: {link.invite_url}\n"
                f"     Активных: {stats['active']}, Вышли: {stats['left']}"
            )
    else:
        text_parts.append("У тебя пока нет активных ссылок.")

    if total_valid >= threshold:
        text_parts.append("\n💰 <b>Порог выплаты достигнут!</b> Обратись к администратору.")
    else:
        text_parts.append(f"\n🎯 Осталось набрать: <b>{missing}</b> чел. до выплаты.")

    return "\n".join(text_parts)


async def show_worker_cabinet(message: Message, session, worker: Worker) -> None:
    if not worker.telegram_id and message.from_user:
        await update_worker_telegram_id(session, worker.id, message.from_user.id)

    text = await _build_worker_text(session, worker)
    await message.answer(
        text,
        reply_markup=_worker_cabinet_kb(),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


@router.callback_query(lambda c: c.data == "worker_refresh")
async def cb_worker_refresh(call: CallbackQuery, session, role: str, worker: Worker | None = None, **kwargs):
    if role != "worker" or not worker:
        await call.answer("Нет доступа", show_alert=True)
        return
    text = await _build_worker_text(session, worker)
    try:
        await call.message.edit_text(
            text,
            reply_markup=_worker_cabinet_kb(),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception:
        pass
    await call.answer("Статистика обновлена")
