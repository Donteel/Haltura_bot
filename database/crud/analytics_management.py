"""
Статистика бота для админки на сайте. Считается прямо из базы, отдельных таблиц нет.

Дни — московские. Вакансия относится к дню, когда её отправили. Записи создаются во времени
сервера, а дата оплаты приходит из ЮKassa в UTC.
"""
import zoneinfo
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from database.base_model import (ExtraLimitsModel, LimitLogsModel, OrdersModel, PostModel, PublicationQueueModel,
                                 ServiceModel, UserModel)
from database.crud.publication_management import user_post_state
from database.crud.verified_management import VERIFIED_SERVICE_NAME
from database.session_config import AsyncSessionLocal

MOSCOW = zoneinfo.ZoneInfo("Europe/Moscow")
PAID = "payment.succeeded"
TOP_SIZE = 5

# период в днях -> шаг графика
PERIODS = {7: "day", 30: "day", 90: "week", 365: "month"}


def server_time(moment: datetime) -> datetime:
    """Так created_at пишет datetime.now()"""
    return moment.astimezone().replace(tzinfo=None)


def utc_time(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def server_day(moment: datetime) -> date:
    return moment.astimezone(MOSCOW).date()


def utc_day(moment: datetime) -> date:
    return moment.replace(tzinfo=timezone.utc).astimezone(MOSCOW).date()


def step_start(day: date, step: str) -> date:
    if step == "week":
        return day - timedelta(days=day.weekday())
    if step == "month":
        return day.replace(day=1)
    return day


def chart_steps(first: date, last: date, step: str) -> list[date]:
    days = ((first + timedelta(days=i)) for i in range((last - first).days + 1))
    return list(dict.fromkeys(step_start(day, step) for day in days))


async def exact_dates_since(session: AsyncSession) -> Optional[datetime]:
    """
    С какого момента даты записей точные (время сервера). None — точные все.

    До исправления в PR 5 все записи одного запуска бота получали время этого запуска.
    У настоящего времени совпадений до микросекунды не бывает, поэтому последняя
    повторяющаяся дата — это последний запуск со старой ошибкой.
    """
    dates = union_all(select(UserModel.created_at.label("at")), select(PostModel.created_at)).subquery()
    repeated = select(dates.c.at).group_by(dates.c.at).having(func.count() > 1).subquery()
    last_repeated = (await session.execute(select(func.max(repeated.c.at)))).scalar()
    if last_repeated is None:
        return None
    first_exact = (await session.execute(select(func.min(dates.c.at)).where(dates.c.at > last_repeated))).scalar()
    return first_exact or datetime.now()


async def _users(session: AsyncSession, start: datetime, end: datetime) -> list[datetime]:
    return list((await session.execute(select(UserModel.created_at).where(
        UserModel.created_at >= server_time(start), UserModel.created_at < server_time(end)))).scalars())


async def _posts(session: AsyncSession, start: datetime, end: datetime) -> list[tuple[PostModel, str]]:
    rows = await session.execute(
        select(PostModel, PublicationQueueModel.id, LimitLogsModel.status)
        .outerjoin(PublicationQueueModel, PublicationQueueModel.post_id == PostModel.id)
        .outerjoin(LimitLogsModel, LimitLogsModel.post_id == PostModel.id)
        .where(PostModel.created_at >= server_time(start), PostModel.created_at < server_time(end)))
    return [(post, user_post_state(post, queue_id is not None, charge)) for post, queue_id, charge in rows.all()]


async def _payments(session: AsyncSession, start: datetime, end: datetime):
    """Успешные оплаты. Старые повторы одного платежа (один order_uuid) считаются один раз."""
    first_records = select(func.min(OrdersModel.id)).where(OrdersModel.status == PAID).group_by(OrdersModel.order_uuid)
    return (await session.execute(
        select(OrdersModel.created_at, OrdersModel.user_id, OrdersModel.order_amount, ServiceModel.service_name)
        .outerjoin(ServiceModel, ServiceModel.id == OrdersModel.payment_method)
        .where(OrdersModel.id.in_(first_records),
               OrdersModel.created_at >= utc_time(start), OrdersModel.created_at < utc_time(end)))).all()


def _totals(users, posts, payments) -> dict:
    published = [post for post, _ in posts if post.message_id]
    return {"users": len(users), "published": len(published),
            "employers": len({post.user_id for post in published}),
            "revenue": round(sum(row.order_amount for row in payments), 2)}


async def build_stats(days: int, now: Optional[datetime] = None, session_factory=AsyncSessionLocal) -> dict:
    """Показатели за последние days дней вместе с сегодняшним и сравнение с такими же днями до них."""
    now = (now or datetime.now(MOSCOW)).astimezone(MOSCOW)
    step = PERIODS[days]
    first_day = now.date() - timedelta(days=days - 1)
    start = datetime.combine(first_day, datetime.min.time(), MOSCOW)
    # прошлый период обрываем на том же часе, иначе неполный сегодняшний день сравнивался бы с полным
    before_start, before_end = start - timedelta(days=days), now - timedelta(days=days)

    async with session_factory() as session:
        users, posts = await _users(session, start, now), await _posts(session, start, now)
        payments = await _payments(session, start, now)
        before = _totals(await _users(session, before_start, before_end),
                         await _posts(session, before_start, before_end),
                         await _payments(session, before_start, before_end))
        exact_since = await exact_dates_since(session)

        published = [post for post, _ in posts if post.message_id]
        employers = Counter(post.user_id for post in published)
        # первая вакансия человека — по номеру записи: он верен и там, где дата неточная
        first_posts = set((await session.execute(
            select(func.min(PostModel.id)).where(PostModel.message_id.is_not(None))
            .group_by(PostModel.user_id))).scalars())
        names = dict((await session.execute(select(UserModel.id, UserModel.username).where(
            UserModel.id.in_([user_id for user_id, _ in employers.most_common(TOP_SIZE)])))).all())

        total_users = (await session.execute(select(func.count(UserModel.id)))).scalar_one()
        balance = (await session.execute(select(func.coalesce(func.sum(ExtraLimitsModel.daily_limit), 0)))).scalar_one()

    def by_step(moments, to_day, amounts=None) -> list:
        sums = Counter()
        for i, moment in enumerate(moments):
            sums[step_start(to_day(moment), step)] += amounts[i] if amounts else 1
        return [round(sums[s], 2) for s in steps]

    steps = chart_steps(first_day, now.date(), step)
    services: dict[str, list] = {}
    for row in payments:
        name = "Пометка «Проверенный»" if row.service_name == VERIFIED_SERVICE_NAME else row.service_name or "Другое"
        entry = services.setdefault(name, [0, 0])
        entry[0] += 1
        entry[1] += row.order_amount

    exact_day = server_day(exact_since) if exact_since else None
    # у оплат даты всегда точные, их сравнивать можно
    comparable = exact_day is None or exact_day <= before_start.date()
    return {
        "days": days,
        "step": step,
        "from": first_day.isoformat(),
        "to": now.date().isoformat(),
        "exact_since": exact_day.isoformat() if exact_day and exact_day > first_day else None,
        "totals": _totals(users, posts, payments),
        "before": {name: value if comparable or name == "revenue" else None for name, value in before.items()},
        "new_employers": sum(post.id in first_posts for post in published),
        "payments": len(payments),
        "payers": len({row.user_id for row in payments}),
        "total_users": total_users,
        "balance_posts": int(balance),
        "steps": [s.isoformat() for s in steps],
        "users": by_step(users, server_day),
        "published": by_step([post.created_at for post in published], server_day),
        "not_published": by_step([post.created_at for post, _ in posts if not post.message_id], server_day),
        "revenue": by_step([row.created_at for row in payments], utc_day, [row.order_amount for row in payments]),
        # закрытые вакансии тоже выходили в канале
        "outcomes": dict(Counter("published" if post.message_id else state for post, state in posts)),
        "services": sorted(({"name": name, "count": count, "amount": round(amount, 2)}
                            for name, (count, amount) in services.items()), key=lambda s: -s["amount"]),
        "top": [{"id": user_id, "username": names.get(user_id), "published": count}
                for user_id, count in employers.most_common(TOP_SIZE)],
    }
