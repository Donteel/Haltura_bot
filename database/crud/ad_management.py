import json
import logging
from typing import Optional

from sqlalchemy import select, update

from database.base_model import AdModel
from database.objects.ad_object import AdObject
from database.session_config import with_session, AsyncSession, AsyncSessionLocal


class AdManagementBase:
    __instance = None

    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    @with_session
    async def create_ad(self, session: AsyncSession, user_id: int, username: Optional[str],
                        ad_text: str, price: float) -> int:
        ad = AdModel(user_id=user_id, username=username, ad_text=ad_text, price=price)
        try:
            session.add(ad)
            await session.commit()
            return ad.id
        except Exception as e:
            await session.rollback()
            logging.error('Ошибка при создании рекламного поста', exc_info=e)
            raise

    @with_session
    async def get_ad(self, session: AsyncSession, ad_id: int) -> Optional[AdObject]:
        stmt = await session.execute(select(AdModel).where(AdModel.id == ad_id))
        if data := stmt.scalars().first():
            return AdObject.model_validate(data.__dict__)
        return None

    @with_session
    async def has_active_ad(self, session: AsyncSession, user_id: int) -> bool:
        """Есть ли у пользователя реклама на модерации или ожидающая оплаты"""
        stmt = await session.execute(
            select(AdModel.id).where(
                AdModel.user_id == user_id,
                AdModel.status.in_(('moderation', 'approved'))
            )
        )
        return stmt.first() is not None

    @with_session
    async def change_status(self, session: AsyncSession, ad_id: int,
                            from_status: str, to_status: str, **fields) -> bool:
        """
        Атомарно меняет статус, только если текущий статус равен from_status.
        Защищает от двойной обработки (два админа, повторный вебхук).
        :return: True, если статус изменён
        """
        stmt = await session.execute(
            update(AdModel)
            .where(AdModel.id == ad_id, AdModel.status == from_status)
            .values(status=to_status, **fields)
        )
        await session.commit()
        return stmt.rowcount == 1

    @with_session
    async def set_fields(self, session: AsyncSession, ad_id: int, **fields) -> None:
        await session.execute(update(AdModel).where(AdModel.id == ad_id).values(**fields))
        await session.commit()

    async def save_admin_messages(self, ad_id: int, messages: dict[int, int]) -> None:
        await self.set_fields(ad_id, admin_messages=json.dumps(messages))

    @staticmethod
    def admin_messages(ad: AdObject) -> dict[int, int]:
        if not ad.admin_messages:
            return {}
        return {int(k): int(v) for k, v in json.loads(ad.admin_messages).items()}
