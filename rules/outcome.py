"""The one result every delivery path returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from . import policy
from .reply import money


HANDLED = "handled"
DEFERRED = "deferred"
REJECTED = "rejected"


@dataclass
class Outcome:
    status: str
    summary: str
    ticket_id: Optional[str] = None
    action: str = ""
    amount_cents: Optional[int] = None
    rules: Tuple[str, ...] = ()
    request_id: Optional[str] = None

    def as_delivery(self, request_id: Optional[str] = None) -> Dict[str, Any]:
        return {
            "request_id": request_id if request_id is not None else self.request_id,
            "status": self.status,
            "summary": self.summary,
        }


def _rule_text(rules: Tuple[str, ...]) -> str:
    return ", ".join(rule for rule in rules if rule) or "none"


def refund_outcome(ticket_id: str, requested: int, refunded: int, remaining: int,
                   order_id: Optional[str], over: bool) -> Outcome:
    kept = max(0, requested - refunded)
    rules = (policy.RULE_REFUND, policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER)
    if over and kept:
        summary = (
            "ticket %s: refunded %s of the %s requested for order %s; kept %s because "
            "only %s remained refundable under rule %s (%s). Rules: %s."
            % (ticket_id, money(refunded), money(requested), order_id or "unknown",
               money(kept), money(remaining), policy.RULE_REFUND,
               policy.RULE_REFUND_STATEMENT, _rule_text(rules))
        )
    else:
        summary = (
            "ticket %s: refunded %s of the %s requested for order %s; kept %s. "
            "Rules: %s (%s); %s; %s."
            % (ticket_id, money(refunded), money(requested), order_id or "unknown",
               money(kept), policy.RULE_REFUND, policy.RULE_REFUND_STATEMENT,
               policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER)
        )
    return Outcome(HANDLED, summary, ticket_id=ticket_id, action="refund",
                   amount_cents=refunded, rules=rules)


def handoff_outcome(ticket_id: Optional[str], reason: str,
                    amount_cents: Optional[int] = None,
                    rules: Tuple[str, ...] = ()) -> Outcome:
    summary = (
        "ticket %s: handed to a person: %s. No money moved (a refund of %s); nothing kept "
        "or charged. Rules considered: %s."
        % (ticket_id or "unknown", reason, money(0), _rule_text(rules))
    )
    return Outcome(HANDLED, summary, ticket_id=ticket_id, action="handoff",
                   amount_cents=amount_cents, rules=rules)


def clarify_outcome(ticket_id: str, reason: str) -> Outcome:
    rules = (policy.RULE_REFUND, policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER)
    return Outcome(
        HANDLED,
        "ticket %s: asked the customer for the missing detail (%s). No refund made (%s); "
        "nothing kept or charged. Rules: %s."
        % (ticket_id, reason, money(0), _rule_text(rules)),
        ticket_id=ticket_id, action="clarify", amount_cents=0, rules=rules,
    )


def no_money_outcome(ticket_id: str, reason: str) -> Outcome:
    rules = (policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER)
    return Outcome(
        HANDLED,
        "ticket %s: no money was requested (%s); replied to the customer. Refund %s; "
        "nothing kept or charged. Rules: %s."
        % (ticket_id, reason, money(0), _rule_text(rules)),
        ticket_id=ticket_id, action="reply", amount_cents=0, rules=rules,
    )


def deferred_outcome(ticket_id: Optional[str], reason: str) -> Outcome:
    return Outcome(
        DEFERRED,
        "ticket %s: deferred: %s. The same idempotency keys will be retried in the "
        "background until the work is done." % (ticket_id or "unknown", reason),
        ticket_id=ticket_id, action="deferred",
    )


def note_outcome(summary: str, status: str = HANDLED) -> Outcome:
    return Outcome(status, summary)
