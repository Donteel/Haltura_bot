import html
import logging

from aiogram import Router, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, ReplyKeyboardRemove

from utils.bot_instance import bot
from utils.config import action_orm
from utils.keyboards import create_inline_keyboard, btn_cancel
from utils.state_models import AdminState

blacklist_router = Router()

PAGE_SIZE = 10

BAN_NOTICE = ("<b>Вы добавлены в черный список!</b>\n"
              "Публиковать вакансии через бота больше нельзя.")
UNBAN_NOTICE = ("<b>Вы удалены из черного списка.</b>\n"
                "Снова можно публиковать вакансии: /start")


async def _is_admin(user_id: int) -> bool:
    return user_id in await action_orm.get_admins_id()


def _parse_user_id(text: str | None) -> int | None:
    text = (text or "").strip()
    return int(text) if text.isdigit() else None


async def _notify(user_id: int, text: str) -> None:
    """Уведомление приходит от основного бота, где пользователь публикует вакансии."""
    try:
        await bot.send_message(chat_id=user_id, text=text)
    except Exception as e:
        logging.info(f"Не удалось уведомить пользователя {user_id}: {e}")


async def ban_user(user_id: int) -> str:
    """Добавляет в чёрный список и возвращает ответ для админа."""
    if user_id in await action_orm.get_admins_id():
        return "Администратора нельзя добавить в черный список."
    if not await action_orm.get_user(user_id):
        return ("Пользователь не найден. Он должен хотя бы раз написать основному боту.\n"
                "ID есть в заявке на модерацию.")
    if not await action_orm.add_to_blacklist(user_id):
        return f"Пользователь <code>{user_id}</code> уже в черном списке."
    await _notify(user_id, BAN_NOTICE)
    return f"⛔ Пользователь <code>{user_id}</code> добавлен в черный список."


async def unban_user(user_id: int) -> str:
    if not await action_orm.remove_from_blacklist(user_id):
        return f"Пользователя <code>{user_id}</code> нет в черном списке."
    await _notify(user_id, UNBAN_NOTICE)
    return f"🔓 Пользователь <code>{user_id}</code> удалён из черного списка."


async def blacklist_page(page: int) -> tuple[str, object]:
    records, total = await action_orm.get_blacklist(limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)

    if total == 0:
        text = "<b>⛔ Черный список пуст.</b>"
    else:
        text = f"<b>⛔ Черный список</b> — всего {total} (стр. {page + 1}/{pages})\n\n"
        for user_id, username, added in records:
            name = f"@{html.escape(username)}" if username and username != "Неизвестно" else "без username"
            date = f", с {added.strftime('%d.%m.%Y')}" if added else ""
            text += f"• <code>{user_id}</code> ({name}){date}\n"
        text += "\nНажми на кнопку с ID, чтобы убрать пользователя из списка."

    rows = [[InlineKeyboardButton(text=f"🔓 Убрать {user_id}", callback_data=f"blUnban:{user_id}:{page}")]
            for user_id, _, _ in records]

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"blPage:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"blPage:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="➕ Добавить по ID", callback_data="blAdd")])

    return text, create_inline_keyboard(rows)


@blacklist_router.message(Command("blacklist"))
async def show_blacklist(message: Message, state: FSMContext):
    if not await _is_admin(message.from_user.id):
        return
    await state.clear()
    text, keyboard = await blacklist_page(0)
    await message.answer(text, reply_markup=keyboard)


@blacklist_router.callback_query(F.data.startswith("blPage:"))
async def turn_page(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer()
        return
    text, keyboard = await blacklist_page(int(callback.data.split(":")[1]))
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@blacklist_router.callback_query(F.data.startswith("blUnban:"))
async def unban_from_list(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer()
        return
    _, user_id, page = callback.data.split(":")
    result = await unban_user(int(user_id))

    # после удаления страница могла опустеть — показываем предыдущую
    page = int(page)
    _, total = await action_orm.get_blacklist(limit=1)
    page = min(page, max(0, (total - 1) // PAGE_SIZE))
    text, keyboard = await blacklist_page(page)
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.message.answer(result)
    await callback.answer()


@blacklist_router.callback_query(F.data == "blAdd")
async def ask_user_id(callback: CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer()
        return
    await state.set_state(AdminState.blacklist_add)
    await callback.message.answer("Отправь ID пользователя, которого нужно добавить в черный список.",
                                  reply_markup=btn_cancel())
    await callback.answer()


@blacklist_router.message(AdminState.blacklist_add, F.text != "❌ Отменить")
async def add_by_id(message: Message, state: FSMContext):
    user_id = _parse_user_id(message.text)
    if user_id is None:
        await message.answer("Нужен числовой ID, например <code>123456789</code>.",
                             reply_markup=btn_cancel())
        return
    await state.clear()
    await message.answer(await ban_user(user_id), reply_markup=ReplyKeyboardRemove())


@blacklist_router.message(Command("ban"))
async def ban_command(message: Message, command: CommandObject):
    if not await _is_admin(message.from_user.id):
        return
    user_id = _parse_user_id(command.args)
    if user_id is None:
        await message.answer("Укажи ID: <code>/ban 123456789</code>")
        return
    await message.answer(await ban_user(user_id))


@blacklist_router.message(Command("unban"))
async def unban_command(message: Message, command: CommandObject):
    if not await _is_admin(message.from_user.id):
        return
    user_id = _parse_user_id(command.args)
    if user_id is None:
        await message.answer("Укажи ID: <code>/unban 123456789</code>")
        return
    await message.answer(await unban_user(user_id))
