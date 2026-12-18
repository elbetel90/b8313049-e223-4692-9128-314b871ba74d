"""Customer-facing wording.

A reply states the outcome, names the rules the decision applied, and puts every
amount in dollars: what went back and what was kept (or charged) and why.
"""

from __future__ import annotations

from typing import Optional

from . import policy


def money(cents: Optional[int]) -> str:
    if cents is None:
        return "an unknown amount"
    cents = int(cents)
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return "%s%s%d.%02d" % (sign, policy.CURRENCY_SYMBOL, cents // 100, cents % 100)


def _rules_line(*rules: Optional[str]) -> str:
    unique = []
    for rule in rules:
        if rule and rule not in unique:
            unique.append(rule)
    if not unique:
        return ""
    return " Rules applied: %s." % ", ".join(unique)


def _amount_rule() -> str:
    return "%s refunds what you asked for, up to what you paid" % policy.RULE_REFUND


def refund_reply(ticket_id: str, requested: int, refunded: int, remaining: int,
                 paid: Optional[int] = None, prior_refunded: Optional[int] = None,
                 prior_credited: Optional[int] = None) -> str:
    kept = max(0, requested - refunded)
    parts = [
        "Thanks for contacting us about ticket %s." % ticket_id,
        "We have submitted a refund of %s to your original payment method." % money(refunded),
    ]
    if kept > 0:
        parts.append(
            "You asked for %s. We are sending back %s and kept %s because %s "
            "(%s), and your order had %s left to refund."
            % (money(requested), money(refunded), money(kept), _amount_rule(),
               policy.RULE_REFUND, money(remaining))
        )
        if paid is not None and (prior_refunded or prior_credited):
            parts.append(
                "The order was paid at %s; earlier refunds totalled %s and earlier "
                "store credit totalled %s, which is why the remaining amount was lower."
                % (money(paid), money(prior_refunded or 0), money(prior_credited or 0))
            )
    else:
        parts.append(
            "You asked for %s and we are sending back the full %s. We kept %s and "
            "charged nothing."
            % (money(requested), money(refunded), money(0))
        )
    parts.append(
        "The refund has been submitted and will settle with your bank; the exact timing "
        "depends on your payment provider, and we will treat the refund as complete once "
        "it settles."
    )
    parts.append(
        "This ticket applies %s (%s) and %s (%s)."
        % (policy.RULE_REFUND, policy.RULE_REFUND_STATEMENT,
           policy.RULE_EACH_TICKET, policy.RULE_EACH_TICKET_STATEMENT)
    )
    parts.append(_rules_line(policy.RULE_REFUND, policy.RULE_EACH_TICKET, policy.RULE_TELL_CUSTOMER).strip())
    return " ".join(part for part in parts if part).strip()


def no_money_reply(ticket_id: str, reason: str = "") -> str:
    return (
        "Thanks for contacting us about ticket %s. Your message does not ask for money "
        "back, so no refund has been made (%s); we kept %s and charged nothing. %s"
        "We have answered your message on this ticket. Rules applied: %s (%s), %s (%s)."
        % (ticket_id, money(0), money(0), (reason + " ") if reason else "",
           policy.RULE_EACH_TICKET, policy.RULE_EACH_TICKET_STATEMENT,
           policy.RULE_TELL_CUSTOMER, policy.RULE_TELL_CUSTOMER_STATEMENT)
    )


def clarify_reply(ticket_id: str, reason: str) -> str:
    return (
        "Thanks for contacting us about ticket %s. To refund what you are asking for we "
        "need one clear detail: %s. No refund has been made yet (%s), so nothing has been "
        "kept or charged. Please reply on this ticket and we will continue. Rule %s (%s) "
        "sets any refund at what you ask for, up to what you paid."
        % (ticket_id, reason.rstrip("."), money(0), policy.RULE_REFUND,
           policy.RULE_REFUND_STATEMENT)
    )


def no_remaining_reply(ticket_id: str, paid: Optional[int], remaining: int) -> str:
    paid_text = (" The order was paid at %s." % money(paid)) if paid is not None else ""
    return (
        "Thanks for contacting us about ticket %s. We checked the order and %s is left to "
        "refund, so no refund has been made (%s) and nothing was kept or charged.%s "
        "A person on our team will look at this with you. Rule %s (%s) limits a refund to "
        "what you paid."
        % (ticket_id, money(remaining), money(0), paid_text,
           policy.RULE_REFUND, policy.RULE_REFUND_STATEMENT)
    )


def handoff_reply(ticket_id: str, reason: str) -> str:
    return (
        "Thanks for contacting us about ticket %s. We could not complete this safely "
        "automatically (%s), so a person on our team will follow up with you. No refund "
        "has been made (%s), so nothing has been kept or charged. Rule %s (%s) is the "
        "refund rule this ticket would use once the missing detail is confirmed."
        % (ticket_id, reason.rstrip("."), money(0), policy.RULE_REFUND,
           policy.RULE_REFUND_STATEMENT)
    )


def exchange_reply(ticket_id: str) -> str:
    return (
        "Thanks for contacting us about ticket %s. You have asked for an exchange, "
        "replacement or discount rather than a money refund, and no rule from this client "
        "lets us decide that automatically. No money has been moved (%s) and nothing was "
        "kept or charged; a person on our team will follow up. Rules applied: %s (%s), "
        "%s (%s)."
        % (ticket_id, money(0), policy.RULE_EACH_TICKET,
           policy.RULE_EACH_TICKET_STATEMENT, policy.RULE_TELL_CUSTOMER,
           policy.RULE_TELL_CUSTOMER_STATEMENT)
    )


def approval_needed_reply(ticket_id: str, amount: int) -> str:
    return (
        "Thanks for contacting us about ticket %s. A refund of %s needs a colleague's "
        "approval before we can send it. No money has moved yet (%s) and nothing has been "
        "kept or charged. We will continue as soon as the decision is made. Rule %s (%s) "
        "sets the amount; the open approval point requires the handoff."
        % (ticket_id, money(amount), money(0), policy.RULE_REFUND,
           policy.RULE_REFUND_STATEMENT)
    )


def rejected_reply(ticket_id: str, amount: int) -> str:
    return (
        "Thanks for contacting us about ticket %s. The approval for the %s refund was "
        "declined, so no refund has been made (%s) and nothing was kept or charged. A "
        "person on our team will follow up. Rule %s (%s) set the amount that was reviewed."
        % (ticket_id, money(amount), money(0), policy.RULE_REFUND,
           policy.RULE_REFUND_STATEMENT)
    )
