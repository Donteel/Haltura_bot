"""Тесты напоминаний работодателям. Запуск: pytest tests/test_reminders.py --noconftest"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

# база создаётся во временной папке: путь к sqlite в base_model относительный
_tmp = tempfile.mkdtemp()
os.chdir(_tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest  # noqa: E402
from aiogram.methods import SendMessage  # noqa: E402

from database.base_model import (Base, engine, UserModel, PostModel, ExtraLimitsModel, BlackListModel,  # noqa: E402
                                 AdminModel, ReminderStateModel)
from database.crud.reminder_management import ReminderManagement, choose_reason  # noqa: E402
from database.session_config import AsyncSessionLocal  # noqa: E402
from utils.reminder_logic import run_reminders, build_reminder_text, build_reminder_keyboard, plural  # noqa: E402

NOW = datetime(2026, 12, 25, 12, 0)
OLD = datetime(2026, 11, 1)          # дата до исправления created_at
orm = ReminderManagement()


class FakeBot:
    def __init__(self, blocked=(), missing=()):
        self.sent = []
        self.blocked = set(blocked)
        self.missing = set(missing)

    async def send_message(self, chat_id, text, reply_markup=None):
        method = SendMessage(chat_id=chat_id, text=text)
        if chat_id in self.blocked:
            raise TelegramForbiddenError(method=method, message="bot was blocked by the user")
        if chat_id in self.missing:
            raise TelegramBadRequest(method=method, message="Bad Request: chat not found")
        self.sent.append((chat_id, text, reply_markup))


@pytest.fixture(autouse=True)
async def db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield


async def add(*objs):
    async with AsyncSessionLocal() as s:
        s.add_all(objs)
        await s.commit()


def user(uid, created=OLD):
    return UserModel(id=uid, username=f"u{uid}", created_at=created)


def post(uid, created, published=True, status="pending"):
    return PostModel(user_id=uid, post_text=f"Вакансия {uid}", created_at=created,
                     message_id=100 if published else None, status=status)


async def test_selection_and_reasons():
    await add(user(1), user(2), user(3), user(4), user(5), user(6), user(7), user(8))
    await add(
        # 1: стартовые не использованы
        ExtraLimitsModel(user_id=1, daily_limit=5),
        # 2: остались публикации, последняя вакансия 20 дней назад
        post(2, NOW - timedelta(days=20)), ExtraLimitsModel(user_id=2, daily_limit=3),
        # 3: регулярно раз в 3 дня, пропал на 15 дней, баланс 0
        post(3, NOW - timedelta(days=21)), post(3, NOW - timedelta(days=18)), post(3, NOW - timedelta(days=15)),
        # 4: публиковал недавно — не пишем
        post(4, NOW - timedelta(days=3)), ExtraLimitsModel(user_id=4, daily_limit=2),
        # 5: старый, без баланса — comeback без числа дней
        post(5, OLD),
        # 6: в чёрном списке
        post(6, OLD), BlackListModel(user_id=6),
        # 7: никогда не публиковал и баланса нет — писать незачем
        # 8: администратор
        post(8, OLD), AdminModel(id=8, user_name="adm", admin_role="admin"),
    )

    found = {c.user_id: c for c in await orm.find_candidates(now=NOW)}
    assert set(found) == {1, 2, 3, 5}
    assert found[1].reason == "starter" and found[1].repeat_post_id is None
    assert found[2].reason == "balance" and found[2].days_since_post == 20 and found[2].balance == 3
    assert found[3].reason == "cadence" and found[3].cadence_days == 3 and found[3].days_since_post == 15
    assert found[5].reason == "comeback" and found[5].days_since_post is None

    assert "3 публикации" in build_reminder_text(found[2])
    assert "20 дней назад" in build_reminder_text(found[2])
    assert "раз в 3 дня" in build_reminder_text(found[3]) and "/shop" in build_reminder_text(found[3])
    assert "Давно не было" in build_reminder_text(found[5])
    assert "5 публикаций бесплатно" in build_reminder_text(found[1])
    buttons = [b.callback_data for row in build_reminder_keyboard(found[2]).inline_keyboard for b in row]
    assert buttons[0].startswith("rmd:repeat:") and "rmd:off" in buttons
    assert len(build_reminder_keyboard(found[1]).inline_keyboard) == 2


async def test_new_user_waits_and_canceled_post_not_repeated():
    await add(user(1, created=NOW - timedelta(days=2)), ExtraLimitsModel(user_id=1, daily_limit=5))
    await add(user(2), post(2, OLD), post(2, OLD, status="canceled"))
    found = {c.user_id: c for c in await orm.find_candidates(now=NOW)}
    assert 1 not in found
    async with AsyncSessionLocal() as s:
        first = min((await s.execute(PostModel.__table__.select())).all(), key=lambda r: r.id)
    assert found[2].repeat_post_id == first.id


async def test_run_cooldown_ignored_unsubscribe_blocked():
    for uid in (1, 2, 3):
        await add(user(uid), post(uid, OLD))
    bot = FakeBot(blocked={2}, missing={3})

    result = await run_reminders(bot, orm, delay=0)
    assert result["sent"] == 1 and result["blocked"] == 2
    assert [m[0] for m in bot.sent] == [1]

    # повторный запуск сразу — пауза две недели, заблокированным не пишем
    result = await run_reminders(bot, orm, delay=0)
    assert result["candidates"] == 0

    # пользователь 2 сам написал боту — снова можно писать (после паузы)
    await orm.mark_active(2)
    async with AsyncSessionLocal() as s:
        st = (await s.execute(ReminderStateModel.__table__.select().where(ReminderStateModel.user_id == 2))).one()
    assert st.blocked is False or st.blocked == 0

    # отписка
    await orm.set_unsubscribed(1, True)
    later = datetime.now() + timedelta(days=30)
    assert 1 not in {c.user_id for c in await orm.find_candidates(now=later)}
    await orm.set_unsubscribed(1, False)
    assert 1 in {c.user_id for c in await orm.find_candidates(now=later)}


async def test_stop_after_three_ignored_and_reset_on_activity():
    await add(user(1), post(1, OLD))
    for _ in range(3):
        async with AsyncSessionLocal() as s:
            await s.execute(ReminderStateModel.__table__.update().values(last_sent_at=OLD))
            await s.commit()
        assert await orm.claim(1) is not None
    async with AsyncSessionLocal() as s:
        await s.execute(ReminderStateModel.__table__.update().values(last_sent_at=OLD))
        await s.commit()
    assert await orm.find_candidates() == []
    await orm.mark_active(1)
    assert [c.user_id for c in await orm.find_candidates()] == [1]


async def test_claim_prevents_double_send():
    await add(user(1), post(1, OLD))
    assert await orm.claim(1) is not None
    assert await orm.claim(1) is None


async def test_stats_counts_returns():
    await add(user(1), post(1, OLD), user(2), post(2, OLD))
    bot = FakeBot()
    await run_reminders(bot, orm, delay=0)
    await orm.log_action(1, "repeat")
    await add(post(1, datetime.now() + timedelta(minutes=1)))
    stats = await orm.stats()
    assert stats["sent"] == 2 and stats["returned"] == 1
    assert stats["by_action"] == {"repeat": 1}


def test_plural_and_reason():
    assert [plural(n, "день", "дня", "дней") for n in (1, 2, 5, 11, 21, 104)] == \
           ["день", "дня", "дней", "дней", "день", "дня"]
    assert choose_reason(0, 0, None, None) is None
    assert choose_reason(2, 0, 7, 10) == "comeback"
    assert choose_reason(2, 0, 7, 14) == "cadence"
