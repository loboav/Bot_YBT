from __future__ import annotations

import csv
import html
import io
from datetime import datetime, timezone

from aiogram import Router
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.keyboards.stats_kb import (
    delete_confirm_kb,
    link_detail_kb,
    links_page_kb,
    reissue_confirm_kb,
    subscribers_list_kb,
)
from config import settings
from database.crud import (
    delete_link_from_db,
    get_active_link_count,
    get_link_by_id,
    get_link_stats,
    get_link_subscribers_list,
    get_link_valid_joins,
    get_links_paginated,
    get_max_slots,
    get_payout_threshold,
    mark_checkpoint_paid,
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
    answer_callback: bool = True,
) -> None:
    links, total = await get_links_paginated(
        session, settings.target_channel_id, page=page, per_page=PAGE_SIZE
    )
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    if page > total_pages:
        page = total_pages
        links, total = await get_links_paginated(
            session, settings.target_channel_id, page=page, per_page=PAGE_SIZE
        )
    active_count = await get_active_link_count(session, settings.target_channel_id)

    link_data = []
    for link in links:
        vj = await get_link_valid_joins(session, link.id)
        link_data.append((link, vj))

    max_slots = await get_max_slots(session)
    text = (
        f"<blockquote>📋 <b>Мои ссылки</b></blockquote>\n"
        f"Слоты: <b>{active_count}</b> из <b>{max_slots}</b>\n"
        f"Страница <b>{page}</b> из <b>{total_pages}</b>\n\n"
        f"Нажми на ссылку, чтобы увидеть вступивших:"
    )
    kb = links_page_kb(link_data, page, total_pages)

    if isinstance(target, Message):
        await target.answer(text, reply_markup=kb, parse_mode="HTML")
    else:
        await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        if answer_callback:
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


@router.callback_query(lambda c: c.data == "noop")
async def cb_noop(call: CallbackQuery, **kwargs):
    await call.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("page_info:"))
async def cb_page_info(call: CallbackQuery, **kwargs):
    _, current, total = call.data.split(":")
    await call.answer(f"Страница {current} из {total}", show_alert=False)


# ============================================================
# Карточка конкретной ссылки
# ============================================================
async def show_link_detail(
    call: CallbackQuery,
    session,
    link_id: int,
    back_page: int,
    answer_callback: bool = True,
) -> None:
    link = await get_link_by_id(session, link_id)
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    stats = await get_link_stats(session, link_id)
    worker = link.worker
    threshold = await get_payout_threshold(session)
    threshold_reached = stats["active"] >= threshold
    progress_text = (
        f"✅ Цель выполнена ({stats['active']}/{threshold})"
        if threshold_reached
        else f"🔄 {stats['active']} / {threshold}"
    )

    safe_name = html.escape(worker.display_name)
    safe_user = f"@{html.escape(worker.username)}" if worker.username else "(без username)"

    text = (
        f"🔗 <b>Слот #{link.slot_number} — {safe_name}</b>\n"
        f"{safe_user}\n\n"
        f"{link.invite_url}\n\n"
        f"📊 <b>Статистика:</b>\n"
        f"  • Всего уникальных: <b>{stats['total']}</b>\n"
        f"  • Активных: <b>{stats['active']}</b>\n"
        f"  • Отписались: <b>{stats['left']}</b>\n\n"
        f"💰 Прогресс до выплаты: {progress_text}\n"
        f"{'⛔ Ссылка отозвана' if link.is_revoked else '✅ Ссылка активна'}"
    )
    await call.message.edit_text(
        text,
        reply_markup=link_detail_kb(
            link_id, back_page, link.is_revoked, threshold_reached=threshold_reached
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    if answer_callback:
        await call.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("link_detail:"))
async def cb_link_detail(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    await show_link_detail(call, session, int(link_id_str), int(page_str))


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
    for idx, sub in enumerate(subs, start=1):
        full_name = html.escape(sub.subscriber_full_name or str(sub.subscriber_tg_id))
        profile_link = f'<a href="tg://user?id={sub.subscriber_tg_id}">{full_name}</a>'
        uname = f" (@{html.escape(sub.subscriber_username)})" if sub.subscriber_username else ""
        status_icon = "✅" if sub.status == SubscriberStatus.joined else "👋"
        joined = sub.joined_at.strftime("%d.%m.%Y %H:%M")

        flags = []
        if not sub.is_unique_global:
            flags.append("🔁 повтор")
        if sub.subscriber_tg_id >= 7_000_000_000 and not sub.subscriber_username:
            flags.append("⚠️ свежий ID без @")

        leave_info = ""
        if sub.status == SubscriberStatus.left and sub.left_at:
            j_dt = sub.joined_at.replace(tzinfo=timezone.utc) if sub.joined_at.tzinfo is None else sub.joined_at
            l_dt = sub.left_at.replace(tzinfo=timezone.utc) if sub.left_at.tzinfo is None else sub.left_at
            mins = max(0, int((l_dt - j_dt).total_seconds() // 60))
            if mins < 60:
                leave_info = f" · вышел через {mins} мин."
            elif mins < 1440:
                leave_info = f" · вышел через {mins // 60} ч."
            else:
                leave_info = f" · вышел через {mins // 1440} дн."

        flag_str = f" · {' | '.join(flags)}" if flags else ""
        entry = (
            f"{idx}. {status_icon} {profile_link}{uname} · <code>{sub.subscriber_tg_id}</code>\n"
            f"    Вступил: {joined}{leave_info}{flag_str}"
        )
        if sum(len(x) + 1 for x in lines) + len(entry) > 3900:
            lines.append("\n<i>…показаны не все (лимит сообщения). Для полного списка нажми «Экспорт CSV».</i>")
            break
        lines.append(entry)

    text = "\n".join(lines)
    await call.message.edit_text(
        text,
        reply_markup=subscribers_list_kb(link_id, back_page),
        parse_mode="HTML",
        disable_web_page_preview=True,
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
    await show_link_detail(call, session, link_id, int(page_str), answer_callback=False)


# ============================================================
# Перевыпустить ссылку
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("reissue_confirm:"))
async def cb_reissue_confirm(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link = await get_link_by_id(session, int(link_id_str))
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return
    await call.message.edit_text(
        f"♻️ Перевыпустить ссылку для слота <b>#{link.slot_number}</b>?\n\n"
        f"Старая ссылка будет отозвана, создана новая.\n"
        f"<b>Статистика вступлений сохранится.</b>",
        reply_markup=reissue_confirm_kb(int(link_id_str), int(page_str)),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("reissue_do:"))
async def cb_reissue_do(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link_id = int(link_id_str)
    link = await get_link_by_id(session, link_id)
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    from bot.services.link_service import reissue_link_for_worker
    new_link = await reissue_link_for_worker(call.bot, session, link)
    if not new_link:
        await call.answer("❌ Не удалось создать ссылку через Telegram API", show_alert=True)
        return

    await call.answer("♻️ Ссылка перевыпущена!", show_alert=True)
    # Показываем карточку новой ссылки
    await show_link_detail(call, session, new_link.id, int(page_str), answer_callback=False)


# ============================================================
# Отметить выплату
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("mark_paid:"))
async def cb_mark_paid(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link = await get_link_by_id(session, int(link_id_str))
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    cp = await mark_checkpoint_paid(session, link.worker_id)
    if cp:
        await call.answer(
            f"💰 Выплата отмечена для {link.worker.display_name}! Новый цикл начат.",
            show_alert=True,
        )
    else:
        await call.answer("⚠️ Нет активного чекпоинта для выплаты", show_alert=True)
    await show_link_detail(call, session, int(link_id_str), int(page_str), answer_callback=False)


# ============================================================
# Удалить ссылку
# ============================================================
@router.callback_query(lambda c: c.data and c.data.startswith("delete_confirm:"))
async def cb_delete_confirm(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link = await get_link_by_id(session, int(link_id_str))
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return
    await call.message.edit_text(
        f"🗑 Удалить слот <b>#{link.slot_number}</b> ({html.escape(link.worker.display_name)})?\n\n"
        f"Ссылка будет отозвана в Telegram (если ещё активна) и полностью удалена из списка.",
        reply_markup=delete_confirm_kb(int(link_id_str), int(page_str)),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("delete_do:"))
async def cb_delete_do(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    _, link_id_str, page_str = call.data.split(":")
    link_id = int(link_id_str)
    link = await get_link_by_id(session, link_id)
    if not link:
        await call.answer("Ссылка не найдена", show_alert=True)
        return

    if not link.is_revoked:
        from bot.services.link_service import safe_revoke_invite_link
        await safe_revoke_invite_link(call.bot, settings.target_channel_id, link.invite_url)

    await delete_link_from_db(session, link_id)
    await call.answer("🗑 Ссылка удалена", show_alert=True)
    await show_links_page(call, session, page=int(page_str), answer_callback=False)


# ============================================================
# Экспорт CSV (одна ссылка)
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
