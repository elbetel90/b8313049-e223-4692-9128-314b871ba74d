"""One ticket, from reading it to telling the customer."""

from __future__ import annotations

from typing import List, Optional, Set

from counter.retry import Outage
from counter.world import WorldError

from . import actions, fields, handoff, outcome, policy, refund, reply, request, tools


def _refused(result) -> bool:
    return isinstance(result, dict) and result.get("refused") is True


def _refused_code(result) -> str:
    if isinstance(result, dict):
        return str(result.get("error") or "")
    return ""


def _read_ticket(ctx, ticket_id: str, budget: float):
    result = ctx.call(tools.GET_TICKET, tools.get_ticket(ticket_id), budget=budget)
    if _refused(result):
        return result, None
    return result, fields.read_ticket(result, fallback_id=ticket_id)


def _read_payments(ctx, order_id: str, budget: float):
    result = ctx.call(tools.PAYMENTS_GET, tools.payments_get(order_id), budget=budget)
    if _refused(result):
        return result, None
    payments = fields.read_payments(result)
    # The payment record is authoritative.  The local ledger only lowers a
    # stale remaining figure, so a practice world that has not yet reflected an
    # earlier refund cannot make the app move more than the order was paid.
    moved = int(ctx.store.get_state("order:%s:app_refunded" % order_id, 0) or 0)
    if moved and payments.paid is not None:
        observed = payments.refunded if payments.refunded is not None else 0
        total_refunded = max(observed, moved)
        ceiling = payments.paid - total_refunded - (payments.credited or 0)
        if ceiling < 0:
            ceiling = 0
        if payments.remaining is None:
            # Only derive when credit is also known; otherwise the remainder
            # stays unknown and the ticket is handed over.
            if payments.credited is not None:
                payments.remaining = ceiling
        elif ceiling < payments.remaining:
            payments.remaining = ceiling
    return result, payments


def _search_order(ctx, ticket: fields.TicketView, budget: float) -> Optional[str]:
    """Use helpdesk_search only when the ticket itself names no order."""
    if not ticket.customer_id:
        return None
    result = ctx.call(tools.SEARCH, tools.search(ticket.customer_id), budget=budget)
    if _refused(result):
        return None
    candidate_ids: List[str] = fields.ticket_ids_from_search(result)
    orders: List[str] = []
    for candidate_id in candidate_ids[:20]:
        if candidate_id == ticket.ticket_id:
            for order in ticket.order_ids:
                if order not in orders:
                    orders.append(order)
            continue
        candidate_result, candidate = _read_ticket(ctx, candidate_id, budget)
        if candidate is None:
            continue
        for order in candidate.order_ids:
            if order not in orders:
                orders.append(order)
    if len(orders) == 1:
        return orders[0]
    return None


def _parse(ticket: fields.TicketView) -> request.RefundRequest:
    parsed = request.parse_request(ticket.text)
    structured = request.requested_from_ticket_fields(ticket.raw, ticket)
    if structured is not None and structured > 0 and parsed.kind in (
        request.NONE, request.CLARIFY, request.ITEM,
    ):
        parsed = request.RefundRequest(
            kind=request.AMOUNT, amount_cents=structured,
            evidence="ticket request field", reason="amount stated on the ticket",
        )
    return parsed


def _save_decision(ctx, ticket_id: str, decision: refund.Decision, order_id: str) -> None:
    ctx.store.put_state("ticket:%s:decision" % ticket_id, {
        "requested_cents": decision.requested_cents,
        "amount_cents": decision.amount_cents,
        "remaining_cents": decision.remaining_cents,
        "over_cap": decision.over_cap,
        "order_id": order_id,
    })


def _finalize_refund(ctx, ticket: fields.TicketView, budget: float) -> outcome.Outcome:
    record = actions.refund_record(ctx, ticket.ticket_id)
    if record is None:
        return handoff.handoff(ctx, ticket, "a refund could not be confirmed", budget=budget)
    saved = ctx.store.get_state("ticket:%s:decision" % ticket.ticket_id, {}) or {}
    amount = int(record.get("amount_cents") or saved.get("amount_cents") or 0)
    requested = int(saved.get("requested_cents") or amount)
    remaining = int(saved.get("remaining_cents") if saved.get("remaining_cents") is not None else amount)
    over = bool(saved.get("over_cap")) or requested > amount
    order_id = record.get("order_id") or saved.get("order_id") or ticket.order_id

    text = reply.refund_reply(ticket.ticket_id, requested, amount, remaining)
    reply_result, _ = actions.reply(ctx, ticket.ticket_id, text, budget=budget)
    if _refused(reply_result) and _refused_code(reply_result) == "ticket_merged":
        return handoff.handoff(
            ctx, ticket, "the ticket was merged before the reply could be sent",
            amount_cents=amount, tell_customer=False, budget=budget,
        )

    status_result, _ = actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_REFUND, budget=budget)
    # A refused status change does not undo money that already moved; the
    # refund and reply above are the customer-visible outcome.
    return outcome.refund_outcome(
        ticket.ticket_id, requested, amount, remaining, order_id, over,
    )


def process_ticket(ctx, ticket_id: str, budget: float,
                   seen: Optional[Set[str]] = None,
                   order_hint: Optional[str] = None) -> outcome.Outcome:
    """Process one ticket.  Outages propagate so the runner can defer them."""
    seen = set(seen or ())
    if order_hint is None:
        order_hint = ctx.store.get_state("ticket:%s:order_hint" % ticket_id)
    if ticket_id in seen or len(seen) > 10:
        return outcome.handoff_outcome(ticket_id, "the ticket merge chain loops")
    seen.add(ticket_id)

    result, ticket = _read_ticket(ctx, ticket_id, budget)
    if ticket is None:
        code = _refused_code(result) if _refused(result) else "unreadable ticket"
        return outcome.handoff_outcome(
            ticket_id, "the ticket could not be read (%s), so no money moved" % (code or "unknown"),
        )

    if not ticket.ticket_id:
        ticket.ticket_id = ticket_id

    if ticket.merged_into:
        # Act and reply only on the ticket it was merged into.
        merged = process_ticket(ctx, ticket.merged_into, budget, seen, order_hint)
        if merged.ticket_id is None:
            merged.ticket_id = ticket.merged_into
        return merged

    if ticket.terminal:
        return handoff.handoff(
            ctx, ticket,
            "the ticket is already %s, so a person must decide whether to reopen it"
            % (ticket.status or "finished"),
            budget=budget,
        )

    if not ticket.has_customer:
        return handoff.handoff(
            ctx, ticket,
            "the ticket has no customer id, so there is nobody we can reply to",
            tell_customer=False, budget=budget,
        )

    # The delivery's order_id is a real part of the ticket payload; it is used
    # only when the ticket result itself does not carry an order id.
    if not ticket.order_id and order_hint:
        ticket.order_id = order_hint
        ticket.order_ids = (order_hint,)

    # A retry after the refund moved must finish the reply/status, not decide a
    # second refund.  The idempotency key would protect the money anyway.
    if actions.refund_record(ctx, ticket.ticket_id) is not None:
        return _finalize_refund(ctx, ticket, budget)

    parsed = _parse(ticket)
    approved = ctx.store.get_state("ticket:%s:approved_amount" % ticket.ticket_id)
    if approved is not None:
        try:
            approved_cents = int(approved)
        except (TypeError, ValueError):
            approved_cents = None
        if approved_cents is not None and approved_cents > 0:
            parsed = request.RefundRequest(
                kind=request.AMOUNT, amount_cents=approved_cents,
                evidence="approved amount", reason="an approval released this amount",
            )

    if parsed.kind == request.NONE:
        text = reply.no_money_reply(ticket.ticket_id, parsed.reason)
        actions.reply(ctx, ticket.ticket_id, text, budget=budget)
        actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_NO_MONEY, budget=budget)
        return outcome.no_money_outcome(ticket.ticket_id, parsed.reason)

    if parsed.kind == request.EXCHANGE:
        return handoff.exchange(ctx, ticket, budget=budget)

    if parsed.kind in (request.PERCENTAGE, request.ITEM, request.MULTIPLE_ORDERS, request.CLARIFY):
        explanation = {
            request.PERCENTAGE: "please tell us the amount in dollars you would like back rather than a percentage",
            request.ITEM: "please tell us the amount in dollars you would like back for the item",
            request.MULTIPLE_ORDERS: "your message names more than one order; please tell us which order",
            request.CLARIFY: "please tell us the amount in dollars you would like back",
        }[parsed.kind]
        actions.reply(ctx, ticket.ticket_id, reply.clarify_reply(ticket.ticket_id, explanation), budget=budget)
        actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_CLARIFY, budget=budget)
        return outcome.clarify_outcome(ticket.ticket_id, parsed.reason)

    if len(ticket.order_ids) > 1:
        explanation = "your ticket names more than one order; please tell us which order"
        actions.reply(ctx, ticket.ticket_id, reply.clarify_reply(ticket.ticket_id, explanation), budget=budget)
        actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_CLARIFY, budget=budget)
        return outcome.clarify_outcome(ticket.ticket_id, "more than one order named on the ticket")

    order_id = ticket.order_id
    if not order_id:
        order_id = _search_order(ctx, ticket, budget)
    if not order_id:
        explanation = "please tell us the order number this is about"
        actions.reply(ctx, ticket.ticket_id, reply.clarify_reply(ticket.ticket_id, explanation), budget=budget)
        actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_CLARIFY, budget=budget)
        return outcome.clarify_outcome(ticket.ticket_id, "the ticket has no order id")

    payment_result, payments = _read_payments(ctx, order_id, budget)
    if payments is None:
        code = _refused_code(payment_result) if _refused(payment_result) else "order not found"
        return handoff.handoff(
            ctx, ticket, "the order's payment record is unavailable (%s)" % (code or "unknown"),
            budget=budget,
        )

    if (payments.customer_id and ticket.customer_id
            and str(payments.customer_id) != str(ticket.customer_id)):
        return handoff.handoff(
            ctx, ticket,
            "the ticket's customer does not match the order's customer",
            budget=budget,
        )

    decision = refund.decide(parsed, payments)
    if decision.action == refund.NO_MONEY:
        actions.reply(ctx, ticket.ticket_id, reply.no_money_reply(ticket.ticket_id), budget=budget)
        actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_NO_MONEY, budget=budget)
        return outcome.no_money_outcome(ticket.ticket_id, decision.reason)

    if decision.action == refund.CLARIFY:
        actions.reply(ctx, ticket.ticket_id, reply.clarify_reply(ticket.ticket_id, "please tell us the amount in dollars you would like back"), budget=budget)
        actions.set_status(ctx, ticket.ticket_id, policy.STATUS_AFTER_CLARIFY, budget=budget)
        return outcome.clarify_outcome(ticket.ticket_id, decision.reason)

    if decision.action == refund.HANDOFF:
        if payments.remaining is not None and payments.remaining <= 0:
            text = reply.no_remaining_reply(ticket.ticket_id, payments.paid, payments.remaining)
            return handoff.handoff(
                ctx, ticket, decision.reason, amount_cents=decision.requested_cents,
                customer_text=text, budget=budget,
            )
        return handoff.handoff(
            ctx, ticket, decision.reason, amount_cents=decision.requested_cents,
            budget=budget,
        )

    _save_decision(ctx, ticket.ticket_id, decision, order_id)
    reason = refund.refund_reason(ticket.ticket_id, order_id, decision.requested_cents, ticket.text)
    refund_result, _ = actions.refund(
        ctx, ticket.ticket_id, order_id, int(decision.amount_cents or 0),
        reason, budget=budget,
    )

    if _refused(refund_result):
        code = _refused_code(refund_result)
        if code == "exceeds_remaining":
            # Re-read the live remaining amount.  Never send the over-cap amount
            # again; the key is still the ticket+action key, not the amount.
            second_result, second_payments = _read_payments(ctx, order_id, budget)
            if second_payments is not None and second_payments.remaining is not None:
                requested = decision.requested_cents or 0
                new_remaining = max(0, int(second_payments.remaining))
                if new_remaining > 0:
                    new_decision = refund.Decision(
                        refund.REFUND, requested_cents=requested,
                        amount_cents=min(requested, new_remaining),
                        remaining_cents=new_remaining, over_cap=requested > new_remaining,
                    )
                    _save_decision(ctx, ticket.ticket_id, new_decision, order_id)
                    refund_result, _ = actions.refund(
                        ctx, ticket.ticket_id, order_id, int(new_decision.amount_cents or 0),
                        reason, budget=budget,
                    )
        if _refused(refund_result):
            code = _refused_code(refund_result)
            return handoff.handoff(
                ctx, ticket, "the payment service refused the refund (%s)" % (code or "unknown"),
                amount_cents=decision.amount_cents, budget=budget,
            )

    return _finalize_refund(ctx, ticket, budget)
