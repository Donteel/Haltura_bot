import logging

from fastapi import FastAPI, Request
from datetime import datetime
from aiogram.types import ReplyKeyboardRemove
from utils.bot_instance import bot
from database.crud.verified_management import VERIFIED_SERVICE_NAME, VERIFIED_ENABLED
from utils.config import orm_services, action_orm, orm_verified
from utils.currency_dict import CUR_ID_MAP
from utils.other import admin_broadcast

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
            if not user_id or not service_id:
                return {"error": "missing user_id or service_id"}

            service = await orm_services.get_service_by_id(int(service_id))

            if service.service_name == VERIFIED_SERVICE_NAME and not VERIFIED_ENABLED:
                # услуга снята с продажи, но ссылку на оплату могли открыть раньше
                received = "Услуга «Проверенный работодатель» больше не продаётся. " \
                           "Администратор свяжется с вами, чтобы вернуть деньги."
                text_for_admins += (f"⚠️ Оплачена отключённая услуга «{service.service_name}», "
                                    f"user {user_id}. Нужно оформить возврат.\n")
            elif service.service_name == VERIFIED_SERVICE_NAME:
                # покупка пометки: granted_by=None значит «куплена»
                await orm_verified.verify(int(user_id), granted_by=None)
                received = "<b>Получено:</b> пометка «✅ Проверенный работодатель». " \
                           "Она будет показываться во всех ваших вакансиях."
                text_for_admins += f"[Услуга] - {service.service_name}, user {user_id}\n"
            else:
                await action_orm.change_extra_limit(
                    user_id=int(user_id),
                    action="plus",
                    limit=int(service.quan)
                )
                received = f"<b>Получено публикаций</b>: {service.quan}"

            text_for_user = (
                f"<b>✅ Платёж успешно проведён!</b>\n\n"
                f"<b>💳 Сумма:</b> {amount} {currency}\n"
                f"<b>🧾 Номер заказа:</b> {payment_id}\n"
                f"{received}\n\n"
                f"<b>Спасибо за покупку!</b>"
            )

            await bot.send_message(
                chat_id=int(user_id),
                text=text_for_user
            )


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