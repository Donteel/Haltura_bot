"""
Разовая выдача стартовых публикаций всем пользователям, которые уже есть в базе.

Запуск из корня проекта (рядом с haltura_base.db):
    python -m scripts.grant_starter_posts

Скрипт можно запускать повторно: кто уже получил стартовые публикации,
второй раз их не получит. Без запуска скрипта старые пользователи получат
публикации автоматически при первом сообщении боту после обновления.
"""
import asyncio

from sqlalchemy import select

from database.base_model import AsyncSessionLocal, UserModel, create_tables
from database.crud.user_management import UserManagementBase, STARTER_POSTS


async def main():
    await create_tables()  # создаёт таблицу starter_grants, если её ещё нет

    async with AsyncSessionLocal() as session:
        user_ids = (await session.execute(select(UserModel.id))).scalars().all()

    orm = UserManagementBase()
    granted = 0
    for user_id in user_ids:
        if await orm.grant_starter_posts(user_id=user_id):
            granted += 1

    print(f"Пользователей в базе: {len(user_ids)}. "
          f"Выдано по {STARTER_POSTS} публикаций: {granted}. "
          f"Уже получали ранее: {len(user_ids) - granted}.")


if __name__ == "__main__":
    asyncio.run(main())
