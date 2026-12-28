from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from utils.other import channel_message, publish_due_posts
from utils.config import VK_PUBLISH, scheduler
from utils.vk_wall import sync_vk_wall
import zoneinfo

time_zone = zoneinfo.ZoneInfo('Europe/Moscow')

# Публикация вакансий, время которых подошло
scheduler.add_job(
    publish_due_posts,
    IntervalTrigger(seconds=10),
    id='publish_due_posts',
    max_instances=1,
    coalesce=True,
    misfire_grace_time=None
)

# Копии вакансий в сообществе ВК
if VK_PUBLISH:
    scheduler.add_job(
        sync_vk_wall,
        IntervalTrigger(seconds=15),
        id='sync_vk_wall',
        max_instances=1,
        coalesce=True,
        misfire_grace_time=None
    )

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