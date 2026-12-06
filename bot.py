from database.base_model import create_tables
from database.crud.verified_management import VERIFIED_SERVICE_NAME, VERIFIED_SERVICE_PRICE
from utils.config import orm_services

from handlers import vacancy_management, shop_handlers, buy_posts_handlers
from handlers import user_handlers, new_post_handlers, reminder_handlers
from middlewares.reminder_activity import ReminderActivityMiddleware

from utils.schedule_tasks import scheduler
from utils.bot_instance import dp, bot

import asyncio
import logging



async def main():


    await create_tables()
    await orm_services.ensure_service(VERIFIED_SERVICE_NAME, VERIFIED_SERVICE_PRICE, quan=0)
    scheduler.start()

    # пользователь написал боту или нажал кнопку — значит, он активен
    dp.message.outer_middleware(ReminderActivityMiddleware())
    dp.callback_query.outer_middleware(ReminderActivityMiddleware())

    dp.include_router(reminder_handlers.reminder_router)
    dp.include_router(user_handlers.user_router)
    dp.include_router(new_post_handlers.create_post_router)
    dp.include_router(shop_handlers.shop_router)
    dp.include_router(vacancy_management.vacancy_router)
    dp.include_router(buy_posts_handlers.buy_posts_router)

    logging.info('все таблицы созданы')

    try:

        await bot.delete_webhook(drop_pending_updates=True)

        await dp.start_polling(bot, dispatcher=dp, polling_timeout=60)

    finally:
        await bot.session.close()  # Закрываем сессию бота
        logging.info('Bot session closed')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info('Shutting down bot...')