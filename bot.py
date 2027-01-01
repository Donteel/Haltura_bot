from aiogram.types import BotCommand

from database.base_model import create_tables
from database.crud.verified_management import VERIFIED_SERVICE_NAME, VERIFIED_SERVICE_PRICE
from utils.config import BOT_PUBLISHING, orm_services

from handlers import vacancy_management, shop_handlers, buy_posts_handlers
from handlers import admin_handlers, app_only_handlers
from handlers import user_handlers, new_post_handlers

from utils.schedule_tasks import scheduler
from utils.bot_instance import dp, bot
from utils.miniapp_button import setup_miniapp_button
from utils.other import restore_publications

import asyncio
import logging



async def main():


    await create_tables()
    await orm_services.ensure_service(VERIFIED_SERVICE_NAME, VERIFIED_SERVICE_PRICE, quan=0)
    await restore_publications()
    scheduler.start()

    # первым: вход в админку не должен зависеть от проверок для работодателей
    dp.include_router(admin_handlers.admin_router)
    if not BOT_PUBLISHING:
        dp.include_router(app_only_handlers.app_only_router)
    dp.include_router(user_handlers.user_router)
    dp.include_router(new_post_handlers.create_post_router)
    dp.include_router(shop_handlers.shop_router)
    dp.include_router(vacancy_management.vacancy_router)
    dp.include_router(buy_posts_handlers.buy_posts_router)

    logging.info('все таблицы созданы')

    try:

        await bot.delete_webhook(drop_pending_updates=True)
        # меню команд, которое Telegram показывает по кнопке «/»
        commands = [
            BotCommand(command="start", description="Главное меню"),
            BotCommand(command="shop", description="Магазин публикаций и баланс"),
            BotCommand(command="rules", description="Правила публикации вакансий"),
            BotCommand(command="help", description="Помощь и связь с администраторами"),
        ]
        if not BOT_PUBLISHING:
            commands = [command for command in commands if command.command != "shop"]
        await bot.set_my_commands(commands)
        await admin_handlers.set_admin_commands(bot, commands)

        await setup_miniapp_button(bot)

        await dp.start_polling(bot, dispatcher=dp, polling_timeout=60)

    finally:
        await bot.session.close()  # Закрываем сессию бота
        logging.info('Bot session closed')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info('Shutting down bot...')