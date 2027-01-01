"""
Мини-приложение: API и раздача страниц.

Весь веб-сервер доступен из интернета, поэтому каждый запрос к API проверяет подпись
Telegram, чёрный список и подписку на канал. Кому открыто приложение, решает MINIAPP_ACCESS.
"""
import html
import logging
import time
import zoneinfo
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Optional

from aiogram.exceptions import TelegramAPIError
from aiogram.utils.web_app import safe_parse_webapp_init_data
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, StringConstraints, model_validator

from database.crud.publication_management import UserPost, utc_now
from database.crud.verified_management import VERIFIED_SERVICE_NAME, VERIFIED_SKIP_AI_CHECK
from handlers.shop_handlers import base_unit_price, get_other_services, get_packages, savings_percent
from utils.keyboards import SUBSCRIBE_LINK
from utils.bot_instance import bot
from utils.config import (MINIAPP_ACCESS, action_orm, bot_token, main_chat, orm_posts,
                          orm_publications, orm_services, orm_verified)
from utils.other import check_member_status
from utils.submission import MAX_POST_LENGTH, telegram_length
from utils.vacancy_service import (CLOSE_FAILED, NO_BALANCE, build_post_text, close_post, hidden_username_reason,
                                   is_missing_contact, moderate, plain_text, post_title, submit_approved,
                                   submit_for_review)
from web_server.payments import start_payment
from web_server.telegram_script import get_telegram_script

STATIC_DIR = Path(__file__).parent / "miniapp"
MOSCOW = zoneinfo.ZoneInfo("Europe/Moscow")
PAGE_SIZE = 20

# Подпись Telegram действует сутки: дольше одно открытие приложения не живёт
INIT_DATA_MAX_AGE = timedelta(hours=24)

# Каждая отправка — платный запрос к ИИ, поэтому не больше 10 за 10 минут
SUBMIT_LIMIT, SUBMIT_WINDOW = 10, 600
_submits: dict[int, deque] = defaultdict(deque)
_payments: dict[int, deque] = defaultdict(deque)

# Сюда человек возвращается со страницы оплаты
BOT_LINK = "https://t.me/Haltura98_bot"

SECURITY_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "frame-ancestors https://web.telegram.org https://*.telegram.org",
}

router = APIRouter(prefix="/app")


def refuse(status: int, code: str, **extra) -> HTTPException:
    """Отказ с кодом, по которому приложение выбирает экран или сообщение"""
    return HTTPException(status, detail={"code": code, **extra})


@dataclass
class Employer:
    id: int
    username: Optional[str]


def read_init_data(authorization: str) -> Employer:
    """Проверяет подпись Telegram и возвращает пользователя."""
    scheme, _, init_data = authorization.partition(" ")
    if scheme != "tma":
        raise refuse(401, "auth")
    try:
        data = safe_parse_webapp_init_data(bot_token, init_data)
    except Exception:
        raise refuse(401, "auth")
    if data.user is None or datetime.now(timezone.utc) - data.auth_date > INIT_DATA_MAX_AGE:
        raise refuse(401, "expired")
    return Employer(id=data.user.id, username=data.user.username)


async def current_employer(authorization: Annotated[str, Header()] = "") -> Employer:
    """Те же проверки, что проходит сообщение боту"""
    employer = read_init_data(authorization)

    if MINIAPP_ACCESS != "all" and not (
            MINIAPP_ACCESS == "admins" and employer.id in await action_orm.get_admins_id()):
        raise refuse(403, "closed")
    if await action_orm.get_user_from_blacklist(employer.id):
        raise refuse(403, "blocked")
    try:
        subscribed = await check_member_status(bot, group_id=main_chat, user_id=employer.id)
    except TelegramAPIError as e:
        logging.error(f"Не удалось проверить подписку {employer.id}: {e}")
        raise refuse(503, "telegram")
    if not subscribed:
        raise refuse(403, "subscribe", link=SUBSCRIBE_LINK)

    if not await action_orm.get_user(employer.id):
        await action_orm.create_user(employer.id, employer.username)
    await action_orm.grant_starter_posts(employer.id)
    return employer


CurrentEmployer = Annotated[Employer, Depends(current_employer)]


async def get_balance(user_id: int) -> int:
    return await action_orm.get_user_limit(user_id) + await action_orm.get_extra_limit(user_id)


def channel_post_link(message_id: Optional[int]) -> Optional[str]:
    channel = str(main_chat)
    if not message_id or not channel.startswith("-100"):
        return None
    return f"https://t.me/c/{channel[4:]}/{message_id}"


def post_view(post: UserPost) -> dict:
    return {
        "id": post.id,
        "title": post_title(post.post_text),
        "text": plain_text(post.post_text),
        "state": post.state,
        # created_at хранится во времени сервера
        "date": post.created_at.astimezone(MOSCOW).date().isoformat(),
        "seconds_left": max(0, round((post.publish_at - utc_now()).total_seconds())) if post.publish_at else None,
        "reason": post.reason,
        "link": channel_post_link(post.message_id) if post.state == "published" else None,
    }


async def find_post(employer: Employer, post_id: int) -> UserPost:
    """Чужая вакансия неотличима от несуществующей"""
    posts = await orm_publications.user_posts(employer.id, limit=1, post_id=post_id)
    if not posts:
        raise refuse(404, "not_found")
    return posts[0]


@router.get("/api/me")
async def me(employer: CurrentEmployer) -> dict:
    posts = await orm_publications.user_posts(employer.id, limit=PAGE_SIZE + 1)
    return {
        "balance": await get_balance(employer.id),
        "username": employer.username,
        "instant": await orm_verified.is_verified(employer.id),
        "today": datetime.now(MOSCOW).date().isoformat(),
        "posts": [post_view(post) for post in posts[:PAGE_SIZE]],
        "has_more": len(posts) > PAGE_SIZE,
    }


@router.get("/api/posts")
async def list_posts(employer: CurrentEmployer, offset: int = 0) -> dict:
    posts = await orm_publications.user_posts(employer.id, limit=PAGE_SIZE + 1, offset=max(0, offset))
    return {"posts": [post_view(post) for post in posts[:PAGE_SIZE]], "has_more": len(posts) > PAGE_SIZE}


@router.get("/api/posts/{post_id}")
async def get_post(post_id: int, employer: CurrentEmployer) -> dict:
    return post_view(await find_post(employer, post_id))


def text_field(max_length: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)]


class VacancyForm(BaseModel):
    job_title: text_field(100)
    place: text_field(150)
    company_name: text_field(150)
    datatime: text_field(60)
    payment: text_field(150)
    work_schedule: text_field(300)
    task: text_field(2500)
    contacts: text_field(200)


class Submission(BaseModel):
    key: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]{16,64}$")]
    # вакансия по шагам или готовый текст: заполнено что-то одно
    form: Optional[VacancyForm] = None
    text: Optional[text_field(MAX_POST_LENGTH)] = None
    # работодатель уверен, что контакты указаны, и просит проверить вакансию вручную
    manual_review: bool = False

    @model_validator(mode="after")
    def only_one_source(self):
        if (self.form is None) == (self.text is None):
            raise ValueError("Нужна либо форма, либо готовый текст")
        return self

    def post_text(self) -> str:
        if self.form:
            return build_post_text(self.form.model_dump())
        return html.escape(self.text, quote=False)


def check_rate(history: dict[int, deque], user_id: int) -> None:
    times, now = history[user_id], time.monotonic()
    while times and now - times[0] > SUBMIT_WINDOW:
        times.popleft()
    if len(times) >= SUBMIT_LIMIT:
        raise refuse(429, "too_often")
    times.append(now)


@router.post("/api/posts")
async def submit_post(submission: Submission, employer: CurrentEmployer) -> dict:
    """
    Проверяет и отправляет вакансию. Ответ:
    done — вакансия создана (post), processing — ещё проверяется, повторить запрос с тем же ключом,
    needs_contact — автопроверка не нашла контактов, вакансия не создана.
    """
    request_id, post_id = await orm_publications.begin_request(employer.id, submission.key)
    if post_id is not None:
        return {"status": "done", "post": post_view(await find_post(employer, post_id)),
                "balance": await get_balance(employer.id)}
    if request_id is None:
        return {"status": "processing"}

    try:
        check_rate(_submits, employer.id)
        post_text = submission.post_text()
        if telegram_length(plain_text(post_text)) > MAX_POST_LENGTH:
            raise refuse(422, "too_long")
        if await get_balance(employer.id) <= 0:
            raise refuse(402, "no_balance")

        username = employer.username or "Неизвестно"
        if submission.manual_review:
            verdict = "нет контакта"
        elif VERIFIED_SKIP_AI_CHECK and await orm_verified.is_verified(employer.id):
            verdict = "pass"
        else:
            verdict = await moderate(post_text)

        # правила те же, что в чате: без username проверяет администратор
        if not employer.username:
            result, post_id = await submit_for_review(employer.id, username, post_text,
                                                      hidden_username_reason(verdict), request_id)
        elif verdict.lower() == "pass":
            result, post_id = await submit_approved(employer.id, username, post_text, request_id)
        elif is_missing_contact(verdict) and not submission.manual_review:
            return {"status": "needs_contact"}
        else:
            result, post_id = await submit_for_review(employer.id, username, post_text, verdict, request_id)

        if result == NO_BALANCE:
            raise refuse(402, "no_balance")
    finally:
        # если вакансия создана, запись остаётся и повтор вернёт тот же ответ
        await orm_publications.drop_request(request_id)

    return {"status": "done", "post": post_view(await find_post(employer, post_id)),
            "balance": await get_balance(employer.id)}


@router.post("/api/posts/{post_id}/close")
async def close(post_id: int, employer: CurrentEmployer) -> dict:
    if (await find_post(employer, post_id)).state not in ("published", "closed"):
        raise refuse(409, "not_published")
    if await close_post(await orm_posts.get_post(post_id)) == CLOSE_FAILED:
        raise refuse(502, "telegram")
    return post_view(await find_post(employer, post_id))


@router.get("/api/shop")
async def shop(employer: CurrentEmployer) -> dict:
    """Те же пакеты и цены, что в магазине бота"""
    packages = await get_packages()
    base = base_unit_price(packages)
    verified = await orm_verified.is_verified(employer.id)
    return {
        "packages": [{"id": id_, "quantity": quantity, "price": price, "saving": savings_percent(price, quantity, base)}
                     for id_, _, price, quantity in packages],
        # других услуг без публикаций сейчас нет: оплата любой такой услуги выдаёт пометку
        "verified": next(({"id": id_, "price": price, "owned": verified}
                          for id_, name, price, _ in await get_other_services() if name == VERIFIED_SERVICE_NAME), None),
        "email": await orm_services.get_receipt_email(employer.id),
    }


class Purchase(BaseModel):
    service_id: int
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


@router.post("/api/payments")
async def pay(purchase: Purchase, employer: CurrentEmployer) -> dict:
    check_rate(_payments, employer.id)
    service = next((item for item in await orm_services.get_services() if item.id == purchase.service_id), None)
    if service is None or not (service.quan or service.service_name == VERIFIED_SERVICE_NAME):
        raise refuse(404, "no_package")
    if service.service_name == VERIFIED_SERVICE_NAME and await orm_verified.is_verified(employer.id):
        raise refuse(409, "already_verified")
    await orm_services.save_receipt_email(employer.id, purchase.email)
    try:
        payment_id, url = await start_payment(amount=service.service_price, return_url=BOT_LINK, user_id=employer.id,
                                              service_id=service.id, email=purchase.email)
    except Exception as e:
        logging.error(f"Не удалось создать платёж для {employer.id}: {e!r}")
        raise refuse(502, "payment")
    return {"id": payment_id, "url": url}


@router.get("/api/payments/{payment_id}")
async def payment_status(payment_id: str, employer: CurrentEmployer) -> dict:
    """Зачислен ли платёж. Зачисляет его уведомление ЮKassa (web_server/app.py)."""
    return {"paid": await orm_services.is_paid(employer.id, payment_id), "balance": await get_balance(employer.id)}


# имена перечислены явно: наружу отдаются только эти файлы
STATIC_FILES = {name: STATIC_DIR / name for name in
                ("app.css", "app.js", "city.png", "rubik-cyrillic.woff2", "rubik-latin.woff2")}


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=SECURITY_HEADERS)


@router.get("/telegram-web-app.js")
async def telegram_script() -> Response:
    script = await get_telegram_script()
    if script is None:
        raise HTTPException(503)
    return Response(script, media_type="text/javascript", headers=SECURITY_HEADERS)


@router.get("/{name}")
async def static_file(name: str) -> FileResponse:
    if name not in STATIC_FILES:
        raise HTTPException(404)
    return FileResponse(STATIC_FILES[name], headers=SECURITY_HEADERS)
