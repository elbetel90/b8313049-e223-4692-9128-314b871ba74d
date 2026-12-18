"""World events delivered as kind "webhook"."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from . import approvals, fields, outcome, policy, reply


def _event_key(event_type: str, data: Any) -> str:
    try:
        body = json.dumps(data, sort_keys=True, default=str)
    except (TypeError, ValueError):
        body = repr(data)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:24]
    return "event:%s:%s" % (event_type, digest)


def handle(ctx, payload: Any, budget: Optional[float] = None) -> outcome.Outcome:
    payload = payload if isinstance(payload, dict) else {}
    event_type = payload.get("type") or payload.get("event") or ""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}

    if event_type == "approval.decided":
        return approvals.decide(ctx, data, event=payload, budget=budget)

    if event_type == "refund.settled":
        refund_id = data.get("refund_id") or data.get("id")
        order_id = data.get("order_id")
        amount = fields._amount(data.get("amount"))
        status = str(data.get("status") or "").strip().lower()
        dedupe = _event_key(event_type, {
            "refund_id": refund_id, "order_id": order_id,
            "amount": amount, "status": status,
        })
        if not ctx.store.claim(dedupe, {"settled": True}):
            return outcome.note_outcome(
                "refund.settled %s for order %s was already recorded; no action repeated."
                % (refund_id or "(no id)", order_id or "(no order id)")
            )
        ctx.store.put_state("refund:settled:%s" % (refund_id or dedupe), data)
        # CONTRACT.md: nothing more is due unless mold.json says so.  mold.json
        # says nothing, so the app acknowledges the settlement and moves no money
        # and sends no further customer message.
        return outcome.note_outcome(
            "refund.settled %s for order %s: %s settled; nothing further is due under "
            "this client's rules (no money moved; no action taken)."
            % (refund_id or "(no id)", order_id or "(no order id)",
               reply.money(amount) if amount is not None else "an unknown amount")
        )

    label = event_type or "(no type)"
    return outcome.note_outcome(
        "event %s: acknowledged; this event type has no work in this client's rules, "
        "so nothing was done." % label
    )
