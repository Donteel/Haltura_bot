from aiogram.filters import Command
from aiogram.types import Message, ReplyKeyboardRemove
from aiogram.fsm.context import FSMContext
from aiogram import Router
from aiogram import F

from middlewares.add_user_middleware import AddUserMiddleware

main_router = Router()

main_router.message.middleware(AddUserMiddleware())
main_router.callback_query.middleware(AddUserMiddleware())

HELP_TEXT = (
    "<b>Команды админки</b>\n\n"
    "<b>Публикации и рассылка</b>\n"
    "/add_limit — добавить или убавить платные публикации пользователю. "
    "Бот спросит ID, дальше кнопками ➕ / ➖ выбираешь количество и жмёшь «🚀 Выполнить». "
    "Пользователь получит уведомление.\n\n"
    "/broadcast — рассылка сообщения всем пользователям основного бота.\n\n"
    "<b>⛔ Черный список</b>\n"
    "Пользователи из черного списка не могут публиковать вакансии и покупать публикации.\n\n"
    "/blacklist — список заблокированных по 10 на странице. "
    "Кнопка «🔓 Убрать ID» разблокирует пользователя, «➕ Добавить по ID» — заблокирует.\n\n"
    "<code>/ban ID</code> — добавить в черный список.\n"
    "Пример: <code>/ban 123456789</code>\n\n"
    "<code>/unban ID</code> — убрать из черного списка.\n"
    "Пример: <code>/unban 123456789</code>\n\n"
    "При блокировке и разблокировке пользователь получает уведомление. "
    "Ещё заблокировать можно кнопками «⛔» в заявке на модерацию.\n\n"
    "<b>Модерация вакансий</b>\n"
    "Заявки приходят от основного бота. Обычная вакансия выходит через 5 минут, "
    "её можно отменить кнопкой «❌ Отменить» или «⛔ Отмена и Блок».\n"
    "На ручную проверку приходят вакансии, которые не прошли автопроверку, "
    "и все вакансии от пользователей со скрытым username. Причина указана в заявке. "
    "Кнопки: «Пропустить 📤» — опубликовать, «Удалить 🗑️» — отклонить с причиной "
    "(публикация вернётся пользователю), «⛔ удалить и Блок» — отклонить и заблокировать.\n\n"
    "ID пользователя указан в каждой заявке на модерацию."
)


@main_router.message(Command("start"))
async def start(message: Message):
    await message.answer("<b>Ты в панели администратора!</b>\n"
                         "Список команд и инструкции: /help")


@main_router.message(Command("help"))
async def help_command(message: Message):
    await message.answer(HELP_TEXT)

@main_router.message(F.text == '❌ Отменить')
async def cancel_func(message: Message,state: FSMContext):
    await state.clear()
    await message.answer('Действие отменено!',reply_markup=ReplyKeyboardRemove())