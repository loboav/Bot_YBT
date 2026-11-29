from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from config import settings


class RoleMiddleware(BaseMiddleware):
    """
    Добавляет в data['role'] строку 'admin' | 'worker' | 'guest'.
    Использует data['event_from_user'] — стандартный ключ aiogram 3.x для update middleware.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        from database.crud import (
            get_worker_by_telegram_id,
            get_worker_by_username,
            update_worker_telegram_id,
        )

        # aiogram 3.x кладёт пользователя в data["event_from_user"] для всех типов апдейтов
        user = data.get("event_from_user")

        role = "guest"
        if user:
            if user.id in settings.admin_ids:
                role = "admin"
            else:
                session = data.get("session")
                if session:
                    worker = await get_worker_by_telegram_id(session, user.id)
                    if not worker and user.username:
                        worker = await get_worker_by_username(session, user.username)
                        if worker:
                            await update_worker_telegram_id(session, worker.id, user.id)
                            worker.telegram_id = user.id
                    if worker:
                        role = "worker"
                        data["worker"] = worker

        data["role"] = role
        return await handler(event, data)
