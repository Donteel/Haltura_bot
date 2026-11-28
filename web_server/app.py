import asyncio
import logging

from fastapi import FastAPI, Request
from datetime import datetime
from aiogram.types import ReplyKeyboardRemove
from utils.bot_instance import bot
from utils.config import orm_services, action_orm
from utils.currency_dict import CUR_ID_MAP
from utils.other import admin_broadcast
from web_server.payments import find_payment

app = FastAPI()


# метод получения уведомления об оплате
@app.post("/payment/yookassa/webhook")
async def payment_complete(request: Request):
    try:
        data = await request.json()
        logging.info(f"Webhook received: {data}")

        event = data.get("event")
        obj = data.get("object", {})

        if not obj:
            # если объект платежа отсутствует, безопасно выйти
            return {"error": "no object in payload"}

        metadata = obj.get("metadata", {})
        user_id = metadata.get("user_id")
        service_id = metadata.get("service_id")

        payment_id = obj.get("id")
        status = obj.get("status")
        amount = obj.get("amount", {}).get("value")
        currency = obj.get("amount", {}).get("currency")
        description = obj.get("description")
        created_at = obj.get("created_at")
        expires_at = obj.get("expires_at")
        payment_method_type = obj.get("payment_method", {}).get("type")
        card_last4 = obj.get("payment_method", {}).get("card", {}).get("last4")

        logging.info(f"Сервер получил уведомление {event}")

        text_for_admins = (f"<b>[тип уведомления] - {event}</b>\n"
                           f"<b>[статус платежа] -</b> {status}\n"
                           f"[Номер заказа] - {payment_id}\n"
                           f"[Сумма пополнения] - {amount} {currency}\n")

        if event == "payment.waiting_for_capture":
            pass

        elif event == "payment.succeeded":
            # Вебхуку на слово не верим: запрашиваем платёж напрямую из API ЮKassa.
            # Иначе любой может прислать поддельный "payment.succeeded" и получить публикации.
            try:
                payment = await asyncio.to_thread(find_payment, payment_id)
            except Exception as e:
                logging.error(f"Платёж {payment_id} не найден в ЮKassa: {e}")
                return {"error": "payment not found"}

            if payment.status != "succeeded":
                logging.error(f"Платёж {payment_id} в ЮKassa имеет статус {payment.status}, а не succeeded")
                return {"error": "payment not succeeded"}

            # данные берём из ответа ЮKassa, а не из тела запроса
            metadata = payment.metadata or {}
            user_id = metadata.get("user_id")
            service_id = metadata.get("service_id")
            amount = payment.amount.value
            currency = payment.amount.currency

            if not user_id or not service_id:
                return {"error": "missing user_id or service_id"}

            # повторное уведомление по тому же платежу не начисляет публикации второй раз
            if await orm_services.order_exists(payment_id):
                logging.info(f"Платёж {payment_id} уже обработан, пропускаю")
                return {"status": "already processed"}

            service = await orm_services.get_service_by_id(int(service_id))

            if float(amount) < float(service.service_price):
                logging.error(f"Сумма платежа {amount} меньше цены услуги {service.service_price}")
                return {"error": "amount mismatch"}

            await orm_services.create_new_order(
                user_id=int(user_id),
                uuid=payment_id,
                pay_method=int(service_id),
                status=event,
                order_amount=amount,
                created_at=datetime.fromisoformat(
                    created_at.replace("Z", "+00:00")
                ) if created_at else None
            )

            await action_orm.change_extra_limit(
                user_id=int(user_id),
                action="plus",
                limit=int(service.quan)
            )

            text_for_user = (
                f"<b>✅ Платёж успешно проведён!</b>\n\n"
                f"<b>💳 Сумма:</b> {amount} {currency}\n"
                f"<b>🧾 Номер заказа:</b> {payment_id}\n"
                f"<b>Получено публикаций</b>: {service.quan} \n\n"
                f"<b>Спасибо за покупку!</b>"
            )

            try:
                await bot.send_message(
                    chat_id=int(user_id),
                    text=text_for_user
                )
            except Exception as e:
                logging.error(f"Не удалось уведомить пользователя {user_id} об оплате: {e}")

        elif event == "payment.canceled":
            if user_id:
                await bot.send_message(chat_id=int(user_id), text="Ваш платеж отклонен!")

        await admin_broadcast(
            admin_data=await action_orm.get_admins_id(),
            text=text_for_admins,
            keyboard=None
        )

        return {"status": "ok"}

    except Exception as e:
        logging.exception("Ошибка при обработке вебхука")
        return {"error": str(e)}