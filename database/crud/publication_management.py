from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update, delete, insert, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.base_model import (AppRequestModel, PostModel, PublicationQueueModel, BlackListModel, RejectReasonModel, UserLimitsModel,
                                 ExtraLimitsModel, LimitLogsModel, VkPostModel)
from database.session_config import AsyncSessionLocal, with_session

# Метки в post.job_id: вакансия стоит (или стояла) в очереди на публикацию.
# По ним видно, как она туда попала: после автопроверки или после решения админа.
JOB_AUTO = "queue"
JOB_REVIEW = "review"

# Для вакансий, которые публикуются сразу, запись в очереди — страховка: если бот
# остановится до отправки, планировщик опубликует вакансию через минуту
INSTANT_DELAY = timedelta(minutes=1)

WAITING = "waiting"
PUBLISHING = "publishing"

# статусы записи о списании в limit_logs
CHARGED = "deleted"
REFUNDED = "returned"


def utc_now() -> datetime:
    """Текущее время UTC без часового пояса — в таком виде время хранится в очереди."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class QueueItem:
    post_id: int
    attempts: int


async def charge(session: AsyncSession, user_id: int, post_id: int) -> bool:
    """
    Списывает одну публикацию за вакансию. Вызывается внутри чужой транзакции.

    Условие «баланс > 0» проверяет сам UPDATE, поэтому одновременные списания
    не теряются и не уводят баланс в минус. False — публикаций нет.
    """
    for model, limit_type in ((UserLimitsModel, "daily"), (ExtraLimitsModel, "extra")):
        row_id = (select(model.id)
                  .where(model.user_id == user_id, model.daily_limit > 0)
                  .limit(1).scalar_subquery())
        result = await session.execute(
            update(model)
            .where(model.id == row_id, model.daily_limit > 0)
            .values(daily_limit=model.daily_limit - 1)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount:
            # post_id в limit_logs уникален: второе списание за ту же вакансию невозможно
            await session.execute(insert(LimitLogsModel).values(
                type=limit_type, post_id=post_id, user_id=user_id, status=CHARGED))
            return True
    return False


async def add_extra(session: AsyncSession, user_id: int, quantity: int) -> None:
    """Меняет баланс публикаций на quantity (можно отрицательное), не опуская ниже нуля."""
    if quantity >= 0:
        new_value = ExtraLimitsModel.daily_limit + quantity
    else:
        new_value = func.max(0, ExtraLimitsModel.daily_limit + quantity)

    result = await session.execute(
        update(ExtraLimitsModel)
        .where(ExtraLimitsModel.user_id == user_id)
        .values(daily_limit=new_value)
        .execution_options(synchronize_session=False)
    )
    if not result.rowcount:
        await session.execute(insert(ExtraLimitsModel).values(
            user_id=user_id, daily_limit=max(0, quantity)))


async def refund(session: AsyncSession, post_id: int) -> bool:
    """
    Возвращает публикацию, списанную за вакансию. Вызывается внутри чужой транзакции.
    False — списания не было или публикацию уже вернули.
    """
    result = await session.execute(
        update(LimitLogsModel)
        .where(LimitLogsModel.post_id == post_id, LimitLogsModel.status == CHARGED)
        .values(status=REFUNDED)
        .execution_options(synchronize_session=False)
    )
    if not result.rowcount:
        return False

    user_id = (await session.execute(
        select(LimitLogsModel.user_id).where(LimitLogsModel.post_id == post_id)
    )).scalar_one()
    await add_extra(session, user_id, 1)
    return True


async def save_reason(session: AsyncSession, post_id: int, reason: str) -> None:
    await session.execute(delete(RejectReasonModel).where(RejectReasonModel.post_id == post_id))
    await session.execute(insert(RejectReasonModel).values(post_id=post_id, reason=reason))


@dataclass
class UserPost:
    """Вакансия работодателя для списка «Мои вакансии»"""
    id: int
    post_text: str
    created_at: datetime
    message_id: Optional[int]
    state: str
    publish_at: Optional[datetime]
    reason: Optional[str]


def user_post_state(post: PostModel, in_queue: bool, charge_status: Optional[str]) -> str:
    """
    Состояние вакансии для работодателя.
    not_published — старые записи: вакансии, потерянные до появления очереди, и те,
    что автопроверка отклонила до появления ручной проверки.
    """
    if post.status == 'deactivate':
        return "closed" if post.message_id else "cancelled"
    if post.status == 'canceled':
        return "rejected"
    if post.message_id:
        return "published"
    if in_queue:
        return "waiting"
    if post.job_id is None and charge_status == CHARGED:
        return "review"
    return "not_published"


class PublicationManagement:
    """
    Путь вакансии от отправки до канала.

    Каждый шаг — одна транзакция: списание, запись вакансии и постановка в очередь
    либо происходят вместе, либо не происходят вовсе.
    """

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    @with_session
    async def submit(self, session: AsyncSession, user_id: int, username: Optional[str],
                     post_text: str, delay: Optional[timedelta],
                     request_id: Optional[int] = None) -> Optional[int]:
        """
        Сохраняет вакансию и списывает публикацию.

        :param delay: через сколько публиковать; None — вакансия ждёт решения администратора
        :param request_id: запись об отправке из мини-приложения, к ней привязывается вакансия
        :return: ID вакансии или None, если на балансе нет публикаций
        """
        post = PostModel(user_id=user_id, username=username, post_text=post_text)
        session.add(post)
        await session.flush()

        if not await charge(session, user_id, post.id):
            await session.rollback()
            return None

        if request_id is not None:
            linked = await session.execute(
                update(AppRequestModel)
                .where(AppRequestModel.id == request_id, AppRequestModel.post_id.is_(None))
                .values(post_id=post.id)
                .execution_options(synchronize_session=False)
            )
            if not linked.rowcount:
                await session.rollback()
                raise RuntimeError(f"Отправка {request_id} уже обработана другим запросом")

        if delay is not None:
            post.job_id = f"{JOB_AUTO}:{post.id}"
            session.add(PublicationQueueModel(post_id=post.id, publish_at=utc_now() + delay))

        await session.commit()
        return post.id

    @with_session
    async def approve(self, session: AsyncSession, post_id: int) -> bool:
        """Админ одобрил вакансию: ставит её в очередь. False — вакансия уже обработана."""
        result = await session.execute(
            update(PostModel)
            .where(PostModel.id == post_id, PostModel.status == 'pending',
                   PostModel.message_id.is_(None), PostModel.job_id.is_(None))
            .values(job_id=f"{JOB_REVIEW}:{post_id}")
            .execution_options(synchronize_session=False)
        )
        if not result.rowcount:
            return False
        session.add(PublicationQueueModel(post_id=post_id, publish_at=utc_now() + INSTANT_DELAY))
        await session.commit()
        return True

    @with_session
    async def reject(self, session: AsyncSession, post_id: int) -> bool:
        """
        Админ отклонил вакансию на ручной проверке: публикация сразу возвращается.
        False — вакансия уже обработана.
        """
        result = await session.execute(
            update(PostModel)
            .where(PostModel.id == post_id, PostModel.status == 'pending',
                   PostModel.message_id.is_(None), PostModel.job_id.is_(None))
            .values(status='canceled')
            .execution_options(synchronize_session=False)
        )
        if not result.rowcount:
            return False
        await refund(session, post_id)
        await session.commit()
        return True

    @with_session
    async def cancel(self, session: AsyncSession, post_id: int, give_back: bool = True) -> bool:
        """
        Снимает вакансию с очереди до публикации.
        False — вакансии в очереди нет: она уже вышла, публикуется или отменена.
        """
        result = await session.execute(
            delete(PublicationQueueModel)
            .where(PublicationQueueModel.post_id == post_id, PublicationQueueModel.state == WAITING)
            .execution_options(synchronize_session=False)
        )
        if not result.rowcount:
            return False
        await session.execute(
            update(PostModel).where(PostModel.id == post_id)
            .values(status='deactivate', job_id=None)
            .execution_options(synchronize_session=False)
        )
        if give_back:
            await refund(session, post_id)
        await session.commit()
        return True

    @with_session
    async def due_posts(self, session: AsyncSession) -> list[int]:
        """Вакансии, которые пора публиковать"""
        stmt = await session.execute(
            select(PublicationQueueModel.post_id)
            .where(PublicationQueueModel.state == WAITING, PublicationQueueModel.publish_at <= utc_now())
            .order_by(PublicationQueueModel.publish_at)
        )
        return list(stmt.scalars().all())

    @with_session
    async def claim(self, session: AsyncSession, post_id: int) -> Optional[QueueItem]:
        """Забирает вакансию на публикацию. None — её уже забрали или отменили."""
        result = await session.execute(
            update(PublicationQueueModel)
            .where(PublicationQueueModel.post_id == post_id, PublicationQueueModel.state == WAITING)
            .values(state=PUBLISHING, attempts=PublicationQueueModel.attempts + 1)
            .execution_options(synchronize_session=False)
        )
        if not result.rowcount:
            return None
        attempts = (await session.execute(
            select(PublicationQueueModel.attempts).where(PublicationQueueModel.post_id == post_id)
        )).scalar_one()
        await session.commit()
        return QueueItem(post_id=post_id, attempts=attempts)

    @with_session
    async def mark_published(self, session: AsyncSession, post_id: int, message_id: int,
                             to_vk: bool = False) -> None:
        """Вакансия вышла в канале. to_vk — поставить её копию в очередь на стену ВК."""
        await session.execute(
            update(PostModel).where(PostModel.id == post_id)
            .values(status='published', message_id=message_id)
            .execution_options(synchronize_session=False)
        )
        await session.execute(delete(PublicationQueueModel).where(PublicationQueueModel.post_id == post_id))
        if to_vk:
            session.add(VkPostModel(post_id=post_id, next_try_at=utc_now()))
        await session.commit()

    @with_session
    async def postpone(self, session: AsyncSession, post_id: int, delay: timedelta) -> None:
        """Временный сбой: вернуть вакансию в очередь и попробовать позже"""
        await session.execute(
            update(PublicationQueueModel).where(PublicationQueueModel.post_id == post_id)
            .values(state=WAITING, publish_at=utc_now() + delay)
            .execution_options(synchronize_session=False)
        )
        await session.commit()

    @with_session
    async def fail(self, session: AsyncSession, post_id: int, reason: str = "") -> bool:
        """Опубликовать не получится: отменяет вакансию и возвращает публикацию."""
        if reason:
            await save_reason(session, post_id, reason)
        await session.execute(delete(PublicationQueueModel).where(PublicationQueueModel.post_id == post_id))
        await session.execute(
            update(PostModel).where(PostModel.id == post_id).values(status='canceled')
            .execution_options(synchronize_session=False)
        )
        returned = await refund(session, post_id)
        await session.commit()
        return returned

    @with_session
    async def take_interrupted(self, session: AsyncSession) -> list[int]:
        """
        Вызывается при запуске бота. Находит вакансии, на которых прошлый запуск оборвался
        прямо во время отправки: могли они выйти в канал или нет, неизвестно.
        Переводит их на ручную проверку, чтобы не опубликовать дважды.
        """
        stmt = await session.execute(
            select(PublicationQueueModel.post_id).where(PublicationQueueModel.state == PUBLISHING)
        )
        post_ids = list(stmt.scalars().all())
        if post_ids:
            await session.execute(delete(PublicationQueueModel)
                                  .where(PublicationQueueModel.post_id.in_(post_ids)))
            await session.execute(update(PostModel).where(PostModel.id.in_(post_ids))
                                  .values(job_id=None, status='pending')
                                  .execution_options(synchronize_session=False))
            await session.commit()
        return post_ids

    @with_session
    async def adopt_old_posts(self, session: AsyncSession, max_age: timedelta = timedelta(minutes=15)) -> int:
        """
        Приводит в порядок записи, созданные до появления очереди.

        * вышедшие в канале вакансии со статусом pending получают статус published;
        * недавние вакансии, которые ждали публикации в памяти старой версии бота,
          ставятся в очередь. Более старые не трогаем: публиковать их уже поздно.
        Повторный вызов ничего не меняет.
        """
        await session.execute(
            update(PostModel)
            .where(PostModel.status == 'pending', PostModel.message_id.is_not(None))
            .values(status='published')
            .execution_options(synchronize_session=False)
        )
        # created_at хранится во времени сервера
        lost = (await session.execute(
            select(PostModel.id).where(
                PostModel.status == 'pending',
                PostModel.message_id.is_(None),
                PostModel.job_id.is_not(None),
                PostModel.created_at >= datetime.now() - max_age,
                PostModel.id.not_in(select(PublicationQueueModel.post_id)),
                PostModel.user_id.not_in(select(BlackListModel.user_id)),
            )
        )).scalars().all()
        for post_id in lost:
            session.add(PublicationQueueModel(post_id=post_id, publish_at=utc_now()))
        await session.commit()
        return len(lost)

    @with_session
    async def set_reason(self, session: AsyncSession, post_id: int, reason: str) -> None:
        """Запоминает, почему вакансия не вышла"""
        await save_reason(session, post_id, reason)
        await session.commit()

    @with_session
    async def user_posts(self, session: AsyncSession, user_id: int, limit: int = 20, offset: int = 0,
                         post_id: Optional[int] = None) -> list[UserPost]:
        """Вакансии работодателя, новые сверху. С post_id — только эта, если она его."""
        stmt = (
            select(PostModel, PublicationQueueModel.publish_at, LimitLogsModel.status, RejectReasonModel.reason)
            .outerjoin(PublicationQueueModel, PublicationQueueModel.post_id == PostModel.id)
            .outerjoin(LimitLogsModel, LimitLogsModel.post_id == PostModel.id)
            .outerjoin(RejectReasonModel, RejectReasonModel.post_id == PostModel.id)
            .where(PostModel.user_id == user_id)
            .order_by(PostModel.id.desc()).limit(limit).offset(offset)
        )
        if post_id is not None:
            stmt = stmt.where(PostModel.id == post_id)
        return [UserPost(id=post.id, post_text=post.post_text, created_at=post.created_at,
                         message_id=post.message_id,
                         state=user_post_state(post, publish_at is not None, charge_status),
                         publish_at=publish_at, reason=reason)
                for post, publish_at, charge_status, reason in (await session.execute(stmt)).all()]

    @with_session
    async def begin_request(self, session: AsyncSession, user_id: int, key: str,
                            stale_after: timedelta = timedelta(minutes=4)) -> tuple[Optional[int], Optional[int]]:
        """
        Начинает отправку из мини-приложения.

        :return: (request_id, None) — можно обрабатывать;
                 (None, post_id) — эта отправка уже создала вакансию;
                 (None, None) — отправка ещё обрабатывается
        """
        # обработка оборвалась (перезапуск сервера): освобождаем ключ
        await session.execute(delete(AppRequestModel).where(
            AppRequestModel.user_id == user_id, AppRequestModel.key == key,
            AppRequestModel.post_id.is_(None), AppRequestModel.started_at < utc_now() - stale_after))
        try:
            result = await session.execute(insert(AppRequestModel).values(
                user_id=user_id, key=key, started_at=utc_now()))
        except IntegrityError:
            await session.rollback()
            post_id = (await session.execute(select(AppRequestModel.post_id).where(
                AppRequestModel.user_id == user_id, AppRequestModel.key == key))).scalar_one_or_none()
            return None, post_id
        request_id = result.inserted_primary_key[0]
        await session.commit()
        return request_id, None

    @with_session
    async def drop_request(self, session: AsyncSession, request_id: int) -> None:
        """Отправка закончилась без вакансии: тот же ключ можно использовать снова"""
        await session.execute(delete(AppRequestModel).where(
            AppRequestModel.id == request_id, AppRequestModel.post_id.is_(None)))
        await session.commit()
