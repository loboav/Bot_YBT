from __future__ import annotations

import logging
import sys

from aiogram import Router
from aiogram.types import CallbackQuery

from bot.keyboards.admin_kb import main_menu_kb, settings_kb
from config import settings
from database.crud import (
    get_admin,
    get_all_workers,
    get_worker_valid_joins,
    toggle_admin_notifications,
)

router = Router()
logger = logging.getLogger(__name__)


@router.callback_query(lambda c: c.data == "settings")
async def cb_settings(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    admin = await get_admin(session, call.from_user.id)
    notif_on = admin.notifications_enabled if admin else True
    await call.message.edit_text(
        f"⚙️ <b>Настройки</b>\n\n"
        f"🔔 Уведомления: {'<b>включены</b>' if notif_on else '<b>выключены</b>'}\n"
        f"📦 Порог выплаты: <b>{settings.payout_threshold}</b> чел.\n"
        f"🔢 Макс. слотов: <b>{settings.max_slots}</b>",
        reply_markup=settings_kb(notif_on),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(lambda c: c.data == "toggle_notifications")
async def cb_toggle_notifications(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    new_state = await toggle_admin_notifications(session, call.from_user.id)
    status = "включены 🔔" if new_state else "выключены 🔕"
    await call.answer(f"Уведомления {status}", show_alert=False)
    await cb_settings(call, session=session, role=role)


@router.callback_query(lambda c: c.data == "overall_stats")
async def cb_overall_stats(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return

    workers = await get_all_workers(session)
    if not workers:
        await call.answer("Нет воркеров в системе", show_alert=True)
        return

    lines = ["📊 <b>Общая статистика</b>\n"]
    total_all = 0
    for w in workers:
        vj = await get_worker_valid_joins(session, w.id)
        total_all += vj
        icon = "💰" if vj >= settings.payout_threshold else "🔄"
        lines.append(f"{icon} {w.display_name}: <b>{vj}</b> акт. / порог {settings.payout_threshold}")

    lines.append(f"\n<b>Итого активных:</b> {total_all}")
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu"))

    await call.message.edit_text(
        "\n".join(lines),
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )
    await call.answer()
