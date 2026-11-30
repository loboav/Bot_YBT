from __future__ import annotations

from typing import List, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import InviteLink


def links_page_kb(
    link_data: List[Tuple[InviteLink, int]],
    current_page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    for link, valid_joins in link_data:
        icon = "⛔" if link.is_revoked else "✅"
        tag_short = link.worker.tag[:8] if link.worker.tag else ""
        btn_text = (
            f"#{link.slot_number} {link.worker.display_name[:15]} "
            f"[{tag_short}...] · {icon} {valid_joins} вступ."
        )
        builder.row(
            InlineKeyboardButton(
                text=btn_text,
                callback_data=f"link_detail:{link.id}:{current_page}",
            )
        )

    # Навигация (всегда 3 кнопки по центру)
    nav_row = [
        InlineKeyboardButton(text="◀️", callback_data=f"links_page:{current_page - 1}")
        if current_page > 1
        else InlineKeyboardButton(text=" ", callback_data="noop"),
        InlineKeyboardButton(
            text=f"{current_page} / {total_pages}",
            callback_data=f"page_info:{current_page}:{total_pages}",
        ),
        InlineKeyboardButton(text="▶️", callback_data=f"links_page:{current_page + 1}")
        if current_page < total_pages
        else InlineKeyboardButton(text=" ", callback_data="noop"),
    ]
    builder.row(*nav_row)

    builder.row(InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu"))
    return builder.as_markup()


def link_detail_kb(
    link_id: int,
    back_page: int,
    is_revoked: bool,
    threshold_reached: bool = False,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="👥 Список вступивших", callback_data=f"link_subs:{link_id}:{back_page}")
    )
    builder.row(
        InlineKeyboardButton(text="📥 Экспорт CSV", callback_data=f"export_csv:{link_id}:{back_page}")
    )
    if not is_revoked:
        builder.row(
            InlineKeyboardButton(text="🚫 Отозвать ссылку", callback_data=f"revoke_confirm:{link_id}:{back_page}")
        )
    # Перевыпустить ссылку (всегда, в т.ч. если отозвана)
    builder.row(
        InlineKeyboardButton(text="♻️ Перевыпустить ссылку", callback_data=f"reissue_confirm:{link_id}:{back_page}")
    )
    # Отметить выплату — только если порог достигнут
    if threshold_reached:
        builder.row(
            InlineKeyboardButton(text="💰 Отметить выплату", callback_data=f"mark_paid:{link_id}:{back_page}")
        )
    builder.row(
        InlineKeyboardButton(text="🗑 Удалить ссылку", callback_data=f"delete_confirm:{link_id}:{back_page}")
    )
    builder.row(
        InlineKeyboardButton(text="◀️ К списку ссылок", callback_data=f"links_page:{back_page}")
    )
    return builder.as_markup()


def subscribers_list_kb(link_id: int, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="◀️ Назад к ссылке", callback_data=f"link_detail:{link_id}:{back_page}")
    )
    return builder.as_markup()


def revoke_confirm_kb(link_id: int, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Да, отозвать", callback_data=f"revoke_do:{link_id}:{back_page}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"link_detail:{link_id}:{back_page}"),
    )
    return builder.as_markup()


def reissue_confirm_kb(link_id: int, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Да, перевыпустить", callback_data=f"reissue_do:{link_id}:{back_page}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"link_detail:{link_id}:{back_page}"),
    )
    return builder.as_markup()


def delete_confirm_kb(link_id: int, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Да, удалить", callback_data=f"delete_do:{link_id}:{back_page}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"link_detail:{link_id}:{back_page}"),
    )
    return builder.as_markup()
