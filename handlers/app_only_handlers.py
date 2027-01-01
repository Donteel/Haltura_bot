"""
Бот только для уведомлений: публикация, закрытие вакансий и магазин живут в приложении.
Работает, когда BOT_PUBLISHING=off. Роутер стоит перед остальными и перехватывает всё,
что раньше начинало публикацию или покупку, в том числе кнопки из старых сообщений.
"""
from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from middlewares.add_user_middleware import AddUserMiddleware
from middlewares.blacklist_middlewares import CheckBlackListMiddleWare
from middlewares.checklimit_middleware import CheckLimitMiddleware
from middlewares.spam_protections import SpamProtected
from middlewares.subscription_verification import SubscriptionVerificationMiddleware
from utils.bot_instance import bot
from utils.config import action_orm, main_chat
from utils.keyboards import btn_admins, btn_home, btn_open_app
from utils.other import check_member_status
from utils.state_models import AdminState

app_only_router = Router()

app_only_router.message.middleware(CheckBlackListMiddleWare())
app_only_router.callback_query.middleware(CheckBlackListMiddleWare())
app_only_router.message.middleware(AddUserMiddleware())
app_only_router.callback_query.middleware(AddUserMiddleware())
app_only_router.message.middleware(SpamProtected(rate_limit=1))
app_only_router.message.middleware(SubscriptionVerificationMiddleware())
app_only_router.message.middleware(CheckLimitMiddleware())

WELCOME_TEXT = ("👋 <b>Это бот канала «Вакансии | СПБ».</b>\n\n"
                "Вакансии публикуются в приложении: там же ваш баланс, пополнение и закрытие вакансий. "
                "А здесь я сообщу, когда вакансия выйдет.")

MOVED_TEXT = "Публикация, закрытие вакансий и магазин теперь в приложении. Откройте его кнопкой ниже 👇"

HELP_TEXT = (
    "❓ <b>Помощь</b>\n\n"
    "<b>В приложении</b> (кнопка «Опубликовать»)\n"
    "• отправить вакансию: по шагам или готовым текстом\n"
    "• закрыть вакансию, когда нашли людей\n"
    "• посмотреть баланс и пополнить его\n\n"
    "<b>Здесь, в боте</b>\n"
    "• уведомления о публикации, отказе и оплате\n"
    "• /rules — правила публикации\n"
    "• /help — это сообщение\n\n"
    "<b>Как проходит публикация</b>\n"
    "1. Каждая вакансия списывает 1 публикацию с баланса.\n"
    "2. Вакансию проверяет автомодерация: нужны вид работы, место, оплата и контакты.\n"
    "3. Если всё в порядке, вакансия выходит в канале через 5 минут.\n"
    "4. Если нужна проверка администратора, дождитесь его ответа. При отказе "
    "публикация вернётся на баланс, а бот пришлёт причину.\n\n"
    "Нужна помощь? Напишите администратору 👇"
)

# администратор пишет причину отказа: эти сообщения обрабатывает vacancy_management
NOT_REJECTING = ~StateFilter(AdminState.waiting_for_reason)


@app_only_router.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    # первое сообщение меняет кнопки под полем ввода: у одного сообщения может быть только одна клавиатура
    await message.answer(WELCOME_TEXT, reply_markup=btn_home())
    await message.answer("Открыть приложение:", reply_markup=btn_open_app())


@app_only_router.message(Command("help"))
@app_only_router.message(F.text == "❓ Помощь")
async def help_message(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(HELP_TEXT, reply_markup=btn_admins(links=await action_orm.get_admins()))


@app_only_router.callback_query(F.data == "subscribe")
async def subscribed(callback: CallbackQuery, state: FSMContext):
    if await check_member_status(bot, user_id=callback.from_user.id, group_id=main_chat):
        await start(callback.message, state)
        await callback.answer()
    else:
        await callback.answer("Вы все еще не подписаны...", show_alert=True)


@app_only_router.message(F.chat.type == "private", NOT_REJECTING, ~Command("rules"), F.text != "📜 Правила")
async def moved(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(MOVED_TEXT, reply_markup=btn_open_app())


@app_only_router.callback_query(F.data.startswith(("shop", "service:", "contact")) | (F.data == "yookassa"))
async def moved_button(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.answer(MOVED_TEXT, reply_markup=btn_open_app())
    await callback.answer()
