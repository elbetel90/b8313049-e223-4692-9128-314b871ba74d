"""Bounded retries for world outages.

``service_unavailable`` (and transport/5xx failures) are retried with growing
waits.  The caller gives a budget; when it is exhausted :class:`Outage` is raised
so the delivery pipeline can answer ``deferred`` and keep retrying in the
background with the same idempotency keys.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from .world import ToolError


RETRYABLE = {408, 425, 429, 500, 502, 503, 504}


class Outage(Exception):
    """The world stayed unavailable for the whole retry budget."""


def call_with_retry(world: Any, name: str, args: dict,
                    budget: float,
                    clock: Callable[[], float] = time.monotonic,
                    sleep: Callable[[float], None] = time.sleep,
                    initial_delay: float = 0.5,
                    maximum_delay: float = 8.0) -> Any:
    started = clock()
    delay = max(0.01, initial_delay)
    while True:
        try:
            return world.call(name, args)
        except ToolError as exc:
            if exc.status not in RETRYABLE:
                raise
            remaining = budget - (clock() - started)
            if remaining <= 0:
                raise Outage("%s stayed unavailable" % name) from exc
            pause = min(delay, remaining, maximum_delay)
            sleep(pause)
            delay = min(delay * 2.0, maximum_delay)
