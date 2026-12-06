"""Кнопки под напоминанием работодателю: повтор вакансии, новая вакансия, отписка."""
import logging

from aiogram import Router, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

from handlers.user_handlers import check_and_publish
from middlewares.add_user_middleware import AddUserMiddleware
from middlewares.blacklist_middlewares import CheckBlackListMiddleWare
from middlewares.subscription_verification import SubscriptionVerificationMiddleware
from utils.config import action_orm, orm_posts, orm_reminders
from utils.keyboards import btn_home, btn_cancel
from utils.reminder_logic import CB_REPEAT, CB_NEW, CB_OFF, CB_SEND, CB_EDIT, CB_CANCEL
from utils.state_models import NewPost, ReminderState

reminder_router = Router()

reminder_router.message.middleware(CheckBlackListMiddleWare())
reminder_router.callback_query.middleware(CheckBlackListMiddleWare())
reminder_router.message.middleware(AddUserMiddleware())
reminder_router.callback_query.middleware(AddUserMiddleware())
reminder_router.message.middleware(SubscriptionVerificationMiddleware())
reminder_router.callback_query.middleware(SubscriptionVerificationMiddleware())

NO_POSTS_TEXT = ("😊 <b>У вас закончились публикации!</b>\n"
                 "Купить публикации можно по команде /shop.")


async def _drop_buttons(callback: CallbackQuery) -> None:
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass


async def _available_posts(user_id: int) -> int:
    return await action_orm.get_user_limit(user_id) + await action_orm.get_extra_limit(user_id)


async def _own_post(callback: CallbackQuery, prefix: str):
    """Вакансия из callback_data, если она принадлежит этому пользователю."""
    try:
        post_id = int(callback.data.removeprefix(prefix))
    except ValueError:
        return None
    post = await orm_posts.get_post(post_id)
    if not post or int(post.user_id) != callback.from_user.id:
        return None
    return post


@reminder_router.callback_query(F.data.startswith(CB_REPEAT))
async def repeat_preview(callback: CallbackQuery, state: FSMContext):
    await orm_reminders.log_action(callback.from_user.id, "repeat")
    post = await _own_post(callback, CB_REPEAT)
    if post is None:
        await callback.answer("Не нашёл эту вакансию. Создайте новую.", show_alert=True)
        return

    # кнопки напоминания оставляем: если человек передумает, сможет нажать ещё раз
    await callback.answer()

    if await _available_posts(callback.from_user.id) <= 0:
        await callback.message.answer(NO_POSTS_TEXT, reply_markup=btn_home())
        return

    await state.clear()
    # одноразовое предложение: старая кнопка «Отправить» не опубликует вакансию второй раз
    await state.update_data(repeat_offer=post.id)
    await callback.message.answer(post.post_text)
    await callback.message.answer(
        "👆 Это ваша прошлая вакансия. Проверьте даты, адрес и оплату.\n"
        "Отправить её на проверку и публикацию? Спишется 1 публикация.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Отправить", callback_data=f"{CB_SEND}{post.id}")],
            [InlineKeyboardButton(text="✏️ Изменить текст", callback_data=f"{CB_EDIT}{post.id}")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data=CB_CANCEL)],
        ])
    )


@reminder_router.callback_query(F.data.startswith(CB_SEND))
async def repeat_send(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() == ReminderState.sending:
        await callback.answer("Вакансия уже отправлена на проверку.")
        return

    post = await _own_post(callback, CB_SEND)
    if post is None:
        await callback.answer("Не нашёл эту вакансию. Создайте новую.", show_alert=True)
        return

    if (await state.get_data()).get("repeat_offer") != post.id:
        await callback.answer("Эта кнопка уже не действует. Нажмите «Повторить» в напоминании ещё раз.",
                              show_alert=True)
        await _drop_buttons(callback)
        return

    await callback.answer()
    await _drop_buttons(callback)

    if await _available_posts(callback.from_user.id) <= 0:
        await callback.message.answer(NO_POSTS_TEXT, reply_markup=btn_home())
        return

    await state.update_data(repeat_offer=None)
    await state.set_state(ReminderState.sending)
    logging.info(f"Пользователь {callback.from_user.id} повторяет вакансию {post.id} из напоминания")
    try:
        await check_and_publish(callback.message, state, callback.from_user.id,
                                callback.from_user.username, post.post_text)
    finally:
        # check_and_publish очищает состояние сам, кроме случая выбора контакта
        if await state.get_state() == ReminderState.sending:
            await state.clear()


@reminder_router.callback_query(F.data.startswith(CB_EDIT))
async def repeat_edit(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await _drop_buttons(callback)

    if await _available_posts(callback.from_user.id) <= 0:
        await callback.message.answer(NO_POSTS_TEXT, reply_markup=btn_home())
        return

    await state.clear()
    await state.update_data(username=callback.from_user.username)
    await state.set_state(NewPost.awaiting_finished_post)
    await callback.message.answer("✏️ Скопируйте текст вакансии выше, исправьте и отправьте мне одним сообщением.",
                                  reply_markup=btn_cancel())


@reminder_router.callback_query(F.data == CB_CANCEL)
async def repeat_cancel(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await _drop_buttons(callback)
    await state.clear()
    await callback.message.answer("Отменено, публикация не списана.", reply_markup=btn_home())


@reminder_router.callback_query(F.data == CB_NEW)
async def reminder_new(callback: CallbackQuery, state: FSMContext):
    await orm_reminders.log_action(callback.from_user.id, "new")
    await callback.answer()
    await state.clear()
    await callback.message.answer("Как вы хотите отправить вакансию?", reply_markup=btn_home())


@reminder_router.callback_query(F.data == CB_OFF)
async def reminder_off(callback: CallbackQuery):
    await orm_reminders.log_action(callback.from_user.id, "off")
    await orm_reminders.set_unsubscribed(callback.from_user.id, True)
    await callback.answer()
    await _drop_buttons(callback)
    await callback.message.answer("🔕 Хорошо, больше не буду напоминать.\n"
                                  "Включить напоминания снова: /reminders_on")


@reminder_router.message(Command("reminders_on"))
async def reminders_on(message: Message):
    await orm_reminders.set_unsubscribed(message.chat.id, False)
    await message.answer("🔔 Напоминания включены. Пишу не чаще раза в две недели "
                         "и только если вы давно не публиковали вакансии.",
                         reply_markup=btn_home())
