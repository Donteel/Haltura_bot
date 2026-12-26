import logging
import zoneinfo
from datetime import datetime
from typing import Sequence

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, insert, update
from sqlalchemy.orm import Mapped
from sqlalchemy.exc import IntegrityError, InvalidRequestError

from database.base_model import UserModel,AdminModel, BlackListModel, UserLimitsModel, ExtraLimitsModel, \
    StarterGrantModel
from database.crud.publication_management import add_extra
from database.objects.user_object import UserObject
from database.session_config import AsyncSessionLocal, with_session

# Сколько публикаций один раз выдаётся каждому работодателю.
# Бесплатных ежедневных публикаций больше нет: после стартовых — только покупка.
STARTER_POSTS = 5


class UserManagementBase:

    __instance = None

    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        self.session_factory = AsyncSessionLocal

    def __del__(self):
        self.__instance = None

    @with_session
    async def create_user(self,session: AsyncSession,tg_id,username):

        user = UserModel(id=tg_id,username=username)

        try:
            session.add(user)
            await session.commit()
            return True
        except IntegrityError as e:
            logging.error(e)
            await session.rollback()
            return False


    @with_session
    async def get_user(self,session: AsyncSession,tg_id:int):

        stmt = await session.execute(select(UserModel).where(UserModel.id==tg_id))
        result = stmt.scalar_one_or_none()
        if result:
            return UserObject.model_validate(result.__dict__)
        else:
            return False

    @staticmethod
    async def get_day_range():

        now = datetime.now()

        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_finish = now.replace(hour=23, minute=59, second=59, microsecond=999999)

        return day_start, day_finish

    @with_session
    async def get_users_ids(self, session: AsyncSession):
        stmt = await session.execute(select(UserModel.id))
        result = stmt.scalars().all()
        logging.info('Я получил ID всех пользователей в таком формате:\n'
                     f'{result}')
        return result


    @with_session
    async def get_admins(self,session: AsyncSession) -> Sequence[Row[tuple[str, str]]]:
        admins = await session.execute(select(AdminModel.user_name,AdminModel.admin_role))
        result = admins.fetchall()
        return result


    @with_session
    async def get_admins_id(self,session: AsyncSession) -> list[int]:
        stmt = await session.execute(select(AdminModel.id))
        result = stmt.scalars().all()
        return [admin_id for admin_id in result]


    @with_session
    async def add_to_blacklist(self,session: AsyncSession,tg_id):
        """Добавляет в чёрный список. False — если пользователь уже там."""
        exists = await session.execute(select(BlackListModel.id).where(BlackListModel.user_id == tg_id))
        if exists.scalars().first() is not None:
            return False

        user = BlackListModel(user_id=tg_id)
        try:
            session.add(user)
            await session.commit()
            return True
        except IntegrityError as e:
            logging.error(e)
            await session.rollback()
            return False


    @with_session
    async def remove_from_blacklist(self,session: AsyncSession,tg_id):
        """Убирает из чёрного списка (все записи пользователя). False — если его там не было."""
        stmt = await session.execute(select(BlackListModel).where(BlackListModel.user_id == tg_id))
        records = stmt.scalars().all()
        if not records:
            return False
        try:
            for record in records:
                await session.delete(record)
            await session.commit()
            return True
        except InvalidRequestError as e:
            await session.rollback()
            logging.info(f'Ошибка при удалении пользователя из черного списка\n'
                         f'{e}'
                         )
            return False


    @with_session
    async def get_blacklist(self, session: AsyncSession, limit: int = 10, offset: int = 0):
        """Страница чёрного списка, новые сверху: [(user_id, username, дата)], всего"""
        total = await session.execute(select(func.count(func.distinct(BlackListModel.user_id))))
        stmt = await session.execute(
            select(BlackListModel.user_id, UserModel.username, func.max(BlackListModel.created_at))
            .outerjoin(UserModel, UserModel.id == BlackListModel.user_id)
            .group_by(BlackListModel.user_id, UserModel.username)
            .order_by(func.max(BlackListModel.id).desc())
            .limit(limit)
            .offset(offset)
        )
        return [tuple(row) for row in stmt.all()], total.scalar_one()


    @with_session
    async def get_user_from_blacklist(self,session: AsyncSession,tg_id):
        stmt = await session.execute(
            select(
                BlackListModel).where(
                    BlackListModel.user_id == tg_id
            )
        )
        stmt = stmt.scalars().first()
        if stmt is None:
            return False
        user = UserObject.model_validate(stmt.__dict__)
        return user


    @with_session
    async def create_user_limit(self,session: AsyncSession,user_id:int,limit:int) -> bool | int:

        day_start, day_finish = await self.get_day_range()

        # получить данные о лимите, и проверить последнюю дату обновления.
        stmt = await session.execute(
            select(UserLimitsModel).where(
                UserLimitsModel.user_id == user_id
            )
        )

        user_limit = stmt.scalar_one_or_none()

        # если записей нет
        if user_limit is None:
            # если данных о лимите нет значит пользователя еще нет в таблице лимитов
            # создаем новую запись и даем новые лимиты

            new_limit = UserLimitsModel(user_id=user_id)

            try:
                session.add(new_limit)
                await session.commit()
                return new_limit.daily_limit

            except IntegrityError as e:
                await session.rollback()
                logging.error('Ошибка при создании лимита для пользователя:\n\n'
                              f'{e.__dict__}')
                raise ValueError

        # если запись есть, но она устарела

        elif user_limit.created_at<day_start:

            # обновляем лимиты и все
            user_limit.daily_limit = limit
            user_limit.created_at = datetime.now(zoneinfo.ZoneInfo('Europe/Moscow'))

            try:
                session.add(user_limit)
                await session.commit()
            except IntegrityError as e:
                await session.rollback()
                logging.error("Произошла ошибка обновления устаревшего лимита",e.__dict__)
                raise IntegrityError
        else:
            pass

    @with_session
    async def grant_starter_posts(self, session: AsyncSession,
                                  user_id: int,
                                  quantity: int = STARTER_POSTS) -> bool:
        """
        Один раз выдаёт пользователю стартовые публикации.

        Публикации зачисляются на баланс extra_limits (тот же, что пополняется
        покупкой), а остаток старого ежедневного лимита обнуляется.
        Повторный вызов ничего не делает. Возвращает True, если выдача произошла.
        """
        # чаще всего публикации уже выданы: не занимаем базу записью
        granted = await session.execute(
            select(StarterGrantModel.id).where(StarterGrantModel.user_id == user_id))
        if granted.first() is not None:
            return False

        # сначала отметка о выдаче: user_id в ней уникален, поэтому из двух
        # одновременных запросов публикации начислит только один
        try:
            await session.execute(insert(StarterGrantModel).values(user_id=user_id, quantity=quantity))
        except IntegrityError:
            await session.rollback()
            return False

        await add_extra(session, user_id, quantity)
        await session.execute(
            update(UserLimitsModel).where(UserLimitsModel.user_id == user_id)
            .values(daily_limit=0)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        return True

    @with_session
    async def get_user_limit(self, session: AsyncSession, user_id) -> Mapped[int] | None:
        stmt = await session.execute(
            select(UserLimitsModel).where(
                UserLimitsModel.user_id == user_id
            )
        )
        user_limit = stmt.scalars().first()

        if user_limit:
            return user_limit.daily_limit
        return 0


    @with_session
    async def get_extra_limit(self, session: AsyncSession, user_id) -> Mapped[int] | int:
        stmt = await session.execute(
            select(ExtraLimitsModel).where(
                ExtraLimitsModel.user_id == user_id
            )
        )
        extra_limit = stmt.scalars().first()

        if extra_limit:
            return extra_limit.daily_limit
        return 0


    @with_session
    async def change_extra_limit(self, session: AsyncSession,
                                 user_id: int,
                                 action: str,
                                 limit: int = 1) -> bool:
        """Меняет баланс публикаций: action "plus" или "minus". Ниже нуля баланс не опускается."""
        if action not in ("plus", "minus"):
            raise ValueError(f"Неизвестное действие с балансом: {action}")
        await add_extra(session, user_id, limit if action == "plus" else -limit)
        await session.commit()
        return True
