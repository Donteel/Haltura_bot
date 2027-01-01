import logging
from typing import Callable, Dict, Any, Awaitable
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Message, CallbackQuery

from database.crud.user_management import STARTER_POSTS
from utils.config import BOT_PUBLISHING, action_orm


class CheckLimitMiddleware(BaseMiddleware):
    """
    Бесплатных ежедневных публикаций больше нет.
    Каждому работодателю (новому и старому) один раз выдаются стартовые публикации,
    дальше публикации можно только купить (/shop).
    """
    def __init__(self):
        pass

    async def __call__(self,
                       handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
                       event: Message | CallbackQuery,
                       data: Dict[str, Any]
                       ):

        if isinstance(event, Message):
            try:
                if await action_orm.grant_starter_posts(user_id=event.chat.id):
                    logging.info(f"Пользователю {event.chat.id} выданы стартовые публикации")
                    await event.answer(
                        f"🎁 <b>Вам начислено {STARTER_POSTS} публикаций вакансий.</b>\n"
                        "Когда они закончатся, публикации можно докупить "
                        + ("по команде /shop" if BOT_PUBLISHING else "в приложении")
                    )
            except Exception as e:
                logging.error(f"Не удалось выдать стартовые публикации {event.chat.id}: {e}")

        return await handler(event, data)
