"""Тесты аналитики. Запуск: pytest tests/test_analytics.py --noconftest"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

# база создаётся во временной папке: путь к sqlite в base_model относительный
_tmp = tempfile.mkdtemp()
os.chdir(_tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from database.base_model import (Base, engine, UserModel, PostModel, BlackListModel, OrdersModel,  # noqa: E402
                                 ServiceModel, ExtraLimitsModel, PaymentMethodsModel)
from database.crud.analytics_management import (build_report, week_bounds, last_days_bounds, MSK,  # noqa: E402
                                                _local)
from database.crud.verified_management import VERIFIED_SERVICE_NAME  # noqa: E402
from database.session_config import AsyncSessionLocal  # noqa: E402
from utils.analytics_report import format_report, delta, period_title  # noqa: E402

pytestmark = pytest.mark.asyncio(loop_scope="function")

# неделя отчёта: пн 7 дек — вс 13 дек 2026, отчёт уходит в пн 14 дек
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=MSK)
START, END = week_bounds(NOW)


def at(day: int, hour: int = 12) -> datetime:
    """Время в декабре 2026 по Москве -> как его записал бы datetime.now() на сервере."""
    return _local(datetime(2026, 12, day, hour, tzinfo=MSK))


def utc(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=MSK).astimezone(timezone.utc).replace(tzinfo=None)


@pytest_asyncio.fixture(autouse=True)
async def db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("DROP TABLE IF EXISTS reminder_logs"))
    yield


async def add(*objs):
    async with AsyncSessionLocal() as s:
        s.add_all(objs)
        await s.commit()


def post(uid, day, status='pending', job=None, msg=None, hour=12):
    return PostModel(user_id=uid, post_text="x", status=status, job_id=job, message_id=msg,
                     created_at=at(day, hour))


async def seed():
    await add(
        # 2 новых за неделю, 1 за прошлую, 1 старый
        UserModel(id=1, created_at=at(8)), UserModel(id=2, created_at=at(13, 23)),
        UserModel(id=3, created_at=at(2)), UserModel(id=4, created_at=datetime(2026, 11, 1)),
        UserModel(id=5, created_at=at(15)),  # после периода
        ServiceModel(id=1, service_name="10 публикаций", service_price=500, quan=10),
        ServiceModel(id=2, service_name=VERIFIED_SERVICE_NAME, service_price=150, quan=0),
        PaymentMethodsModel(id=1, payment_name="x"), PaymentMethodsModel(id=2, payment_name="y"),
    )
    await add(
        # пользователь 4: давно публиковал, вернулся
        post(4, 1, job="j0", msg=100),
        post(4, 9, job="j1", msg=101),
        # пользователь 1: первая вакансия, прошла ИИ
        post(1, 8, job="j2", msg=102),
        # ручная проверка: одобрена, отклонена, ждёт
        post(1, 10, status='published', msg=103),
        post(2, 11, status='canceled'),
        post(3, 12),
        # отменена админом до публикации
        post(3, 12, status='deactivate'),
        # мимо периода
        post(3, 14, job="j3", msg=104),
        BlackListModel(user_id=3, created_at=at(12)),
        ExtraLimitsModel(user_id=1, daily_limit=4), ExtraLimitsModel(user_id=2, daily_limit=0),
        ExtraLimitsModel(user_id=4, daily_limit=10),
        # оплаты: дата из ЮKassa в UTC
        OrdersModel(user_id=4, order_uuid=1, payment_method=1, status='payment.succeeded',
                    order_amount=500, created_at=utc(3)),
        OrdersModel(user_id=4, order_uuid=2, payment_method=1, status='payment.succeeded',
                    order_amount=500, created_at=utc(9)),
        OrdersModel(user_id=1, order_uuid=3, payment_method=2, status='payment.succeeded',
                    order_amount=150, created_at=utc(7, 0)),  # пн 00:00 МСК = вс 21:00 UTC
    )


async def test_week_bounds():
    assert START == datetime(2026, 12, 7, tzinfo=MSK)
    assert END == datetime(2026, 12, 14, tzinfo=MSK)
    # в воскресенье вечером прошлой неделей остаётся предыдущая
    s, e = week_bounds(datetime(2026, 12, 13, 23, 0, tzinfo=MSK))
    assert s == datetime(2026, 11, 30, tzinfo=MSK)
    s, e = last_days_bounds(30, NOW)
    assert e - s == timedelta(days=30)


async def test_metrics():
    await seed()
    r = await build_report(START, END)
    c, p = r.current, r.previous

    assert (c.new_users, c.total_users, c.blacklisted) == (2, 4, 1)
    assert p.new_users == 1

    assert c.posts_submitted == 6
    assert c.posts_published == 3
    assert c.manual_total == 3
    assert (c.manual_approved, c.manual_rejected, c.manual_waiting) == (1, 1, 1)
    assert c.admin_canceled == 1
    assert c.ai_passed == 3

    assert c.active_employers == 2
    assert c.new_employers == 1
    assert c.returning_employers == 1

    assert c.payments == 2 and c.revenue == 650
    assert (c.payments_packages, c.revenue_packages) == (1, 500)
    assert (c.payments_verified, c.revenue_verified) == (1, 150)
    assert c.payers == 2 and c.first_time_payers == 1
    assert p.payments == 1 and p.revenue == 500

    assert (r.snapshot.balance_posts, r.snapshot.balance_users) == (14, 2)
    assert c.reminders_sent is None


async def test_reminders_when_table_exists():
    await seed()
    async with engine.begin() as conn:
        await conn.execute(text(
            "CREATE TABLE reminder_logs (id INTEGER PRIMARY KEY, user_id BIGINT, reason VARCHAR, "
            "action VARCHAR, created_at DATETIME)"))
    async with AsyncSessionLocal() as s:
        for uid, day, action in ((4, 8, 'repeat'), (2, 8, 'off'), (3, 1, None)):
            await s.execute(text("INSERT INTO reminder_logs (user_id, reason, action, created_at) "
                                 "VALUES (:u, 'cadence', :a, :c)"),
                            {"u": uid, "a": action, "c": at(day, 11).isoformat(" ", "microseconds")})
        await s.commit()

    r = await build_report(START, END)
    assert r.current.reminders_sent == 2
    assert r.current.reminders_off == 1
    assert r.current.reminders_returned == 1   # пользователь 4 опубликовал 9 декабря
    assert r.previous.reminders_sent == 1
    assert r.previous.reminders_returned == 0

    text_ = format_report(r)
    assert "Напоминания" in text_
    assert "Опубликовали вакансию в течение недели после напоминания: <b>1</b> (50%)" in text_


async def test_format():
    await seed()
    report = await build_report(START, END)
    out = format_report(report, title="📊 Недельный отчёт")
    assert out.startswith("<b>📊 Недельный отчёт: 7 дек – 13 дек</b>")
    assert "изменение к 30 ноя – 6 дек" in out
    assert "Новых: <b>2</b> <i>(+1, +100%)</i>" in out
    assert "Выручка: <b>650 ₽</b> <i>(+150 ₽, +30%)</i>" in out
    assert "одобрено 1, отклонено 1, ждут решения 1" in out
    assert "Напоминания" not in out
    # прошлая неделя начинается 30.11 — даты уже надёжные
    assert "⚠️" not in out

    older = await build_report(datetime(2026, 11, 23, tzinfo=MSK), datetime(2026, 11, 30, tzinfo=MSK))
    assert "цифры за этот период" in format_report(older)
    assert len(out) < 4096


async def test_helpers():
    assert delta(5, 5) == " <i>(=)</i>"
    assert delta(3, 0) == " <i>(+3)</i>"
    assert delta(2, 4) == " <i>(−2, −50%)</i>"
    s, e = last_days_bounds(1, datetime(2026, 12, 6, 15, 0, tzinfo=MSK))
    assert period_title(type("S", (), {"start": s, "end": e})()) == "5 дек – 6 дек"
