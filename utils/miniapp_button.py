import logging

from aiogram import Bot
from aiogram.types import MenuButtonDefault, MenuButtonWebApp, WebAppInfo

from utils.config import MINIAPP_ACCESS, MINIAPP_URL, action_orm
from utils.keyboards import APP_BUTTON_TEXT


async def setup_miniapp_button(bot: Bot) -> None:
    """
    Кнопка приложения слева от поля ввода. MINIAPP_ACCESS: all — у всех,
    admins — только у администраторов, off — ни у кого (возвращается обычное меню команд).
    """
    app_button = MenuButtonWebApp(text=APP_BUTTON_TEXT, web_app=WebAppInfo(url=MINIAPP_URL)) if MINIAPP_URL else None
    everyone = app_button if MINIAPP_ACCESS == "all" and app_button else MenuButtonDefault()
    admins = app_button if MINIAPP_ACCESS in ("all", "admins") and app_button else MenuButtonDefault()

    chats = [(None, everyone)] + [(admin_id, admins) for admin_id in await action_orm.get_admins_id()]
    for chat_id, button in chats:
        try:
            await bot.set_chat_menu_button(chat_id=chat_id, menu_button=button)
        except Exception as e:
            # админ мог не запускать бота; на работу бота кнопка не влияет
            logging.error(f"Не удалось настроить кнопку приложения для {chat_id}: {e}")
