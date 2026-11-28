"""
Платная реклама в канале.

Сценарий: пользователь присылает текст -> админы модерируют ->
после одобрения пользователь оплачивает через ЮKassa ->
вебхук (web_server/app.py) публикует пост в канал.
"""
import asyncio
import logging

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, ReplyKeyboardRemove

from middlewares.add_user_middleware import AddUserMiddleware
from middlewares.blacklist_middlewares import CheckBlackListMiddleWare
from middlewares.subscription_verification import SubscriptionVerificationMiddleware
from utils.ads import AD_HEADER, mark_admin_messages
from utils.bot_instance import bot
from utils.config import orm_ads, action_orm, AD_PRICE
from utils.keyboards import (btn_home, btn_cancel, btn_link, btn_ad_confirm,
                             btn_ad_moderation, btn_ad_pay)
from utils.state_models import AdState
from web_server.payments import create_ad_payment, find_payment

ad_router = Router()

ad_router.message.middleware(CheckBlackListMiddleWare())
ad_router.callback_query.middleware(CheckBlackListMiddleWare())
ad_router.message.middleware(AddUserMiddleware())
ad_router.callback_query.middleware(AddUserMiddleware())
ad_router.message.middleware(SubscriptionVerificationMiddleware())
ad_router.callback_query.middleware(SubscriptionVerificationMiddleware())

# с запасом под заголовок и служебный текст в сообщении админам (лимит Telegram 4096)
AD_MAX_LENGTH = 3500
EMAIL_REGEXP = r'^[^@\s]+@[^@\s]+\.[^@\s]+$'


async def is_admin(user_id: int) -> bool:
    return user_id in await action_orm.get_admins_id()


# ---------- Пользователь: подача заявки ----------

@ad_router.message(Command('ads'))
@ad_router.message(F.text == '📢 Реклама в канале')
async def start_ad(message: Message, state: FSMContext):
    await state.clear()

    if await orm_ads.has_active_ad(message.from_user.id):
        await message.answer('У вас уже есть рекламный пост на проверке или ожидающий оплаты. '
                             'Дождитесь решения по нему.',
                             reply_markup=btn_home())
        return

    await message.answer(
        f'📢 <b>Рекламный пост в канале — {AD_PRICE:g} ₽</b>\n\n'
        'Как это работает:\n'
        '1. Пришлите текст рекламы одним сообщением.\n'
        '2. Модератор проверит его.\n'
        '3. После одобрения вы оплатите размещение, и пост сразу выйдет в канал.\n\n'
        'Деньги списываются только после одобрения. '
        'Принимаем только текст, ссылки и форматирование сохранятся.',
        reply_markup=btn_cancel()
    )
    await state.set_state(AdState.awaiting_text)


@ad_router.message(AdState.awaiting_text, F.text)
async def get_ad_text(message: Message, state: FSMContext):
    if len(message.text) > AD_MAX_LENGTH:
        await message.answer(f'Текст слишком длинный: {len(message.text)} символов, '
                             f'максимум {AD_MAX_LENGTH}. Сократите и пришлите снова.')
        return

    # html_text сохраняет ссылки и форматирование, спецсимволы экранированы aiogram
    await state.update_data(ad_text=message.html_text)
    await message.answer('Так пост будет выглядеть в канале:', reply_markup=ReplyKeyboardRemove())
    await message.answer(AD_HEADER + message.html_text, reply_markup=btn_ad_confirm())
    await state.set_state(AdState.awaiting_confirm)


@ad_router.callback_query(F.data == 'adRewrite', AdState.awaiting_confirm)
async def rewrite_ad(callback: CallbackQuery, state: FSMContext):
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer('Пришлите новый текст рекламы.', reply_markup=btn_cancel())
    await state.set_state(AdState.awaiting_text)
    await callback.answer()


@ad_router.callback_query(F.data == 'adCancel')
async def cancel_ad(callback: CallbackQuery, state: FSMContext):
    await callback.message.edit_reply_markup(reply_markup=None)
    await state.clear()
    await callback.message.answer('Создание рекламы отменено.', reply_markup=btn_home())
    await callback.answer()


@ad_router.callback_query(F.data == 'adSubmit', AdState.awaiting_confirm)
async def submit_ad(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)

    ad_text = data.get('ad_text')
    if not ad_text:
        await callback.message.answer('Текст не найден, начните заново.', reply_markup=btn_home())
        await callback.answer()
        return

    if await orm_ads.has_active_ad(callback.from_user.id):
        await callback.message.answer('У вас уже есть рекламный пост на проверке.', reply_markup=btn_home())
        await callback.answer()
        return

    username = callback.from_user.username
    ad_id = await orm_ads.create_ad(user_id=callback.from_user.id, username=username,
                                    ad_text=ad_text, price=AD_PRICE)

    sent: dict[int, int] = {}
    for admin_id in await action_orm.get_admins_id():
        try:
            ms = await bot.send_message(
                chat_id=admin_id,
                text=f'📢 <b>Заявка на рекламу №{ad_id}</b> ({AD_PRICE:g} ₽)\n'
                     f'От: @{username or "без username"} (<code>{callback.from_user.id}</code>)\n\n'
                     f'{ad_text}',
                reply_markup=btn_ad_moderation(ad_id)
            )
            sent[admin_id] = ms.message_id
        except Exception as e:
            logging.error(f'Не удалось отправить заявку на рекламу админу {admin_id}: {e}')
    await orm_ads.save_admin_messages(ad_id, sent)

    await callback.message.answer('✅ Реклама отправлена на проверку. '
                                  'Как только модератор её одобрит, пришлю ссылку на оплату.',
                                  reply_markup=btn_home())
    await callback.answer()


# ---------- Администратор: модерация ----------

@ad_router.callback_query(F.data.startswith('adApprove:'))
async def approve_ad(callback: CallbackQuery):
    if not await is_admin(callback.from_user.id):
        await callback.answer('Недостаточно прав', show_alert=True)
        return

    ad_id = int(callback.data.split(':')[1])
    if not await orm_ads.change_status(ad_id, 'moderation', 'approved'):
        await callback.answer('Заявка уже обработана.', show_alert=True)
        return

    await mark_admin_messages(ad_id, '✅ Одобрено, ждёт оплаты')
    ad = await orm_ads.get_ad(ad_id)
    await bot.send_message(
        chat_id=ad.user_id,
        text=f'🎉 <b>Ваша реклама одобрена!</b>\n'
             f'Оплатите размещение ({ad.price:g} ₽), и пост сразу выйдет в канал.',
        reply_markup=btn_ad_pay(ad_id, ad.price)
    )
    await callback.answer('Одобрено, пользователю отправлена ссылка на оплату.')


@ad_router.callback_query(F.data.startswith('adReject:'))
async def reject_ad(callback: CallbackQuery, state: FSMContext):
    if not await is_admin(callback.from_user.id):
        await callback.answer('Недостаточно прав', show_alert=True)
        return

    ad_id = int(callback.data.split(':')[1])
    ad = await orm_ads.get_ad(ad_id)
    if ad is None or ad.status != 'moderation':
        await callback.answer('Заявка уже обработана.', show_alert=True)
        return

    await state.set_state(AdState.admin_waiting_reason)
    await state.update_data(ad_id=ad_id)
    await callback.message.answer(f'Напишите причину отклонения рекламы №{ad_id}.')
    await callback.answer()


@ad_router.message(AdState.admin_waiting_reason, F.text)
async def reject_ad_reason(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    ad_id = int(data['ad_id'])

    if not await orm_ads.change_status(ad_id, 'moderation', 'rejected'):
        await message.answer('Заявка уже обработана другим администратором.')
        return

    await mark_admin_messages(ad_id, '🚫 Отклонено')
    ad = await orm_ads.get_ad(ad_id)
    await bot.send_message(chat_id=ad.user_id,
                           text='<b>Ваша реклама не прошла проверку.</b>\n'
                                f'Причина:\n{message.html_text}\n\n'
                                'Исправьте текст и отправьте заявку заново.',
                           reply_markup=btn_home())
    await message.answer('Причина отправлена пользователю.')


# ---------- Пользователь: оплата ----------

@ad_router.callback_query(F.data.startswith('adPay:'))
async def pay_ad(callback: CallbackQuery, state: FSMContext):
    ad_id = int(callback.data.split(':')[1])
    ad = await orm_ads.get_ad(ad_id)

    if ad is None or ad.user_id != callback.from_user.id:
        await callback.answer('Заявка не найдена.', show_alert=True)
        return
    if ad.status != 'approved':
        await callback.answer('Эта заявка уже оплачена или закрыта.', show_alert=True)
        return

    await state.set_state(AdState.awaiting_email)
    await state.update_data(ad_id=ad_id)
    await callback.message.answer('Введите ваш Email для получения чека.',
                                  reply_markup=btn_cancel())
    await callback.answer()


@ad_router.message(AdState.awaiting_email, F.text.regexp(EMAIL_REGEXP))
async def ad_email(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    ad = await orm_ads.get_ad(int(data['ad_id']))

    if ad is None or ad.status != 'approved':
        await message.answer('Эта заявка уже оплачена или закрыта.', reply_markup=btn_home())
        return

    url = None
    # если ссылка уже выдавалась и платёж ещё не завершён, отдаём ту же,
    # чтобы пользователь не оплатил дважды
    if ad.payment_id:
        try:
            old = await asyncio.to_thread(find_payment, ad.payment_id)
            if old.status == 'pending':
                url = old.confirmation.confirmation_url
        except Exception as e:
            logging.info(f'Не удалось получить старый платёж {ad.payment_id}: {e}')

    if url is None:
        try:
            payment = await asyncio.to_thread(create_ad_payment, ad.id, ad.user_id, ad.price, message.text)
        except Exception as e:
            logging.exception('Ошибка создания платежа за рекламу', exc_info=e)
            await message.answer('Не удалось создать платёж, попробуйте позже.',
                                 reply_markup=btn_ad_pay(ad.id, ad.price))
            return
        await orm_ads.set_fields(ad.id, payment_id=payment.id)
        url = payment.confirmation.confirmation_url

    await message.answer('Ссылка на оплату готова. После оплаты пост сразу выйдет в канал.',
                         reply_markup=btn_home())
    await message.answer(f'Реклама №{ad.id}: {ad.price:g} ₽', reply_markup=btn_link('💳 Оплатить', url))


@ad_router.message(AdState.awaiting_email)
async def ad_wrong_email(message: Message):
    await message.answer('Не похоже на Email, попробуйте ещё раз.', reply_markup=btn_cancel())
