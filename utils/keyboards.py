from aiogram.types import KeyboardButton, InlineKeyboardButton, WebAppInfo
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder
import logging

from utils.config import BOT_PUBLISHING, MINIAPP_URL

logging.basicConfig(level=logging.INFO)


def create_reply_keyboard(buttons: tuple,resize_keyboard=True, adjust=1):
    keyboard = ReplyKeyboardBuilder()
    keyboard.add(*buttons)
    keyboard.adjust(*((adjust,) if isinstance(adjust, int) else adjust))
    return keyboard.as_markup(resize_keyboard=resize_keyboard)

def create_inline_keyboard(buttons: tuple | list,adjust: int|list=1):
    keyboard = InlineKeyboardBuilder()
    for button in buttons:
        keyboard.row(*button)
    return keyboard.as_markup()


# название кнопки, которая открывает приложение
APP_BUTTON_TEXT = 'Опубликовать'


def btn_open_app():
    return create_inline_keyboard([[InlineKeyboardButton(text=APP_BUTTON_TEXT, web_app=WebAppInfo(url=MINIAPP_URL))]])


def btn_home():

    if not BOT_PUBLISHING:
        # приложение из такой кнопки не получает данные для входа, поэтому бот пришлёт ссылку на него
        return create_reply_keyboard((KeyboardButton(text=f'📤 {APP_BUTTON_TEXT}'),
                                      KeyboardButton(text='📜 Правила'),
                                      KeyboardButton(text='❓ Помощь')), adjust=(1, 2))

    btn_1 = KeyboardButton(text='📤 Отправить готовую')
    btn_2 = KeyboardButton(text='📝 Создать вручную')
    btn_3 = KeyboardButton(text='❌ Закрыть вакансию')
    btn_4 = KeyboardButton(text='🛒 Магазин')
    btn_5 = KeyboardButton(text='📜 Правила')
    btn_6 = KeyboardButton(text='❓ Помощь')

    return create_reply_keyboard((btn_1, btn_2, btn_3, btn_4, btn_5, btn_6), adjust=2)


def btn_admins(links: list[str:str]):
    """
    :param links: list содержит кортежи (ссылка/administrator)
    :return: inline клавиатуру
    """

    return create_inline_keyboard(
        [[InlineKeyboardButton(text=f'{name}',url=f't.me/{link}')] for link, name in links]
    )


def btn_confirm():

    btn_1 = KeyboardButton(text='✅ Подтвердить')
    btn_2 = KeyboardButton(text='🔄 Создать заново')

    return create_reply_keyboard((btn_1, btn_2),adjust=2)


def btn_cancel_create():

    btn_1 = KeyboardButton(text='❌ Отменить создание')

    return create_reply_keyboard((btn_1,))


def btn_cancel():

    btn_1 = KeyboardButton(text='❌ Отменить')

    return create_reply_keyboard((btn_1,))


def btn_approval(post_id):

    btn_1 = InlineKeyboardButton(text="Пропустить 📤", callback_data=f"adminConfirm_{post_id}")
    btn_2 = InlineKeyboardButton(text="Удалить 🗑️",callback_data=f"adminDelete_{post_id}")
    btn_3 = InlineKeyboardButton(text="⛔ удалить и Блок",callback_data=f'delAndBlock_{post_id}')

    return create_inline_keyboard([[btn_1, btn_2],[btn_3]])


def btn_add_username(username: str):
    """Предложение прикрепить свой @username к вакансии без контактов"""

    btn_1 = InlineKeyboardButton(text=f"📎 Добавить @{username}", callback_data="contactAddUsername")
    btn_2 = InlineKeyboardButton(text="👮 Отправить на ручную проверку", callback_data="contactManualReview")
    btn_3 = InlineKeyboardButton(text="❌ Отменить", callback_data="contactCancel")

    return create_inline_keyboard([[btn_1], [btn_2], [btn_3]])


def btn_plug(verdict):

    btn_1 = InlineKeyboardButton(text=f'{verdict}',callback_data="plug")

    return create_inline_keyboard([[btn_1],])


def btn_standby():

    btn_1 = KeyboardButton(text='Ожидайте подтверждение')

    return create_reply_keyboard((btn_1,))

def btn_link(button_text: str, rules_link: str):

    btn_1 = InlineKeyboardButton(text=f'{button_text}', url=rules_link)

    return create_inline_keyboard(
        [
            [btn_1]
        ]
    )

SUBSCRIBE_LINK = 'https://t.me/+gtQppDLgOT0xYWMy'


def btn_subscribe():
    btn_1= InlineKeyboardButton(text='Подписаться 👀',url=SUBSCRIBE_LINK)
    btn_2= InlineKeyboardButton(text='Проверить 👮🏻‍♂️', callback_data='subscribe')

    return create_inline_keyboard([[btn_1],[btn_2]])

def btn_rules(rules_link: str):

    btn_1 = InlineKeyboardButton(text='Читать...', url=rules_link)

    return create_inline_keyboard([[btn_1]])


def btn_moderation(temp_id):
    btn_1 = InlineKeyboardButton(text="❌ Отменить", callback_data=f'postingCancel_{temp_id}')
    btn_2 = InlineKeyboardButton(text="⛔ Отмена и Блок", callback_data=f'cancelAndBlock_{temp_id}')

    return create_inline_keyboard([[btn_1,btn_2]])


def btn_pay_methods(methods_list: list[tuple]):
    btn_list = []
    for method in methods_list:
        btn_list.append(
            [InlineKeyboardButton(text=method[1], callback_data=method[1].lower())]
        )

    return create_inline_keyboard(btn_list)


def btn_buy_posts(slug: str):

    btn_1 = InlineKeyboardButton(text="",callback_data=f"buy_publication:{slug}")
    return create_inline_keyboard(
        [
            [btn_1]
        ]
    )

def btn_services(service_list: list[tuple]):
    """
    :param service_list: list[tuple] tuple содержит данные в таком порядке slug, name, price
    :return: inline keyboard
    """

    btn_list = []
    plug = InlineKeyboardButton(text='Не найдено', callback_data='plug')

    for service in service_list:
        btn_list.append(
            [
                InlineKeyboardButton(
                    text=f"⭐️ {service[1]}",
                    callback_data=f"service:{service[0]}")])
    if not btn_list:
        btn_list.append([plug])

    return create_inline_keyboard(btn_list)


def btn_shop(service_list: list[tuple]):
    """
    Витрина магазина: по кнопке на каждый пакет.
    :param service_list: кортежи (id, name, price, quan)
    """
    btn_list = []
    for service_id, name, price, quan in service_list:
        price_text = f"{int(price)}" if float(price).is_integer() else f"{price}"
        text = f"📦 {quan} шт. — {price_text} ₽" if quan else f"⭐️ {name} — {price_text} ₽"
        btn_list.append([InlineKeyboardButton(text=text, callback_data=f"shopPkg:{service_id}")])

    if not btn_list:
        btn_list.append([InlineKeyboardButton(text='Пакетов пока нет', callback_data='plug')])

    return create_inline_keyboard(btn_list)


def btn_shop_package(service_id: int):
    """Карточка пакета: купить или вернуться к списку"""
    return create_inline_keyboard([
        [InlineKeyboardButton(text="💳 Купить", callback_data=f"shopBuy:{service_id}")],
        [InlineKeyboardButton(text="⬅️ Все пакеты", callback_data="shopBack")],
    ])
