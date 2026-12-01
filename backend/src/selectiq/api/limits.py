"""B-15: per-visitor allowances on a shared public server.

Every visitor uses the same Groq key, so one visitor must not be able to use up its
per-minute and daily quota. Visitors are told apart by their anonymous cookie (B-13).
Clearing cookies starts a new allowance, which is acceptable for a supervised event: the
limit stops runaway clients and accidental retry loops, not a determined attacker.

The counts are kept in memory, so the server must run as a single process (one uvicorn
worker), which it already must for the in-memory analysis runner.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, status

from selectiq.domain.access import current_owner

HOUR = 3600.0


class SlidingWindow:
    """At most `limit` events per key in any `window` seconds; a limit of 0 means unlimited."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float]) -> None:
        self.limit = limit
        self.window = window
        self.clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str) -> float | None:
        """Record an event; returns None, or the seconds to wait when the limit is reached."""
        if self.limit <= 0:
            return None
        now = self.clock()
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] <= now - self.window:
                events.popleft()
            if len(events) >= self.limit:
                return events[0] + self.window - now
            events.append(now)
            return None


class VisitorLimits:
    def __init__(self, projects_per_hour: int, ai_requests_per_hour: int) -> None:
        self.clock: Callable[[], float] = time.monotonic  # tests may replace it
        self.projects = SlidingWindow(projects_per_hour, HOUR, self._now)
        self.ai_requests = SlidingWindow(ai_requests_per_hour, HOUR, self._now)

    def _now(self) -> float:
        return self.clock()

    def check_new_project(self) -> None:
        _enforce(
            self.projects,
            f"You can start {self.projects.limit} new culls per hour on this demo. "
            "Please continue with one of your recent culls, or try again in {wait}.",
        )

    def check_ai_request(self) -> None:
        _enforce(
            self.ai_requests,
            f"This demo allows {self.ai_requests.limit} AI requests per visitor per hour, "
            "and they are used up. Try again in {wait}.",
        )


def _enforce(window: SlidingWindow, message: str) -> None:
    owner = current_owner()
    if owner is None:  # acting as the system: scripts and tests calling services directly
        return
    wait = window.acquire(owner)
    if wait is None:
        return
    seconds = max(1, math.ceil(wait))
    readable = f"{math.ceil(seconds / 60)} min" if seconds >= 60 else f"{seconds} s"
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=message.format(wait=readable),
        headers={"Retry-After": str(seconds)},
    )
