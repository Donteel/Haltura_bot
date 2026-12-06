import logging
from datetime import datetime

from aiogram import Router, Bot
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from database.crud.analytics_management import build_report, last_days_bounds, week_bounds, MSK
from utils.analytics_report import format_report
from utils.config import action_orm

stats_router = Router()

DEFAULT_DAYS = 7
MAX_DAYS = 365


@stats_router.message(Command("stats"))
async def show_stats(message: Message, command: CommandObject):
    """/stats [дней] — метрики за последние N дней и сравнение с N днями до них."""
    if message.from_user.id not in await action_orm.get_admins_id():
        return

    args = (command.args or "").strip()
    if args == "week":
        start, end = week_bounds()
        title = "📊 Недельный отчёт"
    else:
        days = int(args) if args.isdigit() else DEFAULT_DAYS
        days = max(1, min(days, MAX_DAYS))
        start, end = last_days_bounds(days)
        title = "📊 Статистика"

    report = await build_report(start, end)
    await message.answer(format_report(report, title=title))


async def send_weekly_report(bot: Bot, now: datetime | None = None) -> None:
    """Еженедельный отчёт за прошлую неделю всем администраторам."""
    start, end = week_bounds(now or datetime.now(MSK))
    text = format_report(await build_report(start, end), title="📊 Недельный отчёт")

    for admin_id in await action_orm.get_admins_id():
        try:
            await bot.send_message(chat_id=admin_id, text=text)
        except Exception as e:
            # админ мог не запускать админ-бота
            logging.info(f"Не удалось отправить недельный отчёт админу {admin_id}: {e}")
