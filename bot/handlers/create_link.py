from __future__ import annotations

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.keyboards.admin_kb import cancel_kb, main_menu_kb
from bot.services.link_service import batch_create_links, create_link_for_worker
from config import settings
from database.crud import (
    create_worker,
    get_worker_by_username,
)

router = Router()


class CreateLinkFSM(StatesGroup):
    choosing_mode = State()
    waiting_username = State()
    waiting_tag = State()
    waiting_batch_list = State()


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
        "👤 Введи <b>@username</b> воркера (или просто имя):",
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
    message: Message, state: FSMContext, session, username_raw: str, tag: str
) -> None:
    username = username_raw.lstrip("@")
    worker = await get_worker_by_username(session, username)
    if not worker:
        worker = await create_worker(session, display_name=username, username=username, tag=tag)

    link = await create_link_for_worker(message.bot, session, worker, tag=tag)
    if link:
        await message.answer(
            f"✅ Ссылка создана!\n\n"
            f"Воркер: <b>{worker.display_name}</b>\n"
            f"Слот: <b>#{link.slot_number}</b>\n"
            f"Ссылка: <code>{link.invite_url}</code>",
            reply_markup=main_menu_kb(),
            parse_mode="HTML",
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
        "Отправь список <b>@username</b> воркеров — каждый с новой строки.\n\n"
        "Пример:\n<code>@golden_agers\n@SOB_WWH\n@RyannnTF</code>",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await state.set_state(CreateLinkFSM.waiting_batch_list)
    await call.answer()


@router.message(CreateLinkFSM.waiting_batch_list, F.text)
async def fsm_got_batch(message: Message, state: FSMContext, session, **kwargs):
    usernames = [line.strip() for line in message.text.split("\n") if line.strip()]
    if not usernames:
        await message.answer("⚠️ Список пустой. Попробуй ещё раз.")
        return

    await message.answer(f"⏳ Создаю ссылки для {len(usernames)} воркеров...")

    results = await batch_create_links(message.bot, session, usernames)

    lines = []
    for username, url, err in results:
        if url:
            lines.append(f"{username} — <code>{url}</code>")
        else:
            lines.append(f"{username} — ❌ {err}")

    result_text = "\n".join(lines)
    # Разбиваем на части по 4000 символов (лимит Telegram ~4096)
    for chunk in [result_text[i:i+4000] for i in range(0, len(result_text), 4000)]:
        await message.answer(chunk, parse_mode="HTML")

    await message.answer("✅ Готово!", reply_markup=main_menu_kb())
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
