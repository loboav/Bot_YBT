from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent

from bot.handlers import (
    admin_menu_router,
    create_link_router,
    stats_router,
    tracking_router,
    worker_cabinet_router,
)
from bot.handlers.settings import router as settings_router
from bot.middlewares import DbSessionMiddleware, RoleMiddleware
from config import settings
from database.base import Base, engine

logger = logging.getLogger(__name__)


async def on_startup(bot: Bot) -> None:
    """Проверка прав бота и инициализация БД."""
    # Создаём таблицы при первом запуске
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("БД инициализирована")

    # Устанавливаем команды для синей кнопки «Меню» в Telegram
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню / Кабинет"),
        BotCommand(command="stats", description="Мои ссылки и статистика"),
    ])

    # Проверяем права бота в целевом канале
    try:
        member = await bot.get_chat_member(settings.target_channel_id, bot.id)
        if not getattr(member, "can_invite_users", False):
            logger.warning(
                "ВНИМАНИЕ: бот не имеет прав can_invite_users в канале %s",
                settings.target_channel_id,
            )
        else:
            logger.info("Бот имеет права в канале ✅")
    except Exception as exc:
        logger.error("Не удалось проверить права бота: %s", exc)


async def main() -> None:
    logging.basicConfig(
        level=logging.DEBUG if settings.debug else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s: %(message)s",
    )

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    dp = Dispatcher(storage=MemoryStorage())

    # Middleware (порядок важен: сначала сессия, потом роль)
    dp.update.middleware(DbSessionMiddleware())
    dp.update.middleware(RoleMiddleware())

    # Роутеры
    dp.include_router(tracking_router)      # Высокий приоритет — chat_member
    dp.include_router(admin_menu_router)
    dp.include_router(create_link_router)
    dp.include_router(stats_router)
    dp.include_router(settings_router)
    dp.include_router(worker_cabinet_router)

    dp.startup.register(on_startup)

    @dp.error()
    async def on_error(event: ErrorEvent):
        if isinstance(event.exception, TelegramBadRequest) and "query is too old" in str(event.exception):
            logger.warning("Пропущен устаревший callback_query")
            return True
        logger.exception("Необработанная ошибка: %s", event.exception)
        return False

    logger.info("Бот запускается...")
    await dp.start_polling(
        bot,
        allowed_updates=[
            "message",
            "callback_query",
            "chat_member",
            "chat_join_request",
        ],
    )


if __name__ == "__main__":
    asyncio.run(main())
