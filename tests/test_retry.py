import socket

import pytest

from mailclient.core.retry import DEFAULT_POLICY, RetryPolicy, call_with_retry, classify, is_retryable
from mailclient.providers.base import AuthFailedError, NetworkError, ProtocolError, RateLimitError


def test_classify_network_errors():
    assert isinstance(classify(ConnectionResetError()), NetworkError)
    assert isinstance(classify(socket.timeout()), NetworkError)
    assert isinstance(classify(TimeoutError()), NetworkError)


def test_classify_keeps_mail_errors():
    err = AuthFailedError("bad")
    assert classify(err) is err


def test_classify_auth_message():
    assert isinstance(classify(Exception("AUTHENTICATIONFAILED invalid credentials")), AuthFailedError)
    assert isinstance(classify(Exception("LOGIN failed")), AuthFailedError)


def test_classify_rate_limit():
    assert isinstance(classify(Exception("NO [LIMIT] too many requests")), RateLimitError)


def test_retryable_flags():
    assert is_retryable(NetworkError("x"))
    assert is_retryable(RateLimitError("x"))
    assert not is_retryable(AuthFailedError("x"))


def test_backoff_grows_and_caps():
    policy = RetryPolicy(base_delay=2, max_delay=20, jitter=0)
    delays = [policy.delay_for(i, NetworkError("x")) for i in range(1, 6)]
    assert delays == [2, 4, 8, 16, 20]


def test_auth_error_not_retried():
    calls = []

    def boom():
        calls.append(1)
        raise AuthFailedError("bad")

    with pytest.raises(AuthFailedError):
        call_with_retry(boom, RetryPolicy(max_attempts=5, base_delay=0, jitter=0))
    assert len(calls) == 1


def test_retry_then_success():
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] < 3:
            raise NetworkError("temp")
        return "ok"

    result = call_with_retry(
        flaky, RetryPolicy(max_attempts=5, base_delay=0, max_delay=0, jitter=0)
    )
    assert result == "ok"
    assert state["n"] == 3


def test_exhausts_attempts():
    def always_fail():
        raise ProtocolError("nope")

    with pytest.raises(ProtocolError):
        call_with_retry(
            always_fail, RetryPolicy(max_attempts=3, base_delay=0, max_delay=0, jitter=0)
        )


def test_rate_limit_delay_longer():
    policy = RetryPolicy(rate_limit_delay=30, max_delay=60, jitter=0)
    assert policy.delay_for(1, RateLimitError("x")) == 30
