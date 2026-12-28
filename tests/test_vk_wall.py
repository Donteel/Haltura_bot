"""
Проверки копий вакансий на стене ВК.
Запуск: python -m pytest tests/test_vk_wall.py --noconftest
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from test_publication_core import ADMIN, USER, run

import utils.other as other
import utils.vk_wall as vk_wall
from database.base_model import VkPostModel
from utils.config import action_orm, orm_posts, orm_publications, orm_vk
from utils.vk_api import VkError
from utils.vk_wall import sync_vk_wall, vk_text


class FakeVk:
    def __init__(self):
        self.calls, self.error = [], None

    async def __call__(self, method, **params):
        self.calls.append((method, params))
        if self.error:
            raise self.error
        return {"post_id": 77}


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    def start(function, to_vk=True):
        async def check(env):
            monkeypatch.setattr(orm_vk, "session_factory", env.sessions)
            monkeypatch.setattr(vk_wall, "VK_GROUP_ID", 5)
            monkeypatch.setattr(other, "VK_PUBLISH", to_vk)
            vk = FakeVk()
            monkeypatch.setattr(vk_wall, "vk_call", vk)
            await function(env, vk)
        run(tmp_path, monkeypatch, check)
    return start


async def publish(text="Грузчик &lt;2 чел&gt;, 3000, @boss_spb"):
    post_id = await orm_publications.submit(USER, "boss", text, timedelta(minutes=-1))
    assert await other.publish_queued_post(post_id) == other.PUBLISHED
    return post_id


async def state(env):
    return await env.scalar(select(VkPostModel.state))


async def retry_now(env):
    async with env.sessions() as session:
        await session.execute(update(VkPostModel).values(next_try_at=datetime(2020, 1, 1)))
        await session.commit()


def test_text():
    assert vk_text("<b>Зарплата:</b>\n1 &lt; 2") == "Зарплата:\n1 < 2"
    assert vk_text("пишите @boss_spb.") == "пишите t.me/boss_spb."
    assert vk_text("почта a@mail.ru, https://t.me/@boss_spb") == "почта a@mail.ru, https://t.me/@boss_spb"


def test_published_once(scenario):
    async def check(env, vk):
        post_id = await publish()
        await sync_vk_wall()
        await sync_vk_wall()
        assert [method for method, _ in vk.calls] == ["wall.post"]
        params = vk.calls[0][1]
        assert params["owner_id"] == -5 and params["guid"] == f"vacancy-{post_id}"
        assert params["message"].startswith("Грузчик <2 чел>, 3000, t.me/boss_spb\n\n📆 В системе с")
    scenario(check)


def test_off_by_default(scenario):
    async def check(env, vk):
        await publish()
        assert await env.scalar(select(func.count(VkPostModel.id))) == 0
    scenario(check, to_vk=False)


def test_close_and_block(scenario):
    async def check(env, vk):
        first = await publish()
        await sync_vk_wall()
        await orm_posts.post_deactivate(first)
        await sync_vk_wall()
        await sync_vk_wall()
        assert vk.calls[1][0] == "wall.createComment" and vk.calls[1][1]["message"] == vk_wall.CLOSED_TEXT
        assert len(vk.calls) == 2 and await state(env) == "closed"

        second = await publish()
        await sync_vk_wall()
        await action_orm.add_to_blacklist(USER)
        await orm_posts.post_deactivate(second)
        await sync_vk_wall()
        await sync_vk_wall()
        # удалить запись ключ сообщества не может: ссылку один раз получает администратор
        assert vk.calls[-1][0] == "wall.post"
        assert len([text for text in env.bot.to(ADMIN) if "vk.ru/wall-5_77" in text]) == 1
    scenario(check)


def test_closed_before_vk(scenario):
    async def check(env, vk):
        await orm_posts.post_deactivate(await publish())
        await sync_vk_wall()
        assert vk.calls == [] and await state(env) == "closed"
    scenario(check)


def test_temporary_error_retried_with_same_guid(scenario):
    async def check(env, vk):
        await publish()
        vk.error = VkError("ВК не отвечает", retry_minutes=1)
        await sync_vk_wall()
        await sync_vk_wall()
        assert len(vk.calls) == 1  # раньше чем через минуту не повторяем
        vk.error = None
        await retry_now(env)
        await sync_vk_wall()
        assert vk.calls[0][1]["guid"] == vk.calls[1][1]["guid"] and await state(env) == "published"
    scenario(check)


@pytest.mark.parametrize("retry, attempts", [(None, 1), (1, vk_wall.MAX_ATTEMPTS)])
def test_gives_up_and_tells_admin_once(scenario, retry, attempts):
    async def check(env, vk):
        await publish()
        balance = await env.balance()
        vk.error = VkError("27: <group auth>", 27, retry)
        for _ in range(attempts + 2):
            await sync_vk_wall()
            await retry_now(env)
        assert len(vk.calls) == attempts and await state(env) == "failed"
        messages = [text for text in env.bot.to(ADMIN) if "не вышла в ВК" in text]
        assert len(messages) == 1 and "&lt;group auth&gt;" in messages[0]
        assert await env.balance() == balance  # в канале вакансия вышла, возврата нет
    scenario(check)


def test_missing_post_is_closed(scenario):
    async def check(env, vk):
        post_id = await publish()
        await sync_vk_wall()
        await orm_posts.post_deactivate(post_id)
        vk.error = VkError("100: post not found", 100)
        await sync_vk_wall()
        assert await state(env) == "closed"
    scenario(check)
