import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.base_model import VerifiedEmployerModel, UserModel, PostModel, BlackListModel
from database.session_config import AsyncSessionLocal, with_session


# Функция «Проверенный работодатель» отключена (2026-12-08).
# Пометка не показывается в канале и у админов, услуга скрыта из /shop,
# моментальной публикации нет, админ-команды /verify /unverify /verified /regulars
# не подключены. Таблица verified_employers и её данные не удаляются:
# чтобы вернуть функцию, поставь True и раскомментируй verified_router в adminka/bot.py.
VERIFIED_ENABLED = False

# Платная услуга «Проверенный работодатель». Строка в таблице services
# создаётся при запуске бота (см. ServiceManagement.ensure_service).
VERIFIED_SERVICE_NAME = "Пометка «Проверенный работодатель»"
VERIFIED_SERVICE_PRICE = 150

# Проверенные работодатели публикуются сразу, без 5-минутной задержки.
# True — их вакансии ещё и не проходят ИИ-проверку.
VERIFIED_SKIP_AI_CHECK = False


@dataclass
class RegularCandidate:
    """Кандидат на пометку «Проверенный работодатель»."""
    user_id: int
    username: Optional[str]
    first_seen: datetime
    published_count: int
    last_post_at: datetime


class VerifiedEmployerManagement:

    __instance = None

    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    @with_session
    async def is_verified(self, session: AsyncSession, user_id: int) -> bool:
        stmt = await session.execute(
            select(VerifiedEmployerModel.id).where(VerifiedEmployerModel.user_id == user_id)
        )
        return stmt.scalar_one_or_none() is not None

    @with_session
    async def verify(self, session: AsyncSession, user_id: int, granted_by: Optional[int] = None) -> bool:
        """Выдаёт пометку. False — если она уже была."""
        session.add(VerifiedEmployerModel(user_id=user_id, granted_by=granted_by))
        try:
            await session.commit()
            return True
        except IntegrityError:
            await session.rollback()
            return False

    @with_session
    async def unverify(self, session: AsyncSession, user_id: int) -> bool:
        """Снимает пометку. False — если её не было."""
        stmt = await session.execute(
            select(VerifiedEmployerModel).where(VerifiedEmployerModel.user_id == user_id)
        )
        record = stmt.scalar_one_or_none()
        if record is None:
            return False
        await session.delete(record)
        await session.commit()
        return True

    @with_session
    async def list_verified(self, session: AsyncSession) -> list[tuple[int, Optional[str], datetime, Optional[int]]]:
        """(user_id, username, дата выдачи, кто выдал). granted_by=None — пометка куплена."""
        stmt = await session.execute(
            select(VerifiedEmployerModel.user_id, UserModel.username,
                   VerifiedEmployerModel.created_at, VerifiedEmployerModel.granted_by)
            .join(UserModel, UserModel.id == VerifiedEmployerModel.user_id)
            .order_by(VerifiedEmployerModel.created_at)
        )
        return [tuple(row) for row in stmt.all()]

    @with_session
    async def find_regulars(self,
                            session: AsyncSession,
                            min_days: int = 180,
                            recent_days: int = 30,
                            min_posts: int = 3,
                            recent_posts: int = 300) -> list[RegularCandidate]:
        """
        Подбирает постоянных работодателей без пометки.

        Условия:
          * в боте не меньше min_days дней (самая ранняя дата из регистрации и первой вакансии);
          * опубликовано (есть message_id в канале) не меньше min_posts вакансий;
          * последняя опубликованная вакансия свежая: не старше recent_days дней
            ИЛИ входит в recent_posts последних публикаций канала.
            Второе условие нужно, потому что до исправления created_at у старых
            записей стоит время запуска бота, а не реальное время.
          * не в чёрном списке и ещё не помечен.
        """
        now = datetime.now()
        tenure_border = now - timedelta(days=min_days)
        recent_border = now - timedelta(days=recent_days)

        # id, начиная с которого публикация считается одной из recent_posts последних
        recent_ids = await session.execute(
            select(PostModel.id)
            .where(PostModel.message_id.is_not(None))
            .order_by(PostModel.id.desc())
            .limit(recent_posts)
        )
        recent_ids = recent_ids.scalars().all()
        recent_id_border = min(recent_ids) if recent_ids else None

        published = (
            select(
                PostModel.user_id.label("user_id"),
                func.count(PostModel.id).label("published_count"),
                func.min(PostModel.created_at).label("first_post_at"),
                func.max(PostModel.created_at).label("last_post_at"),
                func.max(PostModel.id).label("last_post_id"),
            )
            .where(PostModel.message_id.is_not(None))
            .group_by(PostModel.user_id)
            .subquery()
        )

        stmt = await session.execute(
            select(UserModel.id, UserModel.username, UserModel.created_at,
                   published.c.published_count, published.c.first_post_at,
                   published.c.last_post_at, published.c.last_post_id)
            .join(published, published.c.user_id == UserModel.id)
            .where(UserModel.id.not_in(select(BlackListModel.user_id)))
            .where(UserModel.id.not_in(select(VerifiedEmployerModel.user_id)))
        )

        candidates = []
        for user_id, username, registered, count, first_post, last_post, last_post_id in stmt.all():
            first_seen = min(d for d in (registered, first_post) if d is not None)
            is_recent = (last_post >= recent_border
                         or (recent_id_border is not None and last_post_id >= recent_id_border))

            if first_seen <= tenure_border and count >= min_posts and is_recent:
                candidates.append(RegularCandidate(user_id, username, first_seen, count, last_post))

        candidates.sort(key=lambda c: c.published_count, reverse=True)
        logging.info(f"Найдено кандидатов в проверенные работодатели: {len(candidates)}")
        return candidates
