"""
Отправка и закрытие вакансий. Общая логика чата и мини-приложения:
здесь нет сообщений пользователю, только результат, который показывает вызывающий.
"""
import html
import logging
import re
from datetime import timedelta
from typing import Optional

from aiogram.exceptions import TelegramBadRequest

from database.crud.publication_management import INSTANT_DELAY
from utils.bot_instance import bot
from utils.config import action_orm, main_chat, orm_posts, orm_publications, orm_verified
from utils.other import (PUBLISHED, RETRY_LATER, manual_review_sender, post_moderation,
                         publish_queued_post, request_sender)

PUBLICATION_DELAY = timedelta(minutes=5)

# Чем закончилась отправка вакансии. PUBLISHED, RETRY_LATER и "failed" приходят из publish_queued_post
QUEUED = "queued"          # выйдет через 5 минут
REVIEW = "review"          # ждёт администратора
NO_BALANCE = "no_balance"  # на балансе нет публикаций, вакансия не сохранена

# Чем закончилось закрытие вакансии
CLOSED = "closed"
ALREADY_CLOSED = "already_closed"
CLOSE_FAILED = "close_failed"

HIDDEN_USERNAME_REASON = "У отправителя скрыт username в Telegram"

# Признаки того, что автопроверка отклонила вакансию из-за отсутствия контактов
CONTACT_REASON_MARKERS = ("контакт", "связ")

JOB_TITLE_LABEL = "💼 <b>Должность / Вид работы</b>"


def is_missing_contact(reason: str) -> bool:
    """Отклонена ли вакансия из-за отсутствия контактных данных"""
    reason = reason.lower()
    return any(marker in reason for marker in CONTACT_REASON_MARKERS)


def attach_username(post_text: str, username: str) -> str:
    """Добавляет @username пользователя в конец вакансии как контакт для связи"""
    return f"{post_text}\n\n📱 <b>Связь в Telegram:</b> @{username}"


def hidden_username_reason(moderation_result: str) -> str:
    """Причина для админов: скрытый username плюс вердикт автопроверки."""
    if moderation_result.lower() == "pass":
        verdict = "пройдена, замечаний нет"
    else:
        verdict = f"не пройдена: {moderation_result}"
    return f"{HIDDEN_USERNAME_REASON}.\nАвтопроверка: {verdict}"


def build_post_text(data: dict) -> str:
    """
    Собирает текст вакансии из полей формы.
    Поля пишет пользователь: без экранирования знаков «<» и «&» Telegram отклонит вакансию.
    """
    parts = (("📍 <b>Локация:</b>", "place"),
             ("🏢 <b>Компания / Работодатель:</b>", "company_name"),
             ("⏳ <b>Срочность:</b>", "datatime"),
             (JOB_TITLE_LABEL, "job_title"),
             ("🕒 <b>График работы:</b>", "work_schedule"),
             ("📋 <b>Обязанности:</b>", "task"),
             ("💸 <b>Зарплата:</b>", "payment"),
             ("📱 <b>Контакты для связи:</b>", "contacts"))
    return "\n\n".join(f"{label}\n{html.escape(data[key], quote=False)}" for label, key in parts)


def plain_text(post_text: str) -> str:
    """Текст вакансии без разметки Telegram"""
    return html.unescape(re.sub(r"</?(?:b|i|u|s|a|code|pre)\b[^>]*>", "", post_text))


def post_title(post_text: str) -> str:
    """Короткое название вакансии: должность из формы или первая строка готового текста"""
    lines = post_text.split("\n")
    title = ""
    if JOB_TITLE_LABEL in lines[:-1]:
        title = lines[lines.index(JOB_TITLE_LABEL) + 1]
    if not title.strip():
        title = next((line for line in lines if plain_text(line).strip()), "Вакансия")
    title = plain_text(title).strip()
    return title if len(title) <= 80 else title[:79].rstrip() + "…"


async def moderate(post_text: str) -> str:
    """Вердикт автопроверки: "pass" или причина отказа. ИИ получает текст без экранирования."""
    return str(await post_moderation(html.unescape(post_text))).strip()


async def submit_approved(user_id: int, username: str, post_text: str,
                          request_id: Optional[int] = None) -> tuple[str, Optional[int]]:
    """Вакансия прошла автопроверку: списывает публикацию и ставит вакансию в очередь."""

    # проверенный работодатель: публикуем сразу, без 5-минутной задержки
    instant = await orm_verified.is_verified(user_id)

    # запись вакансии, списание публикации и постановка в очередь — одна операция
    post_id = await orm_publications.submit(user_id=user_id, username=username, post_text=post_text,
                                            delay=INSTANT_DELAY if instant else PUBLICATION_DELAY,
                                            request_id=request_id)
    if post_id is None:
        return NO_BALANCE, None

    logging.info(f"В базу данных был записан новый пост, вот его ID {post_id}")

    # publish_queued_post сам сообщает пользователю номер публикации или об отказе
    result = await publish_queued_post(post_id) if instant else QUEUED
    if result in (QUEUED, PUBLISHED, RETRY_LATER):
        await request_sender(admin_data=await action_orm.get_admins_id(),
                             post_id=post_id,
                             published=result == PUBLISHED)
    return result, post_id


async def submit_for_review(user_id: int, username: str, post_text: str, reason: str,
                            request_id: Optional[int] = None) -> tuple[str, Optional[int]]:
    """
    Списывает публикацию и отправляет вакансию администраторам.
    Если её отклонят, публикация вернётся пользователю.
    """
    post_id = await orm_publications.submit(user_id=user_id, username=username, post_text=post_text,
                                            delay=None, request_id=request_id)
    if post_id is None:
        return NO_BALANCE, None

    logging.info(f"Вакансия {post_id} отправлена на ручную проверку")
    await manual_review_sender(admin_data=await action_orm.get_admins_id(),
                               post_id=post_id,
                               reason=reason)
    return REVIEW, post_id


async def close_post(post) -> str:
    """Зачёркивает вакансию в канале и помечает её закрытой."""
    if post.status == 'deactivate' or not post.message_id:
        return ALREADY_CLOSED
    try:
        await bot.edit_message_text(
            text=f"<s>{post.post_text}</s>\n\n ВАКАНСИЯ ЗАКРЫТА❌",
            chat_id=int(main_chat),
            message_id=int(post.message_id)
        )
    except TelegramBadRequest as e:
        error = str(e).lower()
        # сообщение уже зачёркнуто или удалено из канала: закрывать нечего
        if "not modified" not in error and "message to edit not found" not in error:
            logging.error(f"Не удалось закрыть вакансию {post.id}: {e}")
            return CLOSE_FAILED
    except Exception as e:
        logging.error(f"Не удалось закрыть вакансию {post.id}: {e}")
        return CLOSE_FAILED
    await orm_posts.post_deactivate(post_id=int(post.id))
    return CLOSED
