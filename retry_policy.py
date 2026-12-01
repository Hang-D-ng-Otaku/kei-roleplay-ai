"""Retry với exponential backoff cho lỗi tạm thời của provider.

Gateway hay trả 502/503 khi upstream chập chờn. OpenAI SDK có retry riêng nhưng
im lặng và không log, nên ở đây retry ở tầng ứng dụng: log rõ ràng, đọc
`Retry-After`, và tôn trọng `config.LLM_MAX_RETRIES` (mặc định 3 lần thử lại).
"""

import asyncio
import random

import config
from logger import logger

try:  # openai là dependency bắt buộc của bot, nhưng vẫn phòng khi thiếu
    import openai

    _CONNECTION_ERRORS: tuple[type[BaseException], ...] = (
        openai.APIConnectionError,
        openai.APITimeoutError,
    )
except Exception:  # pragma: no cover - chỉ xảy ra khi thiếu package
    _CONNECTION_ERRORS = ()

_TRANSIENT_TEXT_MARKERS = (
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "temporarily unavailable",
    "connection reset",
    "connection error",
    "upstream connect error",
)


def status_of(error: Exception) -> int | None:
    """Lấy HTTP status từ exception của openai/httpx (nếu có)."""
    for attr in ("status_code", "status"):
        value = getattr(error, attr, None)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def is_transient(error: Exception) -> bool:
    """True nếu lỗi là tạm thời và đáng thử lại (502/503/504/429...)."""
    status = status_of(error)
    if status is not None:
        return status in config.LLM_RETRY_STATUSES

    # Hết thời gian chờ / user cancel thì không thử lại.
    if isinstance(error, (asyncio.TimeoutError, asyncio.CancelledError)):
        return False
    if _CONNECTION_ERRORS and isinstance(error, _CONNECTION_ERRORS):
        return True

    # Một số proxy trả trang HTML lỗi mà SDK không gắn status code.
    text = str(error).lower()
    if "<html" in text:
        return True
    return any(marker in text for marker in _TRANSIENT_TEXT_MARKERS)


def delay_for(error: Exception, attempt: int) -> float:
    """Exponential backoff + jitter, ưu tiên header Retry-After của provider.

    attempt = 0 cho lần thử lại đầu tiên -> base_delay.
    """
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    if headers:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw:
            try:
                return max(0.0, min(float(raw), config.LLM_RETRY_MAX_DELAY))
            except (TypeError, ValueError):
                pass

    delay = config.LLM_RETRY_BASE_DELAY * (2 ** attempt)
    delay = min(delay, config.LLM_RETRY_MAX_DELAY)
    return delay * (0.8 + random.random() * 0.4)


async def run_with_retry(factory, *, label: str = "provider request"):
    """Gọi `factory()` (async callable) và thử lại khi gặp lỗi tạm thời.

    Tổng số lần gọi = 1 + config.LLM_MAX_RETRIES. Lỗi không tạm thời (400/404/422,
    timeout, ProfileStoreError...) được raise ngay để nơi gọi xử lý như cũ.
    """
    attempts = max(1, int(getattr(config, "LLM_MAX_RETRIES", 3)) + 1)
    for attempt in range(attempts):
        try:
            return await factory()
        except Exception as exc:
            if attempt + 1 >= attempts or not is_transient(exc):
                raise
            wait = delay_for(exc, attempt)
            logger.warning(
                "%s lỗi tạm thời (status=%s): %s — thử lại %d/%d sau %.1fs",
                label,
                status_of(exc),
                type(exc).__name__,
                attempt + 1,
                attempts - 1,
                wait,
            )
            await asyncio.sleep(wait)
    raise RuntimeError("unreachable")  # pragma: no cover
