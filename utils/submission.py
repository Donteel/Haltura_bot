"""Подготовка вакансии к отправке: длина текста и защита от повторных нажатий."""
from contextlib import asynccontextmanager

# Лимит сообщения Telegram — 4096 символов. Запас нужен для строк, которые бот
# добавляет к тексту в канале и в сообщениях администраторам.
MAX_POST_LENGTH = 3700

_in_progress: set[int] = set()


def telegram_length(text: str) -> int:
    """Длина текста так, как её считает Telegram (в единицах UTF-16: эмодзи — это 2)"""
    return len(text.encode("utf-16-le")) // 2


@asynccontextmanager
async def single_submission(user_id: int):
    """
    Пока одна вакансия пользователя проверяется, вторую не начинаем.
    Возвращает False, если отправка уже идёт (например, кнопку нажали дважды).
    """
    if user_id in _in_progress:
        yield False
        return
    _in_progress.add(user_id)
    try:
        yield True
    finally:
        _in_progress.discard(user_id)
