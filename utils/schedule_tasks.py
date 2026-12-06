from apscheduler.triggers.cron import CronTrigger
# from apscheduler.triggers.interval import IntervalTrigger
import logging

from database.crud.reminder_management import REMINDERS_ENABLED
from utils.bot_instance import bot
from utils.other import channel_message
from utils.config import scheduler, orm_reminders, action_orm
from utils.reminder_logic import run_reminders, format_run_report
import zoneinfo

time_zone = zoneinfo.ZoneInfo('Europe/Moscow')

# Публикация рекламы бота
scheduler.add_job(
    channel_message,
    CronTrigger(hour='8,13,17', timezone=time_zone),
    args=('<b>💼 Ищете сотрудников?</b>\n'
          'Вы можете опубликовать свою вакансию'
          ' через нашего Telegram-бота! 🎯',
          )
)

# Публикация рекламы бота тест
# scheduler.add_job(
#     channel_message,
#     IntervalTrigger(minutes=2, timezone=time_zone),
#     args=('<b>💼 Ищете сотрудников?</b>\n'
#           'Вы можете опубликовать свою вакансию'
#           ' через нашего Telegram-бота! 🎯',
#           )
# )


async def employer_reminders() -> None:
    """Еженедельные напоминания работодателям, которые давно не публиковали вакансии."""
    if not REMINDERS_ENABLED:
        return

    result = await run_reminders(bot, orm_reminders)

    # отчёт администраторам
    for admin_id in await action_orm.get_admins_id():
        try:
            await bot.send_message(chat_id=admin_id, text=format_run_report(result))
        except Exception as e:
            logging.info(f"Не удалось отправить отчёт о напоминаниях админу {admin_id}: {e}")


# Напоминания работодателям: по вторникам в 11:00 МСК
scheduler.add_job(
    employer_reminders,
    CronTrigger(day_of_week='tue', hour=11, minute=0, timezone=time_zone),
    id='employer_reminders',
    replace_existing=True,
    misfire_grace_time=3600,
)
