"""
Бот только для уведомлений (BOT_PUBLISHING=off): сообщения проходят через настоящие роутеры.
Запуск: python -m pytest tests/test_app_only_bot.py --noconftest
"""
import os
import subprocess
import sys
from datetime import datetime

import pytest

from test_publication_core import (ADMIN, USER, orm_publications, run)  # задаёт и переменные окружения
import handlers.app_only_handlers as app_only
import handlers.new_post_handlers as new_post_handlers
import handlers.shop_handlers as shop_handlers
import handlers.user_handlers as user_handlers
import handlers.vacancy_management as vacancy_management
import middlewares.checklimit_middleware as checklimit
import middlewares.pending_confirmation_middlewares as pending
import middlewares.subscription_verification as subscription
import utils.keyboards as keyboards
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User
from utils.state_models import AdminState, NewPost

APP = "https://example.org/app/"


class Recorder(BaseSession):
    """Вместо Telegram: запоминает, что бот отправил"""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        return True

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""


dispatcher = Dispatcher(storage=MemoryStorage())
# порядок как в bot.py
dispatcher.include_routers(app_only.app_only_router, user_handlers.user_router, new_post_handlers.create_post_router,
                           shop_handlers.shop_router, vacancy_management.vacancy_router)


class Chatting:
    def __init__(self):
        self.session = Recorder()
        self.bot = Bot("42:TEST", session=self.session)
        self.update_id = 0

    def state(self, user_id):
        return dispatcher.fsm.get_context(self.bot, chat_id=user_id, user_id=user_id)

    async def feed(self, **event):
        self.session.calls.clear()
        self.update_id += 1
        await dispatcher.feed_update(self.bot, Update(update_id=self.update_id, **event))
        return [call for call in self.session.calls if type(call).__name__ == "SendMessage"]

    def message(self, text, user_id):
        content = {"text": text} if text else {"caption": "фото"}
        return Message(message_id=1, date=datetime.now(), chat=Chat(id=user_id, type="private"),
                       from_user=User(id=user_id, is_bot=False, first_name="Имя", username="boss"), **content)

    async def write(self, text, user_id=USER):
        return await self.feed(message=self.message(text, user_id))

    async def press(self, data, user_id=USER):
        return await self.feed(callback_query=CallbackQuery(
            id="1", chat_instance="1", data=data, message=self.message("x", user_id),
            from_user=User(id=user_id, is_bot=False, first_name="Имя")))


def opens_app(sent):
    return sent[-1].reply_markup.inline_keyboard[0][0].web_app.url == APP


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    def start(function):
        async def check(env):
            async def member(*args, **kwargs):
                return True

            async def state_for_user(user_id):
                return chatting.state(user_id)
            chatting = Chatting()
            for module in (app_only, subscription, user_handlers):
                monkeypatch.setattr(module, "check_member_status", member)
            monkeypatch.setattr(pending, "state_for_user", state_for_user)
            monkeypatch.setattr(keyboards, "BOT_PUBLISHING", False)
            monkeypatch.setattr(keyboards, "MINIAPP_URL", APP)
            monkeypatch.setattr(checklimit, "BOT_PUBLISHING", False)
            for router in (app_only.app_only_router, user_handlers.user_router):
                for middleware in router.message.middleware:
                    if hasattr(middleware, "rate_limit"):
                        monkeypatch.setattr(middleware, "rate_limit", 0)
            await function(env, chatting)
        run(tmp_path, monkeypatch, check)
    return start


def test_everything_about_publishing_leads_to_app(scenario):
    async def check(env, chat):
        for text in ("📤 Отправить готовую", "📝 Создать вручную", "❌ Закрыть вакансию", "🛒 Магазин", "/shop",
                     "📤 Опубликовать", "Нужен грузчик, 3000, @boss", "a@b.ru", None):
            sent = await chat.write(text)
            assert len(sent) == 1 and opens_app(sent), text
        for data in ("shopBuy:1", "shopPkg:1", "shopBack", "service:1", "contactAddUsername", "yookassa"):
            assert opens_app(await chat.press(data)), data
        assert await orm_publications.user_posts(USER) == []
        assert await env.balance() == 5
    scenario(check)


def test_unfinished_vacancy_in_chat_is_dropped(scenario):
    async def check(env, chat):
        await chat.state(USER).set_state(NewPost.awaiting_finished_post)
        assert opens_app(await chat.write("Нужен грузчик, 3000, @boss"))
        assert await chat.state(USER).get_state() is None
        await chat.state(USER).set_state(NewPost.pending_confirmation)
        assert opens_app(await chat.write("/start"))
    scenario(check)


def test_menu_help_and_rules_work(scenario):
    async def check(env, chat):
        sent = await chat.write("/start")
        assert [[button.text for button in row] for row in sent[0].reply_markup.keyboard] == [
            ["📤 Опубликовать"], ["📜 Правила", "❓ Помощь"]]
        assert opens_app(sent)
        assert opens_app(await chat.press("subscribe"))
        for text in ("/help", "❓ Помощь"):
            assert "в приложении" in (await chat.write(text))[0].text.lower()
        for text in ("/rules", "📜 Правила"):
            assert "telegra.ph" in (await chat.write(text))[0].text
    scenario(check)


def test_admin_still_moderates(scenario):
    async def check(env, chat):
        post_id = await orm_publications.submit(USER, "boss", "x", None)
        await chat.press(f"adminDelete_{post_id}", ADMIN)
        assert await chat.state(ADMIN).get_state() == AdminState.waiting_for_reason.state
        await chat.write("Нет оплаты", ADMIN)
        assert (await orm_publications.user_posts(USER))[0].reason == "Нет оплаты"
        assert await env.balance() == 5
    scenario(check)


@pytest.mark.parametrize("access, url, setting, publishing", [
    ("all", APP, "off", False), ("all", APP, "OFF ", False), ("all", APP, "on", True),
    ("admins", APP, "off", True), ("all", "", "off", True)])
def test_bot_stops_publishing_only_when_app_is_open(access, url, setting, publishing):
    code = "from utils.config import BOT_PUBLISHING; print(bool(BOT_PUBLISHING))"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={
        **os.environ, "MINIAPP_ACCESS": access, "MINIAPP_URL": url, "BOT_PUBLISHING": setting})
    assert result.stdout.strip() == str(publishing), result.stderr
