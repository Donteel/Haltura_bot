"""Действия администратора над пользователями и рассылка. Пользователь получает сообщение от основного бота."""
import asyncio
import logging

from aiogram.exceptions import (TelegramAPIError, TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter,
                                TelegramServerError)

from database.crud.admin_management import FAILED
from utils.bot_instance import bot
from utils.config import action_orm, orm_admin

BAN_NOTICE = ("<b>Вы добавлены в черный список!</b>\n"
              "Публиковать вакансии через бота больше нельзя.")
UNBAN_NOTICE = ("<b>Вы удалены из черного списка.</b>\n"
                "Снова можно публиковать вакансии: /start")
VERIFY_NOTICE = ("<b>Вам выдана пометка «✅ Проверенный работодатель»!</b>\n"
                 "Теперь она будет показываться в ваших вакансиях в канале.")

# Telegram разрешает боту около 30 сообщений в секунду; запас нужен для обычной работы бота
BROADCAST_PAUSE = 0.05
RETRY_PAUSE = 5
SEND_ATTEMPTS = 5


async def notify(user_id: int, text: str) -> bool:
    """False — сообщение не дошло, например пользователь заблокировал бота."""
    try:
        await bot.send_message(chat_id=user_id, text=text)
        return True
    except Exception as e:
        logging.info(f"Не удалось уведомить пользователя {user_id}: {e}")
        return False


async def change_balance(user_id: int, change: int) -> bool:
    await action_orm.change_extra_limit(user_id=user_id, action="plus" if change > 0 else "minus", limit=abs(change))
    return await notify(user_id, f"<b>Администратор {'добавил' if change > 0 else 'убавил'} вам "
                                 f"лимиты для публикаций в количестве: {abs(change)}</b>")


async def deliver(user_id: int, text: str) -> bool:
    """
    Отправляет сообщение рассылки. При временных сбоях Telegram ждёт и пробует снова,
    а если связи так и нет, прерывает рассылку ошибкой: её можно продолжить позже.
    """
    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            await bot.send_message(chat_id=user_id, text=text)
            return True
        except TelegramRetryAfter as e:
            if attempt == SEND_ATTEMPTS:
                raise
            await asyncio.sleep(e.retry_after + 1)
        except (TelegramNetworkError, TelegramServerError):
            if attempt == SEND_ATTEMPTS:
                raise
            await asyncio.sleep(RETRY_PAUSE)
        except TelegramBadRequest as e:
            if "parse entities" in str(e):
                raise  # ошибка в самом тексте: не дойдёт никому
            return False
        except TelegramAPIError:
            return False  # пользователь заблокировал бота или удалил аккаунт


async def run_broadcast(broadcast_id: int) -> None:
    """Рассылает до конца или до остановки. После перезапуска продолжает с того же места."""
    try:
        text = (await orm_admin.get_broadcast(broadcast_id)).text
        while (user_id := await orm_admin.next_recipient(broadcast_id)) is not None:
            await orm_admin.count_delivery(broadcast_id, await deliver(user_id, text))
            await asyncio.sleep(BROADCAST_PAUSE)
        await orm_admin.complete_broadcast(broadcast_id)
    except Exception:
        logging.exception(f"Рассылка {broadcast_id} прервана")
        await orm_admin.interrupt_broadcast(broadcast_id, FAILED)


_tasks: set[asyncio.Task] = set()


def launch_broadcast(broadcast_id: int) -> None:
    task = asyncio.create_task(run_broadcast(broadcast_id))
    _tasks.add(task)  # без ссылки asyncio может удалить задачу до её завершения
    task.add_done_callback(_tasks.discard)


async def resume_broadcasts() -> None:
    """При запуске веб-сервера: продолжить рассылки, прерванные перезапуском."""
    for broadcast_id in await orm_admin.running_broadcasts():
        launch_broadcast(broadcast_id)
