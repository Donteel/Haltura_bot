from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database.base_model import BlackListModel, PostModel, VkPostModel
from database.crud.publication_management import utc_now
from database.session_config import AsyncSessionLocal, with_session


@dataclass
class VkItem:
    post_id: int
    vk_post_id: Optional[int]
    attempts: int
    closed: bool
    blocked: bool


class VkManagement:
    """Копии вакансий в сообществе ВК: waiting → published → closed, либо failed."""

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    @with_session
    async def due(self, session: AsyncSession) -> list[VkItem]:
        """Вакансии, которые пора выложить в ВК, и вышедшие в ВК, но уже закрытые в канале."""
        closed = PostModel.status == 'deactivate'
        blocked = PostModel.user_id.in_(select(BlackListModel.user_id))
        rows = await session.execute(
            select(VkPostModel.post_id, VkPostModel.vk_post_id, VkPostModel.attempts, closed, blocked)
            .join(PostModel, PostModel.id == VkPostModel.post_id)
            .where(VkPostModel.next_try_at <= utc_now(),
                   or_(VkPostModel.state == 'waiting', and_(VkPostModel.state == 'published', closed)))
            .order_by(VkPostModel.id))
        return [VkItem(*row) for row in rows.all()]

    async def _update(self, session: AsyncSession, post_id: int, **values) -> None:
        await session.execute(update(VkPostModel).where(VkPostModel.post_id == post_id).values(**values)
                              .execution_options(synchronize_session=False))
        await session.commit()

    @with_session
    async def published(self, session: AsyncSession, post_id: int, vk_post_id: int) -> None:
        await self._update(session, post_id, state='published', vk_post_id=vk_post_id, attempts=0)

    @with_session
    async def postpone(self, session: AsyncSession, post_id: int, delay: timedelta) -> None:
        await self._update(session, post_id, attempts=VkPostModel.attempts + 1, next_try_at=utc_now() + delay)

    @with_session
    async def finish(self, session: AsyncSession, post_id: int, state: str) -> None:
        await self._update(session, post_id, state=state)
