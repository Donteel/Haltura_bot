import asyncio
import logging

import zoneinfo

from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from .admin_handlers import main_handlers, broadcast_handler, limit_remote_handlers, verified_handlers, \
    stats_handlers
from .ad_utils.bot_instance import dp,bot
from database.base_model import create_tables


async def main():

    dp.include_router(main_handlers.main_router)
    dp.include_router(broadcast_handler.broadcast_router)
    dp.include_router(limit_remote_handlers.limit_router)
    dp.include_router(verified_handlers.verified_router)
    dp.include_router(stats_handlers.stats_router)

    await create_tables()

    # еженедельный отчёт админам: по понедельникам в 10:00 МСК за прошлую неделю
    report_scheduler = AsyncIOScheduler()
    report_scheduler.add_job(
        stats_handlers.send_weekly_report,
        CronTrigger(day_of_week='mon', hour=10, minute=0, timezone=zoneinfo.ZoneInfo('Europe/Moscow')),
        args=(bot,),
        id='weekly_report',
        misfire_grace_time=3600,
    )
    report_scheduler.start()

    try:

        await bot.delete_webhook(drop_pending_updates=True)
        # меню команд, которое Telegram показывает по кнопке «/»
        await bot.set_my_commands([
            BotCommand(command="help", description="Список команд и инструкции"),
            BotCommand(command="add_limit", description="Изменить платные публикации"),
            BotCommand(command="broadcast", description="Рассылка пользователям"),
            BotCommand(command="verify", description="Выдать пометку: /verify ID"),
            BotCommand(command="unverify", description="Снять пометку: /unverify ID"),
            BotCommand(command="verified", description="Проверенные работодатели"),
            BotCommand(command="regulars", description="Постоянники: /regulars 180 30 3"),
            BotCommand(command="stats", description="Статистика: /stats 7, /stats 30, /stats week"),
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