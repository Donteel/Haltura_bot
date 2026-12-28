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
from database.crud.vk_management import VkManagement

load_dotenv()

storage = RedisStorage.from_url(os.getenv("REDIS_URL"),state_ttl=3600)

bot_token = os.getenv('BOT_TOKEN')


gpt_key = os.getenv('AI_API_KEY')
main_chat = os.getenv('CHANNEL_ID')
application_group = os.getenv('APPLICATION_GROUP')

# Мини-приложение: адрес страницы и кому она открыта (off / admins / all)
MINIAPP_URL = os.getenv('MINIAPP_URL', '')
MINIAPP_ACCESS = os.getenv('MINIAPP_ACCESS', 'off').strip().lower()

# Админка на сайте: сюда ведёт ссылка для входа, которую бот присылает по /admin
ADMIN_URL = os.getenv('ADMIN_URL', 'https://spbworkbot.ru/admin/')

# Сообщество ВК. Вакансии выходят на его стене, только если VK_PUBLISH=on
VK_GROUP_ID = int(os.getenv('VK_GROUP_ID') or 0)
VK_GROUP_TOKEN = os.getenv('VK_GROUP_TOKEN', '')
VK_PUBLISH = bool(os.getenv('VK_PUBLISH', 'off').strip().lower() == 'on' and VK_GROUP_ID and VK_GROUP_TOKEN)

action_orm = UserManagementBase()
orm_posts = PostManagementBase()
orm_messages = MessageManagementBase()
orm_payments = PaymentManagementBase()
orm_services = ServiceManagement()
orm_verified = VerifiedEmployerManagement()
orm_publications = PublicationManagement()
orm_admin = AdminManagement()
orm_vk = VkManagement()

r = Redis.from_url('redis://localhost:6379/15')

# Планировщик живёт в памяти и только запускает повторяющиеся задачи.
# Вакансии, ждущие публикации, хранятся в базе: таблица publication_queue.
scheduler = AsyncIOScheduler()
