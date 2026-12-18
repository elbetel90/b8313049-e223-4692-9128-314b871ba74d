"""The delivery kinds from CONTRACT.md."""

from __future__ import annotations

from typing import Any, Optional


TICKET_CREATED = "ticket.created"
WEBHOOK = "webhook"
SCHEDULE_PREFIX = "schedule."

TICKET = "ticket"
EVENT = "event"
SCHEDULE = "schedule"
UNKNOWN = "unknown"


def classify(kind: Any) -> str:
    if kind == TICKET_CREATED:
        return TICKET
    if kind == WEBHOOK:
        return EVENT
    if isinstance(kind, str) and kind.startswith(SCHEDULE_PREFIX) and len(kind) > len(SCHEDULE_PREFIX):
        return SCHEDULE
    return UNKNOWN


def is_known(kind: Any) -> bool:
    return classify(kind) != UNKNOWN


def schedule_name(kind: str, payload: Optional[dict] = None) -> str:
    payload = payload or {}
    job = payload.get("job")
    if isinstance(job, str) and job.strip():
        return job.strip()
    if isinstance(kind, str) and kind.startswith(SCHEDULE_PREFIX):
        return kind[len(SCHEDULE_PREFIX):]
    return ""


# Convenient aliases for callers that prefer a verb.
kind_of = classify
known = is_known
