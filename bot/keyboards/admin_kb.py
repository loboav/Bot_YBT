from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def main_menu_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📋 Мои ссылки", callback_data="my_links"))
    builder.row(InlineKeyboardButton(text="➕ Создать ссылку / Добавить воркера", callback_data="create_link"))
    builder.row(InlineKeyboardButton(text="📊 Общая статистика и KPI", callback_data="overall_stats"))
    builder.row(InlineKeyboardButton(text="⚙️ Настройки", callback_data="settings"))
    return builder.as_markup()


def cancel_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_fsm"))
    return builder.as_markup()


def settings_kb(notifications_on: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    notif_text = "🔕 Выключить уведомления" if notifications_on else "🔔 Включить уведомления"
    builder.row(InlineKeyboardButton(text=notif_text, callback_data="toggle_notifications"))
    builder.row(InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu"))
    return builder.as_markup()
