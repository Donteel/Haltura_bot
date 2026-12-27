"""
Скрипт Telegram для мини-приложения.

У части операторов в России telegram.org не открывается, и страница зависала бы на его
загрузке. Поэтому скрипт скачивает сервер и отдаёт его со своего адреса.
"""
import asyncio
import logging
import time
from typing import Optional

import aiohttp

SOURCE = "https://telegram.org/js/telegram-web-app.js"
REFRESH_AFTER = 24 * 3600
RETRY_AFTER = 60

_lock = asyncio.Lock()
_script: Optional[bytes] = None
_next_check = float("-inf")


async def download() -> bytes:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        async with session.get(SOURCE) as response:
            response.raise_for_status()
            script = await response.read()
    if b"isVersionAtLeast" not in script:
        raise ValueError("получен не скрипт мини-приложений")
    return script


async def get_telegram_script() -> Optional[bytes]:
    """Скрипт не старше суток. Если обновить не удалось, отдаём прошлую копию."""
    global _script, _next_check
    if time.monotonic() >= _next_check:
        async with _lock:
            if time.monotonic() >= _next_check:
                try:
                    _script = await download()
                    _next_check = time.monotonic() + REFRESH_AFTER
                except Exception as e:
                    logging.error(f"Не удалось скачать скрипт Telegram: {e!r}")
                    _next_check = time.monotonic() + RETRY_AFTER
    return _script
