"""/reminders в админке: статистика напоминаний работодателям, пример и ручной запуск."""
import asyncio
import logging
from collections import Counter

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from database.crud.reminder_management import (REMINDERS_ENABLED, REMINDER_INACTIVE_DAYS, REMINDER_COOLDOWN_DAYS,
                                               REMINDER_MAX_IGNORED, REMINDER_RETURN_WINDOW_DAYS)
# !bot импортирован из модуля пользовательского бота: напоминания приходят от него
from utils.bot_instance import bot
from utils.config import action_orm, orm_reminders
from utils.reminder_logic import run_reminders, send_sample, format_run_report

reminders_router = Router()

REASON_NAMES = {
    "starter": "не использовали стартовые",
    "balance": "остались публикации",
    "cadence": "пропали после регулярных",
    "comeback": "давно не было вакансий",
}
ACTION_NAMES = {"repeat": "🔁 повторить", "new": "📝 новая", "off": "🔕 не напоминать"}

# чтобы ручной запуск не нажали дважды
_running = asyncio.Lock()


async def _is_admin(user_id: int) -> bool:
    return user_id in await action_orm.get_admins_id()


def _counts(data: dict, names: dict) -> str:
    if not data:
        return "—"
    return ", ".join(f"{names.get(k, k)}: {v}" for k, v in sorted(data.items(), key=lambda kv: -kv[1]))


@reminders_router.message(Command("reminders"))
async def reminders_stats(message: Message):
    if not await _is_admin(message.from_user.id):
        return

    stats = await orm_reminders.stats(days=30)
    candidates = await orm_reminders.find_candidates()
    now_reasons = Counter(c.reason for c in candidates)

    text = (
        "📬 <b>Напоминания работодателям</b>\n"
        f"Статус: {'включены' if REMINDERS_ENABLED else '❌ выключены'}, по вторникам в 11:00 МСК.\n"
        f"Пишем тем, кто не публиковал {REMINDER_INACTIVE_DAYS}+ дней, не чаще раза в "
        f"{REMINDER_COOLDOWN_DAYS} дней, после {REMINDER_MAX_IGNORED} напоминаний без реакции молчим.\n\n"
        "<b>За 30 дней</b>\n"
        f"Отправлено: {stats['sent']}\n"
        f"Вернулись (вакансия в течение {REMINDER_RETURN_WINDOW_DAYS} дней): {stats['returned']}\n"
        f"Поводы: {_counts(stats['by_reason'], REASON_NAMES)}\n"
        f"Нажатия: {_counts(stats['by_action'], ACTION_NAMES)}\n\n"
        "<b>Всего</b>\n"
        f"Отключили напоминания: {stats['unsubscribed']}\n"
        f"Заблокировали бота: {stats['blocked']}\n\n"
        f"<b>Подходят прямо сейчас: {len(candidates)}</b>\n"
        f"{_counts(dict(now_reasons), REASON_NAMES)}"
    )

    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧪 Прислать мне пример", callback_data="rmdAdmin:sample")],
        [InlineKeyboardButton(text=f"▶️ Разослать сейчас ({len(candidates)})", callback_data="rmdAdmin:ask")],
    ]))


@reminders_router.callback_query(F.data == "rmdAdmin:sample")
async def reminders_sample(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        return
    try:
        sent = await send_sample(bot, orm_reminders, callback.from_user.id)
    except Exception as e:
        logging.error(f"Не удалось отправить пример напоминания: {e}")
        sent = False
    if sent:
        await callback.answer("Пример отправлен вам в основной бот.", show_alert=True)
    else:
        await callback.answer("Не получилось. Сначала напишите /start основному боту.", show_alert=True)


@reminders_router.callback_query(F.data == "rmdAdmin:ask")
async def reminders_ask(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        return
    await callback.answer()
    await callback.message.answer(
        "Разослать напоминания сейчас? Получат только те, кому можно по правилам "
        "(давно не публиковали и не получали напоминание последние две недели).",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Да, разослать", callback_data="rmdAdmin:run")],
        ]))


@reminders_router.callback_query(F.data == "rmdAdmin:run")
async def reminders_run(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        return
    if _running.locked():
        await callback.answer("Рассылка уже идёт.", show_alert=True)
        return

    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    async with _running:
        await callback.message.answer("Рассылаю...")
        result = await run_reminders(bot, orm_reminders)
    await callback.message.answer(format_run_report(result))
