from __future__ import annotations

import io
import csv
from datetime import datetime, timezone

from aiogram import Router
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.keyboards.stats_kb import (
    link_detail_kb,
    links_page_kb,
    subscribers_list_kb,
)
from config import settings
from database.crud import (
    get_active_link_count,
    get_link_by_id,
    get_link_stats,
    get_link_subscribers_list,
    get_links_paginated,
    revoke_link,
)
from database.models import SubscriberStatus

router = Router()

PAGE_SIZE = 10


# ============================================================
# Shared helper
# ============================================================
async def show_links_page(
    target: Message | CallbackQuery,
    session,
    page: int = 1,
) -> None:
    links, total = await get_links_paginated(
        session, settings.target_channel_id, page=page, per_page=PAGE_SIZE
    )
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    active_count = await get_active_link_count(session, settings.target_channel_id)

    # Собираем валидные джоины для каждой ссылки
    from database.crud import get_link_valid_joins

    link_data = []
    for link in links:
        vj = await get_link_valid_joins(session, link.id)
        link_data.append((link, vj))

    text = (
        f"📋 <b>Мои ссылки</b>\n"
        f"Слоты: <b>{active_count}</b> из <b>{settings.max_slots}</b>\n"
        f"Страница <b>{page}</b> из <b>{total_pages}</b>\n\n"
        f"<i>Нажми на ссылку, чтобы увидеть вступивших:</i>"
    )
    kb = links_page_kb(link_data, page, total_pages)

    if isinstance(target, Message):
        await target.answer(text, reply_markup=kb, parse_mode="HTML")
    else:
        await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await target.answer()


# ============================================================
# «Мои ссылки» — открыть / перелистать
# ============================================================
@router.callback_query(lambda c: c.data == "my_links")
async def cb_my_links(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    await show_links_page(call, session, page=1)


@router.callback_query(lambda c: c.data and c.data.startswith("links_page:"))
async def cb_links_page(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    page = int(call.data.split(":")[1])
    await show_links_page(call, session, page=page)


@router.callback_query(lambda c: c.data and c.data.startswith("page_info:"))
async def cb_page_info(call: CallbackQuery, **kwargs):
    _, current, total = call.data.split(":")
    await call.answer(f"Страница {current} из {total}", show_alert=False)


# ============================================================
# Карточка конкретной ссылки
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("link_detail:"))
async def cb_link_detail(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link_id = int(link_id_str)
    back_page = int(page_str)

    link = await get_link_by_id(session, link_id)
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    stats = await get_link_stats(session, link_id)
    worker = link.worker
    threshold = settings.payout_threshold
    progress_text = (
        f"✅ Цель выполнена ({stats['active']}/{threshold})"
        if stats["active"] >= threshold
        else f"🔄 {stats['active']} / {threshold}"
    )

    text = (
        f"🔗 <b>Слот #{link.slot_number} — {worker.display_name}</b>\n"
        f"{'@' + worker.username if worker.username else '(без username)'}\n\n"
        f"<code>{link.invite_url}</code>\n\n"
        f"📊 <b>Статистика:</b>\n"
        f"  • Всего уникальных: <b>{stats['total']}</b>\n"
        f"  • Активных: <b>{stats['active']}</b>\n"
        f"  • Отписались: <b>{stats['left']}</b>\n\n"
        f"💰 Прогресс до выплаты: {progress_text}\n"
        f"{'⛔ Ссылка отозвана' if link.is_revoked else '✅ Ссылка активна'}"
    )
    await call.message.edit_text(
        text,
        reply_markup=link_detail_kb(link_id, back_page, link.is_revoked),
        parse_mode="HTML",
    )
    await call.answer()


# ============================================================
# Список вступивших
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("link_subs:"))
async def cb_link_subs(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link_id = int(link_id_str)
    back_page = int(page_str)

    subs = await get_link_subscribers_list(session, link_id, limit=50)
    if not subs:
        await call.answer("Нет вступивших", show_alert=True)
        return

    lines = ["👥 <b>Последние вступившие:</b>\n"]
    for sub in subs:
        name = f"@{sub.subscriber_username}" if sub.subscriber_username else str(sub.subscriber_tg_id)
        status_icon = "✅" if sub.status == SubscriberStatus.joined else "👋"
        joined = sub.joined_at.strftime("%d.%m %H:%M")
        lines.append(f"{status_icon} {name} · {joined}")

    text = "\n".join(lines[:51])  # Hard limit
    await call.message.edit_text(
        text,
        reply_markup=subscribers_list_kb(link_id, back_page),
        parse_mode="HTML",
    )
    await call.answer()


# ============================================================
# Отозвать ссылку
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("revoke_confirm:"))
async def cb_revoke_confirm(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    from bot.keyboards.stats_kb import revoke_confirm_kb
    _, link_id_str, page_str = call.data.split(":")
    link = await get_link_by_id(session, int(link_id_str))
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return
    await call.message.edit_text(
        f"⚠️ Ты уверен, что хочешь отозвать ссылку слота <b>#{link.slot_number}</b>?\n\n"
        f"<code>{link.invite_url}</code>\n\nЭто действие нельзя отменить.",
        reply_markup=revoke_confirm_kb(int(link_id_str), int(page_str)),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("revoke_do:"))
async def cb_revoke_do(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link_id = int(link_id_str)
    link = await get_link_by_id(session, link_id)
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    from bot.services.link_service import safe_revoke_invite_link
    await safe_revoke_invite_link(call.bot, settings.target_channel_id, link.invite_url)
    await revoke_link(session, link_id)
    await call.answer("✅ Ссылка отозвана", show_alert=True)
    # Вернуться к карточке
    await cb_link_detail.__wrapped__(call, session=session, role=role)


# ============================================================
# Экспорт CSV
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("export_csv:"))
async def cb_export_csv(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return

    _, link_id_str, page_str = call.data.split(":")
    link_id = int(link_id_str)
    link = await get_link_by_id(session, link_id)
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    subs = await get_link_subscribers_list(session, link_id, limit=10000)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["tg_id", "username", "full_name", "status", "unique", "joined_at", "left_at"])
    for s in subs:
        writer.writerow([
            s.subscriber_tg_id,
            s.subscriber_username or "",
            s.subscriber_full_name or "",
            s.status.value,
            s.is_unique_global,
            s.joined_at.strftime("%Y-%m-%d %H:%M:%S"),
            s.left_at.strftime("%Y-%m-%d %H:%M:%S") if s.left_at else "",
        ])

    csv_bytes = buf.getvalue().encode("utf-8-sig")  # BOM для Excel
    filename = f"slot_{link.slot_number}_{link.worker.display_name}.csv"
    await call.message.answer_document(
        BufferedInputFile(csv_bytes, filename=filename),
        caption=f"📊 Экспорт слота #{link.slot_number}",
    )
    await call.answer()
