from apscheduler.triggers.cron import CronTrigger
# from apscheduler.triggers.interval import IntervalTrigger
from utils.other import channel_message
from utils.config import scheduler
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