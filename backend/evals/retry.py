"""Retry transient Gemini API failures with exponential backoff."""
import random
import sys
import time

RETRYABLE_HTTP_CODES = {408, 425, 429, 500, 502, 503, 504}
RETRYABLE_EXCEPTION_NAMES = {
    "APIConnectionError",
    "APITimeoutError",
    "ConnectError",
    "ConnectTimeout",
    "InstructorRetryException",
    "PoolTimeout",
    "ReadError",
    "ReadTimeout",
    "RemoteProtocolError",
    "TimeoutError",
}


def is_retryable(error: Exception) -> bool:
    code = getattr(error, "code", None)
    if isinstance(code, int) and code in RETRYABLE_HTTP_CODES:
        return True
    status_code = getattr(error, "status_code", None)
    if isinstance(status_code, int) and status_code in RETRYABLE_HTTP_CODES:
        return True
    if type(error).__name__ in RETRYABLE_EXCEPTION_NAMES:
        return True
    cause = error.__cause__ or error.__context__
    return cause is not None and cause is not error and is_retryable(cause)


def retry_call(action, *, label="operation", attempts=5, base_delay=5.0, max_delay=60.0, sleep=time.sleep):
    if attempts < 1:
        raise ValueError("attempts must be positive")
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except Exception as error:
            if attempt == attempts or not is_retryable(error):
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay += random.uniform(0, min(delay * 0.2, 5.0))
            code = getattr(error, "code", None)
            detail = f"{type(error).__name__}({code})" if code is not None else type(error).__name__
            print(f"Retrying {label} after {detail} in {delay:.1f}s (attempt {attempt}/{attempts})", file=sys.stderr, flush=True)
            sleep(delay)
