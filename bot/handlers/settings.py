from __future__ import annotations

import csv
import html
import io
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.keyboards.admin_kb import main_menu_kb, settings_kb
from config import settings
from database.crud import (
    get_admin,
    get_all_subscribers_for_csv,
    get_all_workers,
    get_bot_setting,
    get_max_slots,
    get_payout_threshold,
    get_worker_total_joins,
    get_worker_valid_joins,
    get_worker_valid_joins_period,
    set_bot_setting,
    toggle_admin_notifications,
)

router = Router()
logger = logging.getLogger(__name__)

STATS_PAGE_SIZE = 15


class SettingsFSM(StatesGroup):
    waiting_new_threshold = State()
    waiting_new_max_slots = State()


# ============================================================
# Настройки
# ============================================================
@router.callback_query(lambda c: c.data == "settings")
async def cb_settings(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    admin = await get_admin(session, call.from_user.id)
    notif_on = admin.notifications_enabled if admin else True
    threshold = await get_payout_threshold(session)
    max_slots_val = await get_max_slots(session)
    await call.message.edit_text(
        f"⚙️ <b>Настройки</b>\n\n"
        f"🔔 Уведомления: {'<b>включены</b>' if notif_on else '<b>выключены</b>'}\n"
        f"📦 Порог выплаты: <b>{threshold}</b> чел.\n"
        f"🔢 Макс. слотов: <b>{max_slots_val}</b>",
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


# ============================================================
# Изменить порог выплаты
# ============================================================
@router.callback_query(lambda c: c.data == "change_threshold")
async def cb_change_threshold(call: CallbackQuery, state: FSMContext, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    from bot.keyboards.admin_kb import cancel_kb
    await call.message.edit_text(
        "📦 Введи новый <b>порог выплаты</b> (число людей):",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(SettingsFSM.waiting_new_threshold)
    await call.answer()


@router.message(SettingsFSM.waiting_new_threshold)
async def fsm_got_new_threshold(message: Message, state: FSMContext, session, **kwargs):
    try:
        val = int(message.text.strip())
        assert 1 <= val <= 100000
    except (ValueError, AssertionError):
        await message.answer("⚠️ Нужно целое число от 1 до 100000. Попробуй ещё раз.")
        return
    await set_bot_setting(session, "payout_threshold", str(val))
    await state.clear()
    await message.answer(
        f"✅ Порог выплаты изменён на <b>{val}</b> чел.",
        reply_markup=main_menu_kb(),
        parse_mode="HTML",
    )


# ============================================================
# Изменить макс. слоты
# ============================================================
@router.callback_query(lambda c: c.data == "change_max_slots")
async def cb_change_max_slots(call: CallbackQuery, state: FSMContext, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    from bot.keyboards.admin_kb import cancel_kb
    await call.message.edit_text(
        "🔢 Введи новый <b>лимит слотов</b>:",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(SettingsFSM.waiting_new_max_slots)
    await call.answer()


@router.message(SettingsFSM.waiting_new_max_slots)
async def fsm_got_new_max_slots(message: Message, state: FSMContext, session, **kwargs):
    try:
        val = int(message.text.strip())
        assert 1 <= val <= 100000
    except (ValueError, AssertionError):
        await message.answer("⚠️ Нужно целое число от 1 до 100000. Попробуй ещё раз.")
        return
    await set_bot_setting(session, "max_slots", str(val))
    await state.clear()
    await message.answer(
        f"✅ Лимит слотов изменён на <b>{val}</b>.",
        reply_markup=main_menu_kb(),
        parse_mode="HTML",
    )


# ============================================================
# Общая статистика (с периодом + лидерборд + пагинация)
# ============================================================
def _period_since(period: str) -> datetime | None:
    now = datetime.now(timezone.utc)
    if period == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == "week":
        return now - timedelta(days=7)
    return None  # all time


@router.callback_query(lambda c: c.data == "overall_stats")
async def cb_overall_stats(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    await _show_stats_page(call, session, period="all", page=1)


@router.callback_query(lambda c: c.data and c.data.startswith("stats_period:"))
async def cb_stats_period(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    # stats_period:<period>:<page>
    parts = call.data.split(":")
    period = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1
    await _show_stats_page(call, session, period=period, page=page)


async def _show_stats_page(
    call: CallbackQuery, session, period: str = "all", page: int = 1
) -> None:
    workers = await get_all_workers(session)
    if not workers:
        await call.answer("Нет воркеров в системе", show_alert=True)
        return

    threshold = await get_payout_threshold(session)
    since = _period_since(period)

    # Собираем данные по всем воркерам
    worker_stats = []
    for w in workers:
        vj = await get_worker_valid_joins_period(session, w.id, since=since)
        total = await get_worker_total_joins(session, w.id)
        churn_pct = round((1 - vj / total) * 100) if total > 0 else 0
        worker_stats.append((w, vj, churn_pct))

    # Сортируем по убыванию валидных вступлений (лидерборд)
    worker_stats.sort(key=lambda x: x[1], reverse=True)

    total_workers = len(worker_stats)
    total_pages = max(1, (total_workers + STATS_PAGE_SIZE - 1) // STATS_PAGE_SIZE)
    if page > total_pages:
        page = total_pages

    start = (page - 1) * STATS_PAGE_SIZE
    page_workers = worker_stats[start: start + STATS_PAGE_SIZE]

    period_label = {
        "today": "📅 Сегодня",
        "week": "📅 7 дней",
        "all": "🕓 Всё время",
    }.get(period, "🕓 Всё время")

    total_all = sum(vj for _, vj, _ in worker_stats)
    lines = [
        f"📊 <b>Общая статистика</b> · {period_label}\n"
        f"Страница <b>{page}</b> из <b>{total_pages}</b>  |  Итого: <b>{total_all}</b>\n"
    ]

    medals = {0: "🥇", 1: "🥈", 2: "🥉"}
    for rank_offset, (w, vj, churn_pct) in enumerate(page_workers):
        abs_rank = start + rank_offset
        icon = medals.get(abs_rank, "💰" if vj >= threshold else "🔄")
        churn_str = f" · отписка {churn_pct}%" if churn_pct > 0 else ""
        lines.append(
            f"{icon} {html.escape(w.display_name)}: <b>{vj}</b>"
            f" (порог {threshold}){churn_str}"
        )

    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:3990] + "\n…"

    from bot.keyboards.admin_kb import overall_stats_kb
    await call.message.edit_text(
        text,
        reply_markup=overall_stats_kb(period=period, page=page, total_pages=total_pages),
        parse_mode="HTML",
    )
    await call.answer()


# ============================================================
# Общий CSV-отчёт (все воркеры)
# ============================================================
@router.callback_query(lambda c: c.data == "export_all_csv")
async def cb_export_all_csv(call: CallbackQuery, session, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer("⏳ Формирую отчёт...", show_alert=False)
    subs = await get_all_subscribers_for_csv(session)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "slot", "worker", "tg_id", "username", "full_name",
        "status", "unique", "joined_at", "left_at"
    ])
    for s in subs:
        slot = s.invite_link.slot_number if s.invite_link else ""
        worker_name = s.worker.display_name if s.worker else ""
        writer.writerow([
            slot,
            worker_name,
            s.subscriber_tg_id,
            s.subscriber_username or "",
            s.subscriber_full_name or "",
            s.status.value,
            s.is_unique_global,
            s.joined_at.strftime("%Y-%m-%d %H:%M:%S"),
            s.left_at.strftime("%Y-%m-%d %H:%M:%S") if s.left_at else "",
        ])

    csv_bytes = buf.getvalue().encode("utf-8-sig")
    now_str = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"all_workers_{now_str}.csv"
    await call.message.answer_document(
        BufferedInputFile(csv_bytes, filename=filename),
        caption="📊 Общий отчёт по всем воркерам",
    )
