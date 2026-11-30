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
    builder.row(
        InlineKeyboardButton(text="📦 Изменить порог выплаты", callback_data="change_threshold"),
        InlineKeyboardButton(text="🔢 Изменить макс. слоты", callback_data="change_max_slots"),
    )
    builder.row(InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu"))
    return builder.as_markup()


def overall_stats_kb(period: str = "all", page: int = 1, total_pages: int = 1) -> InlineKeyboardMarkup:
    """Клавиатура для экрана «Общая статистика»: фильтры периода + пагинация + CSV."""
    builder = InlineKeyboardBuilder()

    # Фильтры периода
    builder.row(
        InlineKeyboardButton(
            text=f"{'✅' if period == 'today' else '📅'} Сегодня",
            callback_data="stats_period:today:1",
        ),
        InlineKeyboardButton(
            text=f"{'✅' if period == 'week' else '📅'} 7 дней",
            callback_data="stats_period:week:1",
        ),
        InlineKeyboardButton(
            text=f"{'✅' if period == 'all' else '🕓'} Всё время",
            callback_data="stats_period:all:1",
        ),
    )

    # Пагинация (только если > 1 страницы)
    if total_pages > 1:
        nav_row = [
            InlineKeyboardButton(text="◀️", callback_data=f"stats_period:{period}:{page - 1}")
            if page > 1
            else InlineKeyboardButton(text=" ", callback_data="noop"),
            InlineKeyboardButton(
                text=f"{page} / {total_pages}",
                callback_data="noop",
            ),
            InlineKeyboardButton(text="▶️", callback_data=f"stats_period:{period}:{page + 1}")
            if page < total_pages
            else InlineKeyboardButton(text=" ", callback_data="noop"),
        ]
        builder.row(*nav_row)

    # Экспорт CSV и назад
    builder.row(InlineKeyboardButton(text="📥 Общий отчёт (CSV)", callback_data="export_all_csv"))
    builder.row(InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu"))
    return builder.as_markup()
