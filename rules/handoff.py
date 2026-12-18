"""Hand a ticket to a person, without moving money."""

from __future__ import annotations

from typing import Optional

from . import actions, fields, outcome, policy, reply


def handoff(ctx, ticket: fields.TicketView, reason: str,
            amount_cents: Optional[int] = None,
            tell_customer: bool = True,
            customer_text: Optional[str] = None,
            budget: Optional[float] = None) -> outcome.Outcome:
    ctx.store.put_state("ticket:%s:handoff" % ticket.ticket_id, {
        "ticket_id": ticket.ticket_id,
        "order_id": ticket.order_id,
        "reason": reason,
    })
    # No team-chat channel was stated by this client, so no post is invented.
    if tell_customer and ticket.ticket_id and ticket.has_customer:
        text = customer_text or reply.handoff_reply(ticket.ticket_id, reason)
        actions.reply(ctx, ticket.ticket_id, text, budget=budget)
    return outcome.handoff_outcome(
        ticket.ticket_id, reason, amount_cents=amount_cents,
        rules=(policy.RULE_REFUND, policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER),
    )


def exchange(ctx, ticket: fields.TicketView, budget: Optional[float] = None) -> outcome.Outcome:
    ctx.store.put_state("ticket:%s:handoff" % ticket.ticket_id, {
        "ticket_id": ticket.ticket_id,
        "order_id": ticket.order_id,
        "reason": "exchange/replacement/discount request",
    })
    if ticket.ticket_id and ticket.has_customer:
        actions.reply(ctx, ticket.ticket_id, reply.exchange_reply(ticket.ticket_id), budget=budget)
    return outcome.handoff_outcome(
        ticket.ticket_id,
        "the ticket asks for an exchange, replacement or discount rather than a money refund",
        rules=(policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER),
    )
