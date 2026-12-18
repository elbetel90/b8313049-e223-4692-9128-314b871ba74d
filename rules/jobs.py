"""Scheduled jobs.

mold.json describes no scheduled report, summary or job.  CONTRACT.md says a job
mold.json does not describe is acknowledged as handled, doing nothing.
"""

from __future__ import annotations

from typing import Any, Optional

from counter.kinds import schedule_name

from . import outcome, policy


def handle(kind: str, payload: Any, ctx=None, budget: Optional[float] = None) -> outcome.Outcome:
    payload = payload if isinstance(payload, dict) else {}
    name = schedule_name(kind, payload) or "(unnamed)"
    if name in policy.SCHEDULED_JOBS:
        job = policy.SCHEDULED_JOBS[name]
        return outcome.note_outcome(
            "schedule.%s: job %r is configured but no implementation is recorded; "
            "acknowledged without changing records." % (name, job)
        )
    return outcome.note_outcome(
        "schedule.%s: this job is not described by the client (mold.json has no "
        "scheduled jobs), so it is acknowledged as handled and nothing is done." % name
    )
