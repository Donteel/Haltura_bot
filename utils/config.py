from apscheduler.schedulers.asyncio import AsyncIOScheduler

from dotenv import load_dotenv
import os
from redis import Redis

from aiogram.fsm.storage.redis import RedisStorage

from database.crud.admin_management import AdminManagement
from database.crud.message_management import MessageManagementBase
from database.crud.payment_management import PaymentManagementBase
from database.crud.post_management import PostManagementBase
from database.crud.publication_management import PublicationManagement
from database.crud.service_management import ServiceManagement
from database.crud.user_management import UserManagementBase
from database.crud.verified_management import VerifiedEmployerManagement

load_dotenv()

storage = RedisStorage.from_url(os.getenv("REDIS_URL"),state_ttl=3600)

bot_token = os.getenv('BOT_TOKEN')


gpt_key = os.getenv('AI_API_KEY')
main_chat = os.getenv('CHANNEL_ID')
application_group = os.getenv('APPLICATION_GROUP')

# Мини-приложение: адрес страницы и кому она открыта (off / admins / all)
MINIAPP_URL = os.getenv('MINIAPP_URL', '')
MINIAPP_ACCESS = os.getenv('MINIAPP_ACCESS', 'off').strip().lower()

# Публикация и магазин в самом боте. off оставляет боту только уведомления, но лишь когда
# приложение открыто для всех: иначе работодателям было бы негде публиковать
BOT_PUBLISHING = not (os.getenv('BOT_PUBLISHING', 'on').strip().lower() == 'off'
                      and MINIAPP_ACCESS == 'all' and MINIAPP_URL)

# Админка на сайте: сюда ведёт ссылка для входа, которую бот присылает по /admin
ADMIN_URL = os.getenv('ADMIN_URL', 'https://spbworkbot.ru/admin/')

action_orm = UserManagementBase()
orm_posts = PostManagementBase()
orm_messages = MessageManagementBase()
orm_payments = PaymentManagementBase()
orm_services = ServiceManagement()
orm_verified = VerifiedEmployerManagement()
orm_publications = PublicationManagement()
orm_admin = AdminManagement()

r = Redis.from_url('redis://localhost:6379/15')

# Планировщик живёт в памяти и только запускает повторяющиеся задачи.
# Вакансии, ждущие публикации, хранятся в базе: таблица publication_queue.
scheduler = AsyncIOScheduler()
