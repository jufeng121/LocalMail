"""重试策略：区分可重试与不可重试错误。"""

from __future__ import annotations

import random
import socket
import ssl
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

from ..providers.base import AuthFailedError, MailError, NetworkError, ProtocolError, RateLimitError

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 2.0
    max_delay: float = 60.0
    jitter: float = 0.3
    rate_limit_delay: float = 30.0

    def delay_for(self, attempt: int, error: Exception) -> float:
        if isinstance(error, RateLimitError):
            return min(self.rate_limit_delay * attempt, self.max_delay)
        raw = min(self.base_delay * (2 ** (attempt - 1)), self.max_delay)
        return raw * (1 + random.uniform(-self.jitter, self.jitter))


DEFAULT_POLICY = RetryPolicy()


def classify(exc: BaseException) -> Exception:
    """把底层异常归一化为协议层异常。"""
    if isinstance(exc, MailError):
        return exc

    if isinstance(exc, (socket.timeout, TimeoutError, ConnectionResetError,
                        ConnectionRefusedError, ConnectionAbortedError, ssl.SSLError,
                        socket.gaierror, OSError)):
        return NetworkError(str(exc) or exc.__class__.__name__)

    text = str(exc).lower()
    if "authenticationfailed" in text or "login failed" in text or "invalid credentials" in text \
            or "auth" in text and "fail" in text or "unsafe login" in text:
        return AuthFailedError(str(exc))
    if "limit" in text or "unavailable" in text or "busy" in text:
        return RateLimitError(str(exc))

    return ProtocolError(str(exc) or exc.__class__.__name__)


def is_retryable(exc: BaseException) -> bool:
    normalized = classify(exc)
    return isinstance(normalized, (NetworkError, RateLimitError, ProtocolError))


def call_with_retry(
    func: Callable[[], T],
    policy: RetryPolicy = DEFAULT_POLICY,
    on_retry: Callable[[int, Exception, float], None] | None = None,
) -> T:
    """执行 func，按策略退避重试。认证类错误立即抛出，不消耗重试次数。"""
    last_error: Exception | None = None

    for attempt in range(1, policy.max_attempts + 1):
        try:
            return func()
        except BaseException as exc:  # noqa: BLE001
            normalized = classify(exc)
            last_error = normalized
            if not is_retryable(normalized) or attempt >= policy.max_attempts:
                raise normalized from exc
            delay = policy.delay_for(attempt, normalized)
            if on_retry:
                on_retry(attempt, normalized, delay)
            time.sleep(delay)

    raise last_error or RuntimeError("重试失败")
