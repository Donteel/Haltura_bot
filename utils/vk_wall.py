"""
Копии вакансий на стене сообщества ВК.

Канал в Telegram главный: вакансия попадает в очередь ВК, когда вышла в канале,
а сбои ВК на канал и баланс работодателя не влияют.
"""
import html
import logging
import re
from datetime import timedelta

from utils.config import VK_GROUP_ID, action_orm, orm_posts, orm_vk
from utils.other import admin_broadcast, channel_text
from utils.vacancy_service import plain_text
from utils.vk_api import VkError, vk_call

MAX_ATTEMPTS = 10
CLOSED_TEXT = "❌ ВАКАНСИЯ ЗАКРЫТА"


def vk_text(channel_post: str) -> str:
    """
    Текст для ВК: без разметки Telegram. «@имя» в ВК превратилось бы в ссылку на
    чужую страницу ВК, поэтому контакт из Telegram пишем как t.me/имя.
    """
    return re.sub(r"(?<![\w.@/+-])@([A-Za-z]\w{3,31})\b", r"t.me/\1", plain_text(channel_post)).strip()


def wall_link(vk_post_id: int) -> str:
    return f"https://vk.ru/wall-{VK_GROUP_ID}_{vk_post_id}"


async def give_up(post_id: int, problem: str, error: Exception, vk_post_id: int | None = None) -> None:
    link = f"\n{wall_link(vk_post_id)}" if vk_post_id else ""
    await admin_broadcast(await action_orm.get_admins_id(),
                          f"Вакансия {post_id}: {problem}{link}\nОшибка: {html.escape(str(error))[:500]}",
                          keyboard=None)


async def publish_copy(post_id: int) -> None:
    text = vk_text(await channel_text(await orm_posts.get_post(post_id)))
    # guid: если ответ ВК потерялся, повтор не создаст вторую запись
    result = await vk_call("wall.post", owner_id=-VK_GROUP_ID, from_group=1, message=text,
                           guid=f"vacancy-{post_id}")
    await orm_vk.published(post_id, result["post_id"])


async def close_copy(post_id: int, vk_post_id: int, blocked: bool) -> None:
    """
    Менять и удалять записи ключ сообщества не может (ошибка 5), поэтому о закрытии
    сообщает комментарий, а вакансию заблокированного работодателя удаляет администратор.
    """
    if blocked:
        await admin_broadcast(await action_orm.get_admins_id(),
                              f"Работодатель заблокирован. Удалите его вакансию {post_id} в ВК, "
                              f"бот этого сделать не может:\n{wall_link(vk_post_id)}",
                              keyboard=None)
    else:
        try:
            await vk_call("wall.createComment", owner_id=-VK_GROUP_ID, post_id=vk_post_id,
                          from_group=VK_GROUP_ID, message=CLOSED_TEXT, guid=f"closed-{post_id}")
        except VkError as e:
            if "not found" not in str(e).lower():
                raise
            logging.info(f"Записи {vk_post_id} в ВК уже нет")
    await orm_vk.finish(post_id, "closed")


async def attempt(item, action, problem: str) -> None:
    try:
        await action
    except Exception as e:
        logging.error(f"ВК, вакансия {item.post_id}, попытка {item.attempts + 1}: {e}")
        # сбой не на стороне ВК, например база занята, тоже временный
        retry = e.retry_minutes if isinstance(e, VkError) else 1
        if retry is not None and item.attempts + 1 < MAX_ATTEMPTS:
            await orm_vk.postpone(item.post_id, timedelta(minutes=retry))
        else:
            await orm_vk.finish(item.post_id, "failed")
            await give_up(item.post_id, problem, e, item.vk_post_id)


async def sync_vk_wall() -> None:
    """Выкладывает в ВК новые вакансии и закрывает закрытые. Запускается планировщиком."""
    for item in await orm_vk.due():
        try:
            if item.vk_post_id is None and item.closed:
                await orm_vk.finish(item.post_id, "closed")  # закрыта раньше, чем вышла в ВК
            elif item.vk_post_id is None:
                await attempt(item, publish_copy(item.post_id), "не вышла в ВК.")
            else:
                await attempt(item, close_copy(item.post_id, item.vk_post_id, item.blocked),
                              "закрыта, но в ВК осталась открытой. Закройте её вручную:")
        except Exception:
            logging.exception(f"Сбой при работе с ВК, вакансия {item.post_id}")
