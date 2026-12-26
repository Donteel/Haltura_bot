"""
Проверки списания, очереди публикации и оплаты.
Запуск: python -m pytest tests/test_publication_core.py --noconftest
"""
import asyncio
import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

for key, value in {"REDIS_URL": "redis://localhost:6379/0", "BOT_TOKEN": "42:TEST", "CHANNEL_ID": "-100",
                   "AI_API_KEY": "x", "SHOP_ID": "1", "SHOP_KEY": "x"}.items():
    os.environ[key] = value

from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError)  # noqa: E402
from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from sqlalchemy import func, select, update  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

import handlers.new_post_handlers as new_post_handlers  # noqa: E402
import handlers.user_handlers as user_handlers  # noqa: E402
import handlers.vacancy_management as vacancy_management  # noqa: E402
import utils.other as other  # noqa: E402
import utils.vacancy_service as vacancy_service  # noqa: E402
import web_server.app as web  # noqa: E402
from database.base_model import (AdminModel, Base, OrdersModel, PostModel, PublicationQueueModel,  # noqa: E402
                                 ServiceModel, UserLimitsModel, UserModel)
from database.crud.verified_management import VERIFIED_SERVICE_NAME  # noqa: E402
from utils.config import (action_orm, orm_messages, orm_payments, orm_posts, orm_publications,  # noqa: E402
                          orm_services, orm_verified)
from utils.state_models import NewPost  # noqa: E402

USER, ADMIN, CHANNEL = 1, 900, -100


class FakeBot:
    """Записывает отправленное. fail(chat_id, text) может вернуть исключение."""

    def __init__(self):
        self.sent, self.deleted, self.fail = [], [], lambda chat_id, text: None

    async def send_message(self, chat_id, text, reply_markup=None):
        await asyncio.sleep(0)
        if error := self.fail(chat_id, text):
            raise error
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=1000 + len(self.sent))

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)

    async def edit_message_reply_markup(self, **kwargs):
        pass

    def to(self, chat_id):
        return [text for chat, text in self.sent if chat == chat_id]


class Env:
    def __init__(self, sessions, bot):
        self.sessions, self.bot, self.verdict = sessions, bot, "pass"
        self.storage = MemoryStorage()

    async def balance(self, user_id=USER):
        return await action_orm.get_extra_limit(user_id)

    async def scalar(self, stmt):
        async with self.sessions() as session:
            return (await session.execute(stmt)).scalar()

    async def make_due(self):
        async with self.sessions() as session:
            await session.execute(update(PublicationQueueModel).values(publish_at=datetime(2020, 1, 1)))
            await session.commit()

    def state(self, user_id=USER):
        return FSMContext(self.storage, StorageKey(bot_id=42, chat_id=user_id, user_id=user_id))

    def message(self, text, user_id=USER, username="boss"):
        answers = []

        async def answer(answer_text, **kwargs):
            answers.append(answer_text)

        return SimpleNamespace(text=text, chat=SimpleNamespace(id=user_id), answer=answer, answers=answers,
                               from_user=SimpleNamespace(id=user_id, username=username))

    def callback(self, data, user_id=ADMIN, username="boss"):
        message = self.message("", user_id)

        async def edit_reply_markup(**kwargs):
            pass
        message.edit_reply_markup = edit_reply_markup
        answers = []

        async def answer(text=None, **kwargs):
            answers.append(text)

        return SimpleNamespace(data=data, message=message, answer=answer, answers=answers,
                               from_user=SimpleNamespace(id=user_id, username=username))

    async def send_ready(self, text, **kwargs):
        """Работодатель отправляет готовую вакансию"""
        await self.state().set_state(NewPost.awaiting_finished_post)
        message = self.message(text, **kwargs)
        await user_handlers.awaiting_post(message, self.state())
        return message


def run(tmp_path, monkeypatch, scenario):
    async def main():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db", connect_args={"timeout": 30})
        sessions = async_sessionmaker(bind=engine, expire_on_commit=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        for orm in (action_orm, orm_messages, orm_payments, orm_posts, orm_publications, orm_services, orm_verified):
            monkeypatch.setattr(orm, "session_factory", sessions)

        bot = FakeBot()
        env = Env(sessions, bot)

        async def moderation(text):
            env.moderated = text
            await asyncio.sleep(0.01)
            return env.verdict
        for module in (other, web, vacancy_management, vacancy_service):
            monkeypatch.setattr(module, "bot", bot)
        monkeypatch.setattr(vacancy_service, "post_moderation", moderation)

        async with sessions() as session:
            session.add_all([UserModel(id=USER, username="boss"),
                             AdminModel(id=ADMIN, user_name="admin", admin_role="admin")])
            await session.commit()
        await action_orm.grant_starter_posts(USER)
        try:
            await scenario(env)
        finally:
            await engine.dispose()
    asyncio.run(main())


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    return lambda function: run(tmp_path, monkeypatch, function)


def bad_request(text="can't parse entities"):
    return TelegramBadRequest(method=None, message=text)


# ---------- баланс

def test_parallel_submissions_charge_exactly(scenario):
    async def check(env):
        results = await asyncio.gather(*[
            orm_publications.submit(USER, "boss", f"вакансия {i}", timedelta(minutes=5)) for i in range(8)])
        assert len([r for r in results if r]) == 5
        assert await env.balance() == 0
        # неоплаченные вакансии не сохраняются
        assert await env.scalar(select(func.count(PostModel.id))) == 5
    scenario(check)


def test_no_balance_no_post(scenario):
    async def check(env):
        await action_orm.change_extra_limit(USER, "minus", 5)
        message = await env.send_ready("Грузчик, Парнас, 3000, @boss")
        assert "закончились" in message.answers[-1]
        assert await env.scalar(select(func.count(PostModel.id))) == 0
    scenario(check)


def test_refund_only_once(scenario):
    async def check(env):
        post_id = await orm_publications.submit(USER, "boss", "x", None)
        assert await env.balance() == 4
        results = await asyncio.gather(*[orm_publications.reject(post_id) for _ in range(5)])
        assert results.count(True) == 1
        await orm_publications.fail(post_id)
        assert await env.balance() == 5
    scenario(check)


def test_daily_limit_is_spent_first_and_returned_to_main_balance(scenario):
    async def check(env):
        async with env.sessions() as session:
            session.add(UserLimitsModel(user_id=USER, daily_limit=1))
            await session.commit()
        post_id = await orm_publications.submit(USER, "boss", "x", None)
        assert await env.balance() == 5 and await action_orm.get_user_limit(USER) == 0
        await orm_publications.reject(post_id)
        assert await env.balance() == 6
    scenario(check)


def test_balance_changes(scenario):
    async def check(env):
        await asyncio.gather(*[action_orm.change_extra_limit(USER, "plus", 10) for _ in range(5)])
        assert await env.balance() == 55
        await action_orm.change_extra_limit(USER, "minus", 100)
        assert await env.balance() == 0
        await action_orm.change_extra_limit(777, "plus", 3)
        assert await env.balance(777) == 3
        granted = await asyncio.gather(*[action_orm.grant_starter_posts(777) for _ in range(4)])
        assert granted.count(True) == 1 and await env.balance(777) == 8
    scenario(check)


# ---------- очередь

def test_post_waits_then_published_once(scenario):
    async def check(env):
        await env.send_ready("Грузчик, Парнас, 3000, @boss")
        await other.publish_due_posts()
        assert env.bot.to(CHANNEL) == []            # 5 минут ещё не прошли
        await env.make_due()
        await asyncio.gather(*[other.publish_due_posts() for _ in range(4)])
        assert len(env.bot.to(CHANNEL)) == 1
        post = await orm_posts.get_post(1)
        assert post.status == "published" and post.message_id
        assert await env.scalar(select(func.count(PublicationQueueModel.id))) == 0
        assert await env.balance() == 4
    scenario(check)


def test_waiting_post_survives_restart(scenario):
    async def check(env):
        await env.send_ready("Грузчик, Парнас, 3000, @boss")
        await env.make_due()
        await other.restore_publications()          # новый запуск бота
        await other.publish_due_posts()
        assert len(env.bot.to(CHANNEL)) == 1
    scenario(check)


def test_interrupted_publication_goes_to_admins(scenario):
    async def check(env):
        post_id = await orm_publications.submit(USER, "boss", "x", timedelta(0))
        await orm_publications.claim(post_id)       # бот остановился во время отправки
        await other.restore_publications()
        await other.publish_due_posts()
        assert env.bot.to(CHANNEL) == []
        assert "Проверьте, нет ли этой вакансии" in env.bot.to(ADMIN)[-1]
        await vacancy_management.confirm_post(env.callback(f"adminConfirm_{post_id}"), env.state(ADMIN))
        assert len(env.bot.to(CHANNEL)) == 1
    scenario(check)


def test_old_records_are_adopted(scenario):
    async def check(env):
        now = datetime.now()
        async with env.sessions() as session:
            session.add_all([
                PostModel(id=1, user_id=USER, post_text="вышла", message_id=5, job_id="a"),
                PostModel(id=2, user_id=USER, post_text="ждала в памяти", job_id="b", created_at=now),
                PostModel(id=3, user_id=USER, post_text="давно", job_id="c", created_at=now - timedelta(days=3)),
                PostModel(id=4, user_id=USER, post_text="на проверке"),
                PostModel(id=6, user_id=USER, post_text="20 минут назад", job_id="e",
                          created_at=now - timedelta(minutes=20)),
                PostModel(id=5, user_id=2, post_text="заблокирован", job_id="d", created_at=now)])
            await session.commit()
        await action_orm.add_to_blacklist(2)
        await other.restore_publications()
        await other.restore_publications()
        assert (await orm_posts.get_post(1)).status == "published"
        assert await orm_publications.due_posts() == [2]
        await other.publish_due_posts()
        # старые невышедшие вакансии остаются как были: без публикации, возврата и сообщений
        assert len(env.bot.to(CHANNEL)) == 1 and len(env.bot.to(USER)) == 1 and await env.balance() == 5
        for post_id, job_id in ((3, "c"), (6, "e")):
            post = await orm_posts.get_post(post_id)
            assert (post.status, post.message_id, post.job_id) == ("pending", None, job_id)
    scenario(check)


# ---------- сбои публикации

def test_angle_bracket_is_published(scenario):
    async def check(env):
        await env.send_ready("Возраст <30 & опыт >1 года")
        assert env.moderated == "Возраст <30 & опыт >1 года"
        await env.make_due()
        await other.publish_due_posts()
        assert "Возраст &lt;30 &amp; опыт &gt;1 года" in env.bot.to(CHANNEL)[0]
    scenario(check)


def test_rejected_by_telegram_is_refunded(scenario):
    async def check(env):
        env.bot.fail = lambda chat, text: bad_request("<b>плохо</b>") if chat == CHANNEL else None
        await env.send_ready("вакансия")
        await env.make_due()
        await other.publish_due_posts()
        assert await env.balance() == 5
        assert (await orm_posts.get_post(1)).status == "canceled"
        assert "возвращена на ваш баланс" in env.bot.to(USER)[-1]
        assert "&lt;b&gt;плохо" in env.bot.to(ADMIN)[-1]
    scenario(check)


def test_network_failure_is_retried(scenario):
    async def check(env):
        env.bot.fail = lambda chat, text: TelegramNetworkError(method=None, message="timeout") if chat == CHANNEL else None
        await env.send_ready("вакансия")
        await env.make_due()
        await other.publish_due_posts()
        assert await env.balance() == 4 and await orm_publications.due_posts() == []
        env.bot.fail = lambda chat, text: None
        await env.make_due()
        await other.publish_due_posts()
        assert len(env.bot.to(CHANNEL)) == 1

        env.bot.fail = lambda chat, text: TelegramNetworkError(method=None, message="timeout") if chat == CHANNEL else None
        await env.send_ready("вторая")
        for _ in range(other.MAX_PUBLISH_ATTEMPTS):
            await env.make_due()
            await other.publish_due_posts()
        assert (await orm_posts.get_post(2)).status == "canceled" and await env.balance() == 4
    scenario(check)


def test_unreachable_user_and_admin_do_not_break(scenario):
    async def check(env):
        env.bot.fail = lambda chat, text: TelegramForbiddenError(method=None, message="blocked") if chat != CHANNEL else None
        await env.send_ready("вакансия")
        await env.make_due()
        await other.publish_due_posts()
        assert (await orm_posts.get_post(1)).status == "published" and await env.balance() == 4
    scenario(check)


# ---------- отправка из чата

def test_double_tap_sends_one(scenario):
    async def check(env):
        await env.state().set_state(NewPost.pending_confirmation)
        await env.state().update_data(post_text="<b>Вакансия</b>")
        await asyncio.gather(*[new_post_handlers.awaiting_pending_confirmation(env.message("✅ Подтвердить"), env.state())
                               for _ in range(3)])
        assert await env.scalar(select(func.count(PostModel.id))) == 1
        assert await env.balance() == 4
    scenario(check)


def test_old_draft_does_not_replace_new_text(scenario):
    async def check(env):
        env.verdict = "нет контакта"
        await env.send_ready("старая")
        env.verdict = "pass"
        await env.send_ready("новая")
        assert (await orm_posts.get_post(1)).post_text == "новая"
    scenario(check)


def test_contact_choice(scenario):
    async def check(env):
        env.verdict = "нет контакта"
        await env.send_ready("Грузчик")
        assert await env.balance() == 5
        env.verdict = "pass"
        await asyncio.gather(*[user_handlers.contact_add_username(env.callback("contactAddUsername", USER), env.state())
                               for _ in range(3)])
        assert await env.scalar(select(func.count(PostModel.id))) == 1
        assert "@boss" in (await orm_posts.get_post(1)).post_text
    scenario(check)


def test_constructor_escapes_and_limits(scenario):
    async def check(env):
        fields = dict(place="СПб", company_name="A&B", datatime="сразу", job_title="Грузчик",
                      work_schedule="5/2", task="до <15 кг", payment="3000")
        await env.state().update_data(**fields)
        message = env.message("@boss")
        await new_post_handlers.awaiting_contacts(message, env.state())
        text = (await env.state().get_data())["post_text"]
        assert "A&amp;B" in text and "до &lt;15 кг" in text and "<b>Локация:</b>" in text

        await env.state().update_data(**{**fields, "task": "я" * 4000})
        message = env.message("@boss")
        await new_post_handlers.awaiting_contacts(message, env.state())
        assert "слишком длинной" in message.answers[-1]
    scenario(check)


def test_long_ready_post_is_not_charged(scenario):
    async def check(env):
        message = await env.send_ready("я" * 3701)
        assert "слишком длинная" in message.answers[-1] and await env.balance() == 5
        await env.send_ready("я" * 3700)
        await env.make_due()
        await other.publish_due_posts()
        assert all(len(text) <= 4096 for _, text in env.bot.sent) and len(env.bot.to(CHANNEL)) == 1
    scenario(check)


def test_verified_is_published_at_once(scenario):
    async def check(env):
        await orm_verified.verify(USER)
        await env.send_ready("вакансия")
        assert len(env.bot.to(CHANNEL)) == 1 and "Проверенный работодатель" in env.bot.to(CHANNEL)[0]
        await env.make_due()
        await other.publish_due_posts()
        assert len(env.bot.to(CHANNEL)) == 1 and await env.balance() == 4
    scenario(check)


# ---------- решения администраторов

def test_admin_cancel(scenario):
    async def check(env):
        await env.send_ready("вакансия")
        callbacks = [env.callback("postingCancel_1") for _ in range(3)]
        await asyncio.gather(*[vacancy_management.cancel_posting(c, env.state(ADMIN)) for c in callbacks])
        await env.make_due()
        await other.publish_due_posts()
        assert env.bot.to(CHANNEL) == [] and await env.balance() == 5
        assert (await orm_posts.get_post(1)).status == "deactivate"
    scenario(check)


def test_manual_review(scenario):
    async def check(env):
        env.verdict = "нет оплаты"
        await env.send_ready("первая")
        await env.send_ready("вторая")
        assert await env.balance() == 3

        await asyncio.gather(*[vacancy_management.confirm_post(env.callback("adminConfirm_1"), env.state(ADMIN))
                               for _ in range(3)])
        assert len(env.bot.to(CHANNEL)) == 1

        await vacancy_management.delete_post(env.callback("adminDelete_2"), env.state(ADMIN))
        assert await env.balance() == 4             # вернулась до того, как админ написал причину
        await vacancy_management.cancel_post(env.message("оплата <1000", ADMIN), env.state(ADMIN))
        assert "оплата &lt;1000" in env.bot.to(USER)[-1] and await env.balance() == 4
        assert (await orm_posts.get_post(2)).status == "canceled"
    scenario(check)


def test_cancel_and_block(scenario):
    async def check(env):
        await env.send_ready("ждёт")
        await vacancy_management.cancel_posting_and_block(env.callback("cancelAndBlock_1"), env.state(ADMIN))
        await env.make_due()
        await other.restore_publications()
        await other.publish_due_posts()
        assert env.bot.to(CHANNEL) == [] and await env.balance() == 4

        await env.send_ready("вышла")
        await env.make_due()
        await other.publish_due_posts()
        message_id = (await orm_posts.get_post(2)).message_id
        await vacancy_management.cancel_posting_and_block(env.callback("cancelAndBlock_2"), env.state(ADMIN))
        assert env.bot.deleted == [message_id]
    scenario(check)


# ---------- оплата

def pay(monkeypatch, payment=None, error=None):
    def find_one(payment_id):
        if error:
            raise error
        return SimpleNamespace(json=lambda: json.dumps(payment))
    monkeypatch.setattr(web, "Payment", SimpleNamespace(find_one=find_one))


def notification(event="payment.succeeded", payment_id="p1"):
    async def body():
        return {"event": event, "object": {"id": payment_id, "metadata": {"user_id": "1", "service_id": "1"}}}
    return SimpleNamespace(json=body)


def yookassa_payment(service_id, status="succeeded"):
    return {"id": "p1", "status": status, "amount": {"value": "500.00", "currency": "RUB"},
            "created_at": "2026-12-26T10:00:00.000Z",
            "metadata": {"user_id": str(USER), "service_id": str(service_id)}}


async def add_services(env):
    async with env.sessions() as session:
        session.add_all([ServiceModel(id=1, service_name="Пакет", service_price=500, quan=10),
                         ServiceModel(id=2, service_name=VERIFIED_SERVICE_NAME, service_price=150, quan=0)])
        await session.commit()


def test_payment_is_credited_once(scenario, monkeypatch):
    async def check(env):
        await add_services(env)
        pay(monkeypatch, yookassa_payment(1))
        await asyncio.gather(*[web.payment_complete(notification()) for _ in range(5)])
        assert await env.balance() == 15
        assert await env.scalar(select(func.count(OrdersModel.id))) == 1
        assert len(env.bot.to(USER)) == 1
    scenario(check)


def test_forged_payment_is_rejected(scenario, monkeypatch):
    async def check(env):
        await add_services(env)
        pay(monkeypatch, error=web.NotFoundError({"type": "error", "code": "not_found"}))
        assert await web.payment_complete(notification()) == {"error": "payment not found"}
        pay(monkeypatch, yookassa_payment(1, status="pending"))
        assert await web.payment_complete(notification()) == {"error": "status mismatch"}
        assert await env.balance() == 5
    scenario(check)


def test_payment_failures_are_retried_by_yookassa(scenario, monkeypatch):
    async def check(env):
        await add_services(env)
        pay(monkeypatch, error=ConnectionError())
        assert (await web.payment_complete(notification())).status_code == 503
        pay(monkeypatch, yookassa_payment(99))       # услуги нет в базе
        assert (await web.payment_complete(notification())).status_code == 503
        assert await env.balance() == 5
        pay(monkeypatch, yookassa_payment(1))
        env.bot.fail = lambda chat, text: TelegramForbiddenError(method=None, message="blocked")
        assert await web.payment_complete(notification()) == {"status": "ok"}
        assert await env.balance() == 15
    scenario(check)


def test_verified_mark_purchase(scenario, monkeypatch):
    async def check(env):
        await add_services(env)
        pay(monkeypatch, yookassa_payment(2))
        await web.payment_complete(notification())
        assert await orm_verified.is_verified(USER) and await env.balance() == 5
    scenario(check)
