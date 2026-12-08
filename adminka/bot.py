import asyncio
import logging

from aiogram.types import BotCommand

from .admin_handlers import main_handlers, broadcast_handler, limit_remote_handlers, blacklist_handlers
# «Проверенный работодатель» отключён (VERIFIED_ENABLED в database/crud/verified_management.py)
# from .admin_handlers import verified_handlers
from .ad_utils.bot_instance import dp,bot
from database.base_model import create_tables


async def main():

    dp.include_router(main_handlers.main_router)
    dp.include_router(broadcast_handler.broadcast_router)
    dp.include_router(limit_remote_handlers.limit_router)
    dp.include_router(blacklist_handlers.blacklist_router)
    # dp.include_router(verified_handlers.verified_router)

    await create_tables()

    try:

        await bot.delete_webhook(drop_pending_updates=True)
        # меню команд, которое Telegram показывает по кнопке «/»
        await bot.set_my_commands([
            BotCommand(command="help", description="Список команд и инструкции"),
            BotCommand(command="add_limit", description="Изменить платные публикации"),
            BotCommand(command="broadcast", description="Рассылка пользователям"),
            BotCommand(command="blacklist", description="Черный список: просмотр и управление"),
            BotCommand(command="ban", description="В черный список: /ban ID"),
            BotCommand(command="unban", description="Убрать из черного списка: /unban ID"),
            # отключено вместе с «Проверенным работодателем»:
            # BotCommand(command="verify", description="Выдать пометку: /verify ID"),
            # BotCommand(command="unverify", description="Снять пометку: /unverify ID"),
            # BotCommand(command="verified", description="Проверенные работодатели"),
            # BotCommand(command="regulars", description="Постоянники: /regulars 180 30 3"),
        ])
        await dp.start_polling(bot, dispatcher=dp, polling_timeout=60)

    finally:
        # Закрываем сессию бота
        await bot.session.close()
        logging.info('Admin bot session closed')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info('Shutting down bot...')