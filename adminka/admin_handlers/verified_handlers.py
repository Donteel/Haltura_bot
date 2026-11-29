import html
import logging

from aiogram import Router, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton

from utils.bot_instance import bot
from utils.config import action_orm, orm_verified
from utils.keyboards import create_inline_keyboard

verified_router = Router()

# Критерии «постоянника» по умолчанию
DEFAULT_MIN_DAYS = 180     # в боте не меньше полугода
DEFAULT_RECENT_DAYS = 30   # последняя публикация не старше месяца
DEFAULT_MIN_POSTS = 3      # минимум опубликованных вакансий

VERIFY_NOTICE = ("<b>Вам выдана пометка «✅ Проверенный работодатель»!</b>\n"
                 "Теперь она будет показываться в ваших вакансиях в канале.")


async def _is_admin(user_id: int) -> bool:
    return user_id in await action_orm.get_admins_id()


def _parse_user_id(command: CommandObject) -> int | None:
    if command.args and command.args.strip().isdigit():
        return int(command.args.strip())
    return None


def _user_label(user_id: int, username: str | None) -> str:
    name = f"@{html.escape(username)}" if username else "без username"
    return f"<code>{user_id}</code> ({name})"


async def _notify(user_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id=user_id, text=text)
    except Exception as e:
        logging.info(f"Не удалось уведомить пользователя {user_id}: {e}")


async def _send_long(message: Message, lines: list[str], **kwargs) -> None:
    """Отправляет список строк несколькими сообщениями, укладываясь в лимит Telegram."""
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3800:
            await message.answer(chunk)
            chunk = ""
        chunk += line + "\n"
    await message.answer(chunk or "—", **kwargs)


@verified_router.message(Command("verify"))
async def verify_employer(message: Message, command: CommandObject):
    if not await _is_admin(message.from_user.id):
        return

    user_id = _parse_user_id(command)
    if user_id is None:
        await message.answer("Укажи ID: <code>/verify 123456789</code>")
        return

    if not await action_orm.get_user(user_id):
        await message.answer("Пользователь не найден.")
        return

    if await orm_verified.verify(user_id, granted_by=message.from_user.id):
        await _notify(user_id, VERIFY_NOTICE)
        await message.answer(f"✅ Пометка выдана пользователю <code>{user_id}</code>.")
    else:
        await message.answer("У пользователя уже есть пометка.")


@verified_router.message(Command("unverify"))
async def unverify_employer(message: Message, command: CommandObject):
    if not await _is_admin(message.from_user.id):
        return

    user_id = _parse_user_id(command)
    if user_id is None:
        await message.answer("Укажи ID: <code>/unverify 123456789</code>")
        return

    if await orm_verified.unverify(user_id):
        await message.answer(f"Пометка снята с пользователя <code>{user_id}</code>.")
    else:
        await message.answer("У пользователя нет пометки.")


@verified_router.message(Command("verified"))
async def list_verified(message: Message):
    if not await _is_admin(message.from_user.id):
        return

    records = await orm_verified.list_verified()
    if not records:
        await message.answer("Проверенных работодателей пока нет.")
        return

    lines = [f"<b>Проверенные работодатели ({len(records)}):</b>"]
    lines += [f"• {_user_label(uid, name)}, с {granted.strftime('%d.%m.%Y')}"
              f"{' (куплена)' if granted_by is None else ''}"
              for uid, name, granted, granted_by in records]
    await _send_long(message, lines)


def _parse_criteria(args: str | None) -> tuple[int, int, int]:
    """/regulars [дней_в_боте] [свежесть_дней] [мин_публикаций]"""
    values = [DEFAULT_MIN_DAYS, DEFAULT_RECENT_DAYS, DEFAULT_MIN_POSTS]
    for i, part in enumerate((args or "").split()[:3]):
        if part.isdigit():
            values[i] = int(part)
    return values[0], values[1], values[2]


@verified_router.message(Command("regulars"))
async def show_regulars(message: Message, command: CommandObject):
    if not await _is_admin(message.from_user.id):
        return

    min_days, recent_days, min_posts = _parse_criteria(command.args)
    candidates = await orm_verified.find_regulars(min_days=min_days,
                                                  recent_days=recent_days,
                                                  min_posts=min_posts)

    header = (f"<b>Постоянники без пометки</b>\n"
              f"В боте от {min_days} дн., последняя вакансия не старше {recent_days} дн., "
              f"опубликовано от {min_posts}.\n"
              f"Найдено: {len(candidates)}\n")

    if not candidates:
        await message.answer(header + "\nПоменять критерии: <code>/regulars 180 30 3</code>")
        return

    lines = [header]
    lines += [f"• {_user_label(c.user_id, c.username)}: {c.published_count} публ., "
              f"в боте с {c.first_seen.strftime('%d.%m.%Y')}, "
              f"последняя {c.last_post_at.strftime('%d.%m.%Y')}"
              for c in candidates]
    lines.append("\nВыдать по одному: <code>/verify ID</code>")

    keyboard = create_inline_keyboard([[
        InlineKeyboardButton(text=f"✅ Выдать всем ({len(candidates)})",
                             callback_data=f"grantRegulars:{min_days}:{recent_days}:{min_posts}")
    ]])
    await _send_long(message, lines, reply_markup=keyboard)


@verified_router.callback_query(F.data.startswith("grantRegulars:"))
async def grant_regulars(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer()
        return

    _, min_days, recent_days, min_posts = callback.data.split(":")
    candidates = await orm_verified.find_regulars(min_days=int(min_days),
                                                  recent_days=int(recent_days),
                                                  min_posts=int(min_posts))
    granted = 0
    for c in candidates:
        if await orm_verified.verify(c.user_id, granted_by=callback.from_user.id):
            granted += 1
            await _notify(c.user_id, VERIFY_NOTICE)

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(f"✅ Пометка выдана: {granted}. Список: /verified")
    await callback.answer()
