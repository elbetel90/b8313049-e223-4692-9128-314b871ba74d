"""Approval requests and their later decisions.

This client stated no approval rule, so the live refund path never calls these
functions.  The plumbing is still complete because the factory contract can
deliver ``approval.decided`` to any app: an unknown approval is acknowledged,
and an approval this app did request is matched by every id-like value in the
result, then by the ticket id in its subject/summary.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from . import actions, fields, outcome, policy, reply, tools


PENDING_PREFIX = "approval:pending:"
DECIDED_PREFIX = "approval:decided:"


def _record_ids(record: Dict[str, Any]) -> Set[str]:
    found: Set[str] = set()
    for value in fields.id_like_values(record):
        if value:
            found.add(str(value))
    for key in ("ticket_id", "order_id", "subject", "approval_id"):
        value = record.get(key)
        if value:
            found.add(str(value))
    return found


def pending_records(ctx) -> List[Dict[str, Any]]:
    records = []
    for key in ctx.store.state_keys(PENDING_PREFIX):
        record = ctx.store.get_state(key)
        if isinstance(record, dict):
            records.append(record)
    return records


def request(ctx, ticket: fields.TicketView, amount_cents: int, reason: str,
            channel: Optional[str] = None, budget: Optional[float] = None) -> outcome.Outcome:
    channel = channel or policy.APPROVAL_CHANNEL
    if not channel:
        from .handoff import handoff
        return handoff(ctx, ticket, "an approval is needed but no approval channel was stated",
                       amount_cents=amount_cents, budget=budget)

    subject = ticket.ticket_id or (ticket.order_id or "")
    result, _ = actions.request_approval(
        ctx, ticket.ticket_id, subject, amount_cents, channel, reason, budget=budget,
    )
    if isinstance(result, dict) and result.get("refused") is True:
        from .handoff import handoff
        return handoff(ctx, ticket, "the approval request was refused", amount_cents=amount_cents,
                       budget=budget)

    # Write tools were never sampled.  Keep every id-like value, wherever it is
    # and whatever it is called (ref, id, approval_id, ...).
    ids = fields.id_like_values(result)
    record = {
        "ticket_id": ticket.ticket_id,
        "order_id": ticket.order_id,
        "subject": subject,
        "amount_cents": amount_cents,
        "channel": channel,
        "ids": ids,
        "result": result,
    }
    ctx.store.put_state(PENDING_PREFIX + str(ticket.ticket_id), record)
    ctx.store.put_state(DECIDED_PREFIX + "request:" + str(ticket.ticket_id), record)
    summary = (
        "ticket %s: approval requested for %s on subject %s; waiting for the decision. "
        "No money moved yet. Rules: %s."
        % (ticket.ticket_id, reply.money(amount_cents), subject, policy.RULE_REFUND)
    )
    return outcome.Outcome(outcome.DEFERRED, summary, ticket_id=ticket.ticket_id,
                           action="approval", amount_cents=amount_cents,
                           rules=(policy.RULE_REFUND,))


def _match(ctx, data: Any, event: Any) -> Optional[Dict[str, Any]]:
    event_ids: Set[str] = set(fields.id_like_values(data)) | set(fields.id_like_values(event))
    for key in ("approval_id", "id", "ref", "subject", "ticket_id", "order_id"):
        value = data.get(key) if isinstance(data, dict) else None
        if value:
            event_ids.add(str(value))
    subject = str(data.get("subject") or "") if isinstance(data, dict) else ""
    summary = str(data.get("summary") or "") if isinstance(data, dict) else ""
    event_strings = fields.strings_in(data) + fields.strings_in(event)

    records = pending_records(ctx)
    for record in records:
        if event_ids & _record_ids(record):
            return record
    for record in records:
        ticket_id = str(record.get("ticket_id") or "")
        if ticket_id and (ticket_id in subject or ticket_id in summary
                          or any(ticket_id in text for text in event_strings)):
            return record
    for record in records:
        record_subject = str(record.get("subject") or "")
        if record_subject and any(record_subject in value for value in event_ids):
            return record
    return None


def decide(ctx, data: Dict[str, Any], event: Any = None,
           budget: Optional[float] = None) -> outcome.Outcome:
    data = data if isinstance(data, dict) else {}
    approval_id = data.get("approval_id") or data.get("id") or data.get("ref")
    record = _match(ctx, data, event)
    if record is None:
        return outcome.note_outcome(
            "approval %s: no matching approval request from this app; acknowledged and "
            "nothing to do." % (approval_id or "(no id)")
        )

    ticket_id = record.get("ticket_id") or record.get("subject")
    decision = str(data.get("decision") or "").strip().lower()
    event_key = "event:approval.decided:%s:%s:%s" % (
        ticket_id, approval_id or "", decision or "unknown",
    )
    if not ctx.store.claim(event_key, {"decided": decision}):
        return outcome.note_outcome(
            "approval %s for ticket %s was already decided; no action repeated."
            % (approval_id or "(no id)", ticket_id)
        )

    from counter.retry import Outage
    from . import ticket as ticket_module

    try:
        if decision == "approved":
            amount = fields._amount(data.get("amount"))
            if amount is None:
                amount = fields._amount(record.get("amount_cents"))
            if amount is not None:
                ctx.store.put_state("ticket:%s:approved_amount" % ticket_id, int(amount))
            result = ticket_module.process_ticket(ctx, str(ticket_id), budget or 1.0)
        elif decision == "rejected":
            amount = fields._amount(data.get("amount")) or int(record.get("amount_cents") or 0)
            ticket_result = ctx.call(
                tools.GET_TICKET, tools.get_ticket(str(ticket_id)), budget=budget or 1.0,
            )
            view = fields.read_ticket(ticket_result, fallback_id=str(ticket_id))
            if view.has_customer:
                actions.reply(ctx, view.ticket_id, reply.rejected_reply(view.ticket_id, amount),
                              budget=budget)
            result = outcome.handoff_outcome(
                str(ticket_id), "the approver rejected the refund request",
                amount_cents=amount, rules=(policy.RULE_REFUND,),
            )
        else:
            result = outcome.note_outcome(
                "approval %s for ticket %s had no approved/rejected decision; left for a person."
                % (approval_id or "(no id)", ticket_id)
            )
    except Outage:
        # Leave the request pending and release the event claim so the retry can
        # finish the same work with the same keys.
        ctx.store.delete_state(event_key)
        raise

    ctx.store.delete_state(PENDING_PREFIX + str(ticket_id))
    ctx.store.put_state(DECIDED_PREFIX + str(ticket_id), {
        "approval": record, "decision": decision, "event": data,
    })
    return result
