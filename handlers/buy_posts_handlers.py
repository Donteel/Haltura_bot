import html
import logging

from aiogram.types import Message, CallbackQuery
from aiogram import F
from aiogram import Router
from aiogram.fsm.context import FSMContext

from utils.config import orm_services, orm_payments, action_orm
from utils.keyboards import btn_pay_methods, btn_link, btn_receipt_email, btn_cancel, btn_home
from utils.state_models import PaymentState
from web_server.payments import create_payment

buy_posts_router = Router()


@buy_posts_router.callback_query(F.data.startswith("service:"),PaymentState.payment_state)
async def service_handler(callback: CallbackQuery, state: FSMContext):
    # клиент нажал на кнопку с определенной услугой
    # получаем данные об услуге
    callback_data,service_id = callback.data.split(":")

    service = await orm_services.get_service_by_id(service_id)

    await state.update_data(
        service_id=service.id,
        quantity=service.quan,
        user_id=callback.from_user.id
    )

    # даем информацию об услуге клиенту и просим выбрать способ оплаты
    payment_methods: list[tuple] = await orm_payments.get_payment_methods()

    await callback.bot.edit_message_text(
        f'<b>Услуга:</b> {service.service_name}\n'
            f'<b>Стоимость:</b> {service.service_price}\n'
            f'\n'
            f'Выберите способ оплаты:',
        chat_id=callback.from_user.id,
        message_id=callback.message.message_id,
        reply_markup=btn_pay_methods(payment_methods)
    )
    await callback.answer()


@buy_posts_router.callback_query(F.data == 'yookassa', PaymentState.payment_state)
async def pay_yookassa_handler(callback: CallbackQuery, state: FSMContext):
    # перед оплатой спрашиваем почту для чека
    saved_email = await action_orm.get_email(callback.from_user.id)

    if saved_email:
        await callback.message.edit_text(
            '<b>Куда отправить чек?</b>\n'
            'Использовать сохранённую почту или указать другую?',
            reply_markup=btn_receipt_email(saved_email)
        )
    else:
        await callback.message.edit_text(
            '<b>Введите ваш Email для получения чека.</b>\n'
            'Мы сохраним его, чтобы в следующий раз не спрашивать заново.'
        )
        await state.set_state(PaymentState.awaiting_email)
    await callback.answer()


@buy_posts_router.callback_query(F.data == 'receiptEmail:saved', PaymentState.payment_state)
async def use_saved_email(callback: CallbackQuery, state: FSMContext):
    saved_email = await action_orm.get_email(callback.from_user.id)
    await callback.message.edit_reply_markup(reply_markup=None)
    if not saved_email:
        await callback.message.answer('Введите ваш Email для получения чека.', reply_markup=btn_cancel())
        await state.set_state(PaymentState.awaiting_email)
    else:
        await send_payment_link(callback.message, state, saved_email)
    await callback.answer()


@buy_posts_router.callback_query(F.data == 'receiptEmail:new', PaymentState.payment_state)
async def enter_new_email(callback: CallbackQuery, state: FSMContext):
    await callback.message.edit_text('Введите новый Email для получения чека.')
    await state.set_state(PaymentState.awaiting_email)
    await callback.answer()


async def send_payment_link(message: Message, state: FSMContext, email: str):
    """Создаёт платёж ЮKassa и отправляет пользователю ссылку на оплату."""
    state_data = await state.get_data()
    service_id = state_data.get('service_id')
    user_id = state_data.get('user_id') or message.chat.id

    if not service_id:
        await state.clear()
        await message.answer('Сессия оплаты устарела, откройте магазин заново: /shop',
                             reply_markup=btn_home())
        return

    service = await orm_services.get_service_by_id(service_id)
    amount_data = {
        "amount": f"{service.service_price}",
        "return_url": "https://t.me/Haltura98_bot",
        "user_id": f"{user_id}",
        "email": f"{email}",
        "currency": "RUB",
        "service_id": f"{service.id}"
    }

    try:
        url = await create_payment(**amount_data)
    except Exception as e:
        logging.exception('Ошибка создания платежа', exc_info=e)
        await message.answer('Не удалось создать платёж, попробуйте позже.', reply_markup=btn_home())
        await state.clear()
        return

    await state.clear()
    await message.answer(f'Чек придёт на <b>{html.escape(email)}</b>.', reply_markup=btn_home())
    await message.answer(
        f'<b>{service.service_name}</b>: {service.service_price} ₽\n'
        'После оплаты вы получите уведомление от бота.',
        reply_markup=btn_link("Оплатить", url)
    )
