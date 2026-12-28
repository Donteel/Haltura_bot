"""Вход в админку. Сама админка живёт на сайте (web_server/admin.py), бот только присылает ссылку."""
import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, CommandStart
from aiogram.types import BotCommand, BotCommandScopeChat, InlineKeyboardButton, Message

from utils.config import ADMIN_URL, action_orm, orm_admin
from utils.keyboards import create_inline_keyboard

admin_router = Router()


class IsAdmin(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return message.chat.type == "private" and message.from_user.id in await action_orm.get_admins_id()


# /start admin — кнопка «Получить ссылку в боте» на странице входа
@admin_router.message(Command("admin"), IsAdmin())
@admin_router.message(CommandStart(deep_link=True, magic=F.args == "admin"), IsAdmin())
async def send_login_link(message: Message):
    token = await orm_admin.create_login(message.from_user.id)
    # ключ после «#»: он не попадает в журналы серверов и не тратится, если ссылку откроет не человек
    button = InlineKeyboardButton(text="Открыть админку", url=f"{ADMIN_URL}#login={token}")
    await message.answer("<b>Вход в админку</b>\n"
                         "Ссылка действует 10 минут и срабатывает один раз. Никому её не пересылайте.",
                         reply_markup=create_inline_keyboard([[button]]))


async def set_admin_commands(bot: Bot, commands: list[BotCommand]) -> None:
    """Команда /admin видна в меню «/» только администраторам."""
    for admin_id in await action_orm.get_admins_id():
        try:
            await bot.set_my_commands(commands + [BotCommand(command="admin", description="Админка на сайте")],
                                      scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception as e:
            # админ мог не запускать бота
            logging.error(f"Не удалось настроить меню команд для {admin_id}: {e}")
