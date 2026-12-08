import html
import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery
from aiogram import F
from aiogram import Router
from aiogram.fsm.context import FSMContext

from database.crud.verified_management import VERIFIED_SERVICE_NAME
from database.objects.service_object import ServiceObject
from middlewares.add_user_middleware import AddUserMiddleware
from middlewares.blacklist_middlewares import CheckBlackListMiddleWare
from utils.config import orm_services, orm_payments, action_orm, orm_verified
from utils.keyboards import btn_cancel, btn_home, btn_shop, btn_shop_package, btn_pay_methods, btn_link
from utils.state_models import PaymentState
from web_server.payments import create_payment

shop_router = Router()

shop_router.message.middleware(CheckBlackListMiddleWare())
shop_router.callback_query.middleware(CheckBlackListMiddleWare())
shop_router.message.middleware(AddUserMiddleware())
shop_router.callback_query.middleware(AddUserMiddleware())

EMAIL_REGEXP = r'[^@\s]+@[^@\s]+\.[^@\s]+'

# Вход в магазин (/shop и кнопка «🛒 Магазин») — в handlers/user_handlers.py,
# чтобы кнопка срабатывала раньше обработчиков ввода вакансии.


def format_price(price: float) -> str:
    """500.0 -> «500 ₽», 99.5 -> «99,5 ₽», 1500 -> «1 500 ₽»"""
    if float(price).is_integer():
        text = f"{int(price):,}".replace(",", " ")
    else:
        text = f"{price:,.2f}".replace(",", " ").replace(".", ",")
    return f"{text} ₽"


def plural_posts(n: int) -> str:
    """1 публикация, 2 публикации, 5 публикаций"""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} публикация"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} публикации"
    return f"{n} публикаций"


async def get_packages() -> list[tuple]:
    """Пакеты публикаций (quan > 0), от меньшего к большему: (id, name, price, quan)"""
    services = await orm_services.get_services()
    packages = [s for s in services if s[3] and s[3] > 0]
    return sorted(packages, key=lambda s: (s[3], s[2]))


async def get_other_services() -> list[tuple]:
    """Услуги без публикаций в составе (quan = 0)"""
    services = await orm_services.get_services()
    return [s for s in services if not s[3]]


def base_unit_price(packages: list[tuple]) -> float | None:
    """Цена одной публикации в самом маленьком пакете — от неё считаем выгоду."""
    if not packages:
        return None
    _, _, price, quan = packages[0]
    return price / quan


def savings_percent(price: float, quan: int, base: float | None) -> int:
    if not base or not quan:
        return 0
    return max(0, round((1 - (price / quan) / base) * 100))


def package_line(price: float, quan: int, base: float | None) -> str:
    line = (f"📦 <b>{plural_posts(quan)}</b> — {format_price(price)} "
            f"<i>({format_price(price / quan)} за 1 шт.")
    saving = savings_percent(price, quan, base)
    if saving:
        line += f", выгода {saving}%"
    return line + ")</i>"


async def shop_text(user_id: int) -> str:
    balance = (await action_orm.get_user_limit(user_id)) + (await action_orm.get_extra_limit(user_id))
    packages = await get_packages()
    others = await get_other_services()
    base = base_unit_price(packages)

    text = ("🛒 <b>Магазин публикаций</b>\n\n"
            f"💼 Ваш баланс: <b>{plural_posts(balance)}</b>\n\n"
            "<b>Как это работает</b>\n"
            "• 1 публикация = 1 вакансия в канале «Вакансии | СПБ»\n"
            "• Публикации не сгорают, тратьте когда удобно\n"
            "• Если вакансию отклонят, публикация вернётся на баланс\n"
            "• Чек об оплате придёт на ваш email\n\n")

    if packages:
        text += "<b>Пакеты</b>\n" + "\n".join(package_line(p[2], p[3], base) for p in packages) + "\n\n"
    if others:
        text += "<b>Другие услуги</b>\n" + "\n".join(
            f"⭐️ <b>{html.escape(s[1])}</b> — {format_price(s[2])}" for s in others) + "\n\n"

    if packages or others:
        text += "Нажмите на пакет, чтобы посмотреть подробности и оплатить 👇"
    else:
        text += "Сейчас в магазине нет доступных пакетов. Загляните позже!"
    return text


async def show_shop(message: Message, state: FSMContext) -> None:
    """Витрина магазина: баланс, правила и список пакетов"""
    await state.clear()
    user_id = message.chat.id
    items = await get_packages() + await get_other_services()
    await message.answer(await shop_text(user_id), reply_markup=btn_shop(items))


def package_card(service: ServiceObject, base: float | None) -> str:
    """Подробное описание пакета или услуги"""
    if service.quan and service.quan > 0:
        text = (f"📦 <b>Пакет «{plural_posts(service.quan)}»</b>\n\n"
                f"<b>Что вы получаете:</b> {plural_posts(service.quan)} в канале «Вакансии | СПБ»\n"
                f"<b>Стоимость:</b> {format_price(service.service_price)}\n"
                f"<b>Цена за 1 публикацию:</b> {format_price(service.service_price / service.quan)}\n")
        saving = savings_percent(service.service_price, service.quan, base)
        if saving:
            text += f"<b>Выгода:</b> {saving}% по сравнению с самым маленьким пакетом\n"
        text += ("\n• Публикации зачислятся на баланс сразу после оплаты\n"
                 "• Срок действия не ограничен\n"
                 "• Если вакансию отклонят, публикация вернётся на баланс\n")
    else:
        text = (f"⭐️ <b>{html.escape(service.service_name)}</b>\n\n"
                f"<b>Стоимость:</b> {format_price(service.service_price)}\n")
        if service.service_name == VERIFIED_SERVICE_NAME:
            text += ("\n• Пометка «✅ Проверенный работодатель» показывается во всех ваших вакансиях в канале\n"
                     "• Вакансии публикуются сразу после автопроверки, без 5 минут ожидания\n"
                     "• Покупается один раз, без срока действия\n")

    return text + "\nНажмите «💳 Купить», чтобы перейти к оплате."


async def edit_or_answer(callback: CallbackQuery, text: str, reply_markup) -> None:
    try:
        await callback.message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=reply_markup)


async def get_available_service(service_id: int) -> ServiceObject | None:
    try:
        service = await orm_services.get_service_by_id(service_id)
    except Exception as e:
        logging.info(f"Услуга {service_id} не найдена: {e}")
        return None
    return service


# Карточка пакета. "service:" — кнопки из старых сообщений магазина
@shop_router.callback_query(F.data.startswith("shopPkg:") | F.data.startswith("service:"))
async def show_package(callback: CallbackQuery):

    service = await get_available_service(int(callback.data.split(":")[1]))
    if service is None:
        await callback.answer("Этот пакет больше не продаётся. Откройте /shop заново.", show_alert=True)
        return

    base = base_unit_price(await get_packages())
    await edit_or_answer(callback, package_card(service, base), btn_shop_package(service.id))
    await callback.answer()


@shop_router.callback_query(F.data == "shopBack")
async def back_to_shop(callback: CallbackQuery, state: FSMContext):

    await state.clear()
    items = await get_packages() + await get_other_services()
    await edit_or_answer(callback, await shop_text(callback.from_user.id), btn_shop(items))
    await callback.answer()


@shop_router.callback_query(F.data.startswith("shopBuy:"))
async def buy_package(callback: CallbackQuery, state: FSMContext):

    service = await get_available_service(int(callback.data.split(":")[1]))
    if service is None:
        await callback.answer("Этот пакет больше не продаётся. Откройте /shop заново.", show_alert=True)
        return

    if (service.service_name == VERIFIED_SERVICE_NAME
            and await orm_verified.is_verified(callback.from_user.id)):
        await callback.answer("У вас уже есть пометка «Проверенный работодатель»!", show_alert=True)
        return

    await state.update_data(service_id=service.id, quantity=service.quan, user_id=callback.from_user.id)
    await state.set_state(PaymentState.awaiting_email)

    await callback.message.answer('📧 <b>Введите email для получения чека.</b>\n'
                                  'Он нужен только для отправки чека об оплате.',
                                  reply_markup=btn_cancel())
    await callback.answer()


@shop_router.message(F.text.regexp(EMAIL_REGEXP), PaymentState.awaiting_email)
async def get_email_for_payment(message: Message, state: FSMContext):

    state_data = await state.get_data()
    service_id = state_data.get("service_id")
    service = await get_available_service(int(service_id)) if service_id else None

    if service is None:
        await state.clear()
        await message.answer("Не удалось найти выбранный пакет, откройте /shop заново.",
                             reply_markup=btn_home())
        return

    email = message.text.strip()
    await state.update_data(email=email)

    summary = (f"<b>Ваш заказ</b>\n"
               f"<b>Услуга:</b> {plural_posts(service.quan) if service.quan else html.escape(service.service_name)}\n"
               f"<b>Стоимость:</b> {format_price(service.service_price)}\n"
               f"<b>Email для чека:</b> {html.escape(email)}\n\n")

    payment_methods: list[tuple] = await orm_payments.get_payment_methods()

    # единственный способ оплаты — ЮKassa: сразу даём ссылку на оплату
    if len(payment_methods) <= 1:
        await message.answer("Создаю ссылку на оплату...", reply_markup=btn_home())
        await state.clear()
        try:
            payment_url = await create_payment(amount=f"{service.service_price}",
                                               return_url="https://t.me/Haltura98_bot",
                                               user_id=f"{message.from_user.id}",
                                               email=email,
                                               currency="RUB",
                                               service_id=f"{service.id}")
        except Exception as e:
            logging.error(f"Не удалось создать платёж для {message.from_user.id}: {e}")
            await message.answer("Не удалось создать ссылку на оплату. Попробуйте позже или напишите "
                                 "администратору: /help")
            return

        await message.answer(summary + "После оплаты бот пришлёт уведомление, "
                                       "а публикации сразу появятся на балансе.",
                             reply_markup=btn_link("💳 Оплатить", payment_url))
        return

    await message.answer(summary + "Выберите способ оплаты:", reply_markup=btn_pay_methods(payment_methods))
    await state.set_state(PaymentState.payment_state)


@shop_router.message(~F.text.regexp(EMAIL_REGEXP), PaymentState.awaiting_email)
async def if_not_email(message: Message, state: FSMContext):

    await message.answer("Это не похоже на email. Пример: <code>name@mail.ru</code>\n"
                         "Повторите ввод или нажмите «❌ Отменить».",
                         reply_markup=btn_cancel()
                         )
