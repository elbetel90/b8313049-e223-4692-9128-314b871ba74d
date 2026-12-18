"""Every write goes through here, so every write is safe to repeat."""

from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional, Tuple

from . import tools
from .reply import money


def is_refused(result: Any) -> bool:
    return isinstance(result, dict) and result.get("refused") is True


def refused_code(result: Any) -> Optional[str]:
    if isinstance(result, dict) and result.get("refused") is True:
        code = result.get("error")
        return str(code) if code is not None else None
    return None


def key(ticket_id: str, action: str) -> str:
    """Built from the ticket and the action, never from an amount.

    The tool limit is 200 characters; normal ids keep a readable key, very long
    ids are represented by a deterministic digest of the same ticket+action.
    """
    raw = "ticket:%s:%s" % (ticket_id, action)
    if len(raw) <= 200:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return ("ticket:%s:%s" % (digest, action))[:200]


def invoke(ctx, idempotency_key: str, action: str, amount_cents: Optional[int],
           name: str, arguments: dict, budget: Optional[float] = None) -> Tuple[Any, bool]:
    """Return (result, replayed).  A known effect is never sent again."""
    existing = ctx.store.effect(idempotency_key)
    if existing is not None:
        return existing.get("result"), True

    if ctx.world is None:
        from counter.world import WorldError
        raise WorldError("WORLD_MCP_URL is not configured")

    result = ctx.call(name, arguments, budget=budget)
    if is_refused(result):
        return result, False
    record = ctx.store.add_effect(idempotency_key, amount_cents, action, result)
    return record.get("result"), False


def refund(ctx, ticket_id: str, order_id: str, amount: int, reason: str,
           budget: Optional[float]) -> Tuple[Any, bool]:
    ticket_key = key(ticket_id, "refund")
    result, replayed = invoke(
        ctx, ticket_key, "refund", amount, tools.REFUND,
        tools.refund(order_id, amount, reason, ticket_key), budget=budget,
    )
    if not is_refused(result):
        record = ctx.store.effect(ticket_key) or {}
        moved_amount = int(record.get("amount_cents", amount) or amount)
        ctx.store.put_state("ticket:%s:refunded" % ticket_id, {
            "ticket_id": ticket_id,
            "order_id": order_id,
            "amount_cents": moved_amount,
            "result": result,
        })
        order_tickets = ctx.store.get_state("order:%s:tickets" % order_id, [])
        if ticket_id not in order_tickets:
            order_tickets.append(ticket_id)
        ctx.store.put_state("order:%s:tickets" % order_id, order_tickets)
        # Local ledger: if the live payment read is stale, the app still never
        # moves more than the order was paid.
        ledger_key = "order:%s:app_refunded" % order_id
        moved = int(ctx.store.get_state(ledger_key, 0) or 0)
        if replayed:
            moved = max(moved, moved_amount)
        else:
            moved += moved_amount
        ctx.store.put_state(ledger_key, moved)
    return result, replayed


def issue_credit(ctx, ticket_id: str, order_id: str, amount: int, reason: str,
                 budget: Optional[float]) -> Tuple[Any, bool]:
    ticket_key = key(ticket_id, "credit")
    return invoke(
        ctx, ticket_key, "credit", amount, tools.ISSUE_CREDIT,
        tools.issue_credit(order_id, amount, reason, ticket_key), budget=budget,
    )


def reply(ctx, ticket_id: str, text: str, budget: Optional[float]) -> Tuple[Any, bool]:
    ticket_key = key(ticket_id, "reply")
    return invoke(
        ctx, ticket_key, "reply", 0, tools.REPLY,
        tools.reply(ticket_id, text, ticket_key), budget=budget,
    )


def set_status(ctx, ticket_id: str, status: str, budget: Optional[float]) -> Tuple[Any, bool]:
    from . import policy
    if status not in policy.STATUS_VALUES:
        raise ValueError("status %r is not one of %s" % (status, policy.STATUS_VALUES))
    ticket_key = key(ticket_id, "status:" + status)
    return invoke(
        ctx, ticket_key, "status", 0, tools.SET_STATUS,
        tools.set_status(ticket_id, status, ticket_key), budget=budget,
    )


def merge(ctx, ticket_id: str, into_ticket_id: str, budget: Optional[float]) -> Tuple[Any, bool]:
    ticket_key = key(ticket_id, "merge")
    return invoke(
        ctx, ticket_key, "merge", 0, tools.MERGE,
        tools.merge(ticket_id, into_ticket_id, ticket_key), budget=budget,
    )


def post(ctx, channel: str, text: str, subject: str, budget: Optional[float]) -> Tuple[Any, bool]:
    ticket_key = key(subject, "post")
    return invoke(
        ctx, ticket_key, "post", 0, tools.POST,
        tools.post(channel, text, ticket_key), budget=budget,
    )


def request_approval(ctx, ticket_id: str, subject: str, amount: int, channel: str,
                     reason: str, budget: Optional[float]) -> Tuple[Any, bool]:
    ticket_key = key(ticket_id, "approval")
    return invoke(
        ctx, ticket_key, "approval", amount, tools.REQUEST_APPROVAL,
        tools.request_approval(subject, amount, channel, reason, ticket_key), budget=budget,
    )


def refund_record(ctx, ticket_id: str) -> Optional[Dict[str, Any]]:
    return ctx.store.get_state("ticket:%s:refunded" % ticket_id)


def status_note(amount: int) -> str:
    return money(amount)
