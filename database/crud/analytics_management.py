"""Сбор метрик бота для отчёта /stats и еженедельного отчёта в админке.

Все цифры считаются прямо из базы, отдельных таблиц для статистики нет.

Как устроены статусы вакансий (таблица post):
* прошла ИИ-проверку — у записи есть job_id (ждёт 5 минут) или она сразу
  опубликована (проверенный работодатель), статус остаётся 'pending';
* ушла на ручную проверку — job_id нет; админ ставит 'published' или 'canceled',
  пока решения нет — 'pending' без job_id и message_id;
* отменена админом до публикации — 'deactivate';
* опубликована в канале — заполнен message_id.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import zoneinfo

from sqlalchemy import select, func, and_, or_, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.base_model import (UserModel, PostModel, BlackListModel, OrdersModel, ServiceModel,
                                 ExtraLimitsModel)
from database.crud.verified_management import VERIFIED_SERVICE_NAME
from database.session_config import AsyncSessionLocal

MSK = zoneinfo.ZoneInfo('Europe/Moscow')

# До этой даты created_at у записей неточный (время импорта, а не создания)
RELIABLE_DATES_FROM = datetime(2026, 11, 30, tzinfo=MSK)

# Сколько дней после напоминания считаем, что работодатель «вернулся»
REMINDER_RETURN_DAYS = 7

PAID_ORDER_STATUS = 'payment.succeeded'


@dataclass
class PeriodStats:
    start: datetime
    end: datetime

    # пользователи
    new_users: int = 0
    total_users: int = 0
    blacklisted: int = 0

    # вакансии
    posts_submitted: int = 0
    posts_published: int = 0
    ai_passed: int = 0
    manual_total: int = 0
    manual_approved: int = 0
    manual_rejected: int = 0
    manual_waiting: int = 0
    admin_canceled: int = 0

    # работодатели
    active_employers: int = 0
    new_employers: int = 0

    # деньги
    payments: int = 0
    revenue: float = 0.0
    revenue_packages: float = 0.0
    payments_packages: int = 0
    revenue_verified: float = 0.0
    payments_verified: int = 0
    payers: int = 0
    first_time_payers: int = 0

    # напоминания (None — таблицы напоминаний ещё нет)
    reminders_sent: int | None = None
    reminders_returned: int | None = None
    reminders_off: int | None = None

    @property
    def returning_employers(self) -> int:
        return self.active_employers - self.new_employers


@dataclass
class Snapshot:
    """Состояние «на сейчас», без сравнения с прошлым периодом."""
    balance_posts: int = 0
    balance_users: int = 0


@dataclass
class Report:
    current: PeriodStats
    previous: PeriodStats
    snapshot: Snapshot = field(default_factory=Snapshot)

    @property
    def current_unreliable(self) -> bool:
        return self.current.start < RELIABLE_DATES_FROM

    @property
    def previous_unreliable(self) -> bool:
        return self.previous.start < RELIABLE_DATES_FROM


def _local(dt: datetime) -> datetime:
    """Граница периода во времени сервера: так created_at пишет datetime.now()."""
    return dt.astimezone().replace(tzinfo=None)


def _utc(dt: datetime) -> datetime:
    """Граница периода в UTC: дата заказа приходит из ЮKassa в UTC."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def week_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Прошлая полная неделя (пн 00:00 — пн 00:00 по Москве)."""
    now = (now or datetime.now(MSK)).astimezone(MSK)
    this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return this_monday - timedelta(days=7), this_monday


def last_days_bounds(days: int, now: datetime | None = None) -> tuple[datetime, datetime]:
    """Последние N дней до текущего момента."""
    now = (now or datetime.now(MSK)).astimezone(MSK)
    return now - timedelta(days=days), now


async def _count(session: AsyncSession, stmt) -> int:
    return int((await session.execute(stmt)).scalar() or 0)


async def _table_exists(session: AsyncSession, name: str) -> bool:
    res = await session.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:n"), {"n": name})
    return res.first() is not None


async def collect_period(start: datetime, end: datetime, session_factory=AsyncSessionLocal) -> PeriodStats:
    s, e = _local(start), _local(end)
    us, ue = _utc(start), _utc(end)
    stats = PeriodStats(start=start, end=end)

    async with session_factory() as session:
        # --- пользователи
        stats.new_users = await _count(session, select(func.count(UserModel.id)).where(
            UserModel.created_at >= s, UserModel.created_at < e))
        stats.total_users = await _count(session, select(func.count(UserModel.id)).where(
            UserModel.created_at < e))
        stats.blacklisted = await _count(session, select(func.count(BlackListModel.id)).where(
            BlackListModel.created_at >= s, BlackListModel.created_at < e))

        # --- вакансии
        in_period = and_(PostModel.created_at >= s, PostModel.created_at < e)
        manual_waiting = and_(PostModel.status == 'pending', PostModel.job_id.is_(None),
                              PostModel.message_id.is_(None))
        manual = or_(PostModel.status.in_(('published', 'canceled')), manual_waiting)

        stats.posts_submitted = await _count(session, select(func.count(PostModel.id)).where(in_period))
        stats.posts_published = await _count(session, select(func.count(PostModel.id)).where(
            in_period, PostModel.message_id.is_not(None)))
        stats.manual_total = await _count(session, select(func.count(PostModel.id)).where(in_period, manual))
        stats.manual_approved = await _count(session, select(func.count(PostModel.id)).where(
            in_period, PostModel.status == 'published'))
        stats.manual_rejected = await _count(session, select(func.count(PostModel.id)).where(
            in_period, PostModel.status == 'canceled'))
        stats.manual_waiting = await _count(session, select(func.count(PostModel.id)).where(
            in_period, manual_waiting))
        stats.admin_canceled = await _count(session, select(func.count(PostModel.id)).where(
            in_period, PostModel.status == 'deactivate'))
        stats.ai_passed = stats.posts_submitted - stats.manual_total

        # --- работодатели: кто опубликовал хотя бы одну вакансию
        published = PostModel.message_id.is_not(None)
        stats.active_employers = await _count(session, select(func.count(func.distinct(PostModel.user_id))).where(
            in_period, published))
        first_post = (select(PostModel.user_id, func.min(PostModel.created_at).label("first_at"))
                      .where(published).group_by(PostModel.user_id).subquery())
        stats.new_employers = await _count(session, select(func.count()).select_from(first_post).where(
            first_post.c.first_at >= s, first_post.c.first_at < e))

        # --- оплаты
        paid = and_(OrdersModel.status == PAID_ORDER_STATUS,
                    OrdersModel.created_at >= us, OrdersModel.created_at < ue)
        rows = (await session.execute(
            select(ServiceModel.service_name, func.count(OrdersModel.id), func.sum(OrdersModel.order_amount))
            .select_from(OrdersModel)
            .outerjoin(ServiceModel, ServiceModel.id == OrdersModel.payment_method)
            .where(paid)
            .group_by(ServiceModel.service_name)
        )).all()
        for name, cnt, amount in rows:
            amount = float(amount or 0)
            stats.payments += cnt
            stats.revenue += amount
            if name == VERIFIED_SERVICE_NAME:
                stats.payments_verified += cnt
                stats.revenue_verified += amount
            else:
                stats.payments_packages += cnt
                stats.revenue_packages += amount

        stats.payers = await _count(session, select(func.count(func.distinct(OrdersModel.user_id))).where(paid))
        first_order = (select(OrdersModel.user_id, func.min(OrdersModel.created_at).label("first_at"))
                       .where(OrdersModel.status == PAID_ORDER_STATUS)
                       .group_by(OrdersModel.user_id).subquery())
        stats.first_time_payers = await _count(session, select(func.count()).select_from(first_order).where(
            first_order.c.first_at >= us, first_order.c.first_at < ue))

        # --- напоминания работодателям (если они уже есть в базе)
        if await _table_exists(session, 'reminder_logs'):
            # в сыром SQL даты передаём строкой в том же виде, в каком их хранит SQLAlchemy
            ps, pe = s.isoformat(" ", "microseconds"), e.isoformat(" ", "microseconds")
            in_window = "r.created_at >= :s AND r.created_at < :e"
            stats.reminders_sent = await _count(session, text(
                f"SELECT COUNT(*) FROM reminder_logs r WHERE {in_window}").bindparams(s=ps, e=pe))
            stats.reminders_off = await _count(session, text(
                f"SELECT COUNT(*) FROM reminder_logs r WHERE {in_window} AND r.action = 'off'"
            ).bindparams(s=ps, e=pe))
            stats.reminders_returned = await _count(session, text(
                "SELECT COUNT(DISTINCT r.user_id) FROM reminder_logs r "
                f"WHERE {in_window} AND EXISTS ("
                "  SELECT 1 FROM post p WHERE p.user_id = r.user_id AND p.message_id IS NOT NULL"
                "  AND p.created_at > r.created_at AND p.created_at <= datetime(r.created_at, :days))"
            ).bindparams(s=ps, e=pe, days=f"+{REMINDER_RETURN_DAYS} days"))

    return stats


async def collect_snapshot(session_factory=AsyncSessionLocal) -> Snapshot:
    async with session_factory() as session:
        row = (await session.execute(
            select(func.coalesce(func.sum(ExtraLimitsModel.daily_limit), 0), func.count(ExtraLimitsModel.id))
            .where(ExtraLimitsModel.daily_limit > 0)
        )).one()
    return Snapshot(balance_posts=int(row[0]), balance_users=int(row[1]))


async def build_report(start: datetime, end: datetime, session_factory=AsyncSessionLocal) -> Report:
    """Метрики за период и за такой же период перед ним."""
    length = end - start
    current = await collect_period(start, end, session_factory)
    previous = await collect_period(start - length, start, session_factory)
    return Report(current=current, previous=previous, snapshot=await collect_snapshot(session_factory))
