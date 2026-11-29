import asyncio
import html
import logging

from datetime import datetime, timedelta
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
from utils.config import scheduler, orm_posts, orm_payments
from utils.schedule_tasks import time_zone
from utils.state_models import NewPost, DeactivatePostState, PaymentState
from utils.config import action_orm, main_chat
from utils.other import request_sender, post_moderation, post_publication, check_member_status, \
    manual_review_sender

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


    await message.answer('Как вы хотите отправить вакансию?'
                        ,reply_markup=btn_home())

    post_count = await orm_posts.get_post_count(message.chat.id)

    print(post_count)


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



@user_router.message(Command('help'))
async def help_func(message: Message):
    await message.reply('Можешь связаться с нужным тебе администратором',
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
            "Вы можете перейти в магазин по команде /shop чтобы купить публикации.",
        reply_markup=btn_home())

        await state.clear()


@user_router.message(F.text == '❌ Закрыть вакансию')
async def create_post(message: Message,state:FSMContext):

    await message.answer('Введите ID сообщение полученное при публикации',
                         reply_markup=btn_cancel()
                         )
    await state.set_state(DeactivatePostState.waiting_post_id)


@user_router.message(Command('shop'))
async def buy_limits_for_user(message: Message, state: FSMContext):


    await message.answer('<b>Прежде чем продолжить</b>\n'
                         'Введите ваш Email для получения чека.\n'
                         'Мы не сохраняем данные пользователей, вы можете не волноваться за безопасность!',
                         reply_markup=btn_cancel())

    await state.set_state(PaymentState.awaiting_email)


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


# обработка готовой вакансии от пользователя
@user_router.message(F.text,NewPost.awaiting_finished_post)
async def awaiting_post(message: Message,state:FSMContext):

    await message.answer('Сейчас я проверю твою вакансию...')

    username = message.from_user.username or "Неизвестно"
    # admin_data = await action_orm.get_admins_id()
    user_data = await state.get_data()
    post_text = user_data.get('post_text',message.text)
    moderation_result = str(await post_moderation(post_text)).strip()

    if moderation_result.lower() == "pass":

        # создать запись в бд
        post_id = await orm_posts.create_new_post(user_id=message.chat.id,
                                                   username=username,
                                                   post_text=post_text
                                                   )

        logging.info(f"В базу данных был записан новый пост, вот его ID {post_id}")

        # Добавляем задачу на публикацию нового поста в канал
        task_data = scheduler.add_job(
            func=post_publication,
            trigger="date",
            args=[main_chat,post_id],
            run_date = datetime.now(time_zone) + timedelta(minutes=5)
        )

        # добавляем job_id к записи
        await orm_posts.addJobId_to_post(post_id,task_data.id)

        # уведомить пользователя
        await message.answer("Всё в порядке!\n"
                             "Вакансия будет опубликована через 5 минут. Спасибо, что остаётесь нами!",
                             reply_markup=btn_home()
                             )

        # отнимаем 1 публикацию пользователя
        await action_orm.change_user_limit(user_id=message.chat.id,
                                           post_id=post_id,
                                           action="minus"
                                           )

        # уведомить администраторов
        await request_sender(admin_data= await action_orm.get_admins_id(),
                             post_id=post_id)

        # удалить временные данные
        await state.clear()

    else:

        # создаём запись о вакансии, она ждёт ручной проверки администратором
        post_id = await orm_posts.create_new_post(user_id=message.chat.id,
                                                   username=username,
                                                   post_text=post_text,
                                                   )

        if post_id is None:
            await message.answer("Не удалось сохранить вакансию, попробуйте позже.",
                                 reply_markup=btn_home())
            await state.clear()
            return

        logging.info(f"Вакансия {post_id} не прошла автопроверку и отправлена на ручную проверку")

        # резервируем 1 публикацию, при отклонении она вернётся пользователю
        await action_orm.change_user_limit(user_id=message.chat.id,
                                           post_id=post_id,
                                           action="minus"
                                           )

        # отправляем вакансию администраторам на ручную проверку
        await manual_review_sender(admin_data=await action_orm.get_admins_id(),
                                   post_id=post_id,
                                   reason=moderation_result)

        # уведомить пользователя
        await message.answer("Система не смогла автоматически одобрить вакансию, "
                             "поэтому она отправлена администраторам на ручную проверку.\n"
                             "<b>Причина:</b>\n"
                             f"{html.escape(moderation_result)}\n\n"
                             "Мы сообщим вам о решении. Если вакансию отклонят, "
                             "публикация вернётся на ваш баланс.",
                             reply_markup=btn_home()
                             )

        await state.clear()
