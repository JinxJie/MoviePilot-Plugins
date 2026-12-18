"""Shared request budget for plugin-initiated site network calls."""

from collections.abc import Iterator
from contextlib import contextmanager
from threading import BoundedSemaphore

SITE_REQUEST_WORKERS = 8
_budget = BoundedSemaphore(SITE_REQUEST_WORKERS)


@contextmanager
def site_slot() -> Iterator[None]:
    """Serialize site requests across refresh, checks and sign-in tasks."""
    with _budget:
        yield
