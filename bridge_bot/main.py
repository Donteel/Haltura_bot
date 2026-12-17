"""Бот-переходник.

На /start отправляет два сообщения: приглашение в канал и ссылку на основного бота,
и записывает каждый старт. Админы смотрят счётчик командой /stats.

Ссылка вида https://t.me/<переходник>?start=<метка> сохраняет метку как источник,
так можно сравнивать рекламные площадки.

Запуск из корня репозитория:  python -m bridge_bot.main
"""
import asyncio
import logging
import os
import re

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from dotenv import load_dotenv

from bridge_bot.storage import StartsStorage

load_dotenv()

BOT_TOKEN = os.getenv("BRIDGE_BOT_TOKEN", "")
CHANNEL_LINK = os.getenv("BRIDGE_CHANNEL_LINK", "https://t.me/+d7P7PxJJoPo1ZTRi")
TARGET_BOT_LINK = os.getenv("BRIDGE_TARGET_BOT_LINK", "https://t.me/Haltura98_bot")
ADMIN_IDS = {int(x) for x in re.findall(r"-?\d+", os.getenv("BRIDGE_ADMIN_IDS", ""))}
DB_PATH = os.getenv("BRIDGE_DB_PATH", "bridge_starts.db")

CHANNEL_TEXT = os.getenv(
    "BRIDGE_CHANNEL_TEXT",
    "👋 Привет! Подработки и вакансии в Петербурге каждый день публикуются в нашем канале.\n\n"
    "Подписывайся, чтобы не пропустить свежие предложения 👇",
)
BOT_TEXT = os.getenv(
    "BRIDGE_BOT_TEXT",
    "🤖 Хочешь разместить свою вакансию? Это делается через нашего бота 👇",
)

router = Router()
storage = StartsStorage(DB_PATH)


def _kb(text: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, url=url)]])


def _clean_source(raw: str | None) -> str | None:
    if not raw:
        return None
    # payload deep-link может содержать только A-Z a-z 0-9 _ - (до 64 символов)
    return re.sub(r"[^A-Za-z0-9_-]", "", raw)[:64] or None


@router.message(CommandStart(), F.chat.type == "private")
async def start(message: Message, command: CommandObject):
    user = message.from_user
    try:
        await storage.add_start(user.id, user.username, _clean_source(command.args))
    except Exception:  # счётчик не должен мешать отправке ссылок
        logging.exception("Не удалось записать старт")

    await message.answer(CHANNEL_TEXT, reply_markup=_kb("📢 Подписаться на канал", CHANNEL_LINK))
    await message.answer(BOT_TEXT, reply_markup=_kb("🤖 Перейти в бота", TARGET_BOT_LINK))


def format_stats(s: dict) -> str:
    lines = [
        "📊 <b>Старты бота-переходника</b>",
        "",
        f"Всего стартов: <b>{s['total']}</b>",
        f"Уникальных пользователей: <b>{s['unique']}</b>",
        "",
        f"Сегодня: {s['today_total']} стартов, новых людей {s['today_new']}",
        f"За 7 дней: {s['week_total']} стартов, новых людей {s['week_new']}",
    ]
    if any(src for src, _, _ in s["sources"]):
        lines += ["", "<b>По источникам</b> (стартов / людей):"]
        for src, cnt, uniq in s["sources"]:
            lines.append(f"• {src or 'без метки'}: {cnt} / {uniq}")
    return "\n".join(lines)


@router.message(Command("stats"), F.from_user.id.in_(ADMIN_IDS))
async def stats(message: Message):
    await message.answer(format_stats(await storage.stats()))


async def main():
    logging.basicConfig(level=logging.INFO)
    if not BOT_TOKEN:
        raise SystemExit("Не задан BRIDGE_BOT_TOKEN в .env")
    if not ADMIN_IDS:
        logging.warning("BRIDGE_ADMIN_IDS пуст: команда /stats никому не доступна")

    await storage.init()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    dp.include_router(router)
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
