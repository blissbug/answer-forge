import pytest

from evals.retry import is_retryable, retry_call


class ClientError(Exception):
    def __init__(self, code):
        super().__init__(str(code))
        self.code = code


def test_retries_transient_errors_with_backoff():
    calls = 0
    sleeps = []

    def action():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ClientError(429)
        return "ok"

    assert retry_call(action, attempts=4, base_delay=1, max_delay=4, sleep=sleeps.append) == "ok"
    assert calls == 3
    assert len(sleeps) == 2
    assert sleeps[0] >= 1
    assert sleeps[1] >= 2


def test_does_not_retry_non_transient_errors():
    calls = 0

    def action():
        nonlocal calls
        calls += 1
        raise ClientError(400)

    with pytest.raises(ClientError):
        retry_call(action, attempts=3, base_delay=1, sleep=lambda _: None)
    assert calls == 1


def test_stops_after_attempt_limit_and_unwraps_transient_cause():
    wrapped = RuntimeError("wrapped")
    wrapped.__cause__ = ClientError(503)
    assert is_retryable(wrapped)
    calls = 0

    def action():
        nonlocal calls
        calls += 1
        raise wrapped

    with pytest.raises(RuntimeError):
        retry_call(action, attempts=2, base_delay=1, sleep=lambda _: None)
    assert calls == 2
