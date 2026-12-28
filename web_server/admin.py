"""
Админка: API и раздача страниц.

Войти можно только по одноразовой ссылке, которую основной бот присылает администратору
по команде /admin. Веб-сервер виден из интернета, поэтому вход проверяет каждый запрос к API.
"""
from pathlib import Path
from typing import Annotated, Literal, Optional

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

from database.crud.admin_management import SESSION_LIFETIME, STOPPED
from database.crud.analytics_management import MOSCOW, build_stats
from database.crud.publication_management import UserPost
from utils.admin_actions import (BAN_NOTICE, UNBAN_NOTICE, VERIFY_NOTICE, change_balance, launch_broadcast, notify)
from utils.bot_instance import bot
from utils.config import action_orm, orm_admin, orm_publications, orm_verified
from utils.vacancy_service import post_title
from web_server.miniapp import channel_post_link, refuse

STATIC_DIR = Path(__file__).parent / "admin"
COOKIE = "admin_session"
PAGE_SIZE = 20
LAST_POSTS = 5

HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
}


async def current_admin(admin_session: Annotated[str, Cookie()] = "") -> int:
    admin = await orm_admin.session_admin(admin_session) if admin_session else None
    if admin is None:
        raise refuse(401, "auth")
    return admin[0]


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/admin", dependencies=[Depends(no_store)])
api = APIRouter(prefix="/api", dependencies=[Depends(current_admin)])
CurrentAdmin = Annotated[int, Depends(current_admin)]


def day(moment) -> str:
    # created_at хранится во времени сервера
    return moment.astimezone(MOSCOW).date().isoformat()


def clean_name(username: Optional[str]) -> Optional[str]:
    return username if username and username != "Неизвестно" else None


# ---------- вход

class Login(BaseModel):
    token: Annotated[str, StringConstraints(min_length=20, max_length=100)]


@router.post("/api/login")
async def login(data: Login, response: Response) -> dict:
    token = await orm_admin.login(data.token)
    if token is None:
        raise refuse(401, "bad_link")
    # Strict: браузер не приложит cookie к запросам с чужих сайтов
    response.set_cookie(COOKIE, token, max_age=int(SESSION_LIFETIME.total_seconds()), path="/admin",
                        secure=True, httponly=True, samesite="strict")
    return {"status": "ok"}


@router.post("/api/logout")
async def logout(response: Response, admin_session: Annotated[str, Cookie()] = "") -> dict:
    await orm_admin.logout(admin_session)
    response.delete_cookie(COOKIE, path="/admin", secure=True, httponly=True, samesite="strict")
    return {"status": "ok"}


# ---------- статистика

@api.get("/stats")
async def stats(days: Literal["7", "30", "90", "365"] = "30") -> dict:
    result = await build_stats(int(days), session_factory=orm_admin.session_factory)
    for employer in result["top"]:
        employer["username"] = clean_name(employer["username"])
    return result


# ---------- пользователи

def post_row(post: UserPost) -> dict:
    return {"id": post.id, "title": post_title(post.post_text), "state": post.state, "date": day(post.created_at),
            "link": channel_post_link(post.message_id) if post.state == "published" else None}


async def user_card(user_id: int) -> dict:
    user = await orm_admin.user_details(user_id)
    if user is None:
        raise refuse(404, "not_found")
    extra = await action_orm.get_extra_limit(user_id)
    return {
        "id": user_id,
        "username": clean_name(user["username"]),
        "since": day(user["created_at"]),
        "balance": extra + await action_orm.get_user_limit(user_id),
        # старый дневной остаток убавить нельзя
        "removable": extra,
        "published": user["published"],
        "verified_since": day(user["verified_at"]) if user["verified_at"] else None,
        "verified_bought": user["verified_bought"],
        "blocked": user["blocked"],
        "is_admin": user_id in await action_orm.get_admins_id(),
        "posts": [post_row(post) for post in await orm_publications.user_posts(user_id, limit=LAST_POSTS)],
    }


@api.get("/users")
async def find_users(q: Annotated[str, Query(max_length=100)]) -> dict:
    return {"users": [{"id": user_id, "username": clean_name(username)}
                      for user_id, username in await orm_admin.find_users(q)]}


@api.get("/users/{user_id}")
async def get_user(user_id: int) -> dict:
    return await user_card(user_id)


class BalanceChange(BaseModel):
    change: Annotated[int, Field(ge=-1000, le=1000)]


@api.post("/users/{user_id}/balance")
async def balance(user_id: int, data: BalanceChange) -> dict:
    card = await user_card(user_id)
    if data.change == 0:
        raise refuse(422, "invalid")
    if card["removable"] + data.change < 0:
        raise refuse(409, "low_balance")
    notified = await change_balance(user_id, data.change)
    return {"user": await user_card(user_id), "notified": notified}


@api.post("/users/{user_id}/{action}")
async def user_action(user_id: int, action: Literal["ban", "unban", "verify", "unverify"],
                      admin_id: CurrentAdmin) -> dict:
    """Повторное действие ничего не меняет и второй раз пользователя не беспокоит."""
    card = await user_card(user_id)
    notice = None
    if action == "ban":
        if card["is_admin"]:
            raise refuse(409, "is_admin")
        changed, notice = await action_orm.add_to_blacklist(user_id), BAN_NOTICE
    elif action == "unban":
        changed, notice = await action_orm.remove_from_blacklist(user_id), UNBAN_NOTICE
    elif action == "verify":
        changed, notice = await orm_verified.verify(user_id, granted_by=admin_id), VERIFY_NOTICE
    else:
        changed = await orm_verified.unverify(user_id)
    notified = await notify(user_id, notice) if changed and notice else None
    return {"user": await user_card(user_id), "notified": notified}


# ---------- списки

@api.get("/blacklist")
async def blacklist(offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    records, total = await action_orm.get_blacklist(limit=PAGE_SIZE, offset=offset)
    return {"total": total, "users": [{"id": user_id, "username": clean_name(username), "date": day(added)}
                                      for user_id, username, added in records]}


@api.get("/verified")
async def verified() -> dict:
    # новые сверху
    return {"users": [{"id": user_id, "username": clean_name(username), "date": day(granted),
                       "bought": granted_by is None}
                      for user_id, username, granted, granted_by in reversed(await orm_verified.list_verified())]}


Criterion = Annotated[int, Query(ge=1, le=3650)]


@api.get("/regulars")
async def regulars(days: Criterion = 180, recent: Criterion = 30, posts: Criterion = 3) -> dict:
    found = await orm_verified.find_regulars(min_days=days, recent_days=recent, min_posts=posts)
    return {"users": [{"id": c.user_id, "username": clean_name(c.username), "published": c.published_count,
                       "since": day(c.first_seen), "last": day(c.last_post_at)} for c in found]}


class UserList(BaseModel):
    ids: Annotated[list[int], Field(min_length=1, max_length=500)]


@api.post("/regulars/verify")
async def verify_regulars(data: UserList, admin_id: CurrentAdmin) -> dict:
    granted = 0
    for user_id in dict.fromkeys(data.ids):
        if await action_orm.get_user(user_id) and await orm_verified.verify(user_id, granted_by=admin_id):
            granted += 1
            await notify(user_id, VERIFY_NOTICE)
    return {"granted": granted}


# ---------- рассылка

class BroadcastText(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]


async def broadcasts_view(admin_id: int) -> dict:
    return {"recipients": await orm_admin.count_recipients(admin_id),
            "broadcasts": [{"id": b.id, "text": b.text, "status": b.status, "total": b.total, "sent": b.sent,
                            "blocked": b.blocked, "date": day(b.created_at)}
                           for b in await orm_admin.list_broadcasts()]}


@api.get("/broadcasts")
async def broadcasts(admin_id: CurrentAdmin) -> dict:
    return await broadcasts_view(admin_id)


@api.post("/broadcasts/preview")
async def preview(data: BroadcastText, admin_id: CurrentAdmin) -> dict:
    """Присылает сообщение самому администратору: так видно оформление и ошибки в разметке."""
    try:
        await bot.send_message(chat_id=admin_id, text=data.text)
    except TelegramBadRequest:
        raise refuse(422, "bad_text")
    except TelegramAPIError:
        raise refuse(503, "telegram")
    return {"status": "ok"}


@api.post("/broadcasts")
async def start_broadcast(data: BroadcastText, admin_id: CurrentAdmin) -> dict:
    broadcast_id = await orm_admin.start_broadcast(admin_id, data.text, await orm_admin.count_recipients(admin_id))
    if broadcast_id is None:
        raise refuse(409, "already_running")
    launch_broadcast(broadcast_id)
    return await broadcasts_view(admin_id)


@api.post("/broadcasts/{broadcast_id}/{action}")
async def control_broadcast(broadcast_id: int, action: Literal["stop", "continue"], admin_id: CurrentAdmin) -> dict:
    if action == "stop":
        await orm_admin.interrupt_broadcast(broadcast_id, STOPPED)
    elif await orm_admin.continue_broadcast(broadcast_id):
        launch_broadcast(broadcast_id)
    else:
        raise refuse(409, "already_running")
    return await broadcasts_view(admin_id)


router.include_router(api)

# имена перечислены явно: наружу отдаются только эти файлы
STATIC_FILES = {name: STATIC_DIR / name for name in ("admin.css", "admin.js")}


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=HEADERS)


@router.get("/{name}")
async def static_file(name: str) -> FileResponse:
    if name not in STATIC_FILES:
        raise HTTPException(404)
    return FileResponse(STATIC_FILES[name], headers=HEADERS)
