import html
import logging

from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from aiogram.fsm.context import FSMContext

from middlewares.add_user_middleware import AddUserMiddleware
from middlewares.blacklist_middlewares import CheckBlackListMiddleWare
from middlewares.subscription_verification import SubscriptionVerificationMiddleware

from utils.bot_instance import bot
from utils.config import orm_posts, main_chat, action_orm, orm_publications
from utils.other import change_admin_message, notify_user, publish_queued_post, FAILED, RETRY_LATER
from utils.state_models import AdminState

# noinspection DuplicatedCode
vacancy_router = Router()


vacancy_router.message.middleware(CheckBlackListMiddleWare())
vacancy_router.callback_query.middleware(CheckBlackListMiddleWare())
vacancy_router.message.middleware(AddUserMiddleware())
vacancy_router.callback_query.middleware(AddUserMiddleware())
vacancy_router.message.middleware(SubscriptionVerificationMiddleware())
vacancy_router.callback_query.middleware(SubscriptionVerificationMiddleware())



@vacancy_router.callback_query(AdminState.action_blocked)
async def action_block(callback: CallbackQuery):
    await callback.answer('Этой вакансией занимается другой администратор,подождите обновлений.')


# Обработка принятия заявки
@vacancy_router.callback_query(F.data.startswith('adminConfirm_'))
async def confirm_post(callback: CallbackQuery, state: FSMContext):

    callback_data,post_id = callback.data.split('_')

    # публикация уже списана при отправке на ручную проверку
    if not await orm_publications.approve(int(post_id)):
        await callback.answer('Эта вакансия уже обработана.', show_alert=True)
        return

    result = await publish_queued_post(int(post_id))
    if result == FAILED:
        # пользователь уже получил сообщение и возврат, админы — текст ошибки
        await callback.answer('Вакансию не удалось опубликовать, публикация возвращена пользователю.',
                              show_alert=True)
        await change_admin_message(admins_data=await action_orm.get_admins_id(),
                                   post_id=int(post_id),
                                   verdict='publishFailed')
        return

    admins_data = await action_orm.get_admins_id()

    await change_admin_message(admins_data=admins_data,
                               post_id=int(post_id),
                               verdict=callback_data
                               )

    await state.clear()
    await callback.answer('Telegram отвечает с перебоями, вакансия выйдет чуть позже.'
                          if result == RETRY_LATER else 'Вакансия опубликована!')


# удаление предложенной вакансии
@vacancy_router.callback_query(F.data.startswith('adminDelete_'))    # noqa
async def delete_post(callback: CallbackQuery,state: FSMContext, answer_text: str | None = None):

    callback_text,post_id = callback.data.split('_')

    # публикация возвращается сразу, даже если админ не напишет причину
    if not await orm_publications.reject(int(post_id)):
        await callback.answer('Эта вакансия уже обработана.', show_alert=True)
        return

    admin_data = await action_orm.get_admins_id()

    await change_admin_message(admins_data=admin_data,
                               post_id=int(post_id),
                               verdict=callback_text
                               )

    await callback.message.answer('Пост пользователя будет отменён,'
                                  'укажите причину отмены для завершения обработки',
                                  reply_markup=ReplyKeyboardRemove())

    await state.set_state(AdminState.waiting_for_reason)

    await state.update_data(post_id=post_id)
    await callback.answer(answer_text, show_alert=bool(answer_text))


# отправка причины удаления пользователю
@vacancy_router.message(AdminState.waiting_for_reason,F.text)
async def cancel_post(message:Message, state: FSMContext):

    data = await state.get_data()
    post_data = await orm_posts.get_post(data['post_id'])
    reason_cancellation = message.text
    await orm_publications.set_reason(post_data.id, reason_cancellation)

    await notify_user(post_data.user_id,
                      "<b>Ваша вакансия не прошла проверку.</b>\n"
                      "Причина:\n"
                      f"{html.escape(reason_cancellation)}\n\n"
                      "Публикация возвращена на ваш баланс.")

    await state.clear()

    await message.answer('Причина отправлена пользователю!')


@vacancy_router.callback_query(F.data.startswith('postingCancel'))
async def cancel_posting(callback: CallbackQuery,state: FSMContext):
    callback_text,post_id = callback.data.split('_')

    # снимает вакансию с очереди и возвращает публикацию одной операцией
    if not await orm_publications.cancel(int(post_id)):
        await callback.answer('Публикация уже опубликована или отменена ранее.')
        return

    post = await orm_posts.get_post(int(post_id))
    await change_admin_message(admins_data=await action_orm.get_admins_id(),
                               post_id=int(post_id),
                               verdict='postCancel')
    await notify_user(post.user_id,
                      '<b>Ваша публикация отменена администратором!</b>\n'
                      'Вы можете снова воспользоваться лимитом. '
                      'Подробнее - /help')
    await state.clear()
    await callback.answer("Вакансия успешно отменена!")


@vacancy_router.callback_query(F.data.startswith('cancelAndBlock'))
async def cancel_posting_and_block(callback: CallbackQuery,state: FSMContext):

    callback_text, post_id = callback.data.split('_')

    post = await orm_posts.get_post(int(post_id))

    admins_data = await action_orm.get_admins_id()

    # добавляем пользователя в чс
    await action_orm.add_to_blacklist(post.user_id)

    logging.info('Пользователь добавлен в чс')

    # снимаем с очереди до уведомлений, чтобы вакансия не успела выйти
    if await orm_publications.cancel(int(post_id), give_back=False):
        logging.info("Вакансия снята с очереди")
    else:
        # пробуем удалить пост с канала
        post = await orm_posts.get_post(int(post_id))
        try:
            await bot.delete_message(chat_id=main_chat,message_id=int(post.message_id))
            await orm_posts.post_deactivate(int(post_id))
            await callback.message.answer('Вакансия пользователя удалена с канала')
        except Exception as e:
            logging.error(f"Вакансия {post_id} не удалена с канала: {e}")
            await callback.message.answer('Пользователь заблокирован, но удалить вакансию из канала '
                                          'не удалось. Проверьте канал вручную.')

    try:
        await bot.send_message(text='<b>Вы добавлены в черный список!</b>\n'
                                    'Спасибо что были с нами!',
                               chat_id=post.user_id,
                               reply_markup=ReplyKeyboardRemove())
    except Exception as e:
        logging.error(f"Не удалось уведомить {post.user_id} о блокировке: {e}")

    await change_admin_message(admins_data=admins_data,
                               post_id=int(post_id),
                               verdict=callback_text
                               )
    await state.clear()


@vacancy_router.callback_query(F.data.startswith('delAndBlock'))
async def delete_and_block(callback: CallbackQuery,state: FSMContext):
    callback_text,post_id = callback.data.split('_')
    post = await orm_posts.get_post(int(post_id))
    if post is None or post.status != 'pending':
        await callback.answer('Эта вакансия уже обработана.', show_alert=True)
        return
    await action_orm.add_to_blacklist(post.user_id)
    await delete_post(callback,state,answer_text='Пользователь добавлен в черный список!')
