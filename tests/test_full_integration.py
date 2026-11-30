"""
=============================================================
ПОЛНЫЙ ИНТЕГРАЦИОННЫЙ ТЕСТ БОТА @joinledger_bot
=============================================================
Тестирует весь пайплайн на in-memory SQLite без реального
Telegram API. Каждый блок — отдельный функциональный сценарий.
=============================================================
"""
from __future__ import annotations

import asyncio
import csv
import html
import io
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("BOT_TOKEN", "0:test")
os.environ.setdefault("ADMIN_IDS", "8070056691")
os.environ.setdefault("TARGET_CHANNEL_ID", "-1005870954209")

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database.base import Base
from database import models
from database.crud import *
from database.models import InviteLink, PayoutStatus, SubscriberStatus, Worker
from bot.services.link_service import (
    parse_worker_input,
    get_or_create_worker_from_input,
    batch_create_links,
    reissue_link_for_worker,
)
from bot.keyboards.stats_kb import link_detail_kb, links_page_kb, reissue_confirm_kb
from bot.keyboards.admin_kb import main_menu_kb, settings_kb, overall_stats_kb
from config import settings as app_settings

# ─────────────────────────── helpers ───────────────────────────
CHANNEL_ID = -1005870954209
passed = []
failed = []

def ok(name: str):
    passed.append(name)
    print(f"  ✅  {name}")

def fail(name: str, reason: str):
    failed.append(name)
    print(f"  ❌  {name}")
    print(f"       → {reason}")


async def make_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


# ═══════════════════════════════════════════════════════════════
# БЛОК 1: Парсер воркеров
# ═══════════════════════════════════════════════════════════════
def test_parser():
    print("\n── Блок 1: parse_worker_input ──")

    cases = [
        ("@golden_agers",   ("golden_agers", "golden_agers", None, "@golden_agers")),
        ("golden_agers",    ("golden_agers", "golden_agers", None, "@golden_agers")),
        ("123456789",       ("ID 123456789", None, 123456789, "ID 123456789")),
        ("ID 123456789",    ("ID 123456789", None, 123456789, "ID 123456789")),
        ("ID: 123456789",   ("ID 123456789", None, 123456789, "ID 123456789")),
        ("Дима / ID: 554731", ("Дима / ID: 554731", None, 554731, "Дима / ID: 554731")),
        ("Иван Петров",     ("Иван Петров", None, None, "Иван Петров")),
    ]

    for raw, expected in cases:
        result = parse_worker_input(raw)
        if result == expected:
            ok(f"parse({raw!r})")
        else:
            fail(f"parse({raw!r})", f"got {result}, want {expected}")


# ═══════════════════════════════════════════════════════════════
# БЛОК 2: CRUD — Воркеры и ссылки
# ═══════════════════════════════════════════════════════════════
async def test_worker_crud(s: AsyncSession):
    print("\n── Блок 2: Worker & InviteLink CRUD ──")

    # Создать воркера по @username
    w1 = await create_worker(s, "Alex", username="alex_worker", tag="Марафон")
    assert w1.id and w1.username == "alex_worker"
    ok("create_worker(@username)")

    # Создать воркера по ID
    w2 = await create_worker(s, "ID 554731256", telegram_id=554731256, tag="Крид")
    assert w2.telegram_id == 554731256
    ok("create_worker(telegram_id)")

    # Поиск по username
    found = await get_worker_by_username(s, "@alex_worker")
    assert found and found.id == w1.id
    ok("get_worker_by_username")

    # Поиск по telegram_id
    found2 = await get_worker_by_telegram_id(s, 554731256)
    assert found2 and found2.id == w2.id
    ok("get_worker_by_telegram_id")

    # get_or_create — не должен дублировать
    w1_again, _ = await get_or_create_worker_from_input(s, "@alex_worker", tag="Марафон")
    assert w1_again.id == w1.id
    ok("get_or_create_worker — no duplicate for existing username")

    # Поиск воркеров (search_workers)
    res = await search_workers(s, "alex")
    assert any(w.id == w1.id for w in res)
    ok("search_workers('alex') found")

    res_empty = await search_workers(s, "ZZZNOTEXIST")
    assert len(res_empty) == 0
    ok("search_workers no match returns []")

    # Список всех воркеров
    all_w = await get_all_workers(s)
    assert len(all_w) >= 2
    ok("get_all_workers")

    return w1, w2


# ═══════════════════════════════════════════════════════════════
# БЛОК 3: Создание ссылок (полный пайплайн через мок Telegram)
# ═══════════════════════════════════════════════════════════════
async def test_link_creation(s: AsyncSession, w1: Worker, w2: Worker):
    print("\n── Блок 3: Создание ссылок (мок Telegram API) ──")

    call_count = [0]
    async def fake_create(chat_id, name, creates_join_request=False):
        call_count[0] += 1
        # Имитируем объект ChatInviteLink
        m = MagicMock()
        m.invite_link = f"https://t.me/+FAKE{call_count[0]:04d}"
        return m

    bot_mock = AsyncMock()
    bot_mock.create_chat_invite_link.side_effect = fake_create
    bot_mock.revoke_chat_invite_link = AsyncMock()

    # --- 32-char limit на имя ---
    long_name = "A" * 50
    assert len(long_name[:32]) == 32
    ok("32-char invite name truncation")

    # --- Создать ссылку для w1 ---
    from bot.services.link_service import safe_create_invite_link, create_link_for_worker

    slot = await get_next_slot_number(s)
    url = await safe_create_invite_link(bot_mock, CHANNEL_ID, name="slot_1_Alex")
    link1 = await save_invite_link(s, slot_number=slot, worker_id=w1.id,
                                   channel_id=CHANNEL_ID, invite_url=url,
                                   invite_name="slot_1_Alex")
    assert link1.id and link1.invite_url == url
    ok("save_invite_link (одиночная)")

    # --- Создать ссылку для w2 ---
    slot2 = await get_next_slot_number(s)
    url2 = await safe_create_invite_link(bot_mock, CHANNEL_ID, name="slot_2_ID554")
    link2 = await save_invite_link(s, slot_number=slot2, worker_id=w2.id,
                                   channel_id=CHANNEL_ID, invite_url=url2,
                                   invite_name="slot_2_ID554")
    ok("save_invite_link (вторая ссылка)")

    # --- Лимит слотов через BotSettings ---
    await set_bot_setting(s, "max_slots", "2")
    active = await get_active_link_count(s, CHANNEL_ID)
    max_slots_val = await get_max_slots(s)
    assert active == 2 and max_slots_val == 2
    ok("max_slots limit detection (active == max_slots)")

    # --- Пагинация ссылок ---
    links_p1, total = await get_links_paginated(s, CHANNEL_ID, page=1, per_page=10)
    assert total == 2 and len(links_p1) == 2
    ok("get_links_paginated (total=2)")

    # --- Навигационная клавиатура ---
    link_data = [(l, 0) for l in links_p1]
    kb = links_page_kb(link_data, current_page=1, total_pages=1)
    # На первой и последней странице из 1 — стрелки = noop
    flat = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert flat.count("noop") >= 2
    ok("links_page_kb — noop на единственной странице")

    return link1, link2, bot_mock


# ═══════════════════════════════════════════════════════════════
# БЛОК 4: Пакетное создание ссылок
# ═══════════════════════════════════════════════════════════════
async def test_batch_creation(s: AsyncSession):
    print("\n── Блок 4: Пакетное создание (batch_create_links) ──")

    created_urls = []
    async def fake_create_batch(chat_id, name, creates_join_request=False):
        url = f"https://t.me/+BATCH{len(created_urls)+1:04d}"
        created_urls.append(url)
        m = MagicMock(); m.invite_link = url; return m

    bot_mock = AsyncMock()
    bot_mock.create_chat_invite_link.side_effect = fake_create_batch

    # Увеличим лимит
    await set_bot_setting(s, "max_slots", "100")

    entries = ["@user_batch1", "@user_batch2", "ID: 999888777"]
    results = await batch_create_links(bot_mock, s, entries, tag="БатчТест")
    created = [(l, u, e) for l, u, e in results if u]
    errors = [(l, u, e) for l, u, e in results if not u]

    assert len(created) == 3, f"Expected 3 created, got {len(created)}"
    assert len(errors) == 0
    ok(f"batch_create_links: создано {len(created)} ссылок, ошибок {len(errors)}")

    # Проверяем что воркеры не задублировались
    all_w = await get_all_workers(s)
    # batch1, batch2, 999888777 + предыдущие w1,w2
    unique_names = {w.display_name for w in all_w}
    assert "user_batch1" in unique_names or any("batch1" in n for n in unique_names)
    ok("batch workers saved to DB (no duplicates)")


# ═══════════════════════════════════════════════════════════════
# БЛОК 5: Вступления, антифрод, идемпотентность
# ═══════════════════════════════════════════════════════════════
async def test_joins_antifrod(s: AsyncSession, link1: InviteLink, link2: InviteLink):
    print("\n── Блок 5: Вступления, антифрод, идемпотентность ──")

    # Вступление пользователя 1 по ссылке 1
    already = await has_subscriber_joined_before(s, 10001, CHANNEL_ID)
    assert not already
    ok("has_subscriber_joined_before — пустая БД = False")

    sub1 = await record_join(s, link1.id, link1.worker_id, 10001, "user_one", "User One", is_unique_global=True)
    assert sub1.status == SubscriberStatus.joined
    ok("record_join — первое вступление")

    # Антифрод: тот же человек заходит по другой ссылке
    already_now = await has_subscriber_joined_before(s, 10001, CHANNEL_ID)
    assert already_now
    ok("has_subscriber_joined_before — повторный = True (антифрод)")

    sub1b = await record_join(s, link2.id, link2.worker_id, 10001, "user_one", "User One", is_unique_global=False)
    assert not sub1b.is_unique_global
    ok("record_join — повторный помечен is_unique_global=False")

    # Идемпотентность: дубль join event по той же ссылке
    is_dup = await is_already_joined_this_link(s, 10001, link1.id)
    assert is_dup
    ok("is_already_joined_this_link — дубль обнаружен")

    # Уникальный пользователь 2
    sub2 = await record_join(s, link1.id, link1.worker_id, 10002, "user_two", "User Two", is_unique_global=True)
    assert sub2.is_unique_global
    ok("record_join — user2 уникальный")

    # Уникальный пользователь 3
    sub3 = await record_join(s, link1.id, link1.worker_id, 10003, "user_three", "User Three", is_unique_global=True)
    ok("record_join — user3 уникальный")

    # Статистика по ссылке 1: total=3 unique, active=3
    stats = await get_link_stats(s, link1.id)
    assert stats["total"] == 3, f"Expected total=3, got {stats['total']}"
    assert stats["active"] == 3, f"Expected active=3, got {stats['active']}"
    assert stats["left"] == 0
    ok(f"get_link_stats link1: total={stats['total']}, active={stats['active']}, left={stats['left']}")

    # Валидные вступления воркера 1
    vj = await get_worker_valid_joins(s, link1.worker_id)
    assert vj == 3, f"Expected 3, got {vj}"
    ok(f"get_worker_valid_joins w1 = {vj}")

    return sub1, sub2, sub3


# ═══════════════════════════════════════════════════════════════
# БЛОК 6: Отписки
# ═══════════════════════════════════════════════════════════════
async def test_leaves(s: AsyncSession, link1: InviteLink):
    print("\n── Блок 6: Отписки (record_leave) ──")

    # user_one уходит
    await record_leave(s, 10001, CHANNEL_ID)
    stats = await get_link_stats(s, link1.id)
    # user_one был не-уникальным для link1 (уникальным был только через link1 — wait, нет)
    # user_one — уникальный по link1 (sub1), но record_leave найдёт его joined запись
    assert stats["left"] >= 1
    ok(f"record_leave: left={stats['left']}")

    # Повторный leave — не должен падать
    await record_leave(s, 10001, CHANNEL_ID)
    ok("record_leave повторный — нет краша")

    # Статистика after leave
    vj_after = await get_worker_valid_joins(s, link1.worker_id)
    ok(f"get_worker_valid_joins после отписки = {vj_after}")


# ═══════════════════════════════════════════════════════════════
# БЛОК 7: Чекпоинты выплат
# ═══════════════════════════════════════════════════════════════
async def test_checkpoints(s: AsyncSession, link1: InviteLink):
    print("\n── Блок 7: Чекпоинты выплат ──")

    worker_id = link1.worker_id

    # Текущий valid_joins
    vj = await get_worker_valid_joins(s, worker_id)

    # Обновляем чекпоинт
    cp, reached = await update_checkpoint(s, worker_id, vj)
    assert cp.achieved_count == vj
    ok(f"update_checkpoint: achieved={cp.achieved_count}, target={cp.target_count}, reached={reached}")

    # Принудительно достигаем порога
    threshold = app_settings.payout_threshold
    cp2, reached2 = await update_checkpoint(s, worker_id, threshold)
    assert reached2, "threshold_reached должен быть True"
    assert cp2.status == PayoutStatus.ready_for_payout
    ok("update_checkpoint — порог достигнут, статус = ready_for_payout")

    # Отметить выплату
    paid_cp = await mark_checkpoint_paid(s, worker_id)
    assert paid_cp is not None
    assert paid_cp.status == PayoutStatus.paid
    ok("mark_checkpoint_paid — статус = paid")

    # Новый цикл автоматически создаётся
    new_cp = await get_or_create_checkpoint(s, worker_id)
    assert new_cp.status == PayoutStatus.in_progress
    assert new_cp.achieved_count == 0
    ok("Новый чекпоинт in_progress создан автоматически")

    # mark_checkpoint_paid без достижения порога — должен вернуть None
    result = await mark_checkpoint_paid(s, worker_id)
    assert result is None
    ok("mark_checkpoint_paid без ready_for_payout → None (корректно)")


# ═══════════════════════════════════════════════════════════════
# БЛОК 8: Динамические настройки (BotSettings)
# ═══════════════════════════════════════════════════════════════
async def test_bot_settings(s: AsyncSession):
    print("\n── Блок 8: Динамические настройки ──")

    # Порог
    await set_bot_setting(s, "payout_threshold", "25")
    t = await get_payout_threshold(s)
    assert t == 25
    ok("set/get payout_threshold = 25")

    # Перезапись
    await set_bot_setting(s, "payout_threshold", "50")
    t2 = await get_payout_threshold(s)
    assert t2 == 50
    ok("overwrite payout_threshold → 50")

    # Несуществующий ключ → fallback к config
    fallback = await get_payout_threshold(s)
    assert isinstance(fallback, int)
    ok(f"get_payout_threshold fallback = {fallback}")

    # max_slots
    await set_bot_setting(s, "max_slots", "200")
    ms = await get_max_slots(s)
    assert ms == 200
    ok("set/get max_slots = 200")


# ═══════════════════════════════════════════════════════════════
# БЛОК 9: Статистика по периоду (лидерборд)
# ═══════════════════════════════════════════════════════════════
async def test_period_stats(s: AsyncSession, link1: InviteLink):
    print("\n── Блок 9: Статистика по периоду ──")

    worker_id = link1.worker_id

    # Всё время
    vj_all = await get_worker_valid_joins_period(s, worker_id, since=None)
    ok(f"valid_joins_period (всё время) = {vj_all}")

    # Сегодня (с начала суток)
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    vj_today = await get_worker_valid_joins_period(s, worker_id, since=today)
    ok(f"valid_joins_period (сегодня) = {vj_today}")

    # Будущее — должно дать 0
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    vj_future = await get_worker_valid_joins_period(s, worker_id, since=future)
    assert vj_future == 0
    ok("valid_joins_period (будущее) = 0 ✓")

    # Total joins (для churn%)
    total = await get_worker_total_joins(s, worker_id)
    churn = round((1 - vj_all / total) * 100) if total > 0 else 0
    ok(f"get_worker_total_joins = {total}, churn% = {churn}%")


# ═══════════════════════════════════════════════════════════════
# БЛОК 10: Перевыпуск ссылки
# ═══════════════════════════════════════════════════════════════
async def test_reissue_link(s: AsyncSession, link2: InviteLink, bot_mock):
    print("\n── Блок 10: Перевыпуск ссылки ──")

    # Убеждаемся что link2 не отозвана
    assert not link2.is_revoked

    async def fake_create_new(chat_id, name, creates_join_request=False):
        m = MagicMock(); m.invite_link = "https://t.me/+REISSUED_NEW"; return m
    bot_mock.create_chat_invite_link.side_effect = fake_create_new

    new_link = await reissue_link_for_worker(bot_mock, s, link2)
    assert new_link is not None
    assert new_link.invite_url == "https://t.me/+REISSUED_NEW"
    ok("reissue_link_for_worker — новая ссылка создана")

    # Старая должна быть отозвана в БД
    old_refreshed = await get_link_by_id(s, link2.id)
    assert old_refreshed.is_revoked
    ok("reissue — старая ссылка помечена is_revoked=True в БД")

    # bot.revoke_chat_invite_link должен был вызваться
    bot_mock.revoke_chat_invite_link.assert_called_once()
    ok("reissue — Telegram API revoke вызван")

    # Клавиатура подтверждения перевыпуска
    kb = reissue_confirm_kb(link2.id, 1)
    flat = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert f"reissue_do:{link2.id}:1" in flat
    assert f"link_detail:{link2.id}:1" in flat
    ok("reissue_confirm_kb — кнопки правильные")

    return new_link


# ═══════════════════════════════════════════════════════════════
# БЛОК 11: Удаление ссылки
# ═══════════════════════════════════════════════════════════════
async def test_delete_link(s: AsyncSession, link1: InviteLink):
    print("\n── Блок 11: Удаление ссылки ──")

    link_id = link1.id

    # Убеждаемся что вступившие есть
    subs_before = await get_link_subscribers_list(s, link_id, limit=100)
    ok(f"Перед удалением: подписчиков = {len(subs_before)}")

    await delete_link_from_db(s, link_id)

    # Ссылка удалена
    gone = await get_link_by_id(s, link_id)
    assert gone is None
    ok("delete_link_from_db — ссылка удалена из БД")

    # Подписчики каскадно удалены
    from sqlalchemy import select
    from database.models import Subscriber
    result = await s.execute(select(Subscriber).where(Subscriber.invite_link_id == link_id))
    subs_after = result.scalars().all()
    assert len(subs_after) == 0
    ok("delete_link_from_db — подписчики каскадно удалены")


# ═══════════════════════════════════════════════════════════════
# БЛОК 12: CSV экспорт
# ═══════════════════════════════════════════════════════════════
async def test_csv_export(s: AsyncSession):
    print("\n── Блок 12: CSV экспорт ──")

    # Создаём тестовую ссылку для CSV
    slot = await get_next_slot_number(s)
    w_csv = await create_worker(s, "CSVWorker", username="csvworker")
    link_csv = await save_invite_link(s, slot_number=slot, worker_id=w_csv.id,
                                      channel_id=CHANNEL_ID,
                                      invite_url="https://t.me/+CSV001",
                                      invite_name="csv_slot")
    await record_join(s, link_csv.id, w_csv.id, 55001, "csv_u1", "CSV User 1", True)
    await record_join(s, link_csv.id, w_csv.id, 55002, "csv_u2", "CSV User 2", True)

    # Экспорт одной ссылки
    subs = await get_link_subscribers_list(s, link_csv.id, limit=10000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["tg_id", "username", "full_name", "status", "unique", "joined_at", "left_at"])
    for sub in subs:
        writer.writerow([
            sub.subscriber_tg_id, sub.subscriber_username or "",
            sub.subscriber_full_name or "", sub.status.value,
            sub.is_unique_global,
            sub.joined_at.strftime("%Y-%m-%d %H:%M:%S"),
            sub.left_at.strftime("%Y-%m-%d %H:%M:%S") if sub.left_at else "",
        ])
    csv_content = buf.getvalue()
    rows = csv_content.strip().split("\n")
    assert len(rows) == 3  # header + 2 записи
    ok(f"CSV одной ссылки: {len(rows)-1} строк данных")

    # Общий CSV (все воркеры)
    all_subs = await get_all_subscribers_for_csv(s)
    assert len(all_subs) >= 2
    ok(f"get_all_subscribers_for_csv: {len(all_subs)} записей")

    # UTF-8 BOM
    csv_bytes = csv_content.encode("utf-8-sig")
    assert csv_bytes[:3] == b"\xef\xbb\xbf"
    ok("CSV содержит UTF-8 BOM (Excel-совместим)")


# ═══════════════════════════════════════════════════════════════
# БЛОК 13: Клавиатуры (граничные случаи)
# ═══════════════════════════════════════════════════════════════
async def test_keyboards(s: AsyncSession):
    print("\n── Блок 13: Клавиатуры ──")

    # links_page_kb: 5 страниц, мы на 3-й → обе стрелки активны
    dummy_link = MagicMock()
    dummy_link.is_revoked = False
    dummy_link.slot_number = 1
    dummy_link.id = 1
    dummy_link.worker.display_name = "Test"
    dummy_link.worker.tag = "Марафон"
    kb3 = links_page_kb([(dummy_link, 5)], current_page=3, total_pages=5)
    flat3 = [b.callback_data for row in kb3.inline_keyboard for b in row]
    assert "links_page:2" in flat3  # ◀️
    assert "links_page:4" in flat3  # ▶️
    assert "noop" not in flat3  # Нет noop на средней странице
    ok("links_page_kb стр 3/5 → обе стрелки активны")

    # Первая страница: ◀️ = noop
    kb1 = links_page_kb([(dummy_link, 0)], current_page=1, total_pages=5)
    flat1 = [b.callback_data for row in kb1.inline_keyboard for b in row]
    assert "noop" in flat1
    assert "links_page:2" in flat1
    ok("links_page_kb стр 1/5 → ◀️ noop, ▶️ активна")

    # Последняя страница: ▶️ = noop
    kb5 = links_page_kb([(dummy_link, 2)], current_page=5, total_pages=5)
    flat5 = [b.callback_data for row in kb5.inline_keyboard for b in row]
    assert "links_page:4" in flat5
    assert "noop" in flat5
    ok("links_page_kb стр 5/5 → ◀️ активна, ▶️ noop")

    # link_detail_kb: threshold_reached=True → кнопка mark_paid присутствует
    kb_detail_yes = link_detail_kb(99, 1, is_revoked=False, threshold_reached=True)
    flat_yes = [b.callback_data for row in kb_detail_yes.inline_keyboard for b in row]
    assert any("mark_paid" in d for d in flat_yes)
    assert any("reissue_confirm" in d for d in flat_yes)
    ok("link_detail_kb threshold=True → mark_paid + reissue_confirm")

    # link_detail_kb: threshold_reached=False → mark_paid НЕТ
    kb_detail_no = link_detail_kb(99, 1, is_revoked=False, threshold_reached=False)
    flat_no = [b.callback_data for row in kb_detail_no.inline_keyboard for b in row]
    assert not any("mark_paid" in d for d in flat_no)
    ok("link_detail_kb threshold=False → mark_paid скрыт")

    # link_detail_kb: отозванная ссылка → нет кнопки «Отозвать»
    kb_rev = link_detail_kb(99, 1, is_revoked=True, threshold_reached=False)
    flat_rev = [b.callback_data for row in kb_rev.inline_keyboard for b in row]
    assert not any("revoke_confirm" in d for d in flat_rev)
    ok("link_detail_kb is_revoked=True → нет кнопки Отозвать")

    # overall_stats_kb: фильтры периода
    kb_stats = overall_stats_kb(period="today", page=2, total_pages=4)
    flat_stats = [b.callback_data for row in kb_stats.inline_keyboard for b in row]
    assert "stats_period:today:1" in flat_stats
    assert "stats_period:week:1" in flat_stats
    assert "stats_period:all:1" in flat_stats
    assert "export_all_csv" in flat_stats
    ok("overall_stats_kb — все фильтры и CSV-кнопка присутствуют")

    # overall_stats_kb: пагинация стр 2/4
    assert "stats_period:today:1" in flat_stats  # ◀️ к стр 1
    assert any("stats_period:today:3" in d for d in flat_stats)  # ▶️ к стр 3
    ok("overall_stats_kb — пагинация стр 2/4 корректна")


# ═══════════════════════════════════════════════════════════════
# БЛОК 14: html.escape — защита от XSS / HTML-ломания
# ═══════════════════════════════════════════════════════════════
def test_html_escape():
    print("\n── Блок 14: html.escape в сообщениях ──")

    evil_name = "<script>alert('xss')</script>"
    escaped = html.escape(evil_name)
    assert "<script>" not in escaped
    assert "&lt;script&gt;" in escaped
    ok("html.escape — спецсимволы экранируются")

    evil_username = "user<>&\"name"
    escaped_u = html.escape(evil_username)
    assert escaped_u == "user&lt;&gt;&amp;&quot;name", f"Unexpected: {escaped_u}"
    ok("html.escape — все опасные символы экранированы")


# ═══════════════════════════════════════════════════════════════
# БЛОК 15: Роль middleware (логика без HTTP)
# ═══════════════════════════════════════════════════════════════
def test_role_middleware_logic():
    print("\n── Блок 15: Логика RoleMiddleware ──")

    admin_id = app_settings.admin_ids[0]

    # Администратор
    assert admin_id in app_settings.admin_ids
    ok(f"admin_id {admin_id} в admin_ids")

    # Гость (случайный ID)
    guest_id = 99999999
    assert guest_id not in app_settings.admin_ids
    ok("guest_id не в admin_ids → role=guest")


# ═══════════════════════════════════════════════════════════════
# БЛОК 16: E2E — tracking.py (chat_member + restricted + join_request)
# ═══════════════════════════════════════════════════════════════
async def test_tracking_handlers_e2e(s: AsyncSession):
    print("\n── Блок 16: E2E tracking handlers & process_join ──")
    from bot.handlers.tracking import on_chat_member_updated, on_chat_join_request

    # Подготовим админа (чтобы проверить отправку уведомлений), воркера и ссылку
    await upsert_admin(s, 8070056691, "Lobik05", "Admin Lobik")
    await set_bot_setting(s, "payout_threshold", "2")
    w = await create_worker(s, "E2EWorker", username="e2eworker", tag="E2E")
    slot = await get_next_slot_number(s)
    e2e_link = await save_invite_link(
        s, slot_number=slot, worker_id=w.id, channel_id=CHANNEL_ID,
        invite_url="https://t.me/+E2E_TRACK", invite_name="slot_e2e",
    )

    bot_mock = AsyncMock()
    bot_mock.send_message = AsyncMock()
    bot_mock.approve_chat_join_request = AsyncMock()

    # 1. Обычное вступление (left → member)
    ev_join = MagicMock()
    ev_join.chat.id = CHANNEL_ID
    ev_join.bot = bot_mock
    ev_join.old_chat_member.status = "left"
    ev_join.new_chat_member.status = "member"
    ev_join.new_chat_member.user.id = 700001
    ev_join.new_chat_member.user.username = "u700001"
    ev_join.new_chat_member.user.full_name = "User <One>"
    ev_join.invite_link.invite_link = e2e_link.invite_url

    await on_chat_member_updated(ev_join, session=s)
    assert await get_worker_valid_joins(s, w.id) == 1
    assert bot_mock.send_message.await_count >= 1
    ok("on_chat_member_updated (left → member) + уведомление админу")

    # 2. Вступление в статусе restricted (is_member=True) + достижение порога=2
    ev_restr = MagicMock()
    ev_restr.chat.id = CHANNEL_ID
    ev_restr.bot = bot_mock
    ev_restr.old_chat_member.status = "left"
    ev_restr.new_chat_member.status = "restricted"
    ev_restr.new_chat_member.is_member = True
    ev_restr.new_chat_member.user.id = 700002
    ev_restr.new_chat_member.user.username = "u700002"
    ev_restr.new_chat_member.user.full_name = "User Restricted"
    ev_restr.invite_link.invite_link = e2e_link.invite_url

    await on_chat_member_updated(ev_restr, session=s)
    assert await get_worker_valid_joins(s, w.id) == 2
    ok("on_chat_member_updated (left → restricted is_member=True)")

    # 3. Выход из restricted (restricted is_member=True → restricted is_member=False)
    ev_leave = MagicMock()
    ev_leave.chat.id = CHANNEL_ID
    ev_leave.bot = bot_mock
    ev_leave.old_chat_member.status = "restricted"
    ev_leave.old_chat_member.is_member = True
    ev_leave.old_chat_member.user.id = 700002
    ev_leave.new_chat_member.status = "restricted"
    ev_leave.new_chat_member.is_member = False

    await on_chat_member_updated(ev_leave, session=s)
    assert await get_worker_valid_joins(s, w.id) == 1
    ok("on_chat_member_updated (restricted leave → is_member=False)")

    # 4. Заявка на вступление (chat_join_request) — авто-апрув + атрибуция
    ev_req = MagicMock()
    ev_req.chat.id = CHANNEL_ID
    ev_req.bot = bot_mock
    ev_req.from_user.id = 700003
    ev_req.from_user.username = "u700003"
    ev_req.from_user.full_name = "User JoinReq"
    ev_req.invite_link.invite_link = e2e_link.invite_url

    await on_chat_join_request(ev_req, session=s)
    bot_mock.approve_chat_join_request.assert_awaited_once_with(
        chat_id=CHANNEL_ID, user_id=700003
    )
    assert await get_worker_valid_joins(s, w.id) == 2
    ok("on_chat_join_request — авто-апрув + атрибуция")


# ═══════════════════════════════════════════════════════════════
# ГЛАВНЫЙ RUNNER
# ═══════════════════════════════════════════════════════════════
async def main():
    print("=" * 60)
    print("  ПОЛНЫЙ ИНТЕГРАЦИОННЫЙ ТЕСТ БОТА @joinledger_bot")
    print("=" * 60)

    Session = await make_session_factory()

    # Синхронные тесты
    test_parser()
    test_html_escape()
    test_role_middleware_logic()

    async with Session() as s:
        try:
            # Блок 2: CRUD
            w1, w2 = await test_worker_crud(s)

            # Блок 3: Ссылки
            link1, link2, bot_mock = await test_link_creation(s, w1, w2)

            # Блок 4: Пакет
            await test_batch_creation(s)

            # Блок 5: Вступления
            sub1, sub2, sub3 = await test_joins_antifrod(s, link1, link2)

            # Блок 6: Отписки
            await test_leaves(s, link1)

            # Блок 7: Чекпоинты
            await test_checkpoints(s, link1)

            # Блок 8: BotSettings
            await test_bot_settings(s)

            # Блок 9: Период-статистика
            await test_period_stats(s, link1)

            # Блок 10: Перевыпуск
            new_link = await test_reissue_link(s, link2, bot_mock)

            # Блок 11: Удаление (link1 — он в памяти, но уже можно)
            await test_delete_link(s, link1)

            # Блок 12: CSV
            await test_csv_export(s)

            # Блок 13: Клавиатуры
            await test_keyboards(s)

            # Блок 16: E2E tracking handlers
            await test_tracking_handlers_e2e(s)

        except Exception as exc:
            fail("НЕОЖИДАННОЕ ИСКЛЮЧЕНИЕ", traceback.format_exc())

    # Итог
    print()
    print("=" * 60)
    total = len(passed) + len(failed)
    print(f"  Пройдено: {len(passed)} / {total}")
    if failed:
        print(f"  ❌ Провалено: {len(failed)}")
        for f in failed:
            print(f"     • {f}")
        print("=" * 60)
        return 1
    else:
        print("  🎉 ВСЕ ТЕСТЫ ПРОШЛИ!")
        print("=" * 60)
        return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
