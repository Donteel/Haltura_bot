"""Вход в админку на сайте, поиск пользователей и рассылки."""
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import String, cast, delete, func, insert, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from database.base_model import (AdminLoginModel, AdminModel, AdminSessionModel, BlackListModel, BroadcastModel,
                                 PostModel, UserModel, VerifiedEmployerModel)
from database.crud.publication_management import utc_now
from database.session_config import AsyncSessionLocal, with_session

LOGIN_LIFETIME = timedelta(minutes=10)
SESSION_LIFETIME = timedelta(days=30)

RUNNING, DONE, STOPPED, FAILED = "running", "done", "stopped", "failed"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AdminManagement:

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    # ---------- вход

    @with_session
    async def create_login(self, session: AsyncSession, admin_id: int) -> str:
        """Новая одноразовая ссылка. Прошлые ссылки этого админа перестают работать."""
        token = secrets.token_urlsafe(32)
        await session.execute(delete(AdminLoginModel).where(
            or_(AdminLoginModel.admin_id == admin_id, AdminLoginModel.expires_at < utc_now())))
        await session.execute(insert(AdminLoginModel).values(
            admin_id=admin_id, token_hash=token_hash(token), expires_at=utc_now() + LOGIN_LIFETIME))
        await session.commit()
        return token

    @with_session
    async def login(self, session: AsyncSession, login_token: str) -> Optional[str]:
        """Меняет ключ из ссылки на ключ сессии. None — ссылка неверная, устарела или уже использована."""
        # удаление и проверка — одна команда, поэтому второй раз ссылка не сработает
        admin_id = (await session.execute(
            delete(AdminLoginModel)
            .where(AdminLoginModel.token_hash == token_hash(login_token), AdminLoginModel.expires_at > utc_now())
            .returning(AdminLoginModel.admin_id)
        )).scalar_one_or_none()
        if admin_id is None:
            return None

        token = secrets.token_urlsafe(32)
        await session.execute(delete(AdminSessionModel).where(AdminSessionModel.expires_at < utc_now()))
        await session.execute(insert(AdminSessionModel).values(
            admin_id=admin_id, token_hash=token_hash(token), expires_at=utc_now() + SESSION_LIFETIME))
        await session.commit()
        return token

    @with_session
    async def session_admin(self, session: AsyncSession, token: str) -> Optional[tuple[int, str]]:
        """(id, имя) вошедшего. Тот, кого убрали из таблицы admin, теряет доступ сразу."""
        row = (await session.execute(
            select(AdminModel.id, AdminModel.user_name)
            .join(AdminSessionModel, AdminSessionModel.admin_id == AdminModel.id)
            .where(AdminSessionModel.token_hash == token_hash(token), AdminSessionModel.expires_at > utc_now())
        )).first()
        return tuple(row) if row else None

    @with_session
    async def logout(self, session: AsyncSession, token: str) -> None:
        await session.execute(delete(AdminSessionModel).where(AdminSessionModel.token_hash == token_hash(token)))
        await session.commit()

    # ---------- пользователи

    @with_session
    async def find_users(self, session: AsyncSession, query: str, limit: int = 20) -> list[tuple[int, Optional[str]]]:
        """Поиск по ID или части username. Точные совпадения первыми."""
        query = query.strip().removeprefix("https://t.me/").removeprefix("@").lower()
        if not query:
            return []
        user_id, username = cast(UserModel.id, String), func.lower(UserModel.username)
        found = await session.execute(
            select(UserModel.id, UserModel.username)
            .where(or_(user_id.startswith(query, autoescape=True), username.contains(query, autoescape=True)))
            .order_by(or_(user_id == query, username == query).desc(), UserModel.id.desc())
            .limit(limit)
        )
        return [tuple(row) for row in found.all()]

    @with_session
    async def user_details(self, session: AsyncSession, user_id: int) -> Optional[dict]:
        user = (await session.execute(select(UserModel).where(UserModel.id == user_id))).scalar_one_or_none()
        if user is None:
            return None
        verified = (await session.execute(
            select(VerifiedEmployerModel.created_at, VerifiedEmployerModel.granted_by)
            .where(VerifiedEmployerModel.user_id == user_id))).first()
        return {
            "username": user.username,
            "created_at": user.created_at,
            "published": (await session.execute(select(func.count(PostModel.id)).where(
                PostModel.user_id == user_id, PostModel.message_id.is_not(None)))).scalar_one(),
            "verified_at": verified.created_at if verified else None,
            "verified_bought": bool(verified) and verified.granted_by is None,
            "blocked": (await session.execute(select(BlackListModel.id).where(
                BlackListModel.user_id == user_id))).first() is not None,
        }

    # ---------- рассылки

    @with_session
    async def count_recipients(self, session: AsyncSession, admin_id: int) -> int:
        return (await session.execute(
            select(func.count(UserModel.id)).where(UserModel.id != admin_id))).scalar_one()

    @with_session
    async def start_broadcast(self, session: AsyncSession, admin_id: int, text: str, total: int) -> Optional[int]:
        """None — другая рассылка ещё идёт. Проверка и запись — одна команда."""
        running = select(BroadcastModel.id).where(BroadcastModel.status == RUNNING).exists()
        values = {"admin_id": admin_id, "text": text, "status": RUNNING, "total": total,
                  "last_user_id": 0, "sent": 0, "blocked": 0, "created_at": datetime.now()}
        result = await session.execute(insert(BroadcastModel).from_select(
            list(values),
            select(*[literal(value, BroadcastModel.__table__.c[name].type) for name, value in values.items()])
            .where(~running),
            include_defaults=False))
        if not result.rowcount:
            await session.rollback()
            return None
        broadcast_id = (await session.execute(select(func.max(BroadcastModel.id)))).scalar_one()
        await session.commit()
        return broadcast_id

    @with_session
    async def continue_broadcast(self, session: AsyncSession, broadcast_id: int) -> bool:
        """Продолжает остановленную или прерванную рассылку с того же места. False — нельзя."""
        # подзапрос по отдельному имени таблицы: иначе он сошлётся на обновляемую строку
        other = aliased(BroadcastModel)
        result = await session.execute(
            update(BroadcastModel)
            .where(BroadcastModel.id == broadcast_id, BroadcastModel.status.in_((STOPPED, FAILED)),
                   ~select(other.id).where(other.status == RUNNING).exists())
            .values(status=RUNNING).execution_options(synchronize_session=False))
        await session.commit()
        return bool(result.rowcount)

    @with_session
    async def get_broadcast(self, session: AsyncSession, broadcast_id: int) -> Optional[BroadcastModel]:
        return await session.get(BroadcastModel, broadcast_id)

    @with_session
    async def list_broadcasts(self, session: AsyncSession, limit: int = 5) -> list[BroadcastModel]:
        return list((await session.execute(
            select(BroadcastModel).order_by(BroadcastModel.id.desc()).limit(limit))).scalars().all())

    @with_session
    async def running_broadcasts(self, session: AsyncSession) -> list[int]:
        return list((await session.execute(
            select(BroadcastModel.id).where(BroadcastModel.status == RUNNING))).scalars().all())

    @with_session
    async def next_recipient(self, session: AsyncSession, broadcast_id: int) -> Optional[int]:
        """
        Следующий получатель. Отметка ставится до отправки: после сбоя кто-то один может
        не получить сообщение, зато никто не получит его дважды.
        None — получателей больше нет или рассылку остановили.
        """
        next_user = (select(func.min(UserModel.id))
                     .where(UserModel.id > BroadcastModel.last_user_id, UserModel.id != BroadcastModel.admin_id)
                     .correlate(BroadcastModel).scalar_subquery())
        user_id = (await session.execute(
            update(BroadcastModel)
            .where(BroadcastModel.id == broadcast_id, BroadcastModel.status == RUNNING, next_user.is_not(None))
            .values(last_user_id=next_user)
            .returning(BroadcastModel.last_user_id)
            .execution_options(synchronize_session=False)
        )).scalar_one_or_none()
        await session.commit()
        return user_id

    @with_session
    async def count_delivery(self, session: AsyncSession, broadcast_id: int, delivered: bool) -> None:
        column = BroadcastModel.sent if delivered else BroadcastModel.blocked
        await session.execute(update(BroadcastModel).where(BroadcastModel.id == broadcast_id)
                              .values({column: column + 1}).execution_options(synchronize_session=False))
        await session.commit()

    @with_session
    async def complete_broadcast(self, session: AsyncSession, broadcast_id: int) -> None:
        """Рассылка дошла до конца. Если получатели ещё есть (её остановили), статус не меняется."""
        left = (select(UserModel.id)
                .where(UserModel.id > BroadcastModel.last_user_id, UserModel.id != BroadcastModel.admin_id)
                .correlate(BroadcastModel).exists())
        await session.execute(
            update(BroadcastModel)
            .where(BroadcastModel.id == broadcast_id, BroadcastModel.status == RUNNING, ~left)
            .values(status=DONE).execution_options(synchronize_session=False))
        await session.commit()

    @with_session
    async def interrupt_broadcast(self, session: AsyncSession, broadcast_id: int, status: str) -> None:
        """Останавливает идущую рассылку: status — STOPPED (решил админ) или FAILED (сбой)."""
        await session.execute(
            update(BroadcastModel).where(BroadcastModel.id == broadcast_id, BroadcastModel.status == RUNNING)
            .values(status=status).execution_options(synchronize_session=False))
        await session.commit()
