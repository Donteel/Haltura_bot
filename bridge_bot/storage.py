"""Хранилище стартов бота-переходника (отдельная SQLite-база)."""
import datetime

import aiosqlite


class StartsStorage:
    def __init__(self, path: str):
        self.path = path

    async def init(self) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS starts (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id    INTEGER NOT NULL,
                    username   TEXT,
                    source     TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.execute("CREATE INDEX IF NOT EXISTS ix_starts_user ON starts(user_id)")
            await db.execute("CREATE INDEX IF NOT EXISTS ix_starts_created ON starts(created_at)")
            await db.commit()

    async def add_start(self, user_id: int, username: str | None, source: str | None,
                        now: datetime.datetime | None = None) -> bool:
        """Записывает старт. Возвращает True, если пользователь нажал /start впервые."""
        now = now or datetime.datetime.now()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute("SELECT 1 FROM starts WHERE user_id = ? LIMIT 1", (user_id,))
            is_new = await cur.fetchone() is None
            await db.execute(
                "INSERT INTO starts (user_id, username, source, created_at) VALUES (?, ?, ?, ?)",
                (user_id, username, source, now.isoformat(sep=" ", timespec="seconds")),
            )
            await db.commit()
        return is_new

    async def stats(self, now: datetime.datetime | None = None) -> dict:
        now = now or datetime.datetime.now()
        today = now.strftime("%Y-%m-%d")
        week_ago = (now - datetime.timedelta(days=7)).isoformat(sep=" ", timespec="seconds")
        async with aiosqlite.connect(self.path) as db:
            async def one(sql: str, *args):
                cur = await db.execute(sql, args)
                row = await cur.fetchone()
                return row[0] or 0

            total = await one("SELECT COUNT(*) FROM starts")
            unique = await one("SELECT COUNT(DISTINCT user_id) FROM starts")
            today_total = await one("SELECT COUNT(*) FROM starts WHERE created_at >= ?", today)
            # новые пользователи = те, чей самый первый старт попал в период
            today_new = await one(
                "SELECT COUNT(*) FROM (SELECT MIN(created_at) AS f FROM starts GROUP BY user_id) WHERE f >= ?",
                today,
            )
            week_total = await one("SELECT COUNT(*) FROM starts WHERE created_at >= ?", week_ago)
            week_new = await one(
                "SELECT COUNT(*) FROM (SELECT MIN(created_at) AS f FROM starts GROUP BY user_id) WHERE f >= ?",
                week_ago,
            )
            cur = await db.execute(
                """
                SELECT COALESCE(source, ''), COUNT(*), COUNT(DISTINCT user_id)
                FROM starts GROUP BY COALESCE(source, '') ORDER BY COUNT(*) DESC LIMIT 20
                """
            )
            sources = [(s, c, u) for s, c, u in await cur.fetchall()]
        return {
            "total": total, "unique": unique,
            "today_total": today_total, "today_new": today_new,
            "week_total": week_total, "week_new": week_new,
            "sources": sources,
        }
