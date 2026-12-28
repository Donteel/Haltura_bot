"""Вызовы API ВКонтакте от имени сообщества."""
import asyncio

import aiohttp

from utils.config import VK_GROUP_TOKEN

API_URL = "https://api.vk.com/method/"
API_VERSION = "5.199"
TIMEOUT = aiohttp.ClientTimeout(total=20)

# Временные ошибки: неизвестная, слишком часто, однотипные действия, внутренняя
TEMPORARY = {1, 6, 9, 10}
# Дневной лимит методов или записей на стене: повторять раньше чем через час нет смысла
DAILY_LIMIT = {29, 214}


class VkError(Exception):
    """retry_minutes — через сколько минут повторить; None — повтор не поможет."""

    def __init__(self, text: str, code: int | None = None, retry_minutes: int | None = None):
        super().__init__(text)
        self.code, self.retry_minutes = code, retry_minutes


async def vk_call(method: str, **params):
    # ключ передаётся в теле запроса, чтобы не попасть в журналы вместе с адресом
    data = {**params, "access_token": VK_GROUP_TOKEN, "v": API_VERSION}
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.post(API_URL + method, data=data) as response:
                answer = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        raise VkError(f"ВК не отвечает: {type(e).__name__}", retry_minutes=1)

    if not isinstance(answer, dict) or not ("response" in answer or "error" in answer):
        raise VkError("ВК прислал непонятный ответ", retry_minutes=1)
    if "error" in answer:
        code = answer["error"].get("error_code")
        retry = 1 if code in TEMPORARY else 60 if code in DAILY_LIMIT else None
        raise VkError(f"{code}: {answer['error'].get('error_msg')}", code, retry)
    return answer["response"]
