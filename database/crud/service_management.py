import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, String, insert, literal, select
from sqlalchemy.dialects.sqlite import insert as upsert
from sqlalchemy.ext.asyncio.session import AsyncSession

from database.base_model import ReceiptEmailModel, ServiceModel, OrdersModel, VerifiedEmployerModel
from database.crud.publication_management import add_extra
from database.objects.service_object import ServiceObject
from database.session_config import AsyncSessionLocal, with_session


class ServiceManagement:

    __instance = None
    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    def __del__(self):
        self.__instance = None

    @with_session
    async def get_services(self, session: AsyncSession):
        stmt = await session.execute(
            select(
                ServiceModel.id,
                ServiceModel.service_name,
                ServiceModel.service_price,
                ServiceModel.quan
            )
        )

        result = stmt.fetchall()
        return result

    @with_session
    async def ensure_service(self, session: AsyncSession, name: str, price: float, quan: int) -> None:
        """Создаёт услугу, если её ещё нет. Цену уже созданной услуги не трогает."""
        stmt = await session.execute(select(ServiceModel.id).where(ServiceModel.service_name == name))
        if stmt.scalars().first() is None:
            session.add(ServiceModel(service_name=name, service_price=price, quan=quan))
            await session.commit()
            logging.info(f"Создана услуга «{name}» за {price}")

    @with_session
    async def get_service_by_id(self, session: AsyncSession, service_id: int):
        stmt = await session.execute(
            select(ServiceModel).where(ServiceModel.id == service_id)
        )


        result = stmt.scalars().first()

        service = ServiceObject.model_validate(result.__dict__)

        return service if service else None

    @with_session
    async def get_receipt_email(self, session: AsyncSession, user_id: int) -> Optional[str]:
        return await session.scalar(select(ReceiptEmailModel.email).where(ReceiptEmailModel.user_id == user_id))

    @with_session
    async def save_receipt_email(self, session: AsyncSession, user_id: int, email: str) -> None:
        await session.execute(upsert(ReceiptEmailModel).values(user_id=user_id, email=email)
                              .on_conflict_do_update(index_elements=["user_id"], set_={"email": email}))
        await session.commit()

    @with_session
    async def is_paid(self, session: AsyncSession, user_id: int, payment_id: str) -> bool:
        """Засчитан ли этот платёж пользователю"""
        stmt = select(OrdersModel.id).where(OrdersModel.order_uuid == literal(payment_id, String),
                                            OrdersModel.user_id == user_id)
        return (await session.execute(stmt)).first() is not None

    @with_session
    async def record_payment(self, session: AsyncSession, payment_id: str, user_id: int, service_id: int,
                             amount: float, created_at: Optional[datetime], quantity: int = 0) -> bool:
        """
        Записывает успешный платёж и начисляет купленное одной транзакцией.

        :param quantity: сколько публикаций начислить; 0 — куплена пометка «Проверенный работодатель»
        :return: False, если этот платёж уже засчитан (ЮKassa прислала уведомление повторно)
        """
        # «Вставить, если такого платежа ещё нет» — одна команда, поэтому два одновременных
        # уведомления не засчитаются дважды
        already_recorded = select(OrdersModel.id).where(OrdersModel.order_uuid == payment_id).exists()
        new_order = select(
            literal(user_id), literal(payment_id, String), literal(service_id),
            literal("payment.succeeded"), literal(amount), literal(created_at or datetime.now(), DateTime)
        ).where(~already_recorded)

        result = await session.execute(insert(OrdersModel).from_select(
            ["user_id", "order_uuid", "payment_method", "status", "order_amount", "created_at"],
            new_order, include_defaults=False))
        if not result.rowcount:
            await session.rollback()
            return False

        if quantity:
            await add_extra(session, user_id, quantity)
        else:
            already_verified = select(VerifiedEmployerModel.id).where(VerifiedEmployerModel.user_id == user_id)
            if (await session.execute(already_verified)).first() is None:
                # granted_by=None значит «пометка куплена»
                session.add(VerifiedEmployerModel(user_id=user_id, granted_by=None))

        await session.commit()
        return True
