from aiogram.types import Message, CallbackQuery
from aiogram import F
from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from utils.config import orm_services
from utils.keyboards import btn_link
from utils.state_models import PaymentState
from web_server.payments import create_payment

buy_posts_router = Router()


# выбор пакета и ввод email — в handlers/shop_handlers.py


@buy_posts_router.callback_query(F.data == 'yookassa', PaymentState.payment_state)
async def pay_freekassa_handler(callback: CallbackQuery, state: FSMContext):

    user_data = await state.get_data()
    service = await orm_services.get_service_by_id(user_data['service_id'])
    state_data = await state.get_data()
    user_email = state_data["email"]

    amount_data = {
        "amount":f"{service.service_price}",
        "return_url":"https://t.me/Haltura98_bot",
        "user_id":f"{callback.from_user.id}",
        "email":f"{user_email}",
        "currency":"RUB",
        "service_id":f"{service.id}"
    }

    await state.clear()

    await callback.bot.edit_message_text(
        'После оплаты бот пришлёт уведомление, а публикации сразу появятся на балансе.',
        chat_id=callback.from_user.id,
        message_id=callback.message.message_id,
        reply_markup=btn_link(
            "💳 Оплатить",
            await create_payment(**amount_data)
        )
    )




