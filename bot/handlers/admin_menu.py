from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bot.keyboards.admin_kb import main_menu_kb
from config import settings
from database.crud import upsert_admin

router = Router()


def _is_admin(user_id: int) -> bool:
    return user_id in settings.admin_ids


@router.message(Command("start"))
async def cmd_start(message: Message, session, role: str, **kwargs):
    if role == "admin":
        await upsert_admin(
            session,
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            full_name=message.from_user.full_name,
        )
        await message.answer(
            "👋 <b>Добро пожаловать, администратор!</b>\n\nВыбери раздел:",
            reply_markup=main_menu_kb(),
            parse_mode="HTML",
        )
    elif role == "worker":
        # Перенаправляем в личный кабинет — обрабатывается в worker_cabinet
        from bot.handlers.worker_cabinet import show_worker_cabinet
        await show_worker_cabinet(message, session, kwargs.get("worker"))
    else:
        await message.answer(
            "👋 Привет! Этот бот работает только для участников системы. "
            "Обратитесь к администратору."
        )


@router.callback_query(lambda c: c.data == "main_menu")
async def cb_main_menu(call: CallbackQuery, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    await call.message.edit_text(
        "👋 <b>Главное меню</b>\n\nВыбери раздел:",
        reply_markup=main_menu_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.message(Command("stats"))
async def cmd_stats(message: Message, role: str, **kwargs):
    if role != "admin":
        return
    # Редиректим в обработчик stats
    from bot.handlers.stats import show_links_page
    await show_links_page(message, kwargs.get("session"), page=1)
