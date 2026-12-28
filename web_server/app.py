import asyncio
import html
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from yookassa.domain.exceptions import BadRequestError, NotFoundError

from utils.admin_actions import resume_broadcasts
from utils.bot_instance import bot
from database.base_model import create_tables
from database.crud.verified_management import VERIFIED_SERVICE_NAME
from utils.config import orm_services, action_orm
from utils.other import admin_broadcast
from web_server.admin import router as admin_router
from web_server.miniapp import router as miniapp_router
from web_server.payments import Payment  # здесь же настраиваются SHOP_ID/SHOP_KEY


@asynccontextmanager
async def lifespan(_: FastAPI):
    await create_tables()
    await resume_broadcasts()
    yield


# Весь сервер виден из интернета, описание API наружу не отдаём
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.include_router(miniapp_router)
app.include_router(admin_router)

# Уведомления, данные которых перепроверяем через API ЮKassa: событие -> статус платежа
CHECKED_EVENTS = {
    "payment.succeeded": "succeeded",
    "payment.canceled": "canceled",
}


def try_again(reason: str) -> JSONResponse:
    """Ответ не 200: ЮKassa пришлёт уведомление ещё раз, и платёж не потеряется."""
    return JSONResponse({"error": reason}, status_code=503)


async def tell_user(user_id: int, text: str) -> None:
    """Пользователь мог заблокировать бота, на зачисление это не влияет."""
    try:
        await bot.send_message(chat_id=user_id, text=text)
    except Exception as e:
        logging.error(f"Не удалось уведомить {user_id} о платеже: {e}")


# метод получения уведомления об оплате
@app.post("/payment/yookassa/webhook")
async def payment_complete(request: Request):
    try:
        data = await request.json()
        event = data["event"]
        payment_id = str(data["object"]["id"])
    except (ValueError, KeyError, TypeError):
        return {"error": "bad payload"}

    logging.info(f"Уведомление ЮKassa: {event}, платёж {payment_id}")

    if event not in CHECKED_EVENTS:
        return {"status": "ok"}

    # Не доверяем телу запроса: берём платёж из API ЮKassa.
    # Поддельное уведомление с выдуманным номером не пройдёт.
    try:
        payment = json.loads((await asyncio.to_thread(Payment.find_one, payment_id)).json())
    except (NotFoundError, BadRequestError):
        logging.warning(f"Платёж {payment_id} не найден в ЮKassa, уведомление отклонено")
        return {"error": "payment not found"}
    except Exception as e:
        logging.error(f"Не удалось проверить платёж {payment_id} в ЮKassa: {e}")
        return try_again("payment check failed")

    if payment.get("status") != CHECKED_EVENTS[event]:
        logging.warning(f"Платёж {payment_id}: в ЮKassa {payment.get('status')}, а в уведомлении {event}")
        return {"error": "status mismatch"}

    metadata = payment.get("metadata") or {}
    user_id = metadata.get("user_id")
    service_id = metadata.get("service_id")
    if not user_id or not service_id:
        return {"error": "missing user_id or service_id"}
    user_id, service_id = int(user_id), int(service_id)

    amount = payment["amount"]["value"]
    currency = payment["amount"]["currency"]
    text_for_admins = (f"<b>[тип уведомления] - {event}</b>\n"
                       f"<b>[статус платежа] -</b> {payment['status']}\n"
                       f"[Номер заказа] - {payment['id']}\n"
                       f"[Сумма пополнения] - {amount} {currency}\n")

    if event == "payment.canceled":
        await tell_user(user_id, "Ваш платеж отклонен!")
        await admin_broadcast(await action_orm.get_admins_id(), text_for_admins, keyboard=None)
        return {"status": "ok"}

    try:
        service = await orm_services.get_service_by_id(service_id)
        is_verified_mark = service.service_name == VERIFIED_SERVICE_NAME
        created_at = payment.get("created_at")

        recorded = await orm_services.record_payment(
            payment_id=payment["id"],
            user_id=user_id,
            service_id=service_id,
            amount=float(amount),
            created_at=datetime.fromisoformat(created_at.replace("Z", "+00:00")) if created_at else None,
            quantity=0 if is_verified_mark else int(service.quan)
        )
    except Exception as e:
        logging.exception(f"Платёж {payment_id} оплачен, но не зачислен")
        await admin_broadcast(await action_orm.get_admins_id(),
                              text_for_admins + f"<b>Не зачислен пользователю {user_id}:</b> "
                                                f"{html.escape(str(e))[:500]}\n"
                                                "ЮKassa пришлёт уведомление ещё раз.",
                              keyboard=None)
        return try_again("payment not recorded")

    if not recorded:
        logging.info(f"Платёж {payment_id} уже засчитан, повтор пропущен")
        return {"status": "ok"}

    if is_verified_mark:
        received = ("<b>Получено:</b> пометка «✅ Проверенный работодатель». "
                    "Она будет показываться во всех ваших вакансиях.")
        text_for_admins += f"[Услуга] - {service.service_name}, user {user_id}\n"
    else:
        received = f"<b>Получено публикаций</b>: {service.quan}"

    await tell_user(user_id,
                    f"<b>✅ Платёж успешно проведён!</b>\n\n"
                    f"<b>💳 Сумма:</b> {amount} {currency}\n"
                    f"<b>🧾 Номер заказа:</b> {payment['id']}\n"
                    f"{received}\n\n"
                    f"<b>Спасибо за покупку!</b>")
    await admin_broadcast(await action_orm.get_admins_id(), text_for_admins, keyboard=None)
    return {"status": "ok"}
