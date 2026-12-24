"""Server-selected notebook identity; never inherited from request parameters."""

import re
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

_current: ContextVar[str] = ContextVar('notebook_owner')
_requests: dict[tuple[str, str], deque[float]] = {}


def allow_request(operation: str, limit: int) -> bool:
    """Sliding minute, shared across tabs on the single Uvicorn event loop."""
    now = monotonic()
    if len(_requests) > 1024:
        for key in list(_requests):
            if _requests[key][-1] <= now - 60:
                del _requests[key]
    times = _requests.setdefault((user_id(), operation), deque())
    while times and times[0] <= now - 60:
        times.popleft()
    if len(times) >= limit:
        return False
    times.append(now)
    return True


def user_id() -> str:
    try:
        return _current.get()
    except LookupError:
        raise RuntimeError('Brak kontekstu użytkownika') from None


@contextmanager
def scope(uid: str):
    if not re.fullmatch('[0-9a-f]{32}', uid):
        raise ValueError('Nieprawidłowy identyfikator konta')
    token = _current.set(uid)
    try:
        yield
    finally:
        _current.reset(token)
