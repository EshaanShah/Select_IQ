"""B-13: who the current code is acting for.

An API request acts for one anonymous visitor (a browser), identified by the SHA-256 hash of
its cookie. Projects created while acting for a visitor belong to that visitor, and other
visitors cannot see them. Code that runs outside a request (background analysis, scripts,
tests that call services directly) acts as the system and is not restricted.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_current_owner: ContextVar[str | None] = ContextVar("selectiq_current_owner", default=None)


def current_owner() -> str | None:
    """The acting visitor's owner hash, or None when acting as the system."""
    return _current_owner.get()


def can_access(owner_hash: str | None) -> bool:
    """Unowned projects (created by the system or before B-13) stay reachable by ID."""
    acting = _current_owner.get()
    return acting is None or owner_hash is None or owner_hash == acting


@contextmanager
def acting_as(owner_hash: str | None) -> Iterator[None]:
    token = _current_owner.set(owner_hash)
    try:
        yield
    finally:
        _current_owner.reset(token)
