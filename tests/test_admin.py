"""
Проверки админки на сайте: вход, действия, рассылка, статистика.
Запуск: python -m pytest tests/test_admin.py --noconftest
"""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select, update

from test_publication_core import ADMIN, USER, bad_request, run, web  # задаёт и переменные окружения
import handlers.admin_handlers as admin_handlers
import utils.admin_actions as admin_actions
import web_server.admin as admin
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from database.base_model import (AdminLoginModel, AdminModel, AdminSessionModel, BroadcastModel,
                                 OrdersModel, PostModel, ServiceModel, UserModel)
from database.crud.analytics_management import MOSCOW, build_stats, server_time, utc_time
from database.crud.verified_management import VERIFIED_SERVICE_NAME
from utils.config import orm_admin, orm_publications, orm_verified

OTHER = 2


class Site:
    def __init__(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app), base_url="https://test")

    async def enter(self, admin_id=ADMIN):
        token = await orm_admin.create_login(admin_id)
        return (await self.client.post("/admin/api/login", json={"token": token})).status_code

    async def get(self, path):
        response = await self.client.get(f"/admin/api/{path}")
        return response.status_code, response.json()

    async def post(self, path, body=None):
        response = await self.client.post(f"/admin/api/{path}", json=body or {})
        return response.status_code, response.json()


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    def start(function, enter=True):
        async def check(env):
            monkeypatch.setattr(orm_admin, "session_factory", env.sessions)
            monkeypatch.setattr(admin, "bot", env.bot)
            monkeypatch.setattr(admin_actions, "bot", env.bot)
            for name in ("BROADCAST_PAUSE", "RETRY_PAUSE"):
                monkeypatch.setattr(admin_actions, name, 0)
            await add(env, UserModel(id=OTHER, username="Other_Name"), UserModel(id=ADMIN, username="admin"))
            site = Site()
            async with site.client:
                if enter:
                    assert await site.enter() == 200
                await function(env, site)
        run(tmp_path, monkeypatch, check)
    return start


async def add(env, *rows):
    async with env.sessions() as session:
        session.add_all(rows)
        await session.commit()


async def finish_tasks():
    while admin_actions._tasks:
        await asyncio.gather(*admin_actions._tasks)


def code(answer):
    return answer[0], answer[1]["detail"]["code"]


# ---------- вход

def test_every_api_route_needs_login(scenario):
    async def check(env, site):
        paths = [(method, route.path) for route in web.app.routes if route.path.startswith("/admin/api")
                 for method in route.methods]
        assert len(paths) > 10
        for method, path in paths:
            if path.endswith(("/login", "/logout")):
                continue
            path = path.replace("{user_id}", "1").replace("{broadcast_id}", "1").replace("{action}", "ban")
            for cookies in ({}, {"admin_session": "x" * 43}):
                response = await site.client.request(method, path, json={}, headers={
                    "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())})
                assert response.status_code == 401, (method, path)
    scenario(check, enter=False)


def test_login_link_works_once_and_expires(scenario):
    async def check(env, site):
        token = await orm_admin.create_login(ADMIN)
        answers = await asyncio.gather(*[
            site.client.post("/admin/api/login", json={"token": token}) for _ in range(5)])
        assert sorted(answer.status_code for answer in answers) == [200, 401, 401, 401, 401]
        cookie = next(a for a in answers if a.status_code == 200).headers["set-cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/admin"):
            assert flag in cookie
        assert (await site.get("blacklist"))[0] == 200

        old, new = await orm_admin.create_login(ADMIN), await orm_admin.create_login(ADMIN)
        assert await orm_admin.login(old) is None      # новая ссылка отменяет прошлую
        async with env.sessions() as session:
            await session.execute(update(AdminLoginModel).values(expires_at=datetime(2020, 1, 1)))
            await session.commit()
        assert await orm_admin.login(new) is None
        # в базе нет самих ключей
        assert await env.scalar(select(AdminSessionModel.token_hash)) not in cookie
    scenario(check, enter=False)


def test_access_ends_with_logout_expiry_or_admin_removal(scenario):
    async def check(env, site):
        await site.post("logout")
        assert (await site.get("blacklist"))[0] == 401

        await site.enter()
        async with env.sessions() as session:
            await session.execute(update(AdminSessionModel).values(expires_at=datetime(2020, 1, 1)))
            await session.commit()
        assert (await site.get("blacklist"))[0] == 401

        await site.enter()
        async with env.sessions() as session:
            await session.delete(await session.get(AdminModel, ADMIN))
            await session.commit()
        assert (await site.get("blacklist"))[0] == 401
    scenario(check)


def test_bot_sends_link_only_to_admins(scenario):
    async def check(env, site):
        def message(user_id, chat="private"):
            return SimpleNamespace(chat=SimpleNamespace(type=chat), from_user=SimpleNamespace(id=user_id))
        is_admin = admin_handlers.IsAdmin()
        assert await is_admin(message(ADMIN))
        assert not await is_admin(message(USER))
        assert not await is_admin(message(ADMIN, "group"))

        sent = {}

        async def answer(text, reply_markup):
            sent["url"] = reply_markup.inline_keyboard[0][0].url
        await admin_handlers.send_login_link(SimpleNamespace(from_user=SimpleNamespace(id=ADMIN), answer=answer))
        address, token = sent["url"].split("#login=")
        assert address == "https://spbworkbot.ru/admin/"
        assert (await site.post("login", {"token": token}))[0] == 200
    scenario(check, enter=False)


def test_pages(scenario):
    async def check(env, site):
        for name in ("", "admin.css", "admin.js"):
            response = await site.client.get(f"/admin/{name}")
            assert response.status_code == 200 and "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert (await site.client.get("/admin/index.html")).status_code == 404
        assert (await site.client.get("/admin/..%2Fadmin.py")).status_code == 404
    scenario(check, enter=False)


# ---------- пользователи

def test_search(scenario):
    async def check(env, site):
        async def ids(query):
            return [user["id"] for user in (await site.get(f"users?q={query}"))[1]["users"]]
        assert await ids("@other") == [OTHER]
        assert await ids("OTHER_NAME") == [OTHER]
        assert await ids("2") == [OTHER]
        assert await ids("%25") == [] and await ids("_") == [OTHER]      # знаки поиска SQL — обычные символы
        assert await ids("%20") == []
    scenario(check)


def test_balance(scenario):
    async def check(env, site):
        status, body = await site.post(f"users/{USER}/balance", {"change": 3})
        assert status == 200 and body["user"]["balance"] == 8 and body["notified"]
        assert "добавил" in env.bot.to(USER)[-1] and "3" in env.bot.to(USER)[-1]
        status, body = await site.post(f"users/{USER}/balance", {"change": -8})
        assert body["user"]["balance"] == 0 and "убавил" in env.bot.to(USER)[-1]
        assert code(await site.post(f"users/{USER}/balance", {"change": -1})) == (409, "low_balance")
        assert (await site.post(f"users/{USER}/balance", {"change": 0}))[0] == 422
        assert (await site.post(f"users/{USER}/balance", {"change": 5000}))[0] == 422
        assert code(await site.post("users/777/balance", {"change": 1})) == (404, "not_found")

        # пользователь заблокировал бота: баланс меняется, админ узнаёт, что сообщение не дошло
        env.bot.fail = lambda chat, text: TelegramForbiddenError(method=None, message="blocked")
        status, body = await site.post(f"users/{USER}/balance", {"change": 2})
        assert status == 200 and body["user"]["balance"] == 2 and body["notified"] is False
    scenario(check)


def test_blacklist_and_mark(scenario):
    async def check(env, site):
        for _ in range(2):
            status, body = await site.post(f"users/{USER}/ban")
            assert status == 200 and body["user"]["blocked"]
        assert len(env.bot.to(USER)) == 1      # повторное нажатие второй раз не пишет
        assert [user["id"] for user in (await site.get("blacklist"))[1]["users"]] == [USER]
        assert not (await site.post(f"users/{USER}/unban"))[1]["user"]["blocked"]
        assert (await site.get("blacklist"))[1]["total"] == 0
        assert code(await site.post(f"users/{ADMIN}/ban")) == (409, "is_admin")

        assert (await site.post(f"users/{USER}/verify"))[1]["user"]["verified_since"]
        assert await orm_verified.is_verified(USER)
        users = (await site.get("verified"))[1]["users"]
        assert (users[0]["id"], users[0]["bought"]) == (USER, False)
        assert (await site.post(f"users/{USER}/unverify"))[1]["user"]["verified_since"] is None
        assert (await site.post(f"users/{USER}/drop"))[0] == 422
    scenario(check)


def test_regulars(scenario):
    async def check(env, site):
        long_ago = datetime.now() - timedelta(days=200)
        await add(env, *[PostModel(user_id=USER, post_text="x", message_id=i, status="published",
                                   created_at=long_ago + timedelta(days=95 * i)) for i in range(1, 3)],
                  PostModel(user_id=USER, post_text="x", message_id=3, status="published", created_at=long_ago))
        assert [user["id"] for user in (await site.get("regulars"))[1]["users"]] == [USER]
        assert (await site.get("regulars?posts=4"))[1]["users"] == []
        assert (await site.get("regulars?days=0"))[0] == 422
        assert (await site.post("regulars/verify", {"ids": [USER, USER, 777]}))[1] == {"granted": 1}
        assert (await site.get("regulars"))[1]["users"] == []
    scenario(check)


def test_card_shows_posts(scenario):
    async def check(env, site):
        await orm_publications.submit(USER, "boss", "Грузчик &lt;ночь&gt;\n3000", None)
        card = (await site.get(f"users/{USER}"))[1]
        assert (card["username"], card["balance"], card["published"]) == ("boss", 4, 0)
        assert (card["posts"][0]["title"], card["posts"][0]["state"]) == ("Грузчик <ночь>", "review")
    scenario(check)


# ---------- рассылка

def test_broadcast_reaches_everyone_once(scenario):
    async def check(env, site):
        await add(env, *[UserModel(id=i) for i in range(10, 20)])
        env.bot.fail = lambda chat, text: TelegramForbiddenError(method=None, message="blocked") if chat == 15 else None
        assert (await site.get("broadcasts"))[1]["recipients"] == 12
        answers = await asyncio.gather(*[site.post("broadcasts", {"text": "Привет"}) for _ in range(3)])
        assert sorted(status for status, _ in answers) == [200, 409, 409]
        await finish_tasks()
        assert sorted(chat for chat, _ in env.bot.sent) == [USER, OTHER, *[i for i in range(10, 20) if i != 15]]
        job = (await site.get("broadcasts"))[1]["broadcasts"][0]
        assert (job["status"], job["sent"], job["blocked"], job["total"]) == ("done", 11, 1, 12)
    scenario(check)


def test_broadcast_stop_and_continue(scenario):
    async def check(env, site):
        await add(env, *[UserModel(id=i) for i in range(10, 20)])
        gate = asyncio.Event()
        original = env.bot.send_message

        async def send_message(chat_id, text, **kwargs):
            if chat_id == 12:
                gate.set()
                await asyncio.sleep(0.05)
            return await original(chat_id, text, **kwargs)
        env.bot.send_message = send_message

        broadcast_id = (await site.post("broadcasts", {"text": "Привет"}))[1]["broadcasts"][0]["id"]
        await gate.wait()
        assert (await site.post(f"broadcasts/{broadcast_id}/stop"))[1]["broadcasts"][0]["status"] == "stopped"
        await finish_tasks()
        assert env.bot.sent[-1][0] == 12
        assert (await site.get("broadcasts"))[1]["broadcasts"][0]["status"] == "stopped"
        assert (await site.post(f"broadcasts/{broadcast_id}/continue"))[0] == 200
        assert (await site.post(f"broadcasts/{broadcast_id}/continue"))[0] == 409
        await finish_tasks()
        chats = [chat for chat, _ in env.bot.sent]
        assert len(chats) == len(set(chats)) == 12
        assert await env.scalar(select(BroadcastModel.status)) == "done"
    scenario(check)


def test_broadcast_resumes_after_restart(scenario):
    async def check(env, site):
        await add(env, BroadcastModel(admin_id=ADMIN, text="Привет", total=2, last_user_id=USER, sent=1))
        await admin_actions.resume_broadcasts()
        await finish_tasks()
        assert [chat for chat, _ in env.bot.sent] == [OTHER]
        assert await env.scalar(select(BroadcastModel.status)) == "done"
    scenario(check)


def test_broadcast_failures(scenario):
    async def check(env, site):
        errors = [TelegramRetryAfter(method=None, message="", retry_after=-1), TelegramNetworkError(method=None, message="x")]
        env.bot.fail = lambda chat, text: errors.pop() if errors else None
        await site.post("broadcasts", {"text": "Привет"})
        await finish_tasks()
        assert await env.scalar(select(BroadcastModel.sent)) == 2      # временные сбои не теряют получателей

        # ошибка в разметке: видна в проверке, а рассылка не тратит время на всех
        env.bot.fail = lambda chat, text: bad_request()
        assert code(await site.post("broadcasts/preview", {"text": "<b>"})) == (422, "bad_text")
        await site.post("broadcasts", {"text": "<b>"})
        await finish_tasks()
        assert (await site.get("broadcasts"))[1]["broadcasts"][0]["status"] == "failed"
        env.bot.fail = lambda chat, text: None
        await site.post("broadcasts/preview", {"text": "Проба"})
        assert env.bot.to(ADMIN) == ["Проба"]
    scenario(check)


# ---------- статистика

NOW = datetime(2026, 12, 28, 15, tzinfo=MOSCOW)


def moscow(month, day, hour=12, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=MOSCOW)


async def seed(env):
    async with env.sessions() as session:
        await session.execute(update(UserModel).values(created_at=datetime(2026, 11, 1)))
        await session.execute(update(UserModel).where(UserModel.id == OTHER).values(
            created_at=server_time(moscow(12, 28, 0, 30))))
        await session.commit()

    def post(user_id, day, status="published", message_id=None, hour=12):
        return PostModel(user_id=user_id, post_text="x", status=status, message_id=message_id,
                         created_at=server_time(moscow(12, day, hour)))
    paid = dict(status="payment.succeeded")
    await add(env,
              post(USER, 20, message_id=1), post(USER, 22, message_id=2), post(USER, 27, "deactivate", 3),
              post(OTHER, 28, message_id=4), post(OTHER, 28, "canceled", hour=13), post(OTHER, 28, "deactivate", hour=14),
              post(OTHER, 21, message_id=5, hour=16),      # прошлый период, но позже текущего часа
              ServiceModel(id=1, service_name="10 публикаций", service_price=500, quan=10),
              ServiceModel(id=2, service_name=VERIFIED_SERVICE_NAME, service_price=150, quan=0),
              # 00:30 по Москве 28-го — это 27-е по UTC; платёж записан три раза
              *[OrdersModel(user_id=USER, order_uuid=11, payment_method=1, order_amount=500,
                            created_at=utc_time(moscow(12, 28, 0, 30)), **paid) for _ in range(3)],
              OrdersModel(user_id=OTHER, order_uuid=12, payment_method=2, order_amount=150,
                          created_at=utc_time(moscow(12, 25)), **paid),
              OrdersModel(user_id=OTHER, order_uuid=13, payment_method=2, order_amount=150,
                          created_at=utc_time(moscow(12, 25)), status="pending"),
              OrdersModel(user_id=USER, order_uuid=14, payment_method=1, order_amount=500,
                          created_at=utc_time(moscow(12, 16)), **paid))


def test_stats_numbers(scenario):
    async def check(env, site):
        await seed(env)
        stats = await build_stats(7, NOW, env.sessions)
        assert (stats["from"], stats["to"], len(stats["steps"])) == ("2026-12-22", "2026-12-28", 7)
        assert stats["totals"] == {"users": 1, "published": 3, "employers": 2, "revenue": 650}
        assert stats["published"] == [1, 0, 0, 0, 0, 1, 1]
        assert stats["not_published"] == [0, 0, 0, 0, 0, 0, 2]
        assert stats["revenue"] == [0, 0, 0, 150, 0, 0, 500]
        assert stats["users"] == [0, 0, 0, 0, 0, 0, 1]
        assert stats["outcomes"] == {"published": 3, "rejected": 1, "cancelled": 1}
        assert [(s["count"], s["amount"]) for s in stats["services"]] == [(1, 500), (1, 150)]
        assert (stats["payments"], stats["payers"]) == (2, 2)
        assert stats["before"]["revenue"] == 500
        assert stats["top"][0] == {"id": USER, "username": "boss", "published": 2}
        for days, steps in ((30, 30), (90, 14), (365, 13)):
            stats = await build_stats(days, NOW, env.sessions)
            assert len(stats["steps"]) == steps
            for name in ("users", "published", "revenue"):
                assert sum(stats[name]) == stats["totals"][name]
    scenario(check)


def test_stats_previous_period_and_wrong_dates(scenario):
    async def check(env, site):
        await seed(env)
        # у двух пользователей одна дата до микросекунды: след старой ошибки, точные даты начались позже
        stats = await build_stats(7, NOW, env.sessions)
        assert stats["exact_since"] is None and stats["before"]["published"] is None
        async with env.sessions() as session:
            await session.execute(update(UserModel).where(UserModel.id == ADMIN).values(created_at=datetime(2026, 10, 1)))
            await session.commit()
        stats = await build_stats(7, NOW, env.sessions)
        # прошлые 7 дней считаются до того же часа: вакансия 21-го в 16:00 не входит
        assert stats["before"] == {"users": 0, "published": 1, "employers": 1, "revenue": 500}
    scenario(check)


def test_stats_api_on_empty_and_bad_period(scenario):
    async def check(env, site):
        for days in ("7", "30", "90", "365"):
            status, body = await site.get(f"stats?days={days}")
            assert status == 200 and body["totals"]["revenue"] == 0
        assert (await site.get("stats?days=5"))[0] == 422
    scenario(check)
