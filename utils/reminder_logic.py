"""
Тексты и рассылка напоминаний работодателям.

Модуль не импортирует utils.config, чтобы его можно было использовать
и из основного бота, и из админки, и в тестах.
"""
import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.crud.reminder_management import (ReminderCandidate, ReminderManagement, REASON_STARTER,
                                               REASON_BALANCE, REASON_CADENCE)

# Telegram разрешает около 30 сообщений в секунду, берём с запасом
SEND_DELAY_SECONDS = 0.05

CB_REPEAT = "rmd:repeat:"
CB_NEW = "rmd:new"
CB_OFF = "rmd:off"
CB_SEND = "rmd:send:"
CB_EDIT = "rmd:edit:"
CB_CANCEL = "rmd:cancel"


def plural(n: int, one: str, few: str, many: str) -> str:
    """plural(5, 'публикация', 'публикации', 'публикаций') -> 'публикаций'"""
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def _posts(n: int) -> str:
    return f"{n} {plural(n, 'публикация', 'публикации', 'публикаций')}"


def _days(n: int) -> str:
    return f"{n} {plural(n, 'день', 'дня', 'дней')}"


def _last_post_line(c: ReminderCandidate) -> str:
    if c.days_since_post is not None:
        return f"Последняя ваша вакансия была {_days(c.days_since_post)} назад."
    return "Давно не было ваших вакансий."


def build_reminder_text(c: ReminderCandidate) -> str:
    if c.reason == REASON_STARTER:
        left = plural(c.balance, "Осталась", "Остались", "Осталось")
        text = (f"🎁 <b>{left} {_posts(c.balance)} бесплатно</b>\n\n"
                "Вы ещё не разместили ни одной вакансии в нашем канале. "
                "Нужны люди на смену или подработку? Отправьте вакансию, "
                "и её увидят подписчики канала.")
    elif c.reason == REASON_BALANCE:
        left = plural(c.balance, "осталась", "остались", "осталось")
        text = (f"📌 <b>На балансе {left} {_posts(c.balance)}</b>\n\n"
                f"{_last_post_line(c)} Если снова нужны сотрудники, "
                "прошлую вакансию можно повторить в один клик.")
    elif c.reason == REASON_CADENCE:
        text = ("📅 <b>Снова нужны люди?</b>\n\n"
                f"Обычно вы публикуете вакансию примерно раз в {_days(c.cadence_days)}, "
                f"а последняя была {_days(c.days_since_post)} назад. "
                "Прошлую вакансию можно повторить в один клик.")
    else:
        text = ("👋 <b>Снова нужны сотрудники?</b>\n\n"
                f"{_last_post_line(c)} Прошлую вакансию можно повторить в один клик "
                "или создать новую.")

    if c.reason != REASON_STARTER and c.balance == 0:
        text += "\n\nПубликации можно купить по команде /shop."

    text += ("\n\n<i>Напоминаем не чаще раза в две недели. "
             "Если не нужно, нажмите «Не напоминать».</i>")
    return text


def build_reminder_keyboard(c: ReminderCandidate) -> InlineKeyboardMarkup:
    rows = []
    if c.repeat_post_id is not None:
        rows.append([InlineKeyboardButton(text="🔁 Повторить прошлую вакансию",
                                          callback_data=f"{CB_REPEAT}{c.repeat_post_id}")])
    rows.append([InlineKeyboardButton(text="📝 Новая вакансия", callback_data=CB_NEW)])
    rows.append([InlineKeyboardButton(text="🔕 Не напоминать", callback_data=CB_OFF)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send(bot: Bot, c: ReminderCandidate) -> None:
    await bot.send_message(chat_id=c.user_id,
                           text=build_reminder_text(c),
                           reply_markup=build_reminder_keyboard(c))


async def send_sample(bot: Bot, orm: ReminderManagement, admin_id: int) -> bool:
    """Присылает администратору напоминание, собранное по его собственным данным. Без учёта в статистике."""
    candidates = await orm.find_candidates(only_user_id=admin_id)
    if not candidates:
        return False
    await _send(bot, candidates[0])
    return True


async def run_reminders(bot: Bot, orm: ReminderManagement,
                        delay: float = SEND_DELAY_SECONDS) -> dict:
    """Рассылает напоминания всем подходящим работодателям. Возвращает счётчики."""
    result = {"candidates": 0, "sent": 0, "blocked": 0, "skipped": 0, "errors": 0}

    candidates = await orm.find_candidates()
    result["candidates"] = len(candidates)

    for c in candidates:
        previous = await orm.claim(c.user_id)
        if previous is None:
            # уже отправили параллельным запуском
            result["skipped"] += 1
            continue

        try:
            try:
                await _send(bot, c)
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                await _send(bot, c)
        except TelegramForbiddenError:
            # бот заблокирован или аккаунт удалён
            await orm.mark_blocked(c.user_id)
            result["blocked"] += 1
        except TelegramBadRequest as e:
            if "chat not found" in str(e).lower():
                await orm.mark_blocked(c.user_id)
                result["blocked"] += 1
            else:
                logging.error(f"Напоминание пользователю {c.user_id} не отправлено: {e}")
                await orm.release(c.user_id, previous)
                result["errors"] += 1
        except Exception as e:
            logging.error(f"Напоминание пользователю {c.user_id} не отправлено: {e}")
            await orm.release(c.user_id, previous)
            result["errors"] += 1
        else:
            await orm.log_sent(c.user_id, c.reason)
            result["sent"] += 1

        await asyncio.sleep(delay)

    logging.info(f"Напоминания работодателям: {result}")
    return result


def format_run_report(result: dict) -> str:
    return ("📬 <b>Напоминания работодателям</b>\n"
            f"Подходило: {result['candidates']}\n"
            f"Отправлено: {result['sent']}\n"
            f"Заблокировали бота: {result['blocked']}\n"
            f"Ошибок: {result['errors']}"
            + (f"\nПропущено (уже отправлено): {result['skipped']}" if result['skipped'] else ""))

