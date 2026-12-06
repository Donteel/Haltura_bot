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
    "<b>Лимиты и рассылка</b>\n"
    "/add_limit — добавить или убавить платные публикации пользователю\n"
    "/broadcast — рассылка всем пользователям\n\n"
    "<b>✅ Проверенные работодатели</b>\n"
    "Пометка «✅ Проверенный работодатель» показывается в вакансиях "
    "работодателя в канале и в заявках на модерацию. "
    "Работодатель может сам купить её в /shop основного бота за 150 ₽. "
    "Цену можно поменять в таблице services. В /verified купленные отмечены «(куплена)».\n"
    "Вакансии проверенных после ИИ-проверки публикуются сразу, без 5 минут ожидания. "
    "Убрать такую вакансию из канала можно кнопкой «⛔ Отмена и Блок».\n\n"
    "<code>/verify ID</code> — выдать пометку. Работодатель получит уведомление.\n"
    "Пример: <code>/verify 123456789</code>\n\n"
    "<code>/unverify ID</code> — снять пометку.\n"
    "Пример: <code>/unverify 123456789</code>\n\n"
    "/verified — список всех проверенных работодателей.\n\n"
    "<code>/regulars [дней] [свежесть] [публикаций]</code> — найти постоянников без пометки.\n"
    "• дней — сколько дней человек в боте (по умолчанию 180)\n"
    "• свежесть — последняя вакансия не старше N дней (по умолчанию 30)\n"
    "• публикаций — минимум опубликованных вакансий (по умолчанию 3)\n"
    "Пример: <code>/regulars</code> или <code>/regulars 365 14 5</code>\n"
    "Под списком есть кнопка «✅ Выдать всем». Перед нажатием просмотри список: "
    "у старых пользователей дата в боте может быть раньше настоящей.\n\n"
    "ID пользователя есть в списке /regulars или в заявке на модерацию.\n\n"
    "<b>📬 Напоминания работодателям</b>\n"
    "По вторникам в 11:00 МСК основной бот пишет работодателям, которые не публиковали "
    "вакансии 14+ дней: одному человеку не чаще раза в 2 недели, после 3 напоминаний "
    "без реакции бот замолкает, пока человек сам не напишет. В напоминании есть кнопки "
    "«Повторить прошлую вакансию», «Новая вакансия» и «Не напоминать». "
    "Работодатель может включить напоминания обратно командой /reminders_on.\n"
    "После рассылки админам приходит короткий отчёт.\n\n"
    "/reminders — статистика за 30 дней, кто подходит сейчас, "
    "кнопки «🧪 Прислать мне пример» и «▶️ Разослать сейчас»."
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