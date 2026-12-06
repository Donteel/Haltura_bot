import logging
from typing import Callable, Dict, Any, Awaitable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from utils.config import orm_reminders


class ReminderActivityMiddleware(BaseMiddleware):
    """
    Любое сообщение или нажатие кнопки от пользователя значит, что он вернулся:
    снимаем отметку «заблокировал бота» и счётчик напоминаний без реакции.
    """

    async def __call__(self,
                       handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject,
                       data: Dict[str, Any]
                       ):
        user = data.get("event_from_user")
        if user is not None:
            try:
                await orm_reminders.mark_active(user.id)
            except Exception as e:
                logging.error(f"Не удалось отметить активность пользователя {user.id}: {e}")

        return await handler(event, data)
