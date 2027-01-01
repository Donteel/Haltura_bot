"""
Проверки API мини-приложения.
Запуск: python -m pytest tests/test_miniapp.py --noconftest
"""
import asyncio
import hashlib
import hmac
import json
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlencode

import httpx
import pytest
from sqlalchemy import func, select, update

from test_publication_core import (ADMIN, USER, bad_request, run, web)  # задаёт и переменные окружения
import web_server.miniapp as miniapp
import web_server.payments as payments
import web_server.telegram_script as telegram_script
from aiogram.exceptions import TelegramNetworkError
from database.base_model import AppRequestModel, PostModel, UserModel
from database.crud.verified_management import VERIFIED_SERVICE_NAME
from utils.config import action_orm, orm_publications, orm_services, orm_verified
from utils.miniapp_button import setup_miniapp_button
import utils.miniapp_button as miniapp_button
from utils.other import publish_due_posts
from utils.vacancy_service import build_post_text, post_title

STRANGER = 2
FORM = {"job_title": "Грузчик <ночь> & день", "place": "СПб, Парнас", "company_name": "Склад", "datatime": "Немедленно",
        "payment": "3 500 ₽ за смену", "work_schedule": "с 9 до 18", "task": "Разгрузка", "contacts": "@boss"}


def init_data(user_id=USER, username="boss", token="42:TEST", age=0):
    user = {"id": user_id, "first_name": "Имя", **({"username": username} if username else {})}
    data = {"auth_date": str(int(time.time()) - age), "query_id": "q", "user": json.dumps(user)}
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    return urlencode({**data, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


class Api:
    def __init__(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app), base_url="http://test")

    async def call(self, path, body=None, auth=None, **who):
        headers = {"Authorization": f"tma {auth if auth is not None else init_data(**who)}"}
        if body is None:
            response = await self.client.get(f"/app/api/{path}", headers=headers)
        else:
            response = await self.client.post(f"/app/api/{path}", headers=headers, json=body)
        return response.status_code, response.json()

    async def send(self, key=None, form=None, **extra):
        who = {name: extra.pop(name) for name in ("user_id", "username") if name in extra}
        return await self.call("posts", {"key": key or str(uuid.uuid4()), "form": {**FORM, **(form or {})}, **extra}, **who)


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    def start(function):
        async def check(env):
            env.subscribed = True

            async def check_member_status(bot, group_id, user_id):
                if isinstance(env.subscribed, Exception):
                    raise env.subscribed
                return env.subscribed

            async def edit_message_text(text, chat_id, message_id):
                if error := env.bot.fail(chat_id, text):
                    raise error
                env.bot.sent.append((chat_id, text))
            env.bot.edit_message_text = edit_message_text
            monkeypatch.setattr(miniapp, "bot", env.bot)
            monkeypatch.setattr(miniapp, "check_member_status", check_member_status)
            monkeypatch.setattr(miniapp, "MINIAPP_ACCESS", "all")
            miniapp._submits.clear()
            miniapp._payments.clear()
            api = Api()
            async with api.client:
                await function(env, api)
        run(tmp_path, monkeypatch, check)
    return start


# ---------- вход

def test_only_signed_fresh_data_is_accepted(scenario):
    async def check(env, api):
        assert (await api.call("me"))[0] == 200
        forged = init_data().replace("boss", "evil")
        for auth in ("", "abc", forged, init_data(token="42:OTHER"), init_data(age=25 * 3600)):
            assert (await api.call("me", auth=auth))[0] == 401
        assert (await api.client.get("/app/api/me")).status_code == 401
    scenario(check)


def test_access_modes(scenario, monkeypatch):
    async def check(env, api):
        for mode, user_status, admin_status in (("off", 403, 403), ("admins", 403, 200), ("all", 200, 200), ("?", 403, 403)):
            monkeypatch.setattr(miniapp, "MINIAPP_ACCESS", mode)
            assert (await api.call("me"))[0] == user_status
            assert (await api.call("me", user_id=ADMIN))[0] == admin_status
    scenario(check)


def test_subscription_and_telegram_failure(scenario):
    async def check(env, api):
        env.subscribed = False
        status, body = await api.call("me")
        assert status == 403 and body["detail"]["code"] == "subscribe" and body["detail"]["link"]
        env.subscribed = TelegramNetworkError(method=None, message="timeout")
        assert (await api.call("me"))[0] == 503
    scenario(check)


def test_new_user_gets_starter_posts_once(scenario):
    async def check(env, api):
        for _ in range(2):
            status, body = await api.call("me", user_id=STRANGER, username="new")
            assert (status, body["balance"], body["posts"]) == (200, 5, [])
        assert await env.scalar(select(UserModel.username).where(UserModel.id == STRANGER)) == "new"
    scenario(check)


# ---------- отправка

def test_vacancy_from_app_is_published_by_bot(scenario):
    async def check(env, api):
        status, body = await api.send()
        assert status == 200 and body["status"] == "done" and body["balance"] == 4
        post = body["post"]
        assert post["state"] == "waiting" and 290 <= post["seconds_left"] <= 300
        assert post["title"] == "Грузчик <ночь> & день"
        assert "<ночь> & день" in env.moderated
        await env.make_due()
        await publish_due_posts()
        assert "&lt;ночь&gt; &amp; день" in env.bot.to(-100)[0]
        assert (await api.call(f"posts/{post['id']}"))[1]["state"] == "published"
    scenario(check)


def test_same_key_never_creates_second_vacancy(scenario):
    async def check(env, api):
        key = str(uuid.uuid4())
        answers = await asyncio.gather(*[api.send(key) for _ in range(5)])
        assert {status for status, _ in answers} == {200}
        assert [body["status"] for _, body in answers].count("done") >= 1
        repeat = (await api.send(key))[1]
        assert repeat["status"] == "done" and repeat["balance"] == 4
        assert await env.scalar(select(func.count(PostModel.id))) == 1
    scenario(check)


def test_interrupted_request_can_be_repeated(scenario):
    async def check(env, api):
        key = str(uuid.uuid4())
        old, _ = await orm_publications.begin_request(USER, key)
        assert (await api.send(key))[1] == {"status": "processing"}
        async with env.sessions() as session:
            await session.execute(update(AppRequestModel).values(
                started_at=AppRequestModel.started_at - timedelta(minutes=5)))
            await session.commit()
        assert (await api.send(key))[1]["status"] == "done"
        # первый обработчик очнулся поздно: списания и вакансии не будет
        with pytest.raises(RuntimeError):
            await orm_publications.submit(USER, "boss", "x", None, request_id=old)
        assert await env.balance() == 4
        assert await env.scalar(select(func.count(PostModel.id))) == 1
    scenario(check)


def test_moderation_failure_keeps_key_and_balance(scenario, monkeypatch):
    async def check(env, api):
        async def broken(text):
            raise TimeoutError
        key, works = str(uuid.uuid4()), miniapp.moderate
        monkeypatch.setattr(miniapp, "moderate", broken)
        with pytest.raises(TimeoutError):
            await api.send(key)
        assert await env.balance() == 5
        monkeypatch.setattr(miniapp, "moderate", works)
        assert (await api.send(key))[1]["status"] == "done"
    scenario(check)


def test_missing_contact_then_manual_review(scenario):
    async def check(env, api):
        env.verdict = "Нет контактов"
        key = str(uuid.uuid4())
        assert (await api.send(key))[1] == {"status": "needs_contact"}
        assert await env.balance() == 5
        body = (await api.send(key, manual_review=True))[1]
        assert body["post"]["state"] == "review" and body["balance"] == 4
        assert env.bot.to(ADMIN)
        await orm_publications.set_reason(body["post"]["id"], "Нет оплаты")
        await orm_publications.reject(body["post"]["id"])
        post = (await api.call(f"posts/{body['post']['id']}"))[1]
        assert (post["state"], post["reason"]) == ("rejected", "Нет оплаты")
        assert await env.balance() == 5
    scenario(check)


def test_hidden_username_and_rejected_go_to_review(scenario):
    async def check(env, api):
        assert (await api.send(username=None))[1]["post"]["state"] == "review"
        env.verdict = "Подозрительная оплата"
        assert (await api.send())[1]["post"]["state"] == "review"
    scenario(check)


def test_verified_employer_is_published_at_once(scenario):
    async def check(env, api):
        await orm_verified.verify(USER)
        body = (await api.send())[1]
        assert body["post"]["state"] == "published"
        assert len(env.bot.to(-100)) == 1
    scenario(check)


def test_bad_forms_and_limits(scenario):
    async def check(env, api):
        assert (await api.send(form={"job_title": "   "}))[0] == 422
        assert (await api.send(form={"task": "я" * 2501}))[0] == 422
        assert (await api.send(key="x"))[0] == 422
        for _ in range(5):
            assert (await api.send())[0] == 200
        status, body = await api.send()
        assert status == 402 and body["detail"]["code"] == "no_balance"
        for _ in range(4):
            await api.send()
        assert (await api.send())[0] == 429
        assert await env.scalar(select(func.count(PostModel.id))) == 5
    scenario(check)


def test_ready_text(scenario):
    async def check(env, api):
        async def send(**body):
            return await api.call("posts", {"key": str(uuid.uuid4()), **body})
        text = "Нужен повар <30 лет & опыт\n\n3000 ₽, @boss"
        status, body = await send(text=f"  {text}\n")
        assert status == 200 and body["balance"] == 4
        assert (body["post"]["title"], body["post"]["text"]) == ("Нужен повар <30 лет & опыт", text)
        await env.make_due()
        await publish_due_posts()
        assert "повар &lt;30 лет &amp; опыт" in env.bot.to(-100)[0]

        assert (await send(text="😀" * 1850))[0] == 200
        status, body = await send(text="😀" * 1851)
        assert status == 422 and body["detail"]["code"] == "too_long"
        for wrong in ({}, {"text": "  "}, {"text": text, "form": FORM}):
            assert (await send(**wrong))[0] == 422
        assert await env.balance() == 3
    scenario(check)


# ---------- список и закрытие

def test_list_shows_only_own_posts_with_pages(scenario):
    async def check(env, api):
        await action_orm.change_extra_limit(USER, "plus", 30)
        for i in range(23):
            await orm_publications.submit(USER, "boss", f"вакансия {i}", None)
        first = (await api.call("me"))[1]
        assert len(first["posts"]) == 20 and first["has_more"] and first["posts"][0]["title"] == "вакансия 22"
        second = (await api.call("posts?offset=20"))[1]
        assert len(second["posts"]) == 3 and not second["has_more"]
        own = first["posts"][0]["id"]
        assert (await api.call("me", user_id=STRANGER))[1]["posts"] == []
        assert (await api.call(f"posts/{own}", user_id=STRANGER))[0] == 404
        assert (await api.call(f"posts/{own}/close", {}, user_id=STRANGER))[0] == 404
    scenario(check)


def test_old_lost_posts_are_not_shown_as_review(scenario):
    async def check(env, api):
        async with env.sessions() as session:
            session.add(PostModel(user_id=USER, username="boss", post_text="старая", status="pending"))
            session.add(PostModel(user_id=USER, username="boss", post_text="потерянная", status="pending", job_id="abc"))
            await session.commit()
        assert {post["state"] for post in (await api.call("me"))[1]["posts"]} == {"not_published"}
    scenario(check)


def test_close(scenario):
    async def check(env, api):
        post_id = (await api.send())[1]["post"]["id"]
        assert (await api.call(f"posts/{post_id}/close", {}))[0] == 409
        await env.make_due()
        await publish_due_posts()

        env.bot.fail = lambda chat_id, text: TelegramNetworkError(method=None, message="timeout")
        assert (await api.call(f"posts/{post_id}/close", {}))[0] == 502
        assert (await api.call(f"posts/{post_id}"))[1]["state"] == "published"

        env.bot.fail = lambda chat_id, text: bad_request("Bad Request: message to edit not found")
        assert (await api.call(f"posts/{post_id}/close", {}))[1]["state"] == "closed"
        assert (await api.call(f"posts/{post_id}/close", {}))[1]["state"] == "closed"
    scenario(check)


# ---------- прочее

async def fill_shop():
    """Пакеты в базе вперемешку, как их мог добавить администратор"""
    for name, price, quan in (("20 штук", 1600, 20), (VERIFIED_SERVICE_NAME, 150, 0), ("1 штука", 150, 1), ("5 штук", 599.5, 5)):
        await orm_services.ensure_service(name, price, quan)


def test_shop_shows_packages_and_mark(scenario):
    async def check(env, api):
        assert (await api.call("shop"))[1] == {"packages": [], "verified": None, "email": None}
        await fill_shop()
        shop = (await api.call("shop"))[1]
        assert [(item["quantity"], item["price"], item["saving"]) for item in shop["packages"]] == [
            (1, 150, 0), (5, 599.5, 20), (20, 1600, 47)]
        assert shop["verified"]["price"] == 150 and not shop["verified"]["owned"]
        await orm_verified.verify(USER)
        assert (await api.call("shop"))[1]["verified"]["owned"]
    scenario(check)


def test_payment_from_app_is_credited(scenario, monkeypatch):
    async def check(env, api):
        await fill_shop()
        shop, orders = (await api.call("shop"))[1], []

        def create(order, key):
            orders.append(order)
            return SimpleNamespace(id="p1", confirmation=SimpleNamespace(confirmation_url="https://yookassa.test/p1"))
        monkeypatch.setattr(payments.Payment, "create", create)
        package = shop["packages"][1]
        assert await api.call("payments", {"service_id": package["id"], "email": " a@b.ru "}) == (
            200, {"id": "p1", "url": "https://yookassa.test/p1"})
        assert orders[0]["amount"] == {"value": "599.50", "currency": "RUB"}
        assert orders[0]["metadata"] == {"user_id": USER, "service_id": package["id"]}
        assert orders[0]["receipt"]["customer"]["email"] == "a@b.ru"
        assert (await api.call("payments/p1"))[1] == {"paid": False, "balance": 5}

        paid = {"id": "p1", "status": "succeeded", **{key: orders[0][key] for key in ("amount", "metadata")}}
        monkeypatch.setattr(web.Payment, "find_one", lambda payment_id: SimpleNamespace(json=lambda: json.dumps(paid)))
        for _ in range(2):
            await api.client.post("/payment/yookassa/webhook", json={"event": "payment.succeeded", "object": {"id": "p1"}})
        assert (await api.call("payments/p1"))[1] == {"paid": True, "balance": 10}
        # чужой платёж не виден
        assert not (await api.call("payments/p1", user_id=STRANGER))[1]["paid"]
    scenario(check)


def test_receipt_email_is_remembered(scenario, monkeypatch):
    async def check(env, api):
        await fill_shop()
        monkeypatch.setattr(payments.Payment, "create", lambda order, key: SimpleNamespace(
            id="p1", confirmation=SimpleNamespace(confirmation_url="https://yookassa.test/p1")))
        package = (await api.call("shop"))[1]["packages"][0]["id"]
        for email in ("a@b.ru", "new@b.ru"):
            assert (await api.call("payments", {"service_id": package, "email": email}))[0] == 200
            assert (await api.call("shop"))[1]["email"] == email
        # неверный адрес не заменяет сохранённый, чужой не виден
        await api.call("payments", {"service_id": package, "email": "a@b"})
        assert (await api.call("shop"))[1]["email"] == "new@b.ru"
        assert (await api.call("shop", user_id=STRANGER))[1]["email"] is None
    scenario(check)


def test_payment_refusals(scenario, monkeypatch):
    async def check(env, api):
        await fill_shop()
        shop = (await api.call("shop"))[1]

        def create(order, key):
            raise OSError("нет связи")
        monkeypatch.setattr(payments.Payment, "create", create)

        async def pay(service_id, email="a@b.ru"):
            status, body = await api.call("payments", {"service_id": service_id, "email": email})
            return status, body["detail"]["code"] if isinstance(body["detail"], dict) else None
        package = shop["packages"][0]["id"]
        assert await pay(999) == (404, "no_package")
        assert await pay(package) == (502, "payment")
        for email in ("", "a@b", "a b@c.ru"):
            assert (await pay(package, email))[0] == 422
        await orm_verified.verify(USER)
        assert await pay(shop["verified"]["id"]) == (409, "already_verified")
        for _ in range(7):
            await pay(package)
        assert await pay(package) == (429, "too_often")
    scenario(check)


def test_telegram_script_is_cached_and_survives_failures(scenario, monkeypatch):
    async def check(env, api):
        clock, answers = SimpleNamespace(now=0.0), [OSError("нет связи"), b"v1", OSError("нет связи"), b"v2"]

        async def download():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(telegram_script, "download", download)
        monkeypatch.setattr(telegram_script, "time", SimpleNamespace(monotonic=lambda: clock.now))
        monkeypatch.setattr(telegram_script, "_next_check", float("-inf"))
        monkeypatch.setattr(telegram_script, "_script", None)

        # (сколько прошло секунд, ответ): неудача, повтор через минуту, копия на сутки, старая копия при сбое
        for passed, status, body in ((0, 503, None), (30, 503, None), (31, 200, b"v1"), (3600, 200, b"v1"),
                                     (86400, 200, b"v1"), (61, 200, b"v2")):
            clock.now += passed
            responses = await asyncio.gather(*[api.client.get("/app/telegram-web-app.js") for _ in range(3)])
            assert {response.status_code for response in responses} == {status}
            assert body is None or responses[0].content == body
        assert "telegram.org/js" not in (await api.client.get("/app/")).text
    scenario(check)


def test_only_listed_files_are_public(scenario):
    async def check(env, api):
        for path, status in (("", 200), ("app.js", 200), ("city.png", 200), ("miniapp.py", 404), ("..%2fapp.py", 404)):
            assert (await api.client.get(f"/app/{path}")).status_code == status
        for path in ("/docs", "/openapi.json", "/redoc"):
            assert (await api.client.get(path)).status_code == 404
    scenario(check)


def test_menu_button(scenario, monkeypatch):
    async def check(env, api):
        for access, expected in (("off", {None: "default", ADMIN: "default"}), ("admins", {None: "default", ADMIN: "web_app"}),
                                 ("all", {None: "web_app", ADMIN: "web_app"})):
            seen = {}

            async def set_chat_menu_button(chat_id, menu_button):
                seen[chat_id] = menu_button.type
                assert menu_button.type == "default" or menu_button.text == "Опубликовать"
            monkeypatch.setattr(miniapp_button, "MINIAPP_ACCESS", access)
            monkeypatch.setattr(miniapp_button, "MINIAPP_URL", "https://example.org/app/")
            await setup_miniapp_button(SimpleNamespace(set_chat_menu_button=set_chat_menu_button))
            assert seen == expected
    scenario(check)


def test_title():
    assert post_title(build_post_text(FORM)) == "Грузчик <ночь> & день"
    assert post_title("\n<b>Нужен повар</b>\nПарнас") == "Нужен повар"
