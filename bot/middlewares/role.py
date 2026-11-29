from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject

from config import settings


class RoleMiddleware(BaseMiddleware):
    """
    Добавляет в data['role'] строку 'admin' | 'worker' | 'guest'.
    Для worker также добавляет data['worker_id'] (worker.id из БД).
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        from database.crud import get_worker_by_telegram_id

        user = None
        if isinstance(event, (Message, CallbackQuery)):
            user = event.from_user

        role = "guest"
        if user:
            if user.id in settings.admin_ids:
                role = "admin"
            else:
                session = data.get("session")
                if session:
                    worker = await get_worker_by_telegram_id(session, user.id)
                    if worker:
                        role = "worker"
                        data["worker"] = worker

        data["role"] = role
        return await handler(event, data)
