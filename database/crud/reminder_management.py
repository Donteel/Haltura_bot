"""
Напоминания работодателям, которые давно не публиковали вакансии.

Раз в неделю (см. utils/schedule_tasks.py) бот пишет тем, кто молчит
REMINDER_INACTIVE_DAYS дней, но одному человеку не чаще раза в
REMINDER_COOLDOWN_DAYS дней. После REMINDER_MAX_IGNORED напоминаний без
реакции бот замолкает, пока человек сам не напишет боту.
"""
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select, update, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.base_model import (UserModel, PostModel, BlackListModel, AdminModel, ExtraLimitsModel,
                                 UserLimitsModel, ReminderStateModel, ReminderLogModel)
from database.session_config import AsyncSessionLocal, with_session

# Выключатель: False — еженедельная задача ничего не отправляет
REMINDERS_ENABLED = True
# Сколько дней без вакансий, чтобы получить напоминание
REMINDER_INACTIVE_DAYS = 14
# Не чаще одного напоминания за столько дней
REMINDER_COOLDOWN_DAYS = 14
# После стольких напоминаний подряд без реакции замолкаем
REMINDER_MAX_IGNORED = 3
# За сколько дней после напоминания новая вакансия считается возвращением
REMINDER_RETURN_WINDOW_DAYS = 14
# До этой даты created_at записывался неверно (время запуска бота, а не создания записи),
# поэтому более старые даты не называем в тексте и не считаем по ним периодичность.
DATES_RELIABLE_SINCE = datetime(2026, 11, 30)

# Поводы напоминания
REASON_STARTER = "starter"     # стартовые публикации ни разу не использованы
REASON_BALANCE = "balance"     # на балансе остались публикации
REASON_CADENCE = "cadence"     # обычно публикует регулярно, а сейчас пропал
REASON_COMEBACK = "comeback"   # просто давно не было вакансий


@dataclass
class ReminderCandidate:
    user_id: int
    username: Optional[str]
    reason: str
    balance: int
    published_count: int
    # id последней опубликованной вакансии для кнопки «Повторить»
    repeat_post_id: Optional[int] = None
    # дней с последней вакансии, если дата надёжная
    days_since_post: Optional[int] = None
    # обычный промежуток между вакансиями в днях
    cadence_days: Optional[int] = None


def _cadence(dates: list[datetime]) -> Optional[int]:
    """Средний промежуток между вакансиями в днях (по надёжным датам, минимум 3 вакансии)."""
    if len(dates) < 3:
        return None
    dates = sorted(dates)
    gap = (dates[-1] - dates[0]) / (len(dates) - 1)
    days = round(gap.total_seconds() / 86400)
    return days if days >= 1 else None


def choose_reason(published_count: int, balance: int,
                  cadence_days: Optional[int], days_since_post: Optional[int]) -> Optional[str]:
    """Повод для напоминания. None — писать незачем."""
    if published_count == 0:
        return REASON_STARTER if balance > 0 else None
    if balance > 0:
        return REASON_BALANCE
    if cadence_days and days_since_post and days_since_post >= 2 * cadence_days:
        return REASON_CADENCE
    return REASON_COMEBACK


class ReminderManagement:

    __instance = None

    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    @with_session
    async def find_candidates(self, session: AsyncSession,
                              now: Optional[datetime] = None,
                              only_user_id: Optional[int] = None) -> list[ReminderCandidate]:
        """
        Работодатели, которым пора напомнить о боте.

        only_user_id — собрать напоминание для одного человека без фильтров
        (пример для администратора).
        """
        now = now or datetime.now()
        inactive_border = now - timedelta(days=REMINDER_INACTIVE_DAYS)
        cooldown_border = now - timedelta(days=REMINDER_COOLDOWN_DAYS)

        users_stmt = select(UserModel.id, UserModel.username, UserModel.created_at)
        if only_user_id is not None:
            users_stmt = users_stmt.where(UserModel.id == only_user_id)
        else:
            users_stmt = (users_stmt
                          .where(UserModel.id.not_in(select(BlackListModel.user_id)))
                          .where(UserModel.id.not_in(select(AdminModel.id))))
        users = (await session.execute(users_stmt)).all()
        if not users:
            return []

        states = {row.user_id: row for row in (await session.execute(select(ReminderStateModel))).scalars()}

        balance: dict[int, int] = defaultdict(int)
        for user_id, value in (await session.execute(
                select(ExtraLimitsModel.user_id, ExtraLimitsModel.daily_limit))).all():
            balance[user_id] += max(value or 0, 0)
        for user_id, value in (await session.execute(
                select(UserLimitsModel.user_id, func.max(UserLimitsModel.daily_limit))
                .group_by(UserLimitsModel.user_id))).all():
            balance[user_id] += max(value or 0, 0)

        # любая вакансия (даже отклонённая) — признак активности
        last_any_post = dict((await session.execute(
            select(PostModel.user_id, func.max(PostModel.created_at)).group_by(PostModel.user_id))).all())

        published: dict[int, list[tuple[int, datetime, str]]] = defaultdict(list)
        for post_id, user_id, created_at, status in (await session.execute(
                select(PostModel.id, PostModel.user_id, PostModel.created_at, PostModel.status)
                .where(PostModel.message_id.is_not(None))
                .order_by(PostModel.id))).all():
            published[user_id].append((post_id, created_at, status))

        candidates = []
        for user_id, username, registered in users:
            if only_user_id is None:
                state = states.get(user_id)
                if state is not None:
                    if state.unsubscribed or state.blocked:
                        continue
                    if state.ignored_count >= REMINDER_MAX_IGNORED:
                        continue
                    if state.last_sent_at is not None and state.last_sent_at > cooldown_border:
                        continue

                last_activity = last_any_post.get(user_id) or registered
                if last_activity is not None and last_activity > inactive_border:
                    continue

            posts = published.get(user_id, [])
            repeatable = [p for p in posts if p[2] != 'canceled']
            repeat_post_id = repeatable[-1][0] if repeatable else None

            days_since_post = None
            cadence_days = None
            if posts:
                last_date = max(p[1] for p in posts)
                if last_date >= DATES_RELIABLE_SINCE:
                    days_since_post = (now - last_date).days
                cadence_days = _cadence([p[1] for p in posts if p[1] >= DATES_RELIABLE_SINCE])

            reason = choose_reason(len(posts), balance[user_id], cadence_days, days_since_post)
            if reason is None:
                if only_user_id is None:
                    continue
                reason = REASON_COMEBACK

            candidates.append(ReminderCandidate(
                user_id=user_id,
                username=username,
                reason=reason,
                balance=balance[user_id],
                published_count=len(posts),
                repeat_post_id=repeat_post_id,
                days_since_post=days_since_post,
                cadence_days=cadence_days if reason == REASON_CADENCE else None,
            ))

        logging.info(f"Кандидатов на напоминание: {len(candidates)}")
        return candidates

    @with_session
    async def claim(self, session: AsyncSession, user_id: int,
                    now: Optional[datetime] = None) -> Optional[tuple[Optional[datetime], int]]:
        """
        Занимает слот отправки: ставит last_sent_at, если с прошлого напоминания
        прошло REMINDER_COOLDOWN_DAYS. Защищает от двойной отправки, если рассылку
        одновременно запустили по расписанию и из админки.

        Возвращает (прежний last_sent_at, прежний ignored_count) или None, если слот занят.
        """
        now = now or datetime.now()
        border = now - timedelta(days=REMINDER_COOLDOWN_DAYS)

        try:
            session.add(ReminderStateModel(user_id=user_id))
            await session.commit()
        except IntegrityError:
            await session.rollback()

        state = (await session.execute(
            select(ReminderStateModel).where(ReminderStateModel.user_id == user_id))).scalar_one()
        previous = (state.last_sent_at, state.ignored_count)

        result = await session.execute(
            update(ReminderStateModel)
            .where(ReminderStateModel.user_id == user_id)
            .where(or_(ReminderStateModel.last_sent_at.is_(None),
                       ReminderStateModel.last_sent_at <= border))
            .values(last_sent_at=now, ignored_count=ReminderStateModel.ignored_count + 1)
        )
        await session.commit()
        return previous if result.rowcount == 1 else None

    @with_session
    async def release(self, session: AsyncSession, user_id: int,
                      previous: tuple[Optional[datetime], int]) -> None:
        """Возвращает состояние, если напоминание не удалось отправить по случайной причине."""
        await session.execute(
            update(ReminderStateModel)
            .where(ReminderStateModel.user_id == user_id)
            .values(last_sent_at=previous[0], ignored_count=previous[1])
        )
        await session.commit()

    @with_session
    async def log_sent(self, session: AsyncSession, user_id: int, reason: str) -> None:
        session.add(ReminderLogModel(user_id=user_id, reason=reason))
        await session.commit()

    async def _set_flag(self, session: AsyncSession, user_id: int, **values) -> None:
        try:
            session.add(ReminderStateModel(user_id=user_id, **values))
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await session.execute(
                update(ReminderStateModel).where(ReminderStateModel.user_id == user_id).values(**values))
            await session.commit()

    @with_session
    async def mark_blocked(self, session: AsyncSession, user_id: int) -> None:
        await self._set_flag(session, user_id, blocked=True)

    @with_session
    async def set_unsubscribed(self, session: AsyncSession, user_id: int, value: bool = True) -> None:
        await self._set_flag(session, user_id, unsubscribed=value)

    @with_session
    async def mark_active(self, session: AsyncSession, user_id: int) -> None:
        """Человек сам написал боту: снимаем «заблокировал» и счётчик напоминаний без реакции."""
        await session.execute(
            update(ReminderStateModel)
            .where(ReminderStateModel.user_id == user_id)
            .where(or_(ReminderStateModel.ignored_count > 0, ReminderStateModel.blocked.is_(True)))
            .values(ignored_count=0, blocked=False)
        )
        await session.commit()

    @with_session
    async def log_action(self, session: AsyncSession, user_id: int, action: str) -> None:
        """Запоминает, какую кнопку нажали под последним напоминанием."""
        last = (await session.execute(
            select(ReminderLogModel)
            .where(ReminderLogModel.user_id == user_id)
            .order_by(ReminderLogModel.id.desc())
            .limit(1))).scalar_one_or_none()
        if last is not None:
            last.action = action
            await session.commit()

    @with_session
    async def stats(self, session: AsyncSession, days: int = 30,
                    now: Optional[datetime] = None) -> dict:
        """Статистика напоминаний за последние days дней."""
        now = now or datetime.now()
        since = now - timedelta(days=days)

        logs = (await session.execute(
            select(ReminderLogModel.user_id, ReminderLogModel.created_at,
                   ReminderLogModel.reason, ReminderLogModel.action)
            .where(ReminderLogModel.created_at >= since))).all()

        user_ids = {row.user_id for row in logs}
        posts: dict[int, list[datetime]] = defaultdict(list)
        if user_ids:
            for user_id, created_at in (await session.execute(
                    select(PostModel.user_id, PostModel.created_at)
                    .where(PostModel.user_id.in_(user_ids))
                    .where(PostModel.created_at >= since))).all():
                posts[user_id].append(created_at)

        window = timedelta(days=REMINDER_RETURN_WINDOW_DAYS)
        returned = 0
        by_reason: dict[str, int] = defaultdict(int)
        by_action: dict[str, int] = defaultdict(int)
        for user_id, sent_at, reason, action in logs:
            by_reason[reason] += 1
            if action:
                by_action[action] += 1
            if any(sent_at < posted <= sent_at + window for posted in posts[user_id]):
                returned += 1

        unsubscribed = (await session.execute(
            select(func.count()).select_from(ReminderStateModel)
            .where(ReminderStateModel.unsubscribed.is_(True)))).scalar_one()
        blocked = (await session.execute(
            select(func.count()).select_from(ReminderStateModel)
            .where(ReminderStateModel.blocked.is_(True)))).scalar_one()

        return {
            "sent": len(logs),
            "returned": returned,
            "by_reason": dict(by_reason),
            "by_action": dict(by_action),
            "unsubscribed": unsubscribed,
            "blocked": blocked,
        }
