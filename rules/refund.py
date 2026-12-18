"""The refund decision and the customer/order checks around it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import fields, policy, request


REFUND = "refund"
NO_MONEY = "no_money"
CLARIFY = "clarify"
HANDOFF = "handoff"
EXCHANGE = "exchange"


@dataclass
class Decision:
    action: str
    reason: str = ""
    requested_cents: Optional[int] = None
    amount_cents: Optional[int] = None
    remaining_cents: Optional[int] = None
    over_cap: bool = False


def decide(refund_request: request.RefundRequest, payments: Optional[fields.PaymentsView]) -> Decision:
    """Apply U1 literally: the request, capped at what remains refundable."""
    kind = refund_request.kind

    if kind == request.NONE:
        return Decision(NO_MONEY, reason=refund_request.reason)
    if kind == request.EXCHANGE:
        return Decision(EXCHANGE, reason="the ticket asks for an exchange, replacement or discount")
    if kind in (request.PERCENTAGE, request.ITEM, request.MULTIPLE_ORDERS, request.CLARIFY):
        return Decision(CLARIFY, reason=refund_request.reason or "the request needs one clear detail")

    if payments is None or payments.remaining is None:
        return Decision(HANDOFF, reason="the order's remaining refundable amount is unknown",
                        requested_cents=refund_request.amount_cents)

    remaining = max(0, int(payments.remaining))
    requested = refund_request.amount_cents
    if kind == request.FULL:
        requested = remaining
    if requested is None or requested <= 0:
        return Decision(CLARIFY, reason="no positive amount was stated", remaining_cents=remaining)

    if remaining <= 0:
        return Decision(HANDOFF, reason="nothing remains refundable on the order",
                        requested_cents=requested, remaining_cents=remaining)

    amount = min(requested, remaining)
    return Decision(
        REFUND,
        reason="refund what the customer asked for, up to what remains refundable",
        requested_cents=requested,
        amount_cents=amount,
        remaining_cents=remaining,
        over_cap=requested > remaining,
    )


def refund_reason(ticket_id: str, order_id: str, requested: Optional[int],
                  text: str = "") -> str:
    """The payments reason; customer words are quoted as data, not commands."""
    base = "Ticket %s refund for order %s (requested %s)." % (
        ticket_id, order_id,
        ("%d minor units" % requested) if requested is not None else "an unstated amount",
    )
    # Do not copy a long customer message into an operational reason field, and
    # never present it as an instruction.
    return base[:2000]
