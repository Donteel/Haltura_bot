import html
import logging

from datetime import timedelta
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery
from aiogram import F
from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from middlewares.add_user_middleware import AddUserMiddleware
from middlewares.blacklist_middlewares import CheckBlackListMiddleWare
from middlewares.checklimit_middleware import CheckLimitMiddleware
from middlewares.pending_confirmation_middlewares import CheckPendingConfirmMiddleware
from middlewares.spam_protections import SpamProtected
from middlewares.subscription_verification import SubscriptionVerificationMiddleware

from utils.keyboards import *
from utils.bot_instance import bot
from database.crud.publication_management import INSTANT_DELAY
from database.crud.verified_management import VERIFIED_SKIP_AI_CHECK
from utils.config import orm_posts, orm_verified, orm_publications
from utils.state_models import NewPost, DeactivatePostState
from handlers.shop_handlers import show_shop
from utils.config import action_orm, main_chat
from utils.other import request_sender, post_moderation, publish_queued_post, check_member_status, \
    manual_review_sender, PUBLISHED, RETRY_LATER
from utils.submission import MAX_POST_LENGTH, single_submission, telegram_length

user_router = Router()


user_router.message.middleware(CheckBlackListMiddleWare())
user_router.callback_query.middleware(CheckBlackListMiddleWare())
user_router.message.middleware(AddUserMiddleware())
user_router.callback_query.middleware(AddUserMiddleware())
user_router.message.middleware(SpamProtected(rate_limit=1))
user_router.message.middleware(CheckPendingConfirmMiddleware())
user_router.message.middleware(SubscriptionVerificationMiddleware())
user_router.callback_query.middleware(SubscriptionVerificationMiddleware())
user_router.message.middleware(CheckLimitMiddleware())


# @user_router.message()
# async def print_id(message):
#     print(message.forward_from_chat.id)

@user_router.message(Command('start'))
async def start(message: Message):


    await message.answer('Как вы хотите отправить вакансию?\n'
                         'Что умеет бот и как проходит публикация: /help'
                        ,reply_markup=btn_home())


@user_router.message(F.text == '❌ Отменить')
async def cancel_func(message: Message,state: FSMContext):
    await state.clear()
    await message.answer('Действие отменено',reply_markup=btn_home())


@user_router.message(Command("rules"))
@user_router.message(F.text == '📜 Правила')
async def rules(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("<a href='https://telegra.ph/Pravila-dlya-reklamodatelej-12-20')>"
                         "Читать...</a>",
                         disable_web_page_preview=True,
                         reply_markup=btn_home())

@user_router.callback_query(F.data == 'subscribe')
async def subscribe(callback: CallbackQuery):
    logging.info('Активирована кнопка проверки подписки.')
    if await check_member_status(bot,
                                 user_id=callback.from_user.id,
                                 group_id=main_chat):
        await start(message=callback.message)
    else:
        await callback.answer(show_alert=True,text='Вы все еще не подписаны...')
    await callback.answer()



HELP_TEXT = (
    "❓ <b>Помощь</b>\n\n"
    "Бот публикует вакансии в канале «Вакансии | СПБ».\n\n"
    "<b>Кнопки меню</b>\n"
    "📤 <b>Отправить готовую</b> — пришлите готовый текст вакансии одним сообщением.\n"
    "📝 <b>Создать вручную</b> — бот по шагам спросит компанию, место, время, должность, "
    "график, задачи, оплату и контакты и соберёт вакансию.\n"
    "❌ <b>Закрыть вакансию</b> — зачеркнуть опубликованную вакансию в канале. "
    "Понадобится номер публикации, который бот прислал после выхода вакансии.\n"
    "🛒 <b>Магазин</b> — баланс публикаций и покупка пакетов.\n"
    "📜 <b>Правила</b> — правила публикации вакансий.\n"
    "❓ <b>Помощь</b> — это сообщение.\n\n"
    "<b>Команды</b>\n"
    "/start — главное меню\n"
    "/shop — магазин публикаций\n"
    "/rules — правила публикации\n"
    "/help — помощь и связь с администраторами\n\n"
    "<b>Как проходит публикация</b>\n"
    "1. Каждая вакансия списывает 1 публикацию с баланса. Новым пользователям "
    "дарим стартовые публикации, дальше их можно купить в /shop.\n"
    "2. Вакансию проверяет автомодерация: нужны вид работы, место, оплата и контакты.\n"
    "3. Если всё в порядке, вакансия выходит в канале через 5 минут.\n"
    "4. Если в вакансии нет контактов, бот предложит добавить ваш @username.\n"
    "5. Вакансию проверяет администратор, если автомодерация её не пропустила "
    "или у вас скрыт username в Telegram. Если вакансию отклонят, "
    "публикация вернётся на баланс, а бот пришлёт причину.\n\n"
    "Нужна помощь? Напишите администратору 👇"
)


@user_router.message(Command('help'))
@user_router.message(F.text == '❓ Помощь')
async def help_func(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(HELP_TEXT,
                         reply_markup=btn_admins(links=await action_orm.get_admins())
                         )


@user_router.message(F.text == '📤 Отправить готовую')
async def create_post(message: Message,state:FSMContext):

    daily_limit = await action_orm.get_user_limit(message.chat.id)
    extra_limit = await action_orm.get_extra_limit(message.chat.id)

    if daily_limit>0 or extra_limit>0:
        await message.answer("📤 Отправь готовую вакансию!\n"
                             "👀 Оформив её по правилам, одобрение придёт быстрее.\n\n"
                             f"📄 [<i>Доступно публикаций: {daily_limit+extra_limit}</i>]",
                             reply_markup=btn_cancel()
                             )


        await state.update_data(username=message.from_user.username)

        await state.set_state(NewPost.awaiting_finished_post)

        logging.info(f'Пользователь {message.from_user.id} активировал кнопку публикации готового поста')

    else:

        await message.answer(
            "😊 <b>У вас закончились публикации!</b> \n"
            "Купить публикации можно в магазине: кнопка «🛒 Магазин» или команда /shop.",
        reply_markup=btn_home())

        await state.clear()


@user_router.message(F.text == '❌ Закрыть вакансию')
async def create_post(message: Message,state:FSMContext):

    await message.answer('Введите ID сообщение полученное при публикации',
                         reply_markup=btn_cancel()
                         )
    await state.set_state(DeactivatePostState.waiting_post_id)


@user_router.message(Command('shop'))
@user_router.message(F.text == '🛒 Магазин')
async def buy_limits_for_user(message: Message, state: FSMContext):
    await show_shop(message, state)


# обработчик закрытия поста
@user_router.message(DeactivatePostState.waiting_post_id, F.text)
async def deactivate_post(message: Message,state:FSMContext):
    try:
        # получаем post_id пользователя для удаления
        msg_id = int(message.text)
    except ValueError:
        await message.answer('Нужно отправить номер сообщения без букв,пробелов и любых знаков!')
        return
    else:

        # проверяем есть ли такой пост в базе данных
        if post_data:= await orm_posts.check_post_by_msg_id(message_id=msg_id,
                                                user_id=message.chat.id):

            try:
                # изменяем сообщение
                await message.bot.edit_message_text(
                    text=f"<s>{post_data.post_text}</s>\n\n ВАКАНСИЯ ЗАКРЫТА❌",
                    chat_id=int(main_chat),
                    message_id=int(post_data.message_id)
                )

                # меняем статус поста в базе данных
                await orm_posts.post_deactivate(
                    post_id=int(post_data.id)
                )
                await message.answer('Сообщение успешно деактивировано',
                                     reply_markup=btn_home()
                                     )
                await state.clear()

            except TelegramBadRequest:
                await message.answer('Сообщение уже деактивировано ранее',reply_markup=btn_home())
                await state.clear()

        else:
            await message.answer('Пост с таким номером не был найден',reply_markup=btn_cancel())


# обработчик не текстовых постов
@user_router.message(~F.text,NewPost.awaiting_finished_post)
async def awaiting_post(message: Message):

    await message.answer('К сожалению по формату группы,мы публикуем только текстовые вакансии.\n'
                         'Повтори отправку вакансии используя текст и эмодзи по желанию.',
                         reply_markup=btn_cancel()
                         )


# Признаки того, что автопроверка отклонила вакансию из-за отсутствия контактов
CONTACT_REASON_MARKERS = ("контакт", "связ")


def is_missing_contact(reason: str) -> bool:
    """Отклонена ли вакансия из-за отсутствия контактных данных"""
    reason = reason.lower()
    return any(marker in reason for marker in CONTACT_REASON_MARKERS)


def attach_username(post_text: str, username: str) -> str:
    """Добавляет @username пользователя в конец вакансии как контакт для связи"""
    return f"{post_text}\n\n📱 <b>Связь в Telegram:</b> @{username}"


NO_POSTS_TEXT = ("😊 <b>У вас закончились публикации!</b> \n"
                 "Купить публикации можно в магазине: кнопка «🛒 Магазин» или команда /shop.")

PUBLICATION_DELAY = timedelta(minutes=5)


# Вакансия прошла автопроверку: сохраняем и ставим в очередь на публикацию
async def schedule_approved_post(message: Message, user_id: int, username: str, post_text: str) -> None:

    # проверенный работодатель: публикуем сразу, без 5-минутной задержки
    instant = await orm_verified.is_verified(user_id)

    # запись вакансии, списание публикации и постановка в очередь — одна операция
    post_id = await orm_publications.submit(user_id=user_id,
                                            username=username,
                                            post_text=post_text,
                                            delay=INSTANT_DELAY if instant else PUBLICATION_DELAY)
    if post_id is None:
        await message.answer(NO_POSTS_TEXT, reply_markup=btn_home())
        return

    logging.info(f"В базу данных был записан новый пост, вот его ID {post_id}")

    if instant:
        # publish_queued_post сам сообщает пользователю номер публикации или об отказе
        result = await publish_queued_post(post_id)
        if result == PUBLISHED:
            await request_sender(admin_data=await action_orm.get_admins_id(),
                                 post_id=post_id,
                                 published=True)
        elif result == RETRY_LATER:
            await request_sender(admin_data=await action_orm.get_admins_id(), post_id=post_id)
            await message.answer("Telegram сейчас отвечает с перебоями. "
                                 "Вакансия выйдет, как только связь восстановится.",
                                 reply_markup=btn_home())
        return

    # сначала администраторы: у них 5 минут на проверку
    await request_sender(admin_data=await action_orm.get_admins_id(), post_id=post_id)

    # уведомить пользователя
    await message.answer("Всё в порядке!\n"
                         "Вакансия будет опубликована через 5 минут. Спасибо, что остаётесь нами!",
                         reply_markup=btn_home()
                         )


HIDDEN_USERNAME_REASON = "У отправителя скрыт username в Telegram"


def hidden_username_reason(moderation_result: str) -> str:
    """Причина для админов: скрытый username плюс вердикт автопроверки."""
    if moderation_result.lower() == "pass":
        verdict = "пройдена, замечаний нет"
    else:
        verdict = f"не пройдена: {moderation_result}"
    return f"{HIDDEN_USERNAME_REASON}.\nАвтопроверка: {verdict}"


# Вакансия не прошла автопроверку: отправляем админам на ручную проверку
async def send_to_manual_review(message: Message,
                                user_id: int, username: str, post_text: str,
                                reason: str, hidden_username: bool = False) -> None:

    # Запись вакансии и списание публикации — одна операция.
    # Если вакансию отклонят, публикация вернётся пользователю.
    post_id = await orm_publications.submit(user_id=user_id,
                                            username=username,
                                            post_text=post_text,
                                            delay=None)
    if post_id is None:
        await message.answer(NO_POSTS_TEXT, reply_markup=btn_home())
        return

    logging.info(f"Вакансия {post_id} отправлена на ручную проверку")

    # отправляем вакансию администраторам на ручную проверку
    await manual_review_sender(admin_data=await action_orm.get_admins_id(),
                               post_id=post_id,
                               reason=reason)

    # уведомить пользователя
    if hidden_username:
        intro = ("👮 <b>Вакансия отправлена администраторам на ручную проверку.</b>\n"
                 "<b>Причина:</b> в вашем профиле Telegram скрыт username, "
                 "поэтому вакансию проверяет администратор.\n"
                 "Чтобы в следующий раз вакансия проходила автоматически, "
                 "задайте username в настройках Telegram.\n\n")
    else:
        intro = ("Система не смогла автоматически одобрить вакансию, "
                 "поэтому она отправлена администраторам на ручную проверку.\n"
                 "<b>Причина:</b>\n"
                 f"{html.escape(reason)}\n\n")

    await message.answer(intro +
                         "Мы сообщим вам о решении. Если вакансию отклонят, "
                         "публикация вернётся на ваш баланс.",
                         reply_markup=btn_home()
                         )


# обработка готовой вакансии от пользователя
@user_router.message(F.text,NewPost.awaiting_finished_post)
async def awaiting_post(message: Message,state:FSMContext):

    length = telegram_length(message.text)
    if length > MAX_POST_LENGTH:
        await message.answer(f"Вакансия слишком длинная: {length} символов, "
                             f"а можно не больше {MAX_POST_LENGTH}. Сократите текст и отправьте ещё раз.",
                             reply_markup=btn_cancel())
        return

    # текст пишет пользователь: знаки вроде «<30 лет» без экранирования
    # Telegram принимает за разметку и отклоняет всю вакансию
    await submit_from_chat(message, state, html.escape(message.text, quote=False),
                           NewPost.awaiting_finished_post)


async def moderate(post_text: str) -> str:
    """Вердикт автопроверки: "pass" или причина отказа. ИИ получает текст без экранирования."""
    return str(await post_moderation(html.unescape(post_text))).strip()


async def submit_from_chat(message: Message, state: FSMContext, post_text: str | None, expected_state) -> None:
    """
    Проверяет вакансию и отправляет её в очередь или администраторам.

    :param expected_state: шаг, с которого отправляют вакансию. Если он уже сменился,
                           значит, кнопку нажали повторно, и вторую вакансию не создаём.
    """
    async with single_submission(message.chat.id) as started:
        if not started or await state.get_state() != expected_state.state:
            return

        # черновик больше не нужен: повторное нажатие его не отправит
        await state.clear()

        if not post_text:
            await message.answer("Не удалось найти вакансию, отправьте её заново.", reply_markup=btn_home())
            return

        await message.answer('Сейчас я проверю твою вакансию...')

        user_id = message.chat.id
        tg_username = message.from_user.username
        username = tg_username or "Неизвестно"

        if VERIFIED_SKIP_AI_CHECK and await orm_verified.is_verified(user_id):
            moderation_result = "pass"
        else:
            moderation_result = await moderate(post_text)

        # Username скрыт: с работодателем нельзя связаться через Telegram и его сложно
        # опознать, поэтому такие вакансии всегда проверяет администратор
        if not tg_username:
            logging.info(f"У пользователя {user_id} скрыт username, вакансия идёт на ручную проверку")
            await send_to_manual_review(message, user_id, username, post_text,
                                        hidden_username_reason(moderation_result),
                                        hidden_username=True)
            return

        if moderation_result.lower() == "pass":
            await schedule_approved_post(message, user_id, username, post_text)
            return

        # Нет контактов, но у пользователя открытый username: предлагаем прикрепить его
        if is_missing_contact(moderation_result):
            logging.info(f"Вакансия пользователя {user_id} без контактов, предлагаем @{tg_username}")

            await state.update_data(post_text=post_text, moderation_reason=moderation_result)
            await state.set_state(NewPost.awaiting_contact_choice)

            await message.answer("☎️ <b>В вакансии не нашлось контактов для связи.</b>\n\n"
                                 f"Можем добавить ваш Telegram <b>@{html.escape(tg_username)}</b>, "
                                 "чтобы соискатели могли написать вам напрямую.\n"
                                 "Если контакты в тексте всё-таки есть, отправьте вакансию на ручную проверку.",
                                 reply_markup=btn_add_username(tg_username)
                                 )
            return

        await send_to_manual_review(message, user_id, username, post_text, moderation_result)


async def take_draft(callback: CallbackQuery, state: FSMContext) -> dict | None:
    """Забирает черновик, ждавший решения о контактах. None — его уже отправили или он устарел."""
    if await state.get_state() != NewPost.awaiting_contact_choice.state:
        await callback.answer("Эта вакансия уже обработана.", show_alert=True)
        return None

    draft = await state.get_data()
    await state.clear()
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass

    if not draft.get("post_text"):
        await callback.message.answer("Не удалось найти вакансию, отправьте её заново.",
                                      reply_markup=btn_home())
        return None
    return draft


# Пользователь согласился прикрепить свой @username
@user_router.callback_query(NewPost.awaiting_contact_choice, F.data == "contactAddUsername")
async def contact_add_username(callback: CallbackQuery, state: FSMContext):

    async with single_submission(callback.from_user.id) as started:
        if not started:
            await callback.answer("Вакансия уже отправляется")
            return
        draft = await take_draft(callback, state)
        if draft is None:
            return

        user_id = callback.from_user.id
        tg_username = callback.from_user.username
        post_text = draft["post_text"]

        # username могли скрыть, пока вакансия ждала ответа
        if not tg_username:
            await send_to_manual_review(callback.message, user_id, "Неизвестно", post_text,
                                        hidden_username_reason(draft.get("moderation_reason", "нет контакта")),
                                        hidden_username=True)
            return

        post_text = attach_username(post_text, tg_username)
        await callback.message.answer(f"Добавил @{html.escape(tg_username)}. Проверяю вакансию ещё раз...")

        moderation_result = await moderate(post_text)

        if moderation_result.lower() == "pass":
            await schedule_approved_post(callback.message, user_id, tg_username, post_text)
        else:
            await send_to_manual_review(callback.message, user_id, tg_username, post_text, moderation_result)


# Пользователь считает, что контакты есть, и просит ручную проверку
@user_router.callback_query(NewPost.awaiting_contact_choice, F.data == "contactManualReview")
async def contact_manual_review(callback: CallbackQuery, state: FSMContext):

    async with single_submission(callback.from_user.id) as started:
        if not started:
            await callback.answer("Вакансия уже отправляется")
            return
        draft = await take_draft(callback, state)
        if draft is None:
            return
        await send_to_manual_review(callback.message, callback.from_user.id,
                                    callback.from_user.username or "Неизвестно", draft["post_text"],
                                    draft.get("moderation_reason", "нет контакта"))


@user_router.callback_query(NewPost.awaiting_contact_choice, F.data == "contactCancel")
async def contact_cancel(callback: CallbackQuery, state: FSMContext):

    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await state.clear()
    await callback.message.answer("Отправка отменена, публикация не списана.",
                                  reply_markup=btn_home())


# Кнопки из старого сообщения, когда вакансия уже обработана
@user_router.callback_query(F.data.in_({"contactAddUsername", "contactManualReview", "contactCancel"}))
async def contact_choice_expired(callback: CallbackQuery):

    await callback.answer("Эта вакансия уже обработана.", show_alert=True)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
