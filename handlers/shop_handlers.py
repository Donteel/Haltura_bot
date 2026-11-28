from aiogram.types import Message
from aiogram import F
from aiogram import Router
from aiogram.fsm.context import FSMContext

from handlers.buy_posts_handlers import send_payment_link
from utils.config import action_orm
from utils.keyboards import btn_cancel
from utils.state_models import PaymentState

shop_router = Router()

EMAIL_REGEXP = r'^[^@\s]+@[^@\s]+\.[^@\s]+$'


# /shop см. buy_limits_for_user в handlers/user_handlers.py
# почта запрашивается перед оплатой, см. handlers/buy_posts_handlers.py
@shop_router.message(F.text.regexp(EMAIL_REGEXP), PaymentState.awaiting_email)
async def get_email_for_payment(message: Message, state: FSMContext):
    email = message.text.strip()
    await action_orm.save_email(message.from_user.id, email)
    await send_payment_link(message, state, email)


@shop_router.message(PaymentState.awaiting_email)
async def if_not_email(message: Message, state: FSMContext):
    await message.answer("Не похоже на Email, повторите попытку!",
                         reply_markup=btn_cancel()
                         )
