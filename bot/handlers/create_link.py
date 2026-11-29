from __future__ import annotations

import html

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.keyboards.admin_kb import cancel_kb, main_menu_kb
from bot.services.link_service import (
    batch_create_links,
    create_link_for_worker,
    get_or_create_worker_from_input,
)

router = Router()


class CreateLinkFSM(StatesGroup):
    choosing_mode = State()
    waiting_username = State()
    waiting_tag = State()
    waiting_batch_list = State()
    waiting_batch_tag = State()


# ============================================================
# Точка входа — кнопка «Создать ссылку»
# ============================================================
@router.callback_query(lambda c: c.data == "create_link")
async def cb_create_link(call: CallbackQuery, state: FSMContext, role: str, **kwargs):
    if role != "admin":
        await call.answer("Нет доступа", show_alert=True)
        return
    from bot.keyboards.create_link_kb import mode_choice_kb
    await call.message.edit_text(
        "➕ <b>Создание ссылки</b>\n\nВыбери режим:",
        reply_markup=mode_choice_kb(),
        parse_mode="HTML",
    )
    await state.set_state(CreateLinkFSM.choosing_mode)
    await call.answer()


# ============================================================
# Одиночный режим
# ============================================================
@router.callback_query(lambda c: c.data == "mode_single", CreateLinkFSM.choosing_mode)
async def cb_mode_single(call: CallbackQuery, state: FSMContext, **kwargs):
    await call.message.edit_text(
        "👤 Введи <b>@username</b>, <b>ID</b> или <b>Имя / ID: 123456</b> воркера:",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(CreateLinkFSM.waiting_username)
    await call.answer()


@router.message(CreateLinkFSM.waiting_username, F.text)
async def fsm_got_username(message: Message, state: FSMContext, **kwargs):
    await state.update_data(username=message.text.strip())
    await message.answer(
        "🏷 Введи тег потока (например: <code>Марафон</code>) или пропусти командой /skip:",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(CreateLinkFSM.waiting_tag)


@router.message(CreateLinkFSM.waiting_tag, Command("skip"))
async def fsm_skip_tag(message: Message, state: FSMContext, session, **kwargs):
    data = await state.get_data()
    await _finish_single_creation(message, state, session, data["username"], "Марафон")


@router.message(CreateLinkFSM.waiting_tag, F.text)
async def fsm_got_tag(message: Message, state: FSMContext, session, **kwargs):
    data = await state.get_data()
    await _finish_single_creation(message, state, session, data["username"], message.text.strip())


async def _finish_single_creation(
    message: Message, state: FSMContext, session, raw_input: str, tag: str
) -> None:
    worker, label = await get_or_create_worker_from_input(session, raw_input, tag=tag)
    link = await create_link_for_worker(message.bot, session, worker, tag=tag)
    if link:
        await message.answer(
            f"✅ <b>Ссылка создана!</b>\n\n"
            f"Воркер: <b>{html.escape(worker.display_name)}</b>\n"
            f"Слот: <b>#{link.slot_number}</b>\n"
            f"{html.escape(label)} — {link.invite_url}",
            reply_markup=main_menu_kb(),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    else:
        await message.answer(
            "❌ Не удалось создать ссылку. Лимит слотов или ошибка Telegram API.",
            reply_markup=main_menu_kb(),
        )
    await state.clear()


# ============================================================
# Массовый режим
# ============================================================
@router.callback_query(lambda c: c.data == "mode_batch", CreateLinkFSM.choosing_mode)
async def cb_mode_batch(call: CallbackQuery, state: FSMContext, **kwargs):
    await call.message.edit_text(
        "📋 <b>Пакетное создание ссылок</b>\n\n"
        "Отправь список воркеров — каждый с новой строки.\n"
        "Поддерживаются <code>@username</code>, <code>ID 123456</code> и <code>Имя / ID: 123456</code>.\n\n"
        "Пример:\n<code>@golden_agers\n@SOB_WWH\nD / ID: 5547311256</code>",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(CreateLinkFSM.waiting_batch_list)
    await call.answer()


@router.message(CreateLinkFSM.waiting_batch_list, F.text)
async def fsm_got_batch_list(message: Message, state: FSMContext, **kwargs):
    entries = [line.strip() for line in message.text.split("\n") if line.strip()]
    if not entries:
        await message.answer("⚠️ Список пустой. Попробуй ещё раз.")
        return
    await state.update_data(entries=entries)
    await message.answer(
        f"📝 Принято воркеров: <b>{len(entries)}</b>\n\n"
        "🏷 Введи тег потока (например: <code>Марафон</code>) или пропусти командой /skip:",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(CreateLinkFSM.waiting_batch_tag)


@router.message(CreateLinkFSM.waiting_batch_tag, Command("skip"))
async def fsm_batch_skip_tag(message: Message, state: FSMContext, session, **kwargs):
    data = await state.get_data()
    await _finish_batch_creation(message, state, session, data["entries"], "Марафон")


@router.message(CreateLinkFSM.waiting_batch_tag, F.text)
async def fsm_batch_got_tag(message: Message, state: FSMContext, session, **kwargs):
    data = await state.get_data()
    await _finish_batch_creation(message, state, session, data["entries"], message.text.strip())


async def _finish_batch_creation(
    message: Message, state: FSMContext, session, entries: list[str], tag: str
) -> None:
    await message.answer(f"⏳ Создаю ссылки для {len(entries)} воркеров (тег: {html.escape(tag)})...")

    results = await batch_create_links(message.bot, session, entries, tag=tag)

    lines = []
    for label, url, err in results:
        safe_label = html.escape(label)
        if url:
            lines.append(f"{safe_label} — {url}")
        else:
            lines.append(f"{safe_label} — ❌ {html.escape(err or 'Ошибка')}")

    result_text = "\n\n".join(lines)
    # Разбиваем по строкам, чтобы не рвать ссылку посередине
    current_chunk = ""
    for block in lines:
        addition = (block + "\n\n")
        if len(current_chunk) + len(addition) > 3900:
            await message.answer(current_chunk.strip(), parse_mode="HTML", disable_web_page_preview=True)
            current_chunk = addition
        else:
            current_chunk += addition
    if current_chunk.strip():
        await message.answer(current_chunk.strip(), parse_mode="HTML", disable_web_page_preview=True)

    created_count = sum(1 for _, url, _ in results if url)
    failed_count = len(results) - created_count
    status_text = (
        f"✅ Готово! Создано ссылок: <b>{created_count}</b>"
        if failed_count == 0
        else f"⚠️ Завершено. Создано: <b>{created_count}</b>, ошибок: <b>{failed_count}</b>"
    )
    await message.answer(status_text, reply_markup=main_menu_kb(), parse_mode="HTML")
    await state.clear()


# ============================================================
# Отмена FSM
# ============================================================
@router.callback_query(lambda c: c.data == "cancel_fsm")
async def cb_cancel(call: CallbackQuery, state: FSMContext, **kwargs):
    await state.clear()
    await call.message.edit_text(
        "❌ Отменено. Возврат в главное меню.",
        reply_markup=main_menu_kb(),
    )
    await call.answer()
